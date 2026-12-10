"""Durable SQLite storage for Night Watch sessions, deliveries, skips, and history.

All writes run inside explicit BEGIN IMMEDIATE ... COMMIT/ROLLBACK transactions
so a response, its cursor advance, and any state changes persist atomically.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Callable

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    config_json TEXT NOT NULL,
    night_start TEXT NOT NULL,
    night_end TEXT NOT NULL,
    hold_capacity_per_hour INTEGER NOT NULL,
    gap_timeout_ms INTEGER NOT NULL,
    next_seq INTEGER NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0,
    rules_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    session_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    balance INTEGER NOT NULL,
    frozen INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, account_id)
);

CREATE TABLE IF NOT EXISTS deliveries (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    ts TEXT NOT NULL,
    payload_canon TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);

CREATE TABLE IF NOT EXISTS skipped_ranges (
    session_id TEXT NOT NULL,
    start_seq INTEGER NOT NULL,
    end_seq INTEGER NOT NULL,
    PRIMARY KEY (session_id, start_seq)
);

CREATE TABLE IF NOT EXISTS events (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    ts TEXT NOT NULL,
    customer_id TEXT,
    account_id TEXT,
    event_json TEXT NOT NULL,
    decision TEXT,
    PRIMARY KEY (session_id, seq)
);

CREATE TABLE IF NOT EXISTS holds (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    source_account_id TEXT NOT NULL,
    amount INTEGER NOT NULL,
    recipient_account_id TEXT,
    status TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);

CREATE TABLE IF NOT EXISTS hourly_hold_usage (
    session_id TEXT NOT NULL,
    hour_bucket TEXT NOT NULL,
    used_count INTEGER NOT NULL,
    PRIMARY KEY (session_id, hour_bucket)
);

CREATE TABLE IF NOT EXISTS confirmed_fraud_payees (
    session_id TEXT NOT NULL,
    payee_account_id TEXT NOT NULL,
    PRIMARY KEY (session_id, payee_account_id)
);
"""


@dataclass
class DeliveryRecord:
    payload_canon: str
    status_code: int
    body: dict[str, Any]


@dataclass
class SessionSnapshot:
    session_id: str
    gap_timeout_ms: int
    next_seq: int
    closed: bool
    accounts: dict[str, int]
    deliveries: dict[int, DeliveryRecord]
    skipped_ranges: list[tuple[int, int]]
    compiled_rules: dict[str, Any]


def open_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA_SQL)
    return conn


