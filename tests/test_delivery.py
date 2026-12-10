"""Phase 3 tests: per-session ordering, gap deadlines, coalescing, replay, isolation, restart."""
from __future__ import annotations

import asyncio
import copy
import json
import sqlite3
import time
from typing import Any

import httpx
import pytest

from app import main
from app.coordinator import ACK, PURE_ACK_TYPES

TS = "2026-12-10T22:30:00+06:00"
CUSTOMER = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 100,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}
RULES = {
    "version": "R-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [{
        "id": "R-1",
        "priority": 10,
        "enabled": True,
        "text": "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
    }],
}


def make_start(sid: str = "S-1", gap_timeout_ms: int = 1500, balance: int = 80000) -> dict[str, Any]:
    return {
        "session_id": sid,
        "seq": 1,
        "type": "SESSION_START",
        "ts": TS,
        "received_at": TS,
        "config": {
            "night_start": TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
            "rules": RULES,
        },
    }


def make_login(sid: str = "S-1", seq: int = 2, device_id: str = "D-1", success: bool = True) -> dict[str, Any]:
    return {
        "session_id": sid,
        "seq": seq,
        "type": "LOGIN",
        "ts": TS,
        "received_at": TS,
        "customer": CUSTOMER,
        "device_id": device_id,
        "geo": "Dhaka",
        "success": success,
    }


def make_sim_swap(sid: str = "S-1", seq: int = 4) -> dict[str, Any]:
    return {
        "session_id": sid,
        "seq": seq,
        "type": "SIM_SWAP",
        "ts": TS,
        "received_at": TS,
        "customer": CUSTOMER,
    }


def make_end(sid: str = "S-1", seq: int = 5) -> dict[str, Any]:
    return {
        "session_id": sid,
        "seq": seq,
        "type": "SESSION_END",
        "ts": TS,
        "received_at": TS,
    }


async def post_json(client: httpx.AsyncClient, payload: dict[str, Any] | str) -> httpx.Response:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return await client.post("/decide", content=content)


def make_stateful_processor(calls: list[tuple[str, int]]):
    """Test processor that records execution order and returns distinct bodies per seq."""
    def proc(conn: sqlite3.Connection, event: dict[str, Any]) -> tuple[int, dict[str, Any], bool]:
        sid = event["session_id"]
        seq = event["seq"]
        etype = event["type"]
        calls.append((sid, seq))
        if etype == "RULES_UPDATE":
            return 422, {"error": "COMPILATION_FAILED"}, True
        if etype == "TRANSFER":
            bal = conn.execute(
                "SELECT balance FROM accounts WHERE session_id = ? AND account_id = ?",
                (sid, event["account_id"]),
            ).fetchone()[0]
            new_bal = bal - event["amount"]
            conn.execute(
                "UPDATE accounts SET balance = ? WHERE session_id = ? AND account_id = ?",
                (new_bal, sid, event["account_id"]),
            )
            return 200, {
                "decision": "APPROVE",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
                "balance_after": new_bal,
                "facts": {},
                "explanation": f"approved seq {seq}",
            }, True
        if etype in PURE_ACK_TYPES:
            return 200, {
                "decision": "ACK",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
                "seen_order": [s for (x_sid, s) in calls if x_sid == sid],
            }, True
        return 501, {"error": "NOT_IMPLEMENTED"}, False
    return proc


