"""Phase 5 tests: complete keyword inventory, boundaries, missing keys, pre-update & declined history."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import facts, main, rules, store

DHAKA = timezone(timedelta(hours=6))


def _ts(dt: datetime) -> str:
    return dt.astimezone(DHAKA).strftime("%Y-%m-%dT%H:%M:%S+06:00")


BASE_DT = datetime(2026, 12, 10, 23, 20, 0, tzinfo=DHAKA)
BASE_TS = _ts(BASE_DT)

CUST1 = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 400,
    "last_active_days": 2,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka",
}
CUST2 = {**CUST1, "id": "C-2", "home_geo": "Rajshahi"}


def _ev(seq: int, typ: str, dt: datetime = BASE_DT, **kw):
    return {"session_id": "S-1", "seq": seq, "type": typ, "ts": _ts(dt), "received_at": _ts(dt), **kw}


def _cp(acct: str = "X-1", first_seen: str | None = None):
    return {"account_id": acct, "bank": "EBL", "name": "Payee", "first_seen": first_seen}


# ============================================================ 1. Full inventory

def test_docs_inventory_matches_rules_and_feature_specs():
    md = Path("docs/facts.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\|\s*`((?:account|txn|counterparty|f)\.[a-z0-9_]+)`\s*\|", md, re.M))
    expected_builtins = set(rules.BUILTINS)
    expected_features = set(rules.FEATURES)

    assert documented == (expected_builtins | expected_features)
    assert set(facts.FEATURE_SPECS) == expected_features
    assert len(expected_builtins) == 8
    assert len(expected_features) == 49


def test_every_single_builtin_and_feature_resolves_accurately():
    t0 = BASE_DT
    history = [
        _ev(2, "MFS_CASHOUT", t0 - timedelta(minutes=80), customer=CUST1, account_id="A-1",
            amount=15000, agent_id="AG-1", geo="Dhaka", memo="cash memo"),
        _ev(3, "TRANSFER", t0 - timedelta(minutes=50), customer=CUST1, account_id="A-1",
            amount=12000, rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", None), memo="tr memo"),
        _ev(4, "CARD_TXN", t0 - timedelta(minutes=25), customer=CUST1, account_id="A-1",
            amount=400, card_id="K-1", merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE"),
        _ev(5, "TRANSFER", t0 - timedelta(minutes=20), customer=CUST2, account_id="A-2",
            amount=3000, rail="NPSB", device_id="D-1", geo="Rajshahi", counterparty=_cp("X-1", "2026-11-01"), memo="other"),
        _ev(6, "DEVICE_CHANGE", t0 - timedelta(minutes=18), customer=CUST1, old_device_id="D-0", new_device_id="D-2"),
        _ev(7, "SIM_SWAP", t0 - timedelta(minutes=15), customer=CUST1),
        _ev(8, "BILL_PAY", t0 - timedelta(minutes=15), customer=CUST1, account_id="A-1",
            amount=200, biller_category="ELECTRICITY"),
        _ev(9, "LOGIN", t0 - timedelta(minutes=12), customer=CUST1, device_id="D-2", geo="Dhaka", success=True),
        _ev(10, "ANALYST_VERDICT", t0 - timedelta(minutes=10), ref_seq=3, verdict="FRAUD"),
        _ev(11, "MFS_CASHOUT", t0 - timedelta(minutes=9), customer=CUST1, account_id="A-1",
            amount=500, agent_id="AG-2", geo="Dhaka"),
        _ev(12, "PASSWORD_RESET", t0 - timedelta(minutes=8), customer=CUST1, device_id="D-1", method="CALL_CENTER"),
        _ev(13, "BENEFICIARY_ADD", t0 - timedelta(minutes=7), customer=CUST1,
            beneficiary={"account_id": "X-1", "bank": "EBL", "name": "Payee"}),
        _ev(14, "LOGIN", t0 - timedelta(minutes=5), customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
        _ev(15, "CARD_TXN", t0 - timedelta(minutes=4), customer=CUST1, account_id="A-1",
            amount=80, card_id="K-1", merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS"),
    ]

    # Probe 1: TRANSFER at seq 16
    tr = _ev(16, "TRANSFER", t0, customer=CUST1, account_id="A-1", amount=1000,
             rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", "2026-12-08"))
    r_tr = facts.FactResolver(tr, history, account_balance=55000)

    # Built-ins on TRANSFER
    assert r_tr.get("account.balance") == 55000
    assert r_tr.get("txn.hour") == 23
    assert r_tr.get("txn.geo_is_home") is True
    assert r_tr.get("txn.amount_pct_of_monthly_avg") == 3  # floor(1000*100/30000)
    assert r_tr.get("counterparty.is_new") is False
    assert r_tr.get("counterparty.first_seen_days") == 2
    assert r_tr.get("counterparty.confirmed_fraud") is True
    assert r_tr.get("counterparty.mins_since_beneficiary_add") == 7

    # Account/customer/device/counterparty features on TRANSFER
    assert r_tr.get("f.agents_90m") == 2
    assert r_tr.get("f.bills_20m") == 1
    assert r_tr.get("f.cash_count_60m") == 1
    assert r_tr.get("f.cash_max_45m") == 500
    assert r_tr.get("f.cashouts_10m") == 1
    assert r_tr.get("f.cp_senders_30m") == 2  # A-2 (seq 14) + current A-1 (seq 16)
    assert r_tr.get("f.cust_amt_60m") == 12000  # TRANSFER 12000; LOGIN skipped
    assert r_tr.get("f.dev_big_60m") == 1  # seq 13 (12000 >= 10000); seq 14 (3000) excluded
    assert r_tr.get("f.dev_fail_30m") == 1  # seq 2
    assert r_tr.get("f.dev_people_60m") == 2  # C-1 + C-2 on D-1
    assert r_tr.get("f.devices_60m") == 2  # D-1 + D-2 for C-1
    assert r_tr.get("f.failed_25m") == 1
    assert r_tr.get("f.failed_logins_20m") == 1
    assert r_tr.get("f.failed_logins_30m") == 1
    assert r_tr.get("f.failed_logins_45m") == 1
    assert r_tr.get("f.failed_logins_60m") == 1
    assert r_tr.get("f.last_memo") == "tr memo"
    assert r_tr.get("f.last_out_memo") is facts.MISSING  # seq 9 MFS_CASHOUT is latest and has no memo
    assert r_tr.get("f.last_reset_method") == "CALL_CENTER"
    assert r_tr.get("f.mins_since_device_change") == 18
    assert r_tr.get("f.mins_since_fail") == 5
    assert r_tr.get("f.mins_since_login") == 12
    assert r_tr.get("f.mins_since_out") == 4  # seq 11 CARD_TXN
    assert r_tr.get("f.mins_since_reset") == 8
    assert r_tr.get("f.mins_since_sim_swap") == 15
    assert r_tr.get("f.new_device") == "D-2"
    assert r_tr.get("f.out_cnt_60m") == 5  # seqs 9,10,11,12,13 (seq 8 is 80m ago)
    assert r_tr.get("f.out_count_10m") == 2  # seqs 9, 11
    assert r_tr.get("f.out_count_15m") == 3  # seqs 9, 10, 11
    assert r_tr.get("f.out_count_20m") == 3
    assert r_tr.get("f.out_count_25m") == 4  # + seq 12
    assert r_tr.get("f.out_count_30m") == 4
    assert r_tr.get("f.out_new_sum_90m") == 12000  # seq 13
    assert r_tr.get("f.out_sum_15m") == 780  # 500 + 200 + 80
    assert r_tr.get("f.out_sum_30m") == 1180  # + 400
    assert r_tr.get("f.out_sum_30m_inc") == 2180  # + current 1000
    assert r_tr.get("f.out_sum_60m") == 13180  # + 12000
    assert r_tr.get("f.out_sum_90m") == 28180  # + seq 8 (15000)
    assert r_tr.get("f.payers_60m") == 2  # A-1 (seq 13) + A-2 (seq 14), current excluded
    assert r_tr.get("f.senders_15m") == 1  # current A-1 only (seqs 13,14 outside 15m)
    assert r_tr.get("f.senders_to_cp_60m") == 2  # A-1 + A-2
    assert r_tr.get("f.tr_max_60m") == 12000

    # Probe 2: CARD_TXN at seq 16 for card features
    card_ev = _ev(16, "CARD_TXN", t0, customer=CUST1, account_id="A-1", amount=1200,
                  card_id="K-1", merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS")
    r_card = facts.FactResolver(card_ev, history, account_balance=55000)
    assert r_card.get("f.card_cnt_5m") == 1  # seq 11
    assert r_card.get("f.card_count_10m") == 1
    assert r_card.get("f.card_txn_15m") == 1
    assert r_card.get("f.card_30m") == 2  # seqs 11, 12
    assert r_card.get("f.card_max_30m") == 400
    assert r_card.get("f.card_max_120m") == 1200  # includes current
    assert r_card.get("f.small_card_10m") == 1  # seq 11 (80 <= 100)
    assert r_card.get("txn.geo_is_home") is facts.MISSING  # CARD_TXN has no geo
    assert r_card.get("counterparty.is_new") is facts.MISSING


# =============================================== 2. Window & time boundaries

def test_inclusive_window_boundaries_and_floored_minutes():
    t0 = BASE_DT
    history = [
        _ev(2, "LOGIN", t0 - timedelta(minutes=20, seconds=1), customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
        _ev(3, "LOGIN", t0 - timedelta(minutes=20), customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
        _ev(4, "LOGIN", t0, customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
        _ev(5, "SIM_SWAP", t0 - timedelta(seconds=119), customer=CUST1),
    ]
    tr = _ev(6, "TRANSFER", t0, customer=CUST1, account_id="A-1", amount=500,
             rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", "2026-12-09"))
    res = facts.FactResolver(tr, history, account_balance=1000)

    # seq 2 is 1s outside [t-20m, t], seqs 3 and 4 at both ends are included.
    assert res.get("f.failed_logins_20m") == 2
    assert res.get("f.failed_logins_30m") == 3
    # 119s floors to 1 minute; 0s floors to 0 minutes.
    assert res.get("f.mins_since_sim_swap") == 1
    assert res.get("f.mins_since_fail") == 0


def test_dhaka_calendar_days_and_hour_and_amount_pct():
    # 02:30+06:00 on Dec 11 is still Dec 10 20:30 UTC; Dhaka date must be Dec 11!
    dhaka_early = datetime(2026, 12, 11, 2, 30, 0, tzinfo=DHAKA)
    cust_zero = {**CUST1, "avg_monthly_out": 0}
    tr = _ev(2, "TRANSFER", dhaka_early, customer=cust_zero, account_id="A-1", amount=7,
             rail="NPSB", device_id="D-1", geo="dhaka", counterparty=_cp("X-1", "2026-12-10"))
    res = facts.FactResolver(tr, [], account_balance=50)
    assert res.get("txn.hour") == 2
    assert res.get("counterparty.first_seen_days") == 1
    assert res.get("txn.amount_pct_of_monthly_avg") == 700  # denom clamped to 1
    assert res.get("txn.geo_is_home") is False  # exact case-sensitive: "dhaka" != "Dhaka"


# =========================== 3. Empty history, missing keys, current-inclusive

def test_empty_history_and_missing_grouping_keys():
    # BILL_PAY lacks device_id, card_id, counterparty.account_id
    bill = _ev(2, "BILL_PAY", BASE_DT, customer=CUST1, account_id="A-1", amount=500, biller_category="GAS")
    res = facts.FactResolver(bill, [], account_balance=1000)

    # Present key + empty history -> 0 for counts/sums/distinct, MISSING for max/latest/mins_since
    assert res.get("f.bills_20m") == 0
    assert res.get("f.out_count_10m") == 0
    assert res.get("f.out_sum_30m") == 0
    assert res.get("f.agents_90m") == 0
    assert res.get("f.tr_max_60m") is facts.MISSING
    assert res.get("f.cash_max_45m") is facts.MISSING
    assert res.get("f.last_memo") is facts.MISSING
    assert res.get("f.mins_since_sim_swap") is facts.MISSING

    # Missing grouping key on current event -> MISSING (not 0!)
    assert res.get("f.dev_fail_30m") is facts.MISSING
    assert res.get("f.card_cnt_5m") is facts.MISSING
    assert res.get("f.payers_60m") is facts.MISSING
    assert res.get("f.senders_15m") is facts.MISSING
    assert res.get("counterparty.confirmed_fraud") is facts.MISSING


def test_current_inclusive_vs_exclusive_and_mfs_vs_transfer():
    history = [
        _ev(2, "MFS_CASHOUT", BASE_DT - timedelta(minutes=10), customer=CUST1, account_id="A-1",
            amount=1000, agent_id="AG-1", geo="Dhaka"),
    ]
    mfs = _ev(3, "MFS_CASHOUT", BASE_DT, customer=CUST1, account_id="A-1",
              amount=2000, agent_id="AG-2", geo="Dhaka")
    res_mfs = facts.FactResolver(mfs, history, account_balance=5000)
    assert res_mfs.get("f.agents_90m") == 2  # AG-1 + current AG-2
    assert res_mfs.get("f.out_sum_30m") == 1000
    assert res_mfs.get("f.out_sum_30m_inc") == 3000

    # Same account on TRANSFER does NOT qualify for MFS_CASHOUT in f.agents_90m, so only AG-1 counts
    tr = _ev(3, "TRANSFER", BASE_DT, customer=CUST1, account_id="A-1", amount=2000,
             rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", None))
    res_tr = facts.FactResolver(tr, history, account_balance=5000)
    assert res_tr.get("f.agents_90m") == 1


# =============================== 4. Pre-update history, declined events & echo

def test_pre_update_and_declined_sqlite_history_and_facts_echo(tmp_path):
    db_file = str(tmp_path / "facts.db")
    r1 = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{
            "id": "R-INIT",
            "priority": 10,
            "enabled": True,
            "text": "If the amount is 999999 or more, decline it as an account takeover and don't check any further rules.",
        }],
    }
    r2 = {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-STOP",
                "priority": 10,
                "enabled": True,
                "text": "If the customer has failed to log in 1 or more times in the 30 minutes before this event and the memo is \"alert\", hold it as an account takeover, and don't check any further rules.",
            },
            {
                "id": "R-AFTER-STOP",
                "priority": 20,
                "enabled": True,
                "text": "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 1 or more and the largest earlier card payment of the same card in the 30 minutes before this one is 100 or more, hold it as card testing and keep checking the rest.",
            },
            {
                "id": "R-DISABLED",
                "priority": 5,
                "enabled": False,
                "text": "If the number of MFS cash-outs of the same customer in the 60 minutes before this event is 1 or more, decline it as mule activity and don't check any further rules.",
            },
        ],
    }

    app = main.create_app(db_file)
    try:
        with TestClient(app) as c:
            start = {
                "session_id": "S-F",
                "seq": 1,
                "type": "SESSION_START",
                "ts": _ts(BASE_DT - timedelta(minutes=20)),
                "received_at": _ts(BASE_DT - timedelta(minutes=20)),
                "config": {
                    "night_start": _ts(BASE_DT - timedelta(minutes=20)),
                    "night_end": _ts(BASE_DT + timedelta(hours=4)),
                    "hold_capacity_per_hour": 5,
                    "gap_timeout_ms": 1500,
                    "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
                    "rules": r1,
                },
            }
            assert c.post("/decide", json=start).status_code == 200
            # Pre-update failed login (seq 2), invalid event (seq 3, 400 -> must NOT enter history!),
            # corrected password reset (seq 3).
            assert c.post("/decide", json={
                **_ev(2, "LOGIN", BASE_DT - timedelta(minutes=10), customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
                "session_id": "S-F",
            }).status_code == 200
            assert c.post("/decide", json={
                "session_id": "S-F", "seq": 3, "type": "LOGIN", "ts": BASE_TS, "received_at": BASE_TS,
                "customer": CUST1, "device_id": "D-1", "geo": "Dhaka", "success": "not-bool",
            }).status_code == 400
            assert c.post("/decide", json={
                **_ev(3, "PASSWORD_RESET", BASE_DT - timedelta(minutes=8), customer=CUST1, device_id="D-1", method="SMS_OTP"),
                "session_id": "S-F",
            }).status_code == 200

            # Persist a DECLINED transfer at seq 4 in SQLite events history (simulating Phase 6 history).
            declined_ev = {
                **_ev(4, "TRANSFER", BASE_DT - timedelta(minutes=5), customer=CUST1, account_id="A-1",
                      amount=4000, rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", None)),
                "session_id": "S-F",
            }
            app.state.manager._run_with_conn(
                store.commit_event_step,
                declined_ev,
                "canon-4",
                lambda _conn, _ev: (200, {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"],
                                          "matched_rules": [], "actions": [], "balance_after": 50000, "explanation": "low"}, True),
            )
            # Keep coordinator cursor in sync and apply RULES_UPDATE at seq 5.
            app.state.manager._coordinators["S-F"].next_seq = 5
            assert c.post("/decide", json={
                "session_id": "S-F", "seq": 5, "type": "RULES_UPDATE",
                "ts": _ts(BASE_DT - timedelta(minutes=2)), "received_at": _ts(BASE_DT - timedelta(minutes=2)),
                "rules": r2,
            }).status_code == 200

            history = app.state.manager._run_with_conn(store.load_history, "S-F")
            compiled = app.state.manager._coordinators["S-F"].compiled_rules
    finally:
        app.state.manager.close()

    # Seq 6 transfer triggers R-STOP (so R-AFTER-STOP is not evaluated), yet facts must include
    # R-AFTER-STOP's f.out_count_10m (1, counting the declined seq 4!) and f.card_max_30m (None),
    # while excluding event.memo and disabled-only f.cash_count_60m.
    tr6 = {
        **_ev(6, "TRANSFER", BASE_DT, customer=CUST1, account_id="A-1", amount=1000,
              rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-2", None), memo="alert"),
        "session_id": "S-F",
    }
    outcome, echoed = facts.evaluate_with_facts(tr6, history, compiled, account_balance=50000)
    assert outcome == {
        "decision": "HOLD",
        "reason_codes": ["ACCOUNT_TAKEOVER"],
        "matched_rules": ["R-STOP"],
        "freeze": False,
    }
    assert echoed == {
        "f.card_max_30m": None,
        "f.failed_logins_30m": 1,
        "f.out_count_10m": 1,
    }
    assert "event.memo" not in echoed
    assert "f.cash_count_60m" not in echoed


def test_night0_seq6_facts_from_real_sqlite_history(tmp_path):
    deliveries = json.load(open("problem_set/Night_Watch_Night_0.json"))["deliveries"]
    app = main.create_app(str(tmp_path / "night0_facts.db"))
    try:
        with TestClient(app) as c:
            for d in deliveries[:5]:
                assert c.post("/decide", json=d["event"]).status_code == 200
            history = app.state.manager._run_with_conn(store.load_history, "S-014")
            compiled = app.state.manager._coordinators["S-014"].compiled_rules
    finally:
        app.state.manager.close()

    seq6 = deliveries[5]
    outcome, echoed = facts.evaluate_with_facts(seq6["event"], history, compiled, account_balance=80000)
    assert echoed == seq6["body"]["facts"]
    assert outcome["decision"] == "HOLD"
    assert outcome["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert outcome["matched_rules"] == ["R-ATO-03"]


def test_latest_memo_null_stops_lookup_and_distinct_types_and_new_sum():
    history = [
        _ev(2, "TRANSFER", BASE_DT - timedelta(minutes=30), customer=CUST1, account_id="A-1",
            amount=5000, rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", None), memo="old"),
        _ev(3, "TRANSFER", BASE_DT - timedelta(minutes=10), customer=CUST1, account_id="A-1",
            amount=2000, rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-2", "2026-10-01"), memo=None),
        # Synthetic events with same string-like vs numeric agent_id values if ever present
        _ev(4, "MFS_CASHOUT", BASE_DT - timedelta(minutes=5), customer=CUST1, account_id="A-1",
            amount=300, agent_id="1", geo="Dhaka"),
        _ev(5, "MFS_CASHOUT", BASE_DT - timedelta(minutes=4), customer=CUST1, account_id="A-1",
            amount=300, agent_id=1, geo="Dhaka"),
    ]
    tr = _ev(6, "TRANSFER", BASE_DT, customer=CUST1, account_id="A-1", amount=100,
             rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-3", None))
    res = facts.FactResolver(tr, history, account_balance=1000)
    assert res.get("f.last_memo") is facts.MISSING
    assert res.get("f.out_new_sum_90m") == 5000  # seq 2 (first_seen=None) only; seq 3 has first_seen date
    assert res.get("f.agents_90m") == 2  # "1" and 1 differ by JSON type


def test_skipped_and_duplicate_deliveries_excluded_from_history(tmp_path):
    db_file = str(tmp_path / "skip_hist.db")
    r1 = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-1", "priority": 10, "enabled": True,
                   "text": "If the customer has failed to log in 1 or more times in the 30 minutes before this event, hold it as an account takeover and keep checking the rest."}],
    }
    app = main.create_app(db_file)
    try:
        with TestClient(app) as c:
            start = {
                "session_id": "S-SK", "seq": 1, "type": "SESSION_START",
                "ts": _ts(BASE_DT - timedelta(minutes=10)), "received_at": _ts(BASE_DT - timedelta(minutes=10)),
                "config": {
                    "night_start": _ts(BASE_DT - timedelta(minutes=10)),
                    "night_end": _ts(BASE_DT + timedelta(hours=4)),
                    "hold_capacity_per_hour": 5, "gap_timeout_ms": 80,
                    "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
                    "rules": r1,
                },
            }
            assert c.post("/decide", json=start).status_code == 200
            login2 = {**_ev(2, "LOGIN", BASE_DT - timedelta(minutes=5), customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
                      "session_id": "S-SK"}
            assert c.post("/decide", json=login2).status_code == 200
            assert c.post("/decide", json=login2).status_code == 200  # duplicate!
            # Skip seq 3 by sending seq 4
            assert c.post("/decide", json={**_ev(4, "SIM_SWAP", BASE_DT - timedelta(minutes=2), customer=CUST1),
                                           "session_id": "S-SK"}).status_code == 200
            # Late seq 3 -> STALE_SEQ
            assert c.post("/decide", json={**_ev(3, "LOGIN", BASE_DT - timedelta(minutes=3), customer=CUST1, device_id="D-1", geo="Dhaka", success=False),
                                           "session_id": "S-SK"}).status_code == 409
            history = app.state.manager._run_with_conn(store.load_history, "S-SK")
            compiled = app.state.manager._coordinators["S-SK"].compiled_rules
    finally:
        app.state.manager.close()

    assert [ev["seq"] for ev in history] == [1, 2, 4]
    tr5 = {**_ev(5, "TRANSFER", BASE_DT, customer=CUST1, account_id="A-1", amount=100,
                 rail="NPSB", device_id="D-1", geo="Dhaka", counterparty=_cp("X-1", None)), "session_id": "S-SK"}
    _, echoed = facts.evaluate_with_facts(tr5, history, compiled, account_balance=10000)
    assert echoed == {"f.failed_logins_30m": 1}