def _in_tx(conn: sqlite3.Connection, fn: Callable[[], Any]) -> Any:
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = fn()
        conn.execute("COMMIT")
        return result
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def load_session(conn: sqlite3.Connection, session_id: str) -> SessionSnapshot | None:
    row = conn.execute(
        "SELECT gap_timeout_ms, next_seq, closed, rules_json FROM sessions WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    gap_timeout_ms, next_seq, closed, rules_json = row

    accounts = {
        acct_id: bal
        for acct_id, bal in conn.execute(
            "SELECT account_id, balance FROM accounts WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    }

    deliveries = {
        seq: DeliveryRecord(
            payload_canon=canon,
            status_code=status,
            body=json.loads(resp_json),
        )
        for seq, canon, status, resp_json in conn.execute(
            "SELECT seq, payload_canon, status_code, response_json "
            "FROM deliveries WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()
    }

    skipped_ranges = [
        (s, e)
        for s, e in conn.execute(
            "SELECT start_seq, end_seq FROM skipped_ranges "
            "WHERE session_id = ? ORDER BY start_seq",
            (session_id,),
        ).fetchall()
    ]

    return SessionSnapshot(
        session_id=session_id,
        gap_timeout_ms=gap_timeout_ms,
        next_seq=next_seq,
        closed=bool(closed),
        accounts=accounts,
        deliveries=deliveries,
        skipped_ranges=skipped_ranges,
        compiled_rules=json.loads(rules_json),
    )


def commit_session_start(
    conn: sqlite3.Connection,
    event: dict[str, Any],
    payload_canon: str,
    status_code: int,
    body: dict[str, Any],
    compiled_rules: dict[str, Any],
) -> SessionSnapshot:
    sid = event["session_id"]
    cfg = event["config"]
    resp_json = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    event_json = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
    cfg_json = json.dumps(cfg, separators=(",", ":"), ensure_ascii=False)
    rules_json = json.dumps(compiled_rules, separators=(",", ":"), ensure_ascii=False)

    def _work() -> SessionSnapshot:
        conn.execute(
            """
            INSERT INTO sessions (
                session_id, config_json, night_start, night_end,
                hold_capacity_per_hour, gap_timeout_ms, next_seq, closed, rules_json
            ) VALUES (?, ?, ?, ?, ?, ?, 2, 0, ?)
            """,
            (
                sid,
                cfg_json,
                cfg["night_start"],
                cfg["night_end"],
                cfg["hold_capacity_per_hour"],
                cfg["gap_timeout_ms"],
                rules_json,
            ),
        )
        accounts: dict[str, int] = {}
        for acct in cfg["accounts"]:
            conn.execute(
                """
                INSERT INTO accounts (session_id, account_id, customer_id, balance, frozen)
                VALUES (?, ?, ?, ?, 0)
                """,
                (sid, acct["account_id"], acct["customer_id"], acct["balance"]),
            )
            accounts[acct["account_id"]] = acct["balance"]

        conn.execute(
            """
            INSERT INTO deliveries (session_id, seq, type, ts, payload_canon, status_code, response_json)
            VALUES (?, 1, 'SESSION_START', ?, ?, ?, ?)
            """,
            (sid, event["ts"], payload_canon, status_code, resp_json),
        )
        conn.execute(
            """
            INSERT INTO events (session_id, seq, type, ts, customer_id, account_id, event_json, decision)
            VALUES (?, 1, 'SESSION_START', ?, NULL, NULL, ?, ?)
            """,
            (sid, event["ts"], event_json, body.get("decision")),
        )
        return SessionSnapshot(
            session_id=sid,
            gap_timeout_ms=cfg["gap_timeout_ms"],
            next_seq=2,
            closed=False,
            accounts=accounts,
            deliveries={1: DeliveryRecord(payload_canon, status_code, body)},
            skipped_ranges=[],
            compiled_rules=compiled_rules,
        )

    return _in_tx(conn, _work)


def load_history(conn: sqlite3.Connection, session_id: str) -> list[dict[str, Any]]:
    """Return every committed event for session_id in ascending seq order."""
    rows = conn.execute(
        "SELECT event_json FROM events WHERE session_id = ? ORDER BY seq",
        (session_id,),
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def update_session_rules(
    conn: sqlite3.Connection,
    session_id: str,
    compiled_rules: dict[str, Any],
) -> None:
    rules_json = json.dumps(compiled_rules, separators=(",", ":"), ensure_ascii=False)
    conn.execute(
        "UPDATE sessions SET rules_json = ? WHERE session_id = ?",
        (rules_json, session_id),
    )


def commit_skip_range(
    conn: sqlite3.Connection,
    session_id: str,
    start_seq: int,
    end_seq: int,
    new_next_seq: int,
) -> None:
    def _work() -> None:
        conn.execute(
            "INSERT INTO skipped_ranges (session_id, start_seq, end_seq) VALUES (?, ?, ?)",
            (session_id, start_seq, end_seq),
        )
        conn.execute(
            "UPDATE sessions SET next_seq = ? WHERE session_id = ?",
            (new_next_seq, session_id),
        )

    _in_tx(conn, _work)


def commit_event_step(
    conn: sqlite3.Connection,
    event: dict[str, Any],
    payload_canon: str,
    apply_fn: Callable[[sqlite3.Connection, dict[str, Any]], tuple[int, dict[str, Any], bool]],
) -> tuple[int, dict[str, Any], bool]:
    """Run apply_fn and, if should_commit is True, persist delivery + history + cursor atomically."""
    sid = event["session_id"]
    seq = event["seq"]
    etype = event["type"]
    ts = event["ts"]
    cust_id = event["customer"]["id"] if isinstance(event.get("customer"), dict) else None
    acct_id = event.get("account_id")
    event_json = json.dumps(event, separators=(",", ":"), ensure_ascii=False)

    conn.execute("BEGIN IMMEDIATE")
    try:
        status_code, body, should_commit = apply_fn(conn, event)
        if not should_commit:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            return status_code, body, False

        resp_json = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO deliveries (session_id, seq, type, ts, payload_canon, status_code, response_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, seq, etype, ts, payload_canon, status_code, resp_json),
        )
        conn.execute(
            """
            INSERT INTO events (session_id, seq, type, ts, customer_id, account_id, event_json, decision)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, seq, etype, ts, cust_id, acct_id, event_json, body.get("decision")),
        )
        closed_inc = 1 if etype == "SESSION_END" else 0
        conn.execute(
            "UPDATE sessions SET next_seq = ?, closed = MAX(closed, ?) WHERE session_id = ?",
            (seq + 1, closed_inc, sid),
        )
        conn.execute("COMMIT")
        return status_code, body, True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