def test_4_arrives_before_3_without_awaiting_4(tmp_path):
    async def _run():
        calls: list[tuple[str, int]] = []
        app = main.create_app(str(tmp_path / "ooo.db"), processor=make_stateful_processor(calls))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (await post_json(client, make_start(gap_timeout_ms=1500))).status_code == 200
                assert (await post_json(client, make_login(seq=2))).status_code == 200

                t0 = time.monotonic()
                task4 = asyncio.create_task(post_json(client, make_sim_swap(seq=4)))
                await asyncio.sleep(0.04)
                assert not task4.done(), "seq 4 must wait for missing seq 3"

                r3 = await post_json(client, make_login(seq=3))
                r4 = await task4
                elapsed = time.monotonic() - t0

                assert r3.status_code == 200 and r4.status_code == 200
                assert calls == [("S-1", 2), ("S-1", 3), ("S-1", 4)]
                assert r3.json()["seen_order"] == [2, 3]
                assert r4.json()["seen_order"] == [2, 3, 4]
                assert elapsed < 0.8, f"seq 4 should wake immediately on seq 3, took {elapsed:.3f}s"
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_night0_wave_seqs_1_to_4(tmp_path):
    async def _run():
        deliveries = json.load(open("problem_set/Night_Watch_Night_0.json"))["deliveries"]
        app = main.create_app(str(tmp_path / "night0.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                r1 = await post_json(client, deliveries[0]["event"])
                assert (r1.status_code, r1.json()) == (200, ACK)
                r2 = await post_json(client, deliveries[1]["event"])
                assert (r2.status_code, r2.json()) == (200, ACK)

                # Wave: send seq 4 before seq 3 without awaiting 4.
                t4 = asyncio.create_task(post_json(client, deliveries[3]["event"]))
                await asyncio.sleep(0.03)
                assert not t4.done()
                r3 = await post_json(client, deliveries[2]["event"])
                r4 = await t4
                assert (r3.status_code, r3.json()) == (200, ACK)
                assert (r4.status_code, r4.json()) == (200, ACK)
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_pending_duplicate_coalescing_and_mismatch(tmp_path):
    async def _run():
        calls: list[tuple[str, int]] = []
        app = main.create_app(str(tmp_path / "coalesce.db"), processor=make_stateful_processor(calls))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=1500))

                ev3 = make_login(seq=3, device_id="D-WAIT")
                t3a = asyncio.create_task(post_json(client, ev3))
                await asyncio.sleep(0.02)

                # Identical pending duplicate (different key order) coalesces and waits.
                reordered = json.dumps(ev3, sort_keys=True)
                t3b = asyncio.create_task(post_json(client, reordered))
                await asyncio.sleep(0.02)
                assert not t3a.done() and not t3b.done()

                # Different payload on pending seq 3 immediately gets 409 PAYLOAD_MISMATCH.
                changed = make_login(seq=3, device_id="D-OTHER")
                rmis = await post_json(client, changed)
                assert (rmis.status_code, rmis.json()) == (409, {"error": "PAYLOAD_MISMATCH"})

                # Deliver seq 2; both pending seq 3 callers get exact same body with one execution.
                r2 = await post_json(client, make_login(seq=2))
                r3a, r3b = await asyncio.gather(t3a, t3b)
                assert r2.status_code == 200
                assert r3a.status_code == 200 and r3b.status_code == 200
                assert r3a.json() == r3b.json()
                assert calls == [("S-1", 2), ("S-1", 3)]
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_completed_duplicate_replay_after_updates_and_end(tmp_path):
    async def _run():
        calls: list[tuple[str, int]] = []
        app = main.create_app(str(tmp_path / "replay.db"), processor=make_stateful_processor(calls))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(balance=5000))
                t2 = {
                    "session_id": "S-1",
                    "seq": 2,
                    "type": "TRANSFER",
                    "ts": TS,
                    "received_at": TS,
                    "customer": CUSTOMER,
                    "account_id": "A-1",
                    "amount": 1200,
                    "rail": "NPSB",
                    "device_id": "D-1",
                    "geo": "Dhaka",
                    "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
                }
                r2 = await post_json(client, t2)
                assert r2.status_code == 200 and r2.json()["balance_after"] == 3800

                # Commit a 422 COMPILATION_FAILED at seq 3 (takes its turn and must replay as 422).
                u3 = {"session_id": "S-1", "seq": 3, "type": "RULES_UPDATE", "ts": TS, "received_at": TS, "rules": RULES}
                r3 = await post_json(client, u3)
                assert (r3.status_code, r3.json()) == (422, {"error": "COMPILATION_FAILED"})

                # Another transfer at seq 4 lowers balance further to 3300, then SESSION_END at seq 5.
                t4 = {**t2, "seq": 4, "amount": 500}
                r4 = await post_json(client, t4)
                assert r4.status_code == 200 and r4.json()["balance_after"] == 3300
                r5 = await post_json(client, make_end(seq=5))
                assert r5.status_code == 200

                before_calls = list(calls)
                # Replays after later balance changes and SESSION_END return exact original responses!
                rep2 = await post_json(client, json.dumps(t2, sort_keys=True))
                rep3 = await post_json(client, u3)
                rep5 = await post_json(client, make_end(seq=5))
                assert (rep2.status_code, rep2.json()) == (200, r2.json())
                assert (rep3.status_code, rep3.json()) == (422, {"error": "COMPILATION_FAILED"})
                assert (rep5.status_code, rep5.json()) == (200, r5.json())
                assert calls == before_calls

                # Changed payloads (including type differences) get 409 PAYLOAD_MISMATCH.
                bad2 = copy.deepcopy(t2)
                bad2["amount"] = 1201
                assert (await post_json(client, bad2)).status_code == 409
                assert (await post_json(client, bad2)).json() == {"error": "PAYLOAD_MISMATCH"}
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_gap_expiry_multi_slot_skip_and_stale_seq(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "gap.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=150))

                # Drop seqs 2, 3, 4 and send seq 5.
                t0 = time.monotonic()
                r5 = await post_json(client, make_sim_swap(seq=5))
                elapsed = time.monotonic() - t0
                assert (r5.status_code, r5.json()) == (200, ACK)
                assert 0.12 <= elapsed < 0.7

                # Late copies of 2, 3, 4 must all return 409 STALE_SEQ.
                for late_seq in (2, 3, 4):
                    rl = await post_json(client, make_login(seq=late_seq))
                    assert (rl.status_code, rl.json()) == (409, {"error": "STALE_SEQ"})

                # Subsequent seq 6 proceeds immediately without waiting.
                t1 = time.monotonic()
                r6 = await post_json(client, make_end(seq=6))
                assert (r6.status_code, r6.json()) == (200, ACK)
                assert time.monotonic() - t1 < 0.1
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_later_arrivals_do_not_reset_gap_deadline(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "noreset.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=260))

                # Drop seq 2. Send 3 at t=0, then 4 at t=100ms, then 5 at t=200ms.
                t0 = time.monotonic()
                t3 = asyncio.create_task(post_json(client, make_login(seq=3)))
                await asyncio.sleep(0.10)
                t4 = asyncio.create_task(post_json(client, make_sim_swap(seq=4)))
                await asyncio.sleep(0.10)
                t5 = asyncio.create_task(post_json(client, make_end(seq=5)))

                r3, r4, r5 = await asyncio.gather(t3, t4, t5)
                elapsed = time.monotonic() - t0

                assert all(r.status_code == 200 and r.json() == ACK for r in (r3, r4, r5))
                # If the deadline had reset on seq 5 (t=200ms), elapsed would be >= 460ms.
                assert elapsed < 0.40, f"gap deadline was extended by later arrivals ({elapsed:.3f}s)"
                assert (await post_json(client, make_login(seq=2))).status_code == 409
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_default_1500ms_gap_deadline(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "gap1500.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=1500))
                t0 = time.monotonic()
                r3 = await post_json(client, make_login(seq=3))
                elapsed = time.monotonic() - t0
                assert (r3.status_code, r3.json()) == (200, ACK)
                assert 1.4 <= elapsed < 2.5
                r2_late = await post_json(client, make_login(seq=2))
                assert (r2_late.status_code, r2_late.json()) == (409, {"error": "STALE_SEQ"})
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_client_cancel_does_not_break_coalesced_waiter(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "cancel.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=1500))
                ev3 = make_login(seq=3)
                t3a = asyncio.create_task(post_json(client, ev3))
                t3b = asyncio.create_task(post_json(client, ev3))
                await asyncio.sleep(0.03)
                t3a.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await t3a

                r2 = await post_json(client, make_login(seq=2))
                r3b = await t3b
                assert (r2.status_code, r2.json()) == (200, ACK)
                assert (r3b.status_code, r3b.json()) == (200, ACK)
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_concurrent_sessions_are_isolated(tmp_path):
    async def _run():
        calls: list[tuple[str, int]] = []
        app = main.create_app(str(tmp_path / "iso.db"), processor=make_stateful_processor(calls))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Two nights share account_id A-1, customer C-1, and seqs 1..4.
                await post_json(client, make_start(sid="S-SLOW", gap_timeout_ms=900, balance=1000))
                await post_json(client, make_start(sid="S-FAST", gap_timeout_ms=900, balance=9999))

                # S-SLOW blocks on missing seq 2.
                slow_task = asyncio.create_task(post_json(client, make_login(sid="S-SLOW", seq=3)))
                await asyncio.sleep(0.02)
                assert not slow_task.done()

                # S-FAST must progress immediately and keep its own balance and history.
                t0 = time.monotonic()
                r_fast2 = await post_json(client, make_login(sid="S-FAST", seq=2))
                r_fast3 = await post_json(client, {
                    "session_id": "S-FAST", "seq": 3, "type": "TRANSFER", "ts": TS, "received_at": TS,
                    "customer": CUSTOMER, "account_id": "A-1", "amount": 500, "rail": "NPSB",
                    "device_id": "D-1", "geo": "Dhaka",
                    "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
                })
                assert r_fast2.status_code == 200
                assert r_fast3.status_code == 200 and r_fast3.json()["balance_after"] == 9499
                assert time.monotonic() - t0 < 0.3
                assert not slow_task.done()

                r_slow3 = await slow_task
                assert r_slow3.status_code == 200

                # Burst across 10 concurrent sessions (30 requests).
                async def run_night(i: int):
                    sid = f"BURST-{i}"
                    assert (await post_json(client, make_start(sid=sid, gap_timeout_ms=200))).status_code == 200
                    t_b3 = asyncio.create_task(post_json(client, make_login(sid=sid, seq=3)))
                    r_b2 = await post_json(client, make_login(sid=sid, seq=2))
                    r_b3 = await t_b3
                    assert r_b2.status_code == 200 and r_b3.status_code == 200

                await asyncio.gather(*(run_night(i) for i in range(10)))
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_atomic_rollback_on_processor_failure(tmp_path):
    async def _run():
        fail_once = {"flag": True}

        def flaky(conn: sqlite3.Connection, event: dict[str, Any]):
            if event["type"] == "TRANSFER":
                conn.execute(
                    "UPDATE accounts SET balance = balance - ? WHERE session_id = ? AND account_id = ?",
                    (event["amount"], event["session_id"], event["account_id"]),
                )
                if fail_once["flag"]:
                    fail_once["flag"] = False
                    raise RuntimeError("simulated crash mid-step")
                bal = conn.execute(
                    "SELECT balance FROM accounts WHERE session_id = ? AND account_id = ?",
                    (event["session_id"], event["account_id"]),
                ).fetchone()[0]
                return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                             "actions": [], "balance_after": bal, "facts": {}, "explanation": "ok"}, True
            return 200, ACK, True

        db_file = str(tmp_path / "atomic.db")
        app = main.create_app(db_file, processor=flaky)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
            ) as client:
                await post_json(client, make_start(balance=5000))
                tx = {
                    "session_id": "S-1", "seq": 2, "type": "TRANSFER", "ts": TS, "received_at": TS,
                    "customer": CUSTOMER, "account_id": "A-1", "amount": 1000, "rail": "NPSB",
                    "device_id": "D-1", "geo": "Dhaka",
                    "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
                }
                r_err = await post_json(client, tx)
                assert r_err.status_code == 500

                # DB balance must still be 5000 and seq 2 must still be unconsumed.
                conn = sqlite3.connect(db_file)
                bal = conn.execute("SELECT balance FROM accounts WHERE session_id='S-1'").fetchone()[0]
                next_seq = conn.execute("SELECT next_seq FROM sessions WHERE session_id='S-1'").fetchone()[0]
                conn.close()
                assert (bal, next_seq) == (5000, 2)

                # Retry same seq 2 succeeds cleanly with balance 4000.
                r_ok = await post_json(client, tx)
                assert r_ok.status_code == 200 and r_ok.json()["balance_after"] == 4000
        finally:
            app.state.manager.close()


    asyncio.run(_run())
def test_retry_after_restart_preserves_replays_stale_and_cursor(tmp_path):
    async def _run():
        db_file = str(tmp_path / "restart.db")
        calls1: list[tuple[str, int]] = []
        app1 = main.create_app(db_file, processor=make_stateful_processor(calls1))
        tx2 = {
            "session_id": "S-1", "seq": 2, "type": "TRANSFER", "ts": TS, "received_at": TS,
            "customer": CUSTOMER, "account_id": "A-1", "amount": 750, "rail": "NPSB",
            "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
        }
        ev4 = make_sim_swap(seq=4)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app1), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=100, balance=4000))
                r2 = await post_json(client, tx2)
                assert r2.status_code == 200 and r2.json()["balance_after"] == 3250
                # Skip seq 3 by letting seq 4 time out.
                r4 = await post_json(client, ev4)
                assert r4.status_code == 200
        finally:
            app1.state.manager.close()

        # Restart with a fresh SessionManager on the same SQLite DB.
        # For already-committed seqs, processor must NOT be called again.
        calls2: list[tuple[str, int]] = []

        def post_restart_proc(conn: sqlite3.Connection, event: dict[str, Any]):
            if event["seq"] <= 4:
                raise AssertionError("committed seq must replay without re-running processor")
            return make_stateful_processor(calls2)(conn, event)

        app2 = main.create_app(db_file, processor=post_restart_proc)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app2), base_url="http://test"
            ) as client:
                # Exact replay of seq 1, seq 2 (with rich balance_after), seq 4.
                rep1 = await post_json(client, make_start(gap_timeout_ms=100, balance=4000))
                rep2 = await post_json(client, tx2)
                rep4 = await post_json(client, ev4)
                assert (rep1.status_code, rep1.json()) == (200, ACK)
                assert (rep2.status_code, rep2.json()) == (200, r2.json())
                assert (rep4.status_code, rep4.json()) == (200, r4.json())

                # Mismatch on committed seq after restart -> 409 PAYLOAD_MISMATCH.
                bad2 = {**tx2, "amount": 751}
                rmis = await post_json(client, bad2)
                assert (rmis.status_code, rmis.json()) == (409, {"error": "PAYLOAD_MISMATCH"})

                # Late copy of skipped seq 3 after restart -> 409 STALE_SEQ.
                rlate = await post_json(client, make_login(seq=3))
                assert (rlate.status_code, rlate.json()) == (409, {"error": "STALE_SEQ"})

                # New seq 5 continues from restored cursor (next_seq=5) and seq 7 uses restored gap_timeout_ms=100.
                r5 = await post_json(client, make_login(seq=5))
                assert r5.status_code == 200
                r7 = await post_json(client, make_end(seq=7))
                assert r7.status_code == 200
                assert (await post_json(client, make_login(seq=6))).status_code == 409
                assert calls2 == [("S-1", 5), ("S-1", 7)]
        finally:
            app2.state.manager.close()
    asyncio.run(_run())


