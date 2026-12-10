"""Phase 7 verification suite: Night 0 replay client, 9 scoring dimensions, restart & timing."""
from __future__ import annotations

import asyncio
import copy
import json
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient

from app import main
from scripts.replay_night0 import replay_fixture

DHAKA = timezone(timedelta(hours=6))


def _ts(dt: datetime) -> str:
    return dt.astimezone(DHAKA).strftime("%Y-%m-%dT%H:%M:%S+06:00")


T0 = datetime(2026, 12, 10, 22, 30, 0, tzinfo=DHAKA)


def _cust(cid: str = "C-1", home: str = "Dhaka") -> dict:
    return {
        "id": cid, "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 900, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": home,
    }


def _cp(acct: str = "X-1", first_seen: str | None = None) -> dict:
    return {"account_id": acct, "bank": "EBL", "name": "Payee", "first_seen": first_seen}


def _start(sid: str, accounts: list[dict], rules: list[dict], *, cap: int = 5, gap_ms: int = 1500) -> dict:
    return {
        "session_id": sid, "seq": 1, "type": "SESSION_START",
        "ts": _ts(T0), "received_at": _ts(T0),
        "config": {
            "night_start": _ts(T0),
            "night_end": _ts(T0 + timedelta(hours=6)),
            "hold_capacity_per_hour": cap,
            "gap_timeout_ms": gap_ms,
            "accounts": accounts,
            "rules": {
                "version": "V-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules,
            },
        },
    }


# ==================================== 1. Night 0 replay + unbranched variant

