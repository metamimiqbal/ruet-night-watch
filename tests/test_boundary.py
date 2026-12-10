"""Phase 2 boundary checks, driven through real HTTP semantics (TestClient)."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from app import coordinator, main

TS = "2026-12-10T22:30:00+06:00"
CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
RULES = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
         "rules": [{"id": "R-1", "priority": 10, "enabled": True,
                    "text": "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest."}]}
START = {"session_id": "S-1", "seq": 1, "type": "SESSION_START", "ts": TS, "received_at": TS,
         "config": {"night_start": TS, "night_end": "2026-12-11T04:00:00+06:00",
                    "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                    "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                                 {"account_id": "A-2", "customer_id": "C-2", "balance": 10}],
                    "rules": RULES}}
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def env(seq, typ, **kw):
    return {"session_id": "S-1", "seq": seq, "type": typ, "ts": TS, "received_at": TS, **kw}


def money(typ, **kw):
    return env(2, typ, customer=CUSTOMER, account_id="A-1", amount=100, **kw)


CP = {"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None}
VALID = {
    "LOGIN": env(2, "LOGIN", customer=CUSTOMER, device_id="D", geo="G", success=False),
    "DEVICE_CHANGE": env(2, "DEVICE_CHANGE", customer=CUSTOMER, old_device_id="a", new_device_id="b"),
    "SIM_SWAP": env(2, "SIM_SWAP", customer=CUSTOMER),
    "PASSWORD_RESET": env(2, "PASSWORD_RESET", customer=CUSTOMER, device_id="D", method="SMS_OTP"),
    "BENEFICIARY_ADD": env(2, "BENEFICIARY_ADD", customer=CUSTOMER,
                           beneficiary={"account_id": "X-1", "bank": "B", "name": "N"}),
    "SALARY_CREDIT": money("SALARY_CREDIT", source="ACME"),
    "REMITTANCE_IN": money("REMITTANCE_IN", source_country="SA"),
    "TRANSFER": money("TRANSFER", rail="NPSB", device_id="D", geo="G", counterparty=CP),
    "MFS_CASHOUT": money("MFS_CASHOUT", agent_id="AG", geo="G"),
    "CARD_TXN": money("CARD_TXN", card_id="K", entry_mode="POS",
                      merchant={"id": "M", "category": "GROCERY", "country": "BD"}),
    "BILL_PAY": money("BILL_PAY", biller_category="ELECTRICITY"),
    "RULES_UPDATE": env(2, "RULES_UPDATE", rules=RULES),
    "ANALYST_VERDICT": env(2, "ANALYST_VERDICT", ref_seq=1, verdict="FRAUD"),
    "SESSION_END": env(2, "SESSION_END"),
}


@pytest.fixture
def app(tmp_path):
    application = main.create_app(str(tmp_path / "boundary.db"))
    yield application
    application.state.manager.close()


@pytest.fixture
def c(app):
    with TestClient(app) as client:
        yield client


def post(c, body):
    return c.post("/decide", content=body if isinstance(body, (bytes, str)) else json.dumps(body))


def start(c):
    r = post(c, START)
    assert r.status_code == 200
    return r


def drop(b, key, how):
    if how == "absent":
        del b[key]
    else:
        b[key] = None


def err(r, status, code):
    assert (r.status_code, r.json()) == (status, {"error": code})


def test_health(c):
    r = c.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_valid_start_acks(c):
    r = start(c)
    assert r.json() == ACK


@pytest.mark.parametrize("body", [b'{"session_id": "S-1", "seq"', b"", b"not json", b"[1,2]", b"[]",
                                  b'"str"', b"42", b"null", b'{"a":NaN}', b"\xff\xfe"])
def test_malformed_or_non_object(c, body):
    err(post(c, body), 400, "MALFORMED_JSON")


@pytest.mark.parametrize("typ", sorted(VALID))
def test_every_non_start_type_validates_after_start(c, typ):
    start(c)
    r = post(c, VALID[typ])
    if typ in coordinator.PURE_ACK_TYPES or typ == "RULES_UPDATE":
        assert (r.status_code, r.json()) == (200, ACK)
    else:
        assert r.status_code == 501  # passed validation; behavior is a later phase


def test_unknown_type(c):
    err(post(c, env(1, "WIRE_FRAUD")), 400, "UNKNOWN_TYPE")


@pytest.mark.parametrize("key", ["session_id", "seq", "type", "ts", "received_at"])
@pytest.mark.parametrize("how", ["absent", "null"])
def test_missing_envelope(c, key, how):
    b = copy.deepcopy(START)
    drop(b, key, how)
    err(post(c, b), 400, "MISSING_FIELD")


@pytest.mark.parametrize("key,val", [("session_id", 5), ("seq", "1"), ("seq", 1.0), ("seq", True),
                                     ("seq", 0), ("seq", -3), ("ts", "2026-12-10 22:30:00"),
                                     ("ts", "2026-12-10T22:30:00Z"), ("ts", "2026-12-10T22:30:00.5+06:00"),
                                     ("ts", "2026-13-10T22:30:00+06:00"), ("received_at", 12345),
                                     ("type", 7)])
def test_invalid_envelope(c, key, val):
    b = copy.deepcopy(START)
    b[key] = val
    err(post(c, b), 400, "INVALID_FIELD")


@pytest.mark.parametrize("typ", sorted(VALID))
def test_missing_required_field_for_each_type(c, typ):
    start(c)
    envelope = {"session_id", "seq", "type", "ts", "received_at"}
    for key in [k for k in VALID[typ] if k not in envelope]:
        for how in ("absent", "null"):
            b = copy.deepcopy(VALID[typ])
            drop(b, key, how)
            err(post(c, b), 400, "MISSING_FIELD")


def test_missing_in_config_and_customer(c):
    for path in (["config", "accounts"], ["config", "rules"], ["config", "gap_timeout_ms"]):
        b = copy.deepcopy(START)
        del b[path[0]][path[1]]
        err(post(c, b), 400, "MISSING_FIELD")
    start(c)
    b = copy.deepcopy(VALID["LOGIN"])
    del b["customer"]["segment"]
    err(post(c, b), 400, "MISSING_FIELD")


@pytest.mark.parametrize("typ,mut", [
    ("TRANSFER", lambda b: b.update(amount=0)),
    ("TRANSFER", lambda b: b.update(amount=-5)),
    ("TRANSFER", lambda b: b.update(amount=10.5)),
    ("TRANSFER", lambda b: b.update(amount=100.0)),
    ("TRANSFER", lambda b: b.update(amount="100")),
    ("TRANSFER", lambda b: b.update(amount=True)),
    ("TRANSFER", lambda b: b.update(rail="SWIFT")),
    ("TRANSFER", lambda b: b.update(rail="npsb")),
    ("TRANSFER", lambda b: b.update(memo=5)),
    ("TRANSFER", lambda b: b.update(counterparty="X-9")),
    ("TRANSFER", lambda b: b["counterparty"].update(first_seen="yesterday")),
    ("TRANSFER", lambda b: b["counterparty"].update(first_seen="2026-02-30")),
    ("TRANSFER", lambda b: b["counterparty"].update(first_seen=20261210)),
    ("TRANSFER", lambda b: b["customer"].update(segment="VIP")),
    ("TRANSFER", lambda b: b["customer"].update(age_band="30-40")),
    ("TRANSFER", lambda b: b["customer"].update(avg_monthly_out="5")),
    ("TRANSFER", lambda b: b["customer"].update(account_age_days=1.5)),
    ("TRANSFER", lambda b: b["customer"].update(last_active_days=True)),
    ("LOGIN", lambda b: b.update(success="true")),
    ("LOGIN", lambda b: b.update(success=1)),
    ("CARD_TXN", lambda b: b.update(entry_mode="TAP")),
    ("CARD_TXN", lambda b: b.update(merchant=[])),
    ("ANALYST_VERDICT", lambda b: b.update(verdict="MAYBE")),
    ("ANALYST_VERDICT", lambda b: b.update(ref_seq="1")),
    ("ANALYST_VERDICT", lambda b: b.update(ref_seq=0)),
    ("RULES_UPDATE", lambda b: b.update(rules=[])),
    ("RULES_UPDATE", lambda b: b["rules"].update(rules="x")),
    ("RULES_UPDATE", lambda b: b["rules"]["rules"][0].update(enabled="yes")),
    ("RULES_UPDATE", lambda b: b["rules"]["rules"][0].update(priority=1.5)),
    ("BENEFICIARY_ADD", lambda b: b.update(beneficiary={"account_id": 1, "bank": "B", "name": "N"})),
    ("DEVICE_CHANGE", lambda b: b.update(new_device_id=9)),
])
def test_invalid_field(c, typ, mut):
    start(c)
    b = copy.deepcopy(VALID[typ])
    mut(b)
    err(post(c, b), 400, "INVALID_FIELD")


def test_invalid_start_config_fields(c):
    for mut in (lambda b: b["config"].update(hold_capacity_per_hour="5"),
                lambda b: b["config"].update(gap_timeout_ms=-1),
                lambda b: b["config"].update(night_start="tonight"),
                lambda b: b["config"]["accounts"][0].update(balance=1.5),
                lambda b: b["config"].update(accounts={}),
                lambda b: b["config"]["rules"]["default"].update(decision="ACK")):
        b = copy.deepcopy(START)
        mut(b)
        err(post(c, b), 400, "INVALID_FIELD")


def test_first_seen_absent_vs_null(c):
    start(c)
    absent = copy.deepcopy(VALID["TRANSFER"])
    del absent["counterparty"]["first_seen"]
    err(post(c, absent), 400, "MISSING_FIELD")
    explicit_null = copy.deepcopy(VALID["TRANSFER"])
    explicit_null["counterparty"]["first_seen"] = None
    assert post(c, explicit_null).status_code == 501  # accepted by validation
    dated = copy.deepcopy(VALID["TRANSFER"])
    dated["counterparty"]["first_seen"] = "2026-11-02"
    assert post(c, dated).status_code == 501


def test_memo_absent_null_or_string(c):
    start(c)
    for memo in ("__absent__", None, "invest bonus", "টাকা পাঠাও", ""):
        b = copy.deepcopy(VALID["TRANSFER"])
        if memo != "__absent__":
            b["memo"] = memo
        assert post(c, b).status_code == 501
        m = copy.deepcopy(VALID["MFS_CASHOUT"])
        if memo != "__absent__":
            m["memo"] = memo
        assert post(c, m).status_code == 501


def test_unlisted_fields_ignored(c):
    b = copy.deepcopy(START)
    b["surprise"] = {"x": 1}
    b["config"]["extra"] = 1
    assert post(c, b).status_code == 200


def test_unknown_session(c, app):
    for typ in ("TRANSFER", "SALARY_CREDIT", "LOGIN", "SESSION_END"):
        err(post(c, VALID[typ]), 400, "UNKNOWN_SESSION")
    assert app.state.manager._coordinators == {}


def test_unknown_account(c):
    start(c)
    for typ in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"):
        b = copy.deepcopy(VALID[typ])
        b["account_id"] = "A-404"
        err(post(c, b), 400, "UNKNOWN_ACCOUNT")


def test_unknown_internal_destination_but_external_ok(c):
    start(c)
    b = copy.deepcopy(VALID["TRANSFER"])
    b["rail"] = "INTERNAL"
    b["counterparty"]["account_id"] = "A-404"
    err(post(c, b), 400, "UNKNOWN_ACCOUNT")
    b["counterparty"]["account_id"] = "A-2"          # known internal account
    assert post(c, b).status_code == 501
    b["rail"] = "NPSB"
    b["counterparty"]["account_id"] = "A-404"          # external rails don't look up
    assert post(c, b).status_code == 501


def test_invalid_then_corrected_same_seq(c, app):
    bad = copy.deepcopy(START)
    del bad["config"]["gap_timeout_ms"]
    err(post(c, bad), 400, "MISSING_FIELD")
    assert app.state.manager._coordinators == {}        # no state, no slot consumed
    good = copy.deepcopy(START)
    r = post(c, good)
    assert (r.status_code, r.json()) == (200, ACK)     # same seq 1 accepted
    # a 400 after start leaves nothing behind either
    coord = app.state.manager._coordinators["S-1"]
    before_next = coord.next_seq
    before_deliveries = dict(coord.deliveries)
    err(post(c, {**VALID["TRANSFER"], "amount": 0}), 400, "INVALID_FIELD")
    assert coord.next_seq == before_next
    assert coord.deliveries == before_deliveries


def test_start_duplicate_and_mismatch(c):
    start(c)
    assert post(c, START).json() == ACK                # identical redelivery replays
    reordered = json.dumps(START, sort_keys=True)      # key order immaterial
    assert post(c, reordered).status_code == 200
    changed = copy.deepcopy(START)
    changed["config"]["accounts"][0]["balance"] = 1
    err(post(c, changed), 409, "PAYLOAD_MISMATCH")
    typed = copy.deepcopy(START)
    typed["config"]["accounts"][0]["balance"] = 80000.0  # 80000 vs 80000.0 invalid anyway
    err(post(c, typed), 400, "INVALID_FIELD")


def test_start_must_be_seq_1(c):
    b = copy.deepcopy(START)
    b["seq"] = 2
    err(post(c, b), 400, "INVALID_FIELD")


def test_sessions_are_independent(c):
    start(c)
    other = copy.deepcopy(VALID["LOGIN"])
    other["session_id"] = "S-OTHER"
    err(post(c, other), 400, "UNKNOWN_SESSION")