def test_partial_drain_preserves_remaining_gap_deadline(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "partial.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start(gap_timeout_ms=250))
                t0 = time.monotonic()
                # Drop 2 and 4; send 5 at t=0, 3 at t=50ms, 2 at t=100ms.
                t5 = asyncio.create_task(post_json(client, make_end(seq=5)))
                await asyncio.sleep(0.05)
                t3 = asyncio.create_task(post_json(client, make_login(seq=3)))
                await asyncio.sleep(0.05)
                r2 = await post_json(client, make_login(seq=2))
                r3 = await t3
                assert r2.status_code == 200 and r3.status_code == 200
                assert time.monotonic() - t0 < 0.22
                assert not t5.done()

                r5 = await t5
                elapsed = time.monotonic() - t0
                assert r5.status_code == 200
                assert elapsed < 0.38
                assert (await post_json(client, make_login(seq=4))).status_code == 409
        finally:
            app.state.manager.close()
    asyncio.run(_run())


def test_in_flight_coalescing_while_processing_head(tmp_path):
    async def _run():
        calls: list[int] = []

        def slow_proc(conn: sqlite3.Connection, event: dict[str, Any]):
            calls.append(event["seq"])
            time.sleep(0.08)
            return 200, {**ACK, "seq_echo": event["seq"]}, True

        app = main.create_app(str(tmp_path / "inflight.db"), processor=slow_proc)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await post_json(client, make_start())
                ev2 = make_login(seq=2)
                t2a = asyncio.create_task(post_json(client, ev2))
                await asyncio.sleep(0.01)
                t2b = asyncio.create_task(post_json(client, json.dumps(ev2, sort_keys=True)))
                t2_bad = asyncio.create_task(post_json(client, make_login(seq=2, device_id="DIFF")))
                r2a, r2b, rbad = await asyncio.gather(t2a, t2b, t2_bad)
                assert r2a.status_code == 200 and r2b.status_code == 200
                assert r2a.json() == r2b.json() == {**ACK, "seq_echo": 2}
                assert (rbad.status_code, rbad.json()) == (409, {"error": "PAYLOAD_MISMATCH"})
                assert calls == [2]
        finally:
            app.state.manager.close()
    asyncio.run(_run())


def test_concurrent_starts_serialized(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "starts.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                s1 = make_start(balance=1000)
                s2 = make_start(balance=1000)
                s_diff = make_start(balance=2000)
                r1, r2, r3 = await asyncio.gather(
                    post_json(client, s1),
                    post_json(client, s2),
                    post_json(client, s_diff),
                )
                codes = sorted([r1.status_code, r2.status_code, r3.status_code])
                assert codes in ([200, 200, 409], [200, 409, 409])
                assert r3.status_code == 409 or (r1.status_code == 409 and r2.status_code == 409)
        finally:
            app.state.manager.close()
    asyncio.run(_run())


def test_received_at_change_is_duplicate_across_lifecycle(tmp_path):
    """Organizer ruling: changed received_at alone is a duplicate; any other change is PAYLOAD_MISMATCH."""
    async def _run():
        db_file = str(tmp_path / "recv_at.db")
        app = main.create_app(db_file)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. SESSION_START duplicate with different received_at -> exact replay; changed ts -> 409
                start1 = make_start(balance=5000, gap_timeout_ms=1500)
                r_s1 = await post_json(client, start1)
                assert (r_s1.status_code, r_s1.json()) == (200, ACK)
                start_later_recv = {**start1, "received_at": "2026-12-10T22:30:09+06:00"}
                r_s1_dup = await post_json(client, start_later_recv)
                assert (r_s1_dup.status_code, r_s1_dup.json()) == (200, ACK)
                start_diff_ts = {**start1, "ts": "2026-12-10T22:30:01+06:00"}
                assert (await post_json(client, start_diff_ts)).status_code == 409

                # 2. Pending out-of-order seq 3: duplicate with different received_at coalesces!
                ev3 = make_login(seq=3, device_id="D-PEND")
                ev3_later_recv = {**ev3, "received_at": "2026-12-10T22:30:15+06:00"}
                t3a = asyncio.create_task(post_json(client, ev3))
                await asyncio.sleep(0.02)
                t3b = asyncio.create_task(post_json(client, ev3_later_recv))
                await asyncio.sleep(0.02)
                assert not t3a.done() and not t3b.done()

                # Changing another field on pending seq 3 still returns 409 PAYLOAD_MISMATCH
                ev3_diff_dev = {**ev3, "device_id": "D-OTHER", "received_at": "2026-12-10T22:30:16+06:00"}
                assert (await post_json(client, ev3_diff_dev)).status_code == 409

                # Deliver seq 2 -> both pending seq 3 callers succeed
                assert (await post_json(client, make_login(seq=2))).status_code == 200
                r3a, r3b = await asyncio.gather(t3a, t3b)
                assert r3a.status_code == 200 and r3a.json() == r3b.json() == ACK

                # 3. Completed money TRANSFER at seq 4 (5000 -> 4000): changed received_at replays and debits once!
                tx4 = {
                    "session_id": "S-1", "seq": 4, "type": "TRANSFER",
                    "ts": "2026-12-10T22:31:00+06:00", "received_at": "2026-12-10T22:31:01+06:00",
                    "customer": CUSTOMER, "account_id": "A-1", "amount": 1000,
                    "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
                    "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
                }
                r4 = await post_json(client, tx4)
                assert r4.status_code == 200 and r4.json()["balance_after"] == 4000
                r4_dup = await post_json(client, {**tx4, "received_at": "2026-12-10T22:31:45+06:00"})
                assert (r4_dup.status_code, r4_dup.json()) == (200, r4.json())
                # Changed amount -> 409 PAYLOAD_MISMATCH
                assert (await post_json(client, {**tx4, "amount": 1001})).status_code == 409

                # 4. After RULES_UPDATE (seq 5), seq 4 with yet another received_at still replays original body!
                upd5 = {
                    "session_id": "S-1", "seq": 5, "type": "RULES_UPDATE",
                    "ts": "2026-12-10T22:32:00+06:00", "received_at": "2026-12-10T22:32:00+06:00",
                    "rules": {
                        "version": "R-2",
                        "default": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
                        "rules": [],
                    },
                }
                assert (await post_json(client, upd5)).status_code == 200
                r4_after_upd = await post_json(client, {**tx4, "received_at": "2026-12-10T22:32:55+06:00"})
                assert (r4_after_upd.status_code, r4_after_upd.json()) == (200, r4.json())

                # Verify balance was debited only once (still 4000, confirmed via SQLite)
                conn = sqlite3.connect(db_file)
                bal = conn.execute("SELECT balance FROM accounts WHERE session_id='S-1'").fetchone()[0]
                conn.close()
                assert bal == 4000

                # 5. After SESSION_END (seq 6), seq 1, 4, 6 with changed received_at still replay verbatim!
                end6 = make_end(seq=6)
                r6 = await post_json(client, end6)
                assert (r6.status_code, r6.json()) == (200, ACK)
                assert (await post_json(client, {**start1, "received_at": "2026-12-10T22:40:00+06:00"})).json() == ACK
                assert (await post_json(client, {**tx4, "received_at": "2026-12-10T22:40:01+06:00"})).json() == r4.json()
                assert (await post_json(client, {**end6, "received_at": "2026-12-10T22:40:02+06:00"})).json() == ACK
        finally:
            app.state.manager.close()
    asyncio.run(_run())