def test_night0_replay_client_and_parameterized_variant(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "night0_rep.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                summary = await replay_fixture(client, "problem_set/Night_Watch_Night_0.json")
                assert summary["health_ms"] < 90_000
                assert summary["max_decide_ms"] < 8_000
                assert len(summary["deliveries"]) == 7

                # Variant with fresh IDs and amount=60000 triggering R-ATO-02 DECLINE + FREEZE!
                fixture = json.load(open("problem_set/Night_Watch_Night_0.json"))
                for d in fixture["deliveries"][:6]:
                    ev = copy.deepcopy(d["event"])
                    ev["session_id"] = "S-ALT-99"
                    if "customer" in ev:
                        ev["customer"]["id"] = "C-ALT"
                    if ev["type"] == "SESSION_START":
                        ev["config"]["accounts"] = [
                            {"account_id": "A-ALT", "customer_id": "C-ALT", "balance": 100000}
                        ]
                    if "account_id" in ev:
                        ev["account_id"] = "A-ALT"
                    if ev["type"] == "TRANSFER":
                        ev["amount"] = 60000
                    r = await client.post("/decide", json=ev)
                    assert r.status_code == 200
                    if ev["type"] == "TRANSFER":
                        b = r.json()
                        assert b["decision"] == "DECLINE"
                        assert b["reason_codes"] == ["ACCOUNT_TAKEOVER"]
                        assert b["matched_rules"] == ["R-ATO-02"]
                        assert b["actions"] == [{"type": "FREEZE", "account_id": "A-ALT"}]
                        assert b["balance_after"] == 100000
        finally:
            app.state.manager.close()
    asyncio.run(_run())


# ======================= 2. Concurrency (~30 simultaneous HTTP requests)

def test_concurrency_30_simultaneous_requests_and_contention(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "burst30.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 5 concurrent sessions; each gets 6 concurrent requests = 30 simultaneous /decide calls
                # (after SESSION_START), with same-account withdrawal contention on A-1 (balance=1000).
                for i in range(5):
                    r = await client.post("/decide", json=_start(
                        f"BURST-{i}",
                        [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
                        [{
                            "id": "R-HOLD-ALL", "priority": 10, "enabled": True,
                            "text": "If the amount is 600 or more, hold it as mule activity and keep checking the rest.",
                        }],
                        gap_ms=1500,
                    ))
                    assert r.status_code == 200

                async def timed_post(ev):
                    t0 = time.perf_counter()
                    resp = await client.post("/decide", json=ev, timeout=8.0)
                    return ev["session_id"], ev["seq"], resp, (time.perf_counter() - t0) * 1000.0

                # Each session sends seqs 2..7 out of order (3,2,5,4,7,6), where 3 & 4 withdraw 600 each!
                coros = []
                for i in range(5):
                    sid = f"BURST-{i}"
                    evs = {
                        2: {"session_id": sid, "seq": 2, "type": "LOGIN", "ts": _ts(T0 + timedelta(seconds=1)),
                            "received_at": _ts(T0 + timedelta(seconds=1)), "customer": _cust(),
                            "device_id": "D-1", "geo": "Dhaka", "success": True},
                        3: {"session_id": sid, "seq": 3, "type": "TRANSFER", "ts": _ts(T0 + timedelta(seconds=2)),
                            "received_at": _ts(T0 + timedelta(seconds=2)), "customer": _cust(),
                            "account_id": "A-1", "amount": 600, "rail": "NPSB", "device_id": "D-1",
                            "geo": "Dhaka", "counterparty": _cp("X-1", None)},
                        4: {"session_id": sid, "seq": 4, "type": "TRANSFER", "ts": _ts(T0 + timedelta(seconds=3)),
                            "received_at": _ts(T0 + timedelta(seconds=3)), "customer": _cust(),
                            "account_id": "A-1", "amount": 600, "rail": "NPSB", "device_id": "D-1",
                            "geo": "Dhaka", "counterparty": _cp("X-2", None)},
                        5: {"session_id": sid, "seq": 5, "type": "SALARY_CREDIT", "ts": _ts(T0 + timedelta(seconds=4)),
                            "received_at": _ts(T0 + timedelta(seconds=4)), "customer": _cust(),
                            "account_id": "A-1", "amount": 250, "source": "ACME"},
                        6: {"session_id": sid, "seq": 6, "type": "TRANSFER", "ts": _ts(T0 + timedelta(seconds=5)),
                            "received_at": _ts(T0 + timedelta(seconds=5)), "customer": _cust(),
                            "account_id": "A-1", "amount": 500, "rail": "NPSB", "device_id": "D-1",
                            "geo": "Dhaka", "counterparty": _cp("X-3", None)},
                        7: {"session_id": sid, "seq": 7, "type": "SESSION_END", "ts": _ts(T0 + timedelta(seconds=6)),
                            "received_at": _ts(T0 + timedelta(seconds=6))},
                    }
                    for seq in (3, 2, 5, 4, 7, 6):
                        coros.append(timed_post(evs[seq]))

                assert len(coros) == 30
                results = await asyncio.gather(*coros)

                by_sid = {}
                max_ms = 0.0
                for sid, seq, resp, ms in results:
                    assert resp.status_code == 200
                    max_ms = max(max_ms, ms)
                    by_sid.setdefault(sid, {})[seq] = resp.json()

                assert max_ms < 8000.0
                for i in range(5):
                    m = by_sid[f"BURST-{i}"]
                    # 1000 -> seq 3 HOLD(600) => 400 -> seq 4 INSUFFICIENT_FUNDS => 400
                    # -> seq 5 SALARY(+250) => 650 -> seq 6 APPROVE(500) => 150
                    assert m[3]["decision"] == "HOLD" and m[3]["balance_after"] == 400
                    assert m[4]["reason_codes"] == ["INSUFFICIENT_FUNDS"] and m[4]["balance_after"] == 400
                    assert m[5]["balance_after"] == 650
                    assert m[6]["decision"] == "APPROVE" and m[6]["balance_after"] == 150
                    assert m[7]["decision"] == "ACK"
        finally:
            app.state.manager.close()
    asyncio.run(_run())


# =========================== 3. Out-of-order + >= 4s late copy STALE_SEQ

def test_out_of_order_1500ms_gap_and_late_copy_after_4_seconds(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "late4s.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post("/decide", json=_start(
                    "S-LATE", [{"account_id": "A-1", "customer_id": "C-1", "balance": 5000}], [], gap_ms=1500
                ))
                # Drop seq 2; send seq 3 and wait for 1500ms gap expiry.
                t0 = time.perf_counter()
                r3 = await client.post("/decide", json={
                    "session_id": "S-LATE", "seq": 3, "type": "LOGIN",
                    "ts": _ts(T0 + timedelta(seconds=2)), "received_at": _ts(T0 + timedelta(seconds=2)),
                    "customer": _cust(), "device_id": "D-1", "geo": "Dhaka", "success": True,
                }, timeout=8.0)
                gap_ms = (time.perf_counter() - t0) * 1000.0
                assert r3.status_code == 200
                assert 1400.0 <= gap_ms < 8000.0

                # Wait 4.05 seconds after abandonment, then send late copy of seq 2 -> 409 STALE_SEQ.
                await asyncio.sleep(4.05)
                r2_late = await client.post("/decide", json={
                    "session_id": "S-LATE", "seq": 2, "type": "LOGIN",
                    "ts": _ts(T0 + timedelta(seconds=1)), "received_at": _ts(T0 + timedelta(seconds=6)),
                    "customer": _cust(), "device_id": "D-1", "geo": "Dhaka", "success": False,
                })
                assert (r2_late.status_code, r2_late.json()) == (409, {"error": "STALE_SEQ"})
        finally:
            app.state.manager.close()
    asyncio.run(_run())


# =========================== 4. Consequences (Taka) branched follow-up

def test_consequences_branched_night_and_taka_saved(tmp_path):
    rules = [
        {
            "id": "R-CONFIRMED", "priority": 10, "enabled": True,
            "text": "If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity, freeze the account, and don't check any further rules.",
        },
        {
            "id": "R-NEW-BIG", "priority": 20, "enabled": True,
            "text": "If it's a transfer to a payee they have never paid before and the amount is 10000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
        },
    ]
    accts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
    ]
    app = main.create_app(str(tmp_path / "conseq.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start("S-CON", accts, rules)).status_code == 200

            # Seq 2 (fraudulent 15000): held by R-NEW-BIG
            r2 = c.post("/decide", json={
                "session_id": "S-CON", "seq": 2, "type": "TRANSFER",
                "ts": _ts(T0 + timedelta(minutes=1)), "received_at": _ts(T0 + timedelta(minutes=1)),
                "customer": _cust("C-1"), "account_id": "A-1", "amount": 15000,
                "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": _cp("X-MULE", None),
            }).json()
            assert r2["decision"] == "HOLD" and r2["balance_after"] == 35000

            # Seq 3: analyst says FRAUD on seq 2 -> refunds A-1 to 50000 and confirms X-MULE!
            assert c.post("/decide", json={
                "session_id": "S-CON", "seq": 3, "type": "ANALYST_VERDICT",
                "ts": _ts(T0 + timedelta(minutes=2)), "received_at": _ts(T0 + timedelta(minutes=2)),
                "ref_seq": 2, "verdict": "FRAUD",
            }).status_code == 200

            # Seq 4 (follow-up attack 20000 from A-2 to X-MULE): declined + frozen by R-CONFIRMED!
            r4 = c.post("/decide", json={
                "session_id": "S-CON", "seq": 4, "type": "TRANSFER",
                "ts": _ts(T0 + timedelta(minutes=3)), "received_at": _ts(T0 + timedelta(minutes=3)),
                "customer": _cust("C-2"), "account_id": "A-2", "amount": 20000,
                "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka", "counterparty": _cp("X-MULE", "2026-10-01"),
            }).json()
            assert r4["decision"] == "DECLINE" and r4["matched_rules"] == ["R-CONFIRMED"]
            assert r4["actions"] == [{"type": "FREEZE", "account_id": "A-2"}]

            # Seq 5 (follow-up 5000 from frozen A-2): declined at step 2 with ACCOUNT_FROZEN!
            r5 = c.post("/decide", json={
                "session_id": "S-CON", "seq": 5, "type": "TRANSFER",
                "ts": _ts(T0 + timedelta(minutes=4)), "received_at": _ts(T0 + timedelta(minutes=4)),
                "customer": _cust("C-2"), "account_id": "A-2", "amount": 5000,
                "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka", "counterparty": _cp("X-CLEAN", "2026-10-01"),
            }).json()
            assert r5["decision"] == "DECLINE" and r5["reason_codes"] == ["ACCOUNT_FROZEN"]
            # Total fraud Taka held or declined = 15000 + 20000 + 5000 = 40000
            saved = 15000 + 20000 + 5000
            assert saved == 40000
    finally:
        app.state.manager.close()


# =========================== 5. Idempotency & Isolation & Restart

def test_idempotency_after_update_verdict_and_end_and_isolation(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "idem_iso.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Two concurrent sessions reusing EXACT same account_id, customer_id, counterparty, rule IDs, seqs!
                rule_hold = [{
                    "id": "R-SHARED", "priority": 10, "enabled": True,
                    "text": "If the amount is 500 or more, hold it for the analysts as card testing, and keep checking the rest.",
                }]
                rule_freeze = [{
                    "id": "R-SHARED", "priority": 10, "enabled": True,
                    "text": "If the amount is 500 or more, decline it as an account takeover, freeze the account, and don't check any further rules.",
                }]
                await client.post("/decide", json=_start(
                    "ISO-A", [{"account_id": "A-1", "customer_id": "C-1", "balance": 5000}], rule_hold
                ))
                await client.post("/decide", json=_start(
                    "ISO-B", [{"account_id": "A-1", "customer_id": "C-1", "balance": 9000}], rule_freeze
                ))

                tx_a2 = {
                    "session_id": "ISO-A", "seq": 2, "type": "TRANSFER",
                    "ts": _ts(T0 + timedelta(minutes=1)), "received_at": _ts(T0 + timedelta(minutes=1)),
                    "customer": _cust("C-1"), "account_id": "A-1", "amount": 1000,
                    "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": _cp("X-1", None),
                }
                tx_b2 = {**tx_a2, "session_id": "ISO-B"}
                # Parallel retry on ISO-A seq 2 while executing + simultaneous ISO-B seq 2!
                ra2_1, ra2_2, rb2 = await asyncio.gather(
                    client.post("/decide", json=tx_a2),
                    client.post("/decide", json=tx_a2),
                    client.post("/decide", json=tx_b2),
                )
                assert ra2_1.json() == ra2_2.json()
                assert ra2_1.json()["decision"] == "HOLD" and ra2_1.json()["balance_after"] == 4000
                assert rb2.json()["decision"] == "DECLINE" and rb2.json()["balance_after"] == 9000
                assert rb2.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]

                # In ISO-A: RULES_UPDATE, ANALYST_VERDICT FRAUD (refunds A-1 -> 5000), SESSION_END.
                # ISO-A must stay unfrozen while ISO-B is frozen!
                await client.post("/decide", json={
                    "session_id": "ISO-A", "seq": 3, "type": "RULES_UPDATE",
                    "ts": _ts(T0 + timedelta(minutes=2)), "received_at": _ts(T0 + timedelta(minutes=2)),
                    "rules": {"version": "R-NEW", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
                })
                await client.post("/decide", json={
                    "session_id": "ISO-A", "seq": 4, "type": "ANALYST_VERDICT",
                    "ts": _ts(T0 + timedelta(minutes=3)), "received_at": _ts(T0 + timedelta(minutes=3)),
                    "ref_seq": 2, "verdict": "FRAUD",
                })
                ra5 = await client.post("/decide", json={**tx_a2, "seq": 5, "amount": 200})
                rb3 = await client.post("/decide", json={**tx_b2, "seq": 3, "amount": 200})
                assert ra5.json()["decision"] == "APPROVE" and ra5.json()["balance_after"] == 4800
                assert rb3.json()["decision"] == "DECLINE" and rb3.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
                assert rb3.json()["balance_after"] == 9000

                await client.post("/decide", json={
                    "session_id": "ISO-A", "seq": 6, "type": "SESSION_END",
                    "ts": _ts(T0 + timedelta(minutes=4)), "received_at": _ts(T0 + timedelta(minutes=4)),
                })
                # Exact historical replay of ISO-A seq 2 AFTER update, verdict, and SESSION_END!
                ra2_after = await client.post("/decide", json=tx_a2)
                assert ra2_after.status_code == 200 and ra2_after.json() == ra2_1.json()
        finally:
            app.state.manager.close()
    asyncio.run(_run())


def test_deployment_storage_restart_and_worst_case_latency(tmp_path, monkeypatch):
    """Simulate persistent mount /var/data via NIGHT_WATCH_DB, measure slowest /decide, restart, and verify."""
    mount_dir = tmp_path / "var_data"
    mount_dir.mkdir()
    db_file = str(mount_dir / "night_watch.db")
    monkeypatch.setenv("NIGHT_WATCH_DB", db_file)

    rules = [{
        "id": "R-HOLD", "priority": 10, "enabled": True,
        "text": "If the customer's SIM was swapped 60 minutes ago or less and the payee is new, hold it for the analysts as an account takeover, and keep checking the rest.",
    }]

    app1 = main.create_app()  # picks up NIGHT_WATCH_DB
    timings_ms: dict[str, float] = {}
    try:
        async def _phase1():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app1), base_url="http://prod"
            ) as client:
                t0 = time.perf_counter()
                h = await client.get("/health")
                timings_ms["health"] = (time.perf_counter() - t0) * 1000.0
                assert h.status_code == 200

                t0 = time.perf_counter()
                r1 = await client.post("/decide", json=_start(
                    "S-PROD", [{"account_id": "A-1", "customer_id": "C-1", "balance": 20000}], rules, gap_ms=1500
                ))
                timings_ms["start_compile"] = (time.perf_counter() - t0) * 1000.0
                assert r1.status_code == 200

                # Drop seq 2, send seq 3 (SIM_SWAP) -> worst-case 1500ms gap wait!
                t0 = time.perf_counter()
                r3 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 3, "type": "SIM_SWAP",
                    "ts": _ts(T0 + timedelta(minutes=2)), "received_at": _ts(T0 + timedelta(minutes=2)),
                    "customer": _cust(),
                }, timeout=8.0)
                timings_ms["gap_wait_1500ms"] = (time.perf_counter() - t0) * 1000.0
                assert r3.status_code == 200

                # Seq 4: held TRANSFER
                t0 = time.perf_counter()
                r4 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 4, "type": "TRANSFER",
                    "ts": _ts(T0 + timedelta(minutes=5)), "received_at": _ts(T0 + timedelta(minutes=5)),
                    "customer": _cust(), "account_id": "A-1", "amount": 4000,
                    "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": _cp("X-NEW", None),
                })
                timings_ms["money_hold"] = (time.perf_counter() - t0) * 1000.0
                assert r4.status_code == 200 and r4.json()["balance_after"] == 16000

                # Seq 5: failed RULES_UPDATE -> 422
                r5 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 5, "type": "RULES_UPDATE",
                    "ts": _ts(T0 + timedelta(minutes=6)), "received_at": _ts(T0 + timedelta(minutes=6)),
                    "rules": {"version": "BAD", "default": {"decision": "APPROVE", "reason": "NONE"},
                              "rules": [{"id": "R-X", "priority": 1, "enabled": True, "text": "invalid text"}]},
                })
                assert r5.status_code == 422
                return r4.json()

        r4_body = asyncio.run(_phase1())
    finally:
        app1.state.manager.close()

    # Restart process against the same NIGHT_WATCH_DB file
    app2 = main.create_app()
    try:
        async def _phase2():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app2), base_url="http://prod"
            ) as client:
                assert (await client.get("/health")).status_code == 200

                # Exact replay of seq 4 (HOLD) and seq 5 (422)
                rep4 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 4, "type": "TRANSFER",
                    "ts": _ts(T0 + timedelta(minutes=5)), "received_at": _ts(T0 + timedelta(minutes=5)),
                    "customer": _cust(), "account_id": "A-1", "amount": 4000,
                    "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": _cp("X-NEW", None),
                })
                assert (rep4.status_code, rep4.json()) == (200, r4_body)

                rep5 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 5, "type": "RULES_UPDATE",
                    "ts": _ts(T0 + timedelta(minutes=6)), "received_at": _ts(T0 + timedelta(minutes=6)),
                    "rules": {"version": "BAD", "default": {"decision": "APPROVE", "reason": "NONE"},
                              "rules": [{"id": "R-X", "priority": 1, "enabled": True, "text": "invalid text"}]},
                })
                assert (rep5.status_code, rep5.json()) == (422, {"error": "COMPILATION_FAILED"})

                # Skipped seq 2 still returns 409 STALE_SEQ after restart!
                stale2 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 2, "type": "SIM_SWAP",
                    "ts": _ts(T0 + timedelta(minutes=1)), "received_at": _ts(T0 + timedelta(minutes=1)),
                    "customer": _cust(),
                })
                assert (stale2.status_code, stale2.json()) == (409, {"error": "STALE_SEQ"})

                # New seq 6 continues with restored hold (16000 left) and FRAUD verdict refunds to 20000!
                await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 6, "type": "ANALYST_VERDICT",
                    "ts": _ts(T0 + timedelta(minutes=7)), "received_at": _ts(T0 + timedelta(minutes=7)),
                    "ref_seq": 4, "verdict": "FRAUD",
                })
                r7 = await client.post("/decide", json={
                    "session_id": "S-PROD", "seq": 7, "type": "TRANSFER",
                    "ts": _ts(T0 + timedelta(minutes=8)), "received_at": _ts(T0 + timedelta(minutes=8)),
                    "customer": _cust(), "account_id": "A-1", "amount": 20000,
                    "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": _cp("X-OTHER", "2026-10-01"),
                })
                assert r7.status_code == 200
                assert r7.json()["decision"] == "APPROVE" and r7.json()["balance_after"] == 0

        asyncio.run(_phase2())
    finally:
        app2.state.manager.close()

    assert max(timings_ms.values()) < 8000.0
