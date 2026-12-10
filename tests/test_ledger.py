"""Phase 6 tests: §10 decision pipeline, ledger reconciliation, holds, freezes, verdicts, concurrency, Night 0."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient

from app import main

DHAKA = timezone(timedelta(hours=6))


def _ts(dt: datetime) -> str:
    return dt.astimezone(DHAKA).strftime("%Y-%m-%dT%H:%M:%S+06:00")


T0 = datetime(2026, 12, 10, 22, 10, 0, tzinfo=DHAKA)
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _cust(cid: str = "C-1") -> dict:
    return {
        "id": cid, "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 500, "last_active_days": 1,
        "avg_monthly_out": 20000, "home_geo": "Dhaka",
    }


def _cp(acct: str = "X-1", first_seen: str | None = None) -> dict:
    return {"account_id": acct, "bank": "EBL", "name": "Payee", "first_seen": first_seen}


def _start(sid: str, accounts: list[dict], rules: list[dict], *, cap: int = 5,
           default: dict | None = None) -> dict:
    return {
        "session_id": sid, "seq": 1, "type": "SESSION_START",
        "ts": _ts(T0), "received_at": _ts(T0),
        "config": {
            "night_start": _ts(T0),
            "night_end": _ts(T0 + timedelta(hours=6)),
            "hold_capacity_per_hour": cap,
            "gap_timeout_ms": 1500,
            "accounts": accounts,
            "rules": {
                "version": "R-1",
                "default": default or {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules,
            },
        },
    }


def _tr(sid: str, seq: int, dt: datetime, *, cid: str = "C-1", acct: str = "A-1",
        amount: int = 1000, rail: str = "NPSB", cp_acct: str = "X-1",
        first_seen: str | None = None, memo: str | None = None) -> dict:
    ev = {
        "session_id": sid, "seq": seq, "type": "TRANSFER",
        "ts": _ts(dt), "received_at": _ts(dt),
        "customer": _cust(cid), "account_id": acct, "amount": amount,
        "rail": rail, "device_id": "D-1", "geo": "Dhaka",
        "counterparty": _cp(cp_acct, first_seen),
    }
    if memo is not None:
        ev["memo"] = memo
    return ev


def _verdict(sid: str, seq: int, dt: datetime, ref_seq: int, verdict: str) -> dict:
    return {
        "session_id": sid, "seq": seq, "type": "ANALYST_VERDICT",
        "ts": _ts(dt), "received_at": _ts(dt),
        "ref_seq": ref_seq, "verdict": verdict,
    }


# =============================================== 1. Incoming, frozen, funds

def test_incoming_credits_frozen_account_and_replay_credits_once(tmp_path):
    rules = [{
        "id": "R-FREEZE", "priority": 10, "enabled": True,
        "text": "If the amount is 500 or more, decline it as an account takeover, freeze the account, and don't check any further rules.",
    }]
    app = main.create_app(str(tmp_path / "in.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start(
                "S-IN", [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}], rules
            )).status_code == 200

            # Seq 2: triggers freeze on A-1; balance remains 1000.
            r2 = c.post("/decide", json=_tr("S-IN", 2, T0 + timedelta(minutes=1), amount=500)).json()
            assert r2["decision"] == "DECLINE"
            assert r2["reason_codes"] == ["ACCOUNT_TAKEOVER"]
            assert r2["matched_rules"] == ["R-FREEZE"]
            assert r2["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
            assert r2["balance_after"] == 1000
            assert isinstance(r2["explanation"], str) and r2["explanation"]

            # Seq 3: even with insufficient funds (2000 > 1000), frozen beats funds -> ACCOUNT_FROZEN.
            r3 = c.post("/decide", json=_tr("S-IN", 3, T0 + timedelta(minutes=2), amount=2000)).json()
            assert r3["decision"] == "DECLINE"
            assert r3["reason_codes"] == ["ACCOUNT_FROZEN"]
            assert r3["matched_rules"] == []
            assert r3["actions"] == []
            assert r3["balance_after"] == 1000
            assert "facts" not in r3
            assert isinstance(r3["explanation"], str) and r3["explanation"]

            # Seq 4: SALARY_CREDIT into frozen A-1 credits immediately and bypasses rules.
            sal = {
                "session_id": "S-IN", "seq": 4, "type": "SALARY_CREDIT",
                "ts": _ts(T0 + timedelta(minutes=3)), "received_at": _ts(T0 + timedelta(minutes=3)),
                "customer": _cust("C-1"), "account_id": "A-1", "amount": 5000, "source": "ACME",
            }
            r4 = c.post("/decide", json=sal).json()
            assert r4["decision"] == "APPROVE"
            assert r4["reason_codes"] == ["NONE"]
            assert r4["matched_rules"] == []
            assert r4["actions"] == []
            assert r4["balance_after"] == 6000
            assert "facts" not in r4
            assert isinstance(r4["explanation"], str) and r4["explanation"]

            # Seq 5: REMITTANCE_IN + duplicate retry credits only once!
            rem = {
                "session_id": "S-IN", "seq": 5, "type": "REMITTANCE_IN",
                "ts": _ts(T0 + timedelta(minutes=4)), "received_at": _ts(T0 + timedelta(minutes=4)),
                "customer": _cust("C-1"), "account_id": "A-1", "amount": 2500, "source_country": "SA",
            }
            r5 = c.post("/decide", json=rem).json()
            assert r5["balance_after"] == 8500
            r5_dup = c.post("/decide", json=rem).json()
            assert r5_dup == r5

            # Seq 6: outgoing after credits still declined with ACCOUNT_FROZEN and shows 8500.
            r6 = c.post("/decide", json=_tr("S-IN", 6, T0 + timedelta(minutes=5), amount=100)).json()
            assert r6["reason_codes"] == ["ACCOUNT_FROZEN"]
            assert r6["balance_after"] == 8500
    finally:
        app.state.manager.close()


def test_exact_funds_and_insufficient_funds(tmp_path):
    app = main.create_app(str(tmp_path / "funds.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start(
                "S-F", [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}], []
            )).status_code == 200

            # Too high -> INSUFFICIENT_FUNDS, balance unchanged
            r2 = c.post("/decide", json=_tr("S-F", 2, T0 + timedelta(minutes=1), amount=1001)).json()
            assert r2["decision"] == "DECLINE" and r2["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            assert r2["matched_rules"] == [] and r2["actions"] == [] and r2["balance_after"] == 1000
            assert "facts" not in r2

            # Exact funds -> APPROVE, balance_after == 0
            r3 = c.post("/decide", json=_tr("S-F", 3, T0 + timedelta(minutes=2), amount=1000)).json()
            assert r3["decision"] == "APPROVE" and r3["balance_after"] == 0
    finally:
        app.state.manager.close()


# ====================== 2. Internal transfers, HOLD->LEGIT & HOLD->FRAUD

def test_internal_approval_and_hold_verdict_reconciliation(tmp_path):
    rules = [{
        "id": "R-HOLD", "priority": 10, "enabled": True,
        "text": 'If the memo is "holdme", hold it for the analysts as mule activity, and keep checking the rest.',
    }]
    accts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 100},
    ]
    app = main.create_app(str(tmp_path / "internal.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start("S-INT", accts, rules)).status_code == 200

            # Seq 2: Approved INTERNAL transfer of 1500 from A-1 -> A-2 (credits A-2 immediately: 100 -> 1600)
            r2 = c.post("/decide", json=_tr(
                "S-INT", 2, T0 + timedelta(minutes=1), cid="C-1", acct="A-1",
                amount=1500, rail="INTERNAL", cp_acct="A-2",
            )).json()
            assert r2["decision"] == "APPROVE" and r2["balance_after"] == 8500

            # Seq 3: Held INTERNAL transfer of 2000 from A-1 -> A-2 (reserves A-1 -> 6500; A-2 still 1600!)
            r3 = c.post("/decide", json=_tr(
                "S-INT", 3, T0 + timedelta(minutes=2), cid="C-1", acct="A-1",
                amount=2000, rail="INTERNAL", cp_acct="A-2", memo="holdme",
            )).json()
            assert r3["decision"] == "HOLD" and r3["balance_after"] == 6500

            # Seq 4: A-2 tries to spend 2000 before LEGIT verdict -> INSUFFICIENT_FUNDS (only has 1600)
            r4 = c.post("/decide", json=_tr(
                "S-INT", 4, T0 + timedelta(minutes=3), cid="C-2", acct="A-2", amount=2000,
            )).json()
            assert r4["reason_codes"] == ["INSUFFICIENT_FUNDS"] and r4["balance_after"] == 1600

            # Seq 5: LEGIT verdict on seq 3 -> no second debit on A-1 (6500), A-2 credited to 3600!
            r5 = c.post("/decide", json=_verdict("S-INT", 5, T0 + timedelta(minutes=4), 3, "LEGIT"))
            assert (r5.status_code, r5.json()) == (200, ACK)

            # Seq 6: Repeated verdict (FRAUD on already-resolved seq 3) has NO money effect!
            r6 = c.post("/decide", json=_verdict("S-INT", 6, T0 + timedelta(minutes=5), 3, "FRAUD"))
            assert (r6.status_code, r6.json()) == (200, ACK)

            # Confirm A-2 now has 3600 (spend 3600 -> 0) and A-1 still has 6500 (spend 100 -> 6400).
            r7 = c.post("/decide", json=_tr(
                "S-INT", 7, T0 + timedelta(minutes=6), cid="C-2", acct="A-2", amount=3600,
            )).json()
            assert r7["decision"] == "APPROVE" and r7["balance_after"] == 0

            r8 = c.post("/decide", json=_tr(
                "S-INT", 8, T0 + timedelta(minutes=7), cid="C-1", acct="A-1", amount=100,
            )).json()
            assert r8["decision"] == "APPROVE" and r8["balance_after"] == 6400

            # Seq 9: Another held INTERNAL transfer of 1400 A-1 -> A-2 (A-1 -> 5000), then FRAUD verdict -> A-1 back to 6400, A-2 stays 0.
            r9 = c.post("/decide", json=_tr(
                "S-INT", 9, T0 + timedelta(minutes=8), cid="C-1", acct="A-1",
                amount=1400, rail="INTERNAL", cp_acct="A-2", memo="holdme",
            )).json()
            assert r9["decision"] == "HOLD" and r9["balance_after"] == 5000
            assert c.post("/decide", json=_verdict("S-INT", 10, T0 + timedelta(minutes=9), 9, "FRAUD")).status_code == 200

            r11 = c.post("/decide", json=_tr(
                "S-INT", 11, T0 + timedelta(minutes=10), cid="C-1", acct="A-1", amount=6400,
            )).json()
            assert r11["decision"] == "APPROVE" and r11["balance_after"] == 0
            r12 = c.post("/decide", json=_tr(
                "S-INT", 12, T0 + timedelta(minutes=11), cid="C-2", acct="A-2", amount=1,
            )).json()
            assert r12["reason_codes"] == ["INSUFFICIENT_FUNDS"] and r12["balance_after"] == 0
    finally:
        app.state.manager.close()


# ============================= 3. Hourly hold capacity & hour boundaries

def test_hourly_hold_capacity_and_dhaka_hour_boundaries(tmp_path):
    rules = [{
        "id": "R-H", "priority": 10, "enabled": True,
        "text": "If the amount is 100 or more, hold it for the analysts as card testing, and keep checking the rest.",
    }]
    app = main.create_app(str(tmp_path / "cap.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start(
                "S-CAP", [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}], rules, cap=2
            )).status_code == 200

            # Hour 22 (22:10 and 22:20): 2 holds allowed
            r2 = c.post("/decide", json=_tr("S-CAP", 2, T0, amount=100)).json()
            r3 = c.post("/decide", json=_tr("S-CAP", 3, T0 + timedelta(minutes=10), amount=100)).json()
            assert r2["decision"] == "HOLD" and r3["decision"] == "HOLD"

            # Resolve seq 2 as FRAUD -> capacity MUST NOT return!
            assert c.post("/decide", json=_verdict("S-CAP", 4, T0 + timedelta(minutes=15), 2, "FRAUD")).status_code == 200

            # Still hour 22 (22:55) -> converted to APPROVE with HOLD_CAPACITY_EXCEEDED, matched_rules preserved!
            r5 = c.post("/decide", json=_tr("S-CAP", 5, T0 + timedelta(minutes=45), amount=100)).json()
            assert r5["decision"] == "APPROVE"
            assert r5["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
            assert r5["matched_rules"] == ["R-H"]
            assert r5["actions"] == []
            assert r5["balance_after"] == 9800  # 10000 - 100(r3) - 100(r5)

            # Next hour (23:00+06:00) -> fresh bucket, HOLD works again!
            h23 = datetime(2026, 12, 10, 23, 0, 0, tzinfo=DHAKA)
            r6 = c.post("/decide", json=_tr("S-CAP", 6, h23, amount=100)).json()
            assert r6["decision"] == "HOLD" and r6["reason_codes"] == ["CARD_TESTING"]
            assert r6["balance_after"] == 9700
    finally:
        app.state.manager.close()


# =========== 4. FRAUD verdict confirms payee regardless of original decision

def test_fraud_verdict_confirms_payee_even_on_approved_and_declined_transfers(tmp_path):
    rules = [{
        "id": "R-CF", "priority": 10, "enabled": True,
        "text": "If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity, freeze the account, and don't check any further rules.",
    }]
    accts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 5000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 5000},
    ]
    app = main.create_app(str(tmp_path / "payee.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start("S-PAY", accts, rules)).status_code == 200

            # Seq 2: APPROVE transfer A-1 -> X-BAD1
            r2 = c.post("/decide", json=_tr("S-PAY", 2, T0 + timedelta(minutes=1), cid="C-1", acct="A-1",
                                            amount=200, cp_acct="X-BAD1")).json()
            assert r2["decision"] == "APPROVE"
            assert r2["facts"] == {"counterparty.confirmed_fraud": False}

            # Seq 3: DECLINE (INSUFFICIENT_FUNDS) transfer A-1 -> X-BAD2
            r3 = c.post("/decide", json=_tr("S-PAY", 3, T0 + timedelta(minutes=2), cid="C-1", acct="A-1",
                                            amount=99999, cp_acct="X-BAD2")).json()
            assert r3["decision"] == "DECLINE" and r3["reason_codes"] == ["INSUFFICIENT_FUNDS"]

            # Seq 4 & 5: FRAUD verdicts on seq 2 (APPROVE) and seq 3 (DECLINE) + invalid refs (99, 1)
            assert c.post("/decide", json=_verdict("S-PAY", 4, T0 + timedelta(minutes=3), 2, "FRAUD")).status_code == 200
            assert c.post("/decide", json=_verdict("S-PAY", 5, T0 + timedelta(minutes=4), 3, "FRAUD")).status_code == 200
            assert c.post("/decide", json=_verdict("S-PAY", 6, T0 + timedelta(minutes=5), 99, "FRAUD")).status_code == 200  # future
            assert c.post("/decide", json=_verdict("S-PAY", 7, T0 + timedelta(minutes=6), 1, "FRAUD")).status_code == 200   # SESSION_START

            # Seq 8: Different sender C-2 pays X-BAD1 -> confirmed_fraud is True!
            r8 = c.post("/decide", json=_tr("S-PAY", 8, T0 + timedelta(minutes=7), cid="C-2", acct="A-2",
                                            amount=100, cp_acct="X-BAD1")).json()
            assert r8["decision"] == "DECLINE" and r8["matched_rules"] == ["R-CF"]
            assert r8["actions"] == [{"type": "FREEZE", "account_id": "A-2"}]
            assert r8["facts"] == {"counterparty.confirmed_fraud": True}
            assert r8["balance_after"] == 5000

            # Seq 9: A-1 pays X-BAD2 -> confirmed_fraud is True!
            r9 = c.post("/decide", json=_tr("S-PAY", 9, T0 + timedelta(minutes=8), cid="C-1", acct="A-1",
                                            amount=100, cp_acct="X-BAD2")).json()
            assert r9["decision"] == "DECLINE" and r9["facts"] == {"counterparty.confirmed_fraud": True}
    finally:
        app.state.manager.close()


# ====================== 5. Two simultaneous withdrawals exceeding balance

def test_concurrent_withdrawals_exceeding_balance(tmp_path):
    async def _run():
        app = main.create_app(str(tmp_path / "race.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post("/decide", json=_start(
                    "S-RACE", [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}], []
                ))
                w2 = _tr("S-RACE", 2, T0 + timedelta(seconds=10), amount=600)
                w3 = _tr("S-RACE", 3, T0 + timedelta(seconds=20), amount=600)
                # Launch seq 3 slightly before seq 2 concurrently!
                t3 = asyncio.create_task(client.post("/decide", json=w3))
                await asyncio.sleep(0.01)
                t2 = asyncio.create_task(client.post("/decide", json=w2))
                r2, r3 = await asyncio.gather(t2, t3)

                b2, b3 = r2.json(), r3.json()
                assert b2["decision"] == "APPROVE" and b2["balance_after"] == 400
                assert b3["decision"] == "DECLINE" and b3["reason_codes"] == ["INSUFFICIENT_FUNDS"]
                assert b3["balance_after"] == 400
        finally:
            app.state.manager.close()
    asyncio.run(_run())


# =========================================== 6. Full Night 0 HTTP replay

def test_night0_full_http_replay(tmp_path):
    async def _run():
        fixture = json.load(open("problem_set/Night_Watch_Night_0.json"))
        deliveries = fixture["deliveries"]
        app = main.create_app(str(tmp_path / "night0_full.db"))
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1 & 2 sequential
                for d in deliveries[:2]:
                    r = await client.post("/decide", json=d["event"])
                    assert (r.status_code, r.json()) == (d["status"], d["body"])

                # 3 & 4 out-of-order concurrent wave (send 4 before 3)
                d3, d4 = deliveries[2], deliveries[3]
                t4 = asyncio.create_task(client.post("/decide", json=d4["event"]))
                await asyncio.sleep(0.02)
                r3 = await client.post("/decide", json=d3["event"])
                r4 = await t4
                assert (r3.status_code, r3.json()) == (d3["status"], d3["body"])
                assert (r4.status_code, r4.json()) == (d4["status"], d4["body"])

                # 5: RULES_UPDATE
                d5 = deliveries[4]
                r5 = await client.post("/decide", json=d5["event"])
                assert (r5.status_code, r5.json()) == (d5["status"], d5["body"])

                # 6: TRANSFER -> HOLD, ACCOUNT_TAKEOVER, R-ATO-03, balance 65000, exact 4 facts
                d6 = deliveries[5]
                r6 = await client.post("/decide", json=d6["event"])
                assert r6.status_code == d6["status"]
                got6, exp6 = r6.json(), d6["body"]
                for field in ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts"):
                    assert got6[field] == exp6[field]
                assert isinstance(got6["explanation"], str) and got6["explanation"]

                # 7: SESSION_END
                d7 = deliveries[6]
                r7 = await client.post("/decide", json=d7["event"])
                assert (r7.status_code, r7.json()) == (d7["status"], d7["body"])

                # Duplicate replay of seq 6 after SESSION_END returns exact original body!
                r6_rep = await client.post("/decide", json=d6["event"])
                assert (r6_rep.status_code, r6_rep.json()) == (200, got6)
        finally:
            app.state.manager.close()
    asyncio.run(_run())


def test_mfs_card_bill_and_zero_capacity_and_midnight_boundary(tmp_path):
    rules = [{
        "id": "R-H", "priority": 10, "enabled": True,
        "text": "If the amount is 50 or more, hold it for the analysts as social engineering scam, and keep checking the rest.",
    }]
    app = main.create_app(str(tmp_path / "all_out.db"))
    try:
        with TestClient(app) as c:
            assert c.post("/decide", json=_start(
                "S-M", [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}], rules, cap=1
            )).status_code == 200

            dt_2355 = datetime(2026, 12, 10, 23, 55, 0, tzinfo=DHAKA)
            dt_0005 = datetime(2026, 12, 11, 0, 5, 0, tzinfo=DHAKA)

            # Seq 2: MFS_CASHOUT at 23:55 -> HOLD (uses 2026-12-10T23 capacity 1/1), balance 900
            mfs = {
                "session_id": "S-M", "seq": 2, "type": "MFS_CASHOUT",
                "ts": _ts(dt_2355), "received_at": _ts(dt_2355),
                "customer": _cust("C-1"), "account_id": "A-1", "amount": 100,
                "agent_id": "AG-1", "geo": "Dhaka",
            }
            r2 = c.post("/decide", json=mfs).json()
            assert r2["decision"] == "HOLD" and r2["balance_after"] == 900

            # Seq 3: BILL_PAY at 23:59 -> HOLD_CAPACITY_EXCEEDED -> APPROVE, balance 820
            bill = {
                "session_id": "S-M", "seq": 3, "type": "BILL_PAY",
                "ts": _ts(dt_2355 + timedelta(minutes=4)), "received_at": _ts(dt_2355 + timedelta(minutes=4)),
                "customer": _cust("C-1"), "account_id": "A-1", "amount": 80,
                "biller_category": "ELECTRICITY",
            }
            r3 = c.post("/decide", json=bill).json()
            assert r3["decision"] == "APPROVE" and r3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
            assert r3["balance_after"] == 820

            # Seq 4: CARD_TXN at 00:05 next day -> new hour bucket, HOLD, balance 750
            card = {
                "session_id": "S-M", "seq": 4, "type": "CARD_TXN",
                "ts": _ts(dt_0005), "received_at": _ts(dt_0005),
                "customer": _cust("C-1"), "account_id": "A-1", "amount": 70,
                "card_id": "K-1", "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
                "entry_mode": "POS",
            }
            r4 = c.post("/decide", json=card).json()
            assert r4["decision"] == "HOLD" and r4["balance_after"] == 750

            # Seq 5: FRAUD verdict on seq 2 (MFS_CASHOUT) refunds 100 -> 850 (does not restore hour 23 capacity)
            assert c.post("/decide", json=_verdict("S-M", 5, dt_0005 + timedelta(minutes=1), 2, "FRAUD")).status_code == 200
            # Seq 6: small BILL_PAY of 10 -> APPROVE, balance 840
            bill6 = {**bill, "seq": 6, "ts": _ts(dt_0005 + timedelta(minutes=2)), "received_at": _ts(dt_0005 + timedelta(minutes=2)), "amount": 10}
            r6 = c.post("/decide", json=bill6).json()
            assert r6["decision"] == "APPROVE" and r6["balance_after"] == 840
    finally:
        app.state.manager.close()
