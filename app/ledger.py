"""Bank mechanics: §10 decision pipeline, ledger settlement, holds, freezes, and analyst verdicts."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from . import facts, store

INCOMING_MONEY_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _dhaka_hour_bucket(ts: str) -> str:
    return datetime.fromisoformat(ts).astimezone(facts.DHAKA_TZ).strftime("%Y-%m-%dT%H")


def _format_facts(echoed: dict[str, Any]) -> str:
    if not echoed:
        return ""
    parts = []
    for k, v in echoed.items():
        if v is None:
            sval = "null"
        elif isinstance(v, bool):
            sval = "true" if v else "false"
        else:
            sval = str(v)
        parts.append(f"{k}={sval}")
    return "; facts: " + ", ".join(parts)


def process_money_event(
    conn: sqlite3.Connection, event: dict[str, Any]
) -> tuple[int, dict[str, Any], bool]:
    """Execute Problem Statement §10.2 steps 1-7 inside the active SQLite transaction."""
    sid = event["session_id"]
    seq = event["seq"]
    etype = event["type"]
    account_id = event["account_id"]
    amount = event["amount"]

    balance, frozen = conn.execute(
        "SELECT balance, frozen FROM accounts WHERE session_id = ? AND account_id = ?",
        (sid, account_id),
    ).fetchone()

    # Step 1: Money coming in (credits even into a frozen account; bypasses rules).
    if etype in INCOMING_MONEY_TYPES:
        new_bal = balance + amount
        conn.execute(
            "UPDATE accounts SET balance = ? WHERE session_id = ? AND account_id = ?",
            (new_bal, sid, account_id),
        )
        return (
            200,
            {
                "decision": "APPROVE",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
                "balance_after": new_bal,
                "explanation": (
                    f"APPROVE incoming {etype} of {amount} Taka to {account_id}; "
                    f"balance_after={new_bal}."
                ),
            },
            True,
        )

    # Step 2: Frozen source account.
    if frozen:
        return (
            200,
            {
                "decision": "DECLINE",
                "reason_codes": ["ACCOUNT_FROZEN"],
                "matched_rules": [],
                "actions": [],
                "balance_after": balance,
                "explanation": (
                    f"DECLINE {etype} of {amount} Taka from {account_id} "
                    f"(ACCOUNT_FROZEN); balance_after={balance}."
                ),
            },
            True,
        )

    # Step 3: Insufficient available funds.
    if balance < amount:
        return (
            200,
            {
                "decision": "DECLINE",
                "reason_codes": ["INSUFFICIENT_FUNDS"],
                "matched_rules": [],
                "actions": [],
                "balance_after": balance,
                "explanation": (
                    f"DECLINE {etype} of {amount} Taka from {account_id} "
                    f"(INSUFFICIENT_FUNDS: available={balance}); balance_after={balance}."
                ),
            },
            True,
        )

    # Step 4: Rule engine.
    hold_capacity, rules_json = conn.execute(
        "SELECT hold_capacity_per_hour, rules_json FROM sessions WHERE session_id = ?",
        (sid,),
    ).fetchone()
    compiled_rules = json.loads(rules_json)
    history = store.load_history(conn, sid)
    confirmed_payees = {
        row[0]
        for row in conn.execute(
            "SELECT payee_account_id FROM confirmed_fraud_payees WHERE session_id = ?",
            (sid,),
        ).fetchall()
    }

    outcome, echoed_facts = facts.evaluate_with_facts(
        event,
        history,
        compiled_rules,
        account_balance=balance,
        confirmed_fraud_payees=confirmed_payees,
    )
    decision: str = outcome["decision"]
    reason_codes: list[str] = list(outcome["reason_codes"])
    matched_rules: list[str] = list(outcome["matched_rules"])
    should_freeze: bool = bool(outcome["freeze"])

    # Step 5: Hourly hold capacity (Dhaka clock date+hour).
    capacity_note = ""
    if decision == "HOLD":
        hour_bucket = _dhaka_hour_bucket(event["ts"])
        row = conn.execute(
            "SELECT used_count FROM hourly_hold_usage WHERE session_id = ? AND hour_bucket = ?",
            (sid, hour_bucket),
        ).fetchone()
        used = row[0] if row is not None else 0
        if used >= hold_capacity:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
            capacity_note = " (HOLD overridden by HOLD_CAPACITY_EXCEEDED)"
        else:
            conn.execute(
                """
                INSERT INTO hourly_hold_usage (session_id, hour_bucket, used_count)
                VALUES (?, ?, 1)
                ON CONFLICT(session_id, hour_bucket)
                DO UPDATE SET used_count = used_count + 1
                """,
                (sid, hour_bucket),
            )

    # Step 6: Freeze only on final DECLINE with a matched freezing DECLINE rule.
    if decision == "DECLINE" and should_freeze:
        actions = [{"type": "FREEZE", "account_id": account_id}]
        conn.execute(
            "UPDATE accounts SET frozen = 1 WHERE session_id = ? AND account_id = ?",
            (sid, account_id),
        )
    else:
        actions = []

    # Step 7: Apply money effect and compute balance_after.
    if decision == "APPROVE":
        conn.execute(
            "UPDATE accounts SET balance = balance - ? WHERE session_id = ? AND account_id = ?",
            (amount, sid, account_id),
        )
        if etype == "TRANSFER" and event["rail"] == "INTERNAL":
            recipient = event["counterparty"]["account_id"]
            conn.execute(
                "UPDATE accounts SET balance = balance + ? WHERE session_id = ? AND account_id = ?",
                (amount, sid, recipient),
            )
    elif decision == "HOLD":
        conn.execute(
            "UPDATE accounts SET balance = balance - ? WHERE session_id = ? AND account_id = ?",
            (amount, sid, account_id),
        )
        recipient = (
            event["counterparty"]["account_id"]
            if (etype == "TRANSFER" and event["rail"] == "INTERNAL")
            else None
        )
        conn.execute(
            """
            INSERT INTO holds (session_id, seq, source_account_id, amount, recipient_account_id, status)
            VALUES (?, ?, ?, ?, ?, 'OPEN')
            """,
            (sid, seq, account_id, amount, recipient),
        )

    balance_after = conn.execute(
        "SELECT balance FROM accounts WHERE session_id = ? AND account_id = ?",
        (sid, account_id),
    ).fetchone()[0]

    rule_desc = ", ".join(matched_rules) if matched_rules else "default"
    reasons_desc = ", ".join(reason_codes)
    freeze_note = f"; froze {account_id}" if actions else ""
    explanation = (
        f"{decision} by {rule_desc} ({reasons_desc}){capacity_note}{freeze_note}"
        f"{_format_facts(echoed_facts)}; balance_after={balance_after}."
    )

    return (
        200,
        {
            "decision": decision,
            "reason_codes": reason_codes,
            "matched_rules": matched_rules,
            "actions": actions,
            "balance_after": balance_after,
            "facts": echoed_facts,
            "explanation": explanation,
        },
        True,
    )


def process_analyst_verdict(
    conn: sqlite3.Connection, event: dict[str, Any]
) -> tuple[int, dict[str, Any], bool]:
    """Execute Problem Statement §10.4 inside the active SQLite transaction."""
    sid = event["session_id"]
    ref_seq = event["ref_seq"]
    verdict = event["verdict"]

    hold = conn.execute(
        """
        SELECT source_account_id, amount, recipient_account_id, status
        FROM holds WHERE session_id = ? AND seq = ?
        """,
        (sid, ref_seq),
    ).fetchone()

    if hold is not None and hold[3] == "OPEN":
        src_acct, amount, recipient_acct, _status = hold
        if verdict == "FRAUD":
            conn.execute(
                "UPDATE accounts SET balance = balance + ? WHERE session_id = ? AND account_id = ?",
                (amount, sid, src_acct),
            )
            conn.execute(
                "UPDATE holds SET status = 'FRAUD' WHERE session_id = ? AND seq = ?",
                (sid, ref_seq),
            )
        else:  # LEGIT
            if recipient_acct is not None:
                conn.execute(
                    "UPDATE accounts SET balance = balance + ? WHERE session_id = ? AND account_id = ?",
                    (amount, sid, recipient_acct),
                )
            conn.execute(
                "UPDATE holds SET status = 'LEGIT' WHERE session_id = ? AND seq = ?",
                (sid, ref_seq),
            )

    if verdict == "FRAUD":
        ref_row = conn.execute(
            "SELECT type, event_json FROM events WHERE session_id = ? AND seq = ?",
            (sid, ref_seq),
        ).fetchone()
        if ref_row is not None and ref_row[0] == "TRANSFER":
            payee_acct = json.loads(ref_row[1])["counterparty"]["account_id"]
            conn.execute(
                """
                INSERT OR IGNORE INTO confirmed_fraud_payees (session_id, payee_account_id)
                VALUES (?, ?)
                """,
                (sid, payee_acct),
            )

    return 200, ACK, True
