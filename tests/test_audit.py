"""Independent final-audit regression tests covering §1/§2 phrasings, grouping, validation, and rulings."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main, rules

DHAKA = timezone(timedelta(hours=6))
TS = "2026-12-10T22:30:00+06:00"
CUST = {
    "id": "C-1", "segment": "SALARIED", "age_band": "26-35",
    "account_age_days": 0, "last_active_days": 0,
    "avg_monthly_out": 0, "home_geo": "Rajshahi",
}


# ==================== 1. Published §2 Meaning phrasings across keywords

@pytest.mark.parametrize("expected_fact,expected_op,expected_val,text", [
    (
        "txn.geo_is_home", "eq", False,
        "If whether where this event was made is the customer's usual city or district is false, hold it as an account takeover and keep checking the rest.",
    ),
    (
        "event.customer.home_geo", "eq", "Rajshahi",
        'If the customer\'s usual city or district is "Rajshahi", hold it as account takeover and keep checking the rest.',
    ),
    (
        "event.geo", "eq", "Dhaka",
        'If where this event was made is "Dhaka", hold it as account takeover and keep checking the rest.',
    ),
    (
        "event.geo", "eq", "Sylhet",
        'If the city or district where the event was made is "Sylhet", hold it as account takeover and keep checking the rest.',
    ),
    (
        "event.type", "eq", "CARD_TXN",
        "If the event type is card payment, hold it as card testing and keep checking the rest.",
    ),
    (
        "event.type", "neq", "BILL_PAY",
        "If it is not a bill payment, hold it as mule activity and keep checking the rest.",
    ),
    (
        "counterparty.is_new", "eq", True,
        "If this is a transfer to a payee this customer has never paid before, hold it as social engineering scam and keep checking the rest.",
    ),
    (
        "counterparty.mins_since_beneficiary_add", "lte", 10,
        "If full minutes that had passed, when this event happened, since this customer last added this payee as a beneficiary is 10 or less, hold it as social engineering scam and keep checking the rest.",
    ),
    (
        "f.mins_since_device_change", "lte", 30,
        "If whole minutes, rounded down, from the latest earlier device change of the same customer to this event is 30 or less, hold it as account takeover and keep checking the rest.",
    ),
    (
        "f.mins_since_fail", "lte", 10,
        "If the customer's latest login whose success equals false was 10 minutes ago or less, hold it as account takeover and keep checking the rest.",
    ),
    (
        "f.dev_fail_30m", "eq", 3,
        "If the number of earlier logins of the same device whose success equals false in the 30 minutes before this event equals 3, hold it as account takeover and keep checking the rest.",
    ),
    (
        "f.failed_logins_20m", "gte", 2,
        "If the number of earlier logins of the same customer whose success is false in the 20 minutes before this event is 2 or more, hold it as account takeover and keep checking the rest.",
    ),
    (
        "f.out_new_sum_90m", "gte", 50000,
        "If the sum of the amount over the earlier transfers of the same account to a payee whose first-paid date is missing or null in the 90 minutes before this event is 50000 or more, hold it as social engineering scam and keep checking the rest.",
    ),
    (
        "f.agents_90m", "gte", 3,
        "If the number of different MFS agents among the earlier MFS cash-outs of the same account in the 90 minutes before this event, where the current event also counts if it qualifies, is 3 or more, hold it as mule activity and keep checking the rest.",
    ),
    (
        "f.card_max_120m", "gte", 50000,
        "If the largest amount among the earlier card payments of the same card in the 120 minutes before this event, where the current event also counts if it qualifies, is 50000 or more, hold it as card testing and keep checking the rest.",
    ),
    (
        "f.cp_senders_30m", "gte", 3,
        "If the number of different accounts among the earlier transfers to the same payee account in the 30 minutes before this event, where the current event also counts if it qualifies, is 3 or more, hold it as mule activity and keep checking the rest.",
    ),
    (
        "f.out_sum_30m_inc", "gte", 50000,
        "If the sum of the amount over the earlier transfers, MFS cash-outs, card payments or bill payments of the same account in the 30 minutes before this event, where the current event also counts if it qualifies, is 50000 or more, hold it as mule activity and keep checking the rest.",
    ),
    (
        "f.senders_15m", "gte", 2,
        "If the number of different sender accounts among the earlier transfers of the same payee account in the 15 minutes before this event, where the current event also counts if it qualifies, is 2 or more, hold it as mule activity and keep checking the rest.",
    ),
    (
        "f.senders_to_cp_60m", "gte", 3,
        "If the number of different sender accounts among the earlier transfers of the same payee account in the 60 minutes before this event, where the current event also counts if it qualifies, is 3 or more, hold it as mule activity and keep checking the rest.",
    ),
])
def test_section2_published_wordings_compile_cleanly(expected_fact, expected_op, expected_val, text):
    when, _then, _stop = rules.compile_text(text)
    assert when == {"fact": expected_fact, "op": expected_op, "value": expected_val}


# ================ 2. Grouping & outcome verb disambiguation

def test_grouping_either_3_branches_and_colon_subexpressions_and_hold_verb():
    # 3-way either nested inside both
    w1, _, _ = rules.compile_text(
        "If both the payee is new and either the rail is RTGS, the rail is BEFTN, or the amount is at least 50000, "
        "hold it as mule activity and keep checking the rest."
    )
    assert w1 == {
        "all": [
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {
                "any": [
                    {"fact": "event.rail", "op": "eq", "value": "RTGS"},
                    {"fact": "event.rail", "op": "eq", "value": "BEFTN"},
                    {"fact": "event.amount", "op": "gte", "value": 50000},
                ]
            },
        ]
    }

    # Colon 'all of these:' as first branch of outer 'either ... or ...'
    w2, _, _ = rules.compile_text(
        "If either all of these: the payee is new and the rail is NPSB, or the amount is at least 90000, "
        "hold it as mule activity and keep checking the rest."
    )
    assert w2 == {
        "any": [
            {
                "all": [
                    {"fact": "counterparty.is_new", "op": "eq", "value": True},
                    {"fact": "event.rail", "op": "eq", "value": "NPSB"},
                ]
            },
            {"fact": "event.amount", "op": "gte", "value": 90000},
        ]
    }

    # Colon 'any one of these:' followed by '; and' outer clause
    w3, _, _ = rules.compile_text(
        "If any one of these: the rail is RTGS or the amount is at least 90000; and the payee is new, "
        "hold it as mule activity and keep checking the rest."
    )
    assert w3 == {
        "all": [
            {
                "any": [
                    {"fact": "event.rail", "op": "eq", "value": "RTGS"},
                    {"fact": "event.amount", "op": "gte", "value": 90000},
                ]
            },
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
        ]
    }

    # Condition verbs 'hold:' and 'holds' must not shadow the real outcome decision
    w4, t4, s4 = rules.compile_text(
        "If it is not the case that all of these hold: the payee is new and the rail is NPSB, "
        "approve it with no fraud reason and keep checking the rest."
    )
    assert t4 == {"decision": "APPROVE", "reason": "NONE", "freeze": False}
    assert s4 is False
    assert w4 == {
        "not": {
            "all": [
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {"fact": "event.rail", "op": "eq", "value": "NPSB"},
            ]
        }
    }

    w5, t5, s5 = rules.compile_text(
        "If the available balance the account holds is less than 5000, "
        "decline it as an account takeover and don't check any further rules."
    )
    assert t5 == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": False}
    assert s5 is True
    assert w5 == {"fact": "account.balance", "op": "lt", "value": 5000}


# ============ 3. Validation of impossible negative integers vs zero

def test_negative_profile_and_opening_balance_rejected_while_zero_accepted(tmp_path):
    start = {
        "session_id": "S-VAL", "seq": 1, "type": "SESSION_START", "ts": TS, "received_at": TS,
        "config": {
            "night_start": TS, "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 0, "gap_timeout_ms": 0,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 0}],
            "rules": {"version": "V", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }
    app = main.create_app(str(tmp_path / "val.db"))
    try:
        with TestClient(app) as c:
            bad_bal = copy.deepcopy(start)
            bad_bal["config"]["accounts"][0]["balance"] = -1
            r = c.post("/decide", json=bad_bal)
            assert (r.status_code, r.json()) == (400, {"error": "INVALID_FIELD"})

            # Zero balance, zero capacity, zero gap_timeout_ms accepted
            assert c.post("/decide", json=start).status_code == 200

            login_zero = {
                "session_id": "S-VAL", "seq": 2, "type": "LOGIN", "ts": TS, "received_at": TS,
                "customer": CUST, "device_id": "D-1", "geo": "Dhaka", "success": True,
            }
            for field in ("account_age_days", "last_active_days", "avg_monthly_out"):
                bad = copy.deepcopy(login_zero)
                bad["customer"][field] = -1
                r_bad = c.post("/decide", json=bad)
                assert (r_bad.status_code, r_bad.json()) == (400, {"error": "INVALID_FIELD"})

            # Zero values on all three customer integers accepted at the same unconsumed seq 2
            assert c.post("/decide", json=login_zero).status_code == 200
    finally:
        app.state.manager.close()


# ==== 4. End-to-end HTTP check of organizer multi-match + restart received_at

def test_http_multimatch_reasons_and_post_restart_received_at_replay(tmp_path):
    db_file = str(tmp_path / "e2e_audit.db")
    start = {
        "session_id": "S-AUD", "seq": 1, "type": "SESSION_START", "ts": TS, "received_at": TS,
        "config": {
            "night_start": TS, "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            "rules": {
                "version": "V-AUD",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-APP", "priority": 10, "enabled": True,
                        "text": "If the amount is 100 or more, approve it as card testing and keep checking the rest.",
                    },
                    {
                        "id": "R-HOLD-NONE", "priority": 20, "enabled": True,
                        "text": "If the amount is 100 or more, hold it with no fraud reason and keep checking the rest.",
                    },
                    {
                        "id": "R-HOLD-MULE", "priority": 30, "enabled": True,
                        "text": "If the amount is 100 or more, hold it as mule activity and keep checking the rest.",
                    },
                ],
            },
        },
    }
    tx = {
        "session_id": "S-AUD", "seq": 2, "type": "TRANSFER",
        "ts": "2026-12-10T22:35:00+06:00", "received_at": "2026-12-10T22:35:01+06:00",
        "customer": CUST, "account_id": "A-1", "amount": 500,
        "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "P", "first_seen": None},
    }

    app1 = main.create_app(db_file)
    try:
        with TestClient(app1) as c:
            assert c.post("/decide", json=start).status_code == 200
            r2 = c.post("/decide", json=tx)
            assert r2.status_code == 200
            body2 = r2.json()
            assert body2["decision"] == "HOLD"
            # Losing APPROVE reason (CARD_TESTING) excluded; winning NONE omitted alongside MULE_ACTIVITY
            assert body2["reason_codes"] == ["MULE_ACTIVITY"]
            assert body2["matched_rules"] == ["R-APP", "R-HOLD-NONE", "R-HOLD-MULE"]
            assert body2["balance_after"] == 9500
    finally:
        app1.state.manager.close()

    # Restart against the same SQLite DB and replay seq 1 and seq 2 with different received_at
    app2 = main.create_app(db_file)
    try:
        with TestClient(app2) as c:
            r1_re = c.post("/decide", json={**start, "received_at": "2026-12-10T23:00:00+06:00"})
            assert r1_re.status_code == 200 and r1_re.json()["decision"] == "ACK"
            r2_re = c.post("/decide", json={**tx, "received_at": "2026-12-10T23:00:05+06:00"})
            assert (r2_re.status_code, r2_re.json()) == (200, body2)
    finally:
        app2.state.manager.close()
