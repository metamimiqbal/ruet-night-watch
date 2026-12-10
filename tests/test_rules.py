"""Phase 4 tests: deterministic rule compiler, typed evaluator, multi-match policy, and HTTP 422/update."""
from __future__ import annotations

import copy
import json
import unicodedata

import pytest
from fastapi.testclient import TestClient

from app import main, rules

TS = "2026-12-10T22:30:00+06:00"
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _facts_fn(mapping: dict):
    return lambda k: mapping[k] if k in mapping else rules.MISSING


# ============================================================ Night 0 trees

def test_night0_r1_and_r2_match_published_trees():
    deliveries = json.load(open("problem_set/Night_Watch_Night_0.json"))["deliveries"]
    c1 = rules.compile_ruleset(deliveries[0]["event"]["config"]["rules"])
    c2 = rules.compile_ruleset(deliveries[4]["event"]["rules"])

    expected_ato_02_when = {
        "all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {
                "any": [
                    {"fact": "event.amount", "op": "gte", "value": 50000},
                    {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                ]
            },
        ]
    }
    expected_ato_03_when = {
        "all": [
            {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        ]
    }

    assert c1["rules"][0]["when"] == expected_ato_02_when
    assert c1["rules"][0]["then"] == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}
    assert c1["rules"][0]["stop"] is True

    assert c2["rules"][0]["when"] == expected_ato_02_when
    assert c2["rules"][0]["then"] == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}
    assert c2["rules"][0]["stop"] is True

    assert c2["rules"][1]["when"] == expected_ato_03_when
    assert c2["rules"][1]["then"] == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}
    assert c2["rules"][1]["stop"] is False

    # Referenced facts exclude event.amount and include all enabled rules' built-ins/features.
    assert rules.referenced_facts(c2) == [
        "counterparty.is_new",
        "f.failed_logins_45m",
        "f.mins_since_sim_swap",
        "f.out_count_10m",
    ]

    # Night 0 seq 6 evaluation against R-2
    res = rules.evaluate(
        c2,
        _facts_fn({
            "event.amount": 15000,
            "f.mins_since_sim_swap": 15,
            "counterparty.is_new": True,
            "f.out_count_10m": 0,
            "f.failed_logins_45m": 2,
        }),
    )
    assert res == {
        "decision": "HOLD",
        "reason_codes": ["ACCOUNT_TAKEOVER"],
        "matched_rules": ["R-ATO-03"],
        "freeze": False,
    }


# ===================================================== unfamiliar paraphrases

def test_paraphrases_outcome_placement_and_bangla_quotes():
    when, then, stop = rules.compile_text(
        'Hold it for the analysts with no fraud reason and keep checking the rest '
        'if the memo contains any of these, ignoring case: "Cash", "টাকা পাঠাও", "urgent, now".'
    )
    assert when == {
        "fact": "event.memo",
        "op": "contains_any",
        "value": ["Cash", "টাকা পাঠাও", "urgent, now"],
    }
    assert then == {"decision": "HOLD", "reason": "NONE", "freeze": False}
    assert stop is False

    # Case-insensitive + Unicode NFC matching on Bangla and Latin
    nfd_bangla = unicodedata.normalize("NFD", "একটু টাকা পাঠাও প্লিজ")
    assert rules.eval_condition(when, _facts_fn({"event.memo": nfd_bangla})) is True
    assert rules.eval_condition(when, _facts_fn({"event.memo": "need CASH today"})) is True
    assert rules.eval_condition(when, _facts_fn({"event.memo": "ordinary rent"})) is False


def test_single_element_not_in_and_empty_lists_and_groups():
    w1, t1, s1 = rules.compile_text(
        'If the merchant country is none of these: "BD", decline it as card testing and don\'t check any further rules.'
    )
    assert w1 == {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}
    assert t1 == {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False}
    assert s1 is True

    w2, _, _ = rules.compile_text(
        "If the merchant category is one of an empty list of values, which is never true, "
        "decline it as card testing and keep checking the rest."
    )
    assert w2 == {"fact": "event.merchant.category", "op": "in", "value": []}
    assert rules.eval_condition(w2, _facts_fn({"event.merchant.category": "GROCERY"})) is False

    w3, _, _ = rules.compile_text(
        "If all of an empty list of conditions are met, which is always true, "
        "approve it with no fraud reason and don't check any further rules."
    )
    assert w3 == {"all": []}
    assert rules.eval_condition(w3, _facts_fn({})) is True

    w4, _, _ = rules.compile_text(
        "If any one of an empty list of conditions is met, which is never true, "
        "hold it as mule activity and keep checking the rest."
    )
    assert w4 == {"any": []}
    assert rules.eval_condition(w4, _facts_fn({})) is False


def test_nested_groups_up_to_five_levels():
    text = (
        'If it is not the case that either both the rail is NPSB and the amount is more than 1000 '
        'or all of these: the merchant country is "US", the entry mode is online, and the hour in Dhaka is less than 6, '
        'hold it as card testing and keep checking the rest.'
    )
    when, then, stop = rules.compile_text(text)
    assert when == {
        "not": {
            "any": [
                {
                    "all": [
                        {"fact": "event.rail", "op": "eq", "value": "NPSB"},
                        {"fact": "event.amount", "op": "gt", "value": 1000},
                    ]
                },
                {
                    "all": [
                        {"fact": "event.merchant.country", "op": "eq", "value": "US"},
                        {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"},
                        {"fact": "txn.hour", "op": "lt", "value": 6},
                    ]
                },
            ]
        }
    }
    assert then == {"decision": "HOLD", "reason": "CARD_TESTING", "freeze": False}
    assert stop is False

    # Neither inner branch matches -> outer not makes it True
    assert rules.eval_condition(when, _facts_fn({"event.rail": "BEFTN", "event.amount": 500})) is True
    # First inner branch matches -> outer not makes it False
    assert rules.eval_condition(when, _facts_fn({"event.rail": "NPSB", "event.amount": 2000})) is False


def test_feature_paraphrases_inclusive_vs_exclusive_and_unknown_windows():
    w_inc, _, _ = rules.compile_text(
        "If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
        "from the same account in the 30 minutes before this one, including this event, is 100000 Taka or more, "
        "hold it as mule activity and keep checking the rest."
    )
    assert w_inc == {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 100000}

    w_exc, _, _ = rules.compile_text(
        "If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
        "from the same account in the 30 minutes before this one is 100000 Taka or more, "
        "hold it as mule activity and keep checking the rest."
    )
    assert w_exc == {"fact": "f.out_sum_30m", "op": "gte", "value": 100000}

    w_senders, _, _ = rules.compile_text(
        "If the number of different accounts that made transfers to the same payee account in the 60 minutes "
        "before this one, including this transfer, is 3 or more, decline it as mule activity and keep checking the rest."
    )
    assert w_senders == {"fact": "f.senders_to_cp_60m", "op": "gte", "value": 3}

    w_payers, _, _ = rules.compile_text(
        "If the number of different accounts that made earlier transfers to the same payee account in the 60 minutes "
        "before this one is 3 or more, decline it as mule activity and keep checking the rest."
    )
    assert w_payers == {"fact": "f.payers_60m", "op": "gte", "value": 3}

    w_small, _, _ = rules.compile_text(
        "If the number of earlier card payments of the same card whose amount is at most 100 in the 10 minutes "
        "before this one is 3 or more, decline it as card testing and don't check any further rules."
    )
    assert w_small == {"fact": "f.small_card_10m", "op": "gte", "value": 3}

    w_big, _, _ = rules.compile_text(
        "If the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 "
        "in the 60 minutes before this one is 2 or more, hold it as an account takeover and keep checking the rest."
    )
    assert w_big == {"fact": "f.dev_big_60m", "op": "gte", "value": 2}

    # Unsupported window (7m) and unknown fact ("risk score") always read as MISSING.
    w_bad_win, _, _ = rules.compile_text(
        "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
        "from the same account in the 7 minutes before this one is 1 or more, hold it as mule activity and keep checking the rest."
    )
    assert w_bad_win["fact"].startswith("unknown:")
    assert rules.eval_condition(w_bad_win, _facts_fn({"f.out_count_10m": 99})) is False

    w_unk, _, _ = rules.compile_text(
        "If the external risk score is missing or null, hold it as an account takeover and keep checking the rest."
    )
    assert w_unk["fact"].startswith("unknown:") and w_unk["op"] == "is_missing"
    assert rules.eval_condition(w_unk, _facts_fn({})) is True


# ========================================== strict types, missing, large ints

def test_strict_types_missing_empty_string_and_large_integers():
    # Bool != int
    w_num, _, _ = rules.compile_text(
        "If whether the payee is new equals the number 1, decline it as mule activity and keep checking the rest."
    )
    assert w_num == {"fact": "counterparty.is_new", "op": "eq", "value": 1}
    assert rules.eval_condition(w_num, _facts_fn({"counterparty.is_new": True})) is False

    # Int != str
    w_str, _, _ = rules.compile_text(
        'If the amount equals the string "7000", hold it as card testing and keep checking the rest.'
    )
    assert w_str == {"fact": "event.amount", "op": "eq", "value": "7000"}
    assert rules.eval_condition(w_str, _facts_fn({"event.amount": 7000})) is False

    # Missing/null makes ordinary operators (including neq & not_in) False; surrounding not makes True.
    assert rules.eval_leaf(rules.MISSING, "neq", "BD") is False
    assert rules.eval_leaf(None, "not_in", ["BD"]) is False
    assert rules.eval_leaf(None, "is_missing", None) is True
    assert rules.eval_condition({"not": {"fact": "event.memo", "op": "neq", "value": "x"}}, _facts_fn({})) is True

    # Empty string "" is present (not missing) and empty-string needle matches any present string.
    assert rules.eval_leaf("", "is_missing", None) is False
    assert rules.eval_leaf("", "eq", "") is True
    assert rules.eval_leaf("", "neq", "x") is True
    assert rules.eval_leaf("hello", "contains_any", [""]) is True
    assert rules.eval_leaf(123, "contains_any", [""]) is False

    # Mixed types inside in / not_in: element of wrong type never equals fact.
    assert rules.eval_leaf(True, "in", [1, "true"]) is False
    assert rules.eval_leaf(True, "not_in", [1, "true"]) is True
    assert rules.eval_leaf("BD", "not_in", []) is True

    # Large (>32-bit) and negative integers.
    big = 10**18
    assert rules.eval_leaf(big + 1, "gt", big) is True
    assert rules.eval_leaf(big, "gt", big) is False
    assert rules.eval_leaf(-5, "lte", -5) is True


# ================================ priority, ID order, disabled, stop, default

def test_ordering_disabled_stop_and_default():
    rs = {
        "version": "V-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "R-2", "priority": 10, "enabled": True,
             "text": "If the amount is 100 or more, hold it as mule activity and keep checking the rest."},
            {"id": "R-10", "priority": 10, "enabled": True,
             "text": "If the amount is 100 or more, hold it as card testing and keep checking the rest."},
            {"id": "R-DIS", "priority": 1, "enabled": False,
             "text": "If the customer's SIM was swapped 5 minutes ago or less, decline it as an account takeover and don't check any further rules."},
            {"id": "R-STOP", "priority": 20, "enabled": True,
             "text": "If the amount is 500 or more, decline it as an account takeover, freeze the account, and don't check any further rules."},
            {"id": "R-AFTER", "priority": 30, "enabled": True,
             "text": "If the customer has failed to log in 1 or more times in the 30 minutes before this event, hold it as a social engineering scam and keep checking the rest."},
        ],
    }
    compiled = rules.compile_ruleset(rs)

    # Disabled rule's fact excluded; rule AFTER stop rule still included in referenced_facts.
    assert rules.referenced_facts(compiled) == ["f.failed_logins_30m"]

    # Code-point tie-break: "R-10" < "R-2". R-STOP (DECLINE) matches at 500 and stops before R-AFTER.
    # Only winning-decision (DECLINE) reasons appear in reason_codes; matched_rules keeps all matched rules.
    res = rules.evaluate(compiled, _facts_fn({"event.amount": 500, "f.failed_logins_30m": 3}))
    assert res == {
        "decision": "DECLINE",
        "reason_codes": ["ACCOUNT_TAKEOVER"],
        "matched_rules": ["R-10", "R-2", "R-STOP"],
        "freeze": True,
    }

    # Non-matching stop rule has no effect: R-AFTER still runs at amount=200.
    res2 = rules.evaluate(compiled, _facts_fn({"event.amount": 200, "f.failed_logins_30m": 3}))
    assert res2["matched_rules"] == ["R-10", "R-2", "R-AFTER"]
    assert res2["decision"] == "HOLD"

    # No rule matches -> default.
    res3 = rules.evaluate(compiled, _facts_fn({"event.amount": 10, "f.failed_logins_30m": 0}))
    assert res3 == {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "freeze": False}


# ==================== multi-match policy (organizer ruling + repeated caveat)

class TestMultiMatchPolicy:
    """Tests for organizer-confirmed multi-match semantics and the provisional repeated-reason choice."""

    def _rule(self, rid: str, prio: int, dec: str, reason: str, freeze: bool = False) -> dict:
        return {
            "id": rid,
            "priority": prio,
            "enabled": True,
            "when": {"all": []},
            "then": {"decision": dec, "reason": reason, "freeze": freeze},
            "stop": False,
        }

    def test_strongest_decision_wins_and_filters_reasons_keeping_all_matched_rules(self):
        default = {"decision": "APPROVE", "reason": "NONE"}
        # Order A: HOLD, DECLINE, APPROVE -> DECLINE wins; reason_codes has only DECLINE's reason
        order_a = {
            "version": "A",
            "default": default,
            "rules": [
                self._rule("R1", 10, "HOLD", "MULE_ACTIVITY"),
                self._rule("R2", 20, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True),
                self._rule("R3", 30, "APPROVE", "NONE"),
            ],
        }
        # Order B: APPROVE, DECLINE, HOLD -> DECLINE wins; matched_rules preserves all 3 in order
        order_b = {
            "version": "B",
            "default": default,
            "rules": [
                self._rule("R1", 10, "APPROVE", "NONE"),
                self._rule("R2", 20, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True),
                self._rule("R3", 30, "HOLD", "MULE_ACTIVITY"),
            ],
        }
        # Order C: APPROVE + HOLD -> HOLD wins; excludes APPROVE reason
        order_c = {
            "version": "C",
            "default": default,
            "rules": [
                self._rule("R1", 10, "APPROVE", "NONE"),
                self._rule("R2", 20, "HOLD", "CARD_TESTING"),
            ],
        }
        res_a = rules.evaluate(order_a, _facts_fn({}))
        res_b = rules.evaluate(order_b, _facts_fn({}))
        res_c = rules.evaluate(order_c, _facts_fn({}))

        assert res_a == {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_TAKEOVER"],
            "matched_rules": ["R1", "R2", "R3"],
            "freeze": True,
        }
        assert res_b == {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_TAKEOVER"],
            "matched_rules": ["R1", "R2", "R3"],
            "freeze": True,
        }
        assert res_c == {
            "decision": "HOLD",
            "reason_codes": ["CARD_TESTING"],
            "matched_rules": ["R1", "R2"],
            "freeze": False,
        }

    def test_multiple_winning_rules_with_different_reasons_preserve_evaluation_order(self):
        default = {"decision": "APPROVE", "reason": "NONE"}
        rs = {
            "version": "MULTI",
            "default": default,
            "rules": [
                self._rule("R1", 10, "HOLD", "CARD_TESTING"),
                self._rule("R2", 20, "DECLINE", "MULE_ACTIVITY"),
                self._rule("R3", 30, "APPROVE", "NONE"),
                self._rule("R4", 40, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True),
            ],
        }
        res = rules.evaluate(rs, _facts_fn({}))
        assert res == {
            "decision": "DECLINE",
            "reason_codes": ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"],
            "matched_rules": ["R1", "R2", "R3", "R4"],
            "freeze": True,
        }

    def test_none_alone_vs_none_with_other_winning_reasons_and_losing_reasons(self):
        default = {"decision": "APPROVE", "reason": "NONE"}

        # 1. NONE alone on winning decision -> ["NONE"]
        rs_none_only = {
            "version": "N1",
            "default": default,
            "rules": [self._rule("R1", 10, "HOLD", "NONE")],
        }
        assert rules.evaluate(rs_none_only, _facts_fn({})) == {
            "decision": "HOLD",
            "reason_codes": ["NONE"],
            "matched_rules": ["R1"],
            "freeze": False,
        }

        # 2. ["NONE", "MULE_ACTIVITY"] on winning decision -> ["MULE_ACTIVITY"]
        rs_none_plus_fraud = {
            "version": "N2",
            "default": default,
            "rules": [
                self._rule("R1", 10, "HOLD", "NONE"),
                self._rule("R2", 20, "HOLD", "MULE_ACTIVITY"),
            ],
        }
        assert rules.evaluate(rs_none_plus_fraud, _facts_fn({})) == {
            "decision": "HOLD",
            "reason_codes": ["MULE_ACTIVITY"],
            "matched_rules": ["R1", "R2"],
            "freeze": False,
        }

        # 3. Losing HOLD rule has MULE_ACTIVITY, winning DECLINE rule has NONE:
        #    losing reason must NOT enter reason_codes, so winning NONE remains ["NONE"].
        rs_losing_excluded = {
            "version": "N3",
            "default": default,
            "rules": [
                self._rule("R1", 10, "HOLD", "MULE_ACTIVITY"),
                self._rule("R2", 20, "DECLINE", "NONE", freeze=False),
            ],
        }
        assert rules.evaluate(rs_losing_excluded, _facts_fn({})) == {
            "decision": "DECLINE",
            "reason_codes": ["NONE"],
            "matched_rules": ["R1", "R2"],
            "freeze": False,
        }

    def test_repeated_winning_reasons_deduped_in_first_seen_order_provisional(self):
        # Discriminating test for the still-unsettled detail: repeated non-NONE reasons among winning rules.
        default = {"decision": "APPROVE", "reason": "NONE"}
        rs = {
            "version": "REP",
            "default": default,
            "rules": [
                self._rule("R1", 10, "HOLD", "MULE_ACTIVITY"),
                self._rule("R2", 20, "HOLD", "CARD_TESTING"),
                self._rule("R3", 30, "HOLD", "MULE_ACTIVITY"),
            ],
        }
        res = rules.evaluate(rs, _facts_fn({}))
        assert res["decision"] == "HOLD"
        assert res["reason_codes"] == ["MULE_ACTIVITY", "CARD_TESTING"]
        assert res["matched_rules"] == ["R1", "R2", "R3"]


# ========================================== HTTP 422, update & restart

def _start_payload(sid: str, ruleset: dict) -> dict:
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
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
            "rules": ruleset,
        },
    }


def _update_payload(sid: str, seq: int, ruleset: dict) -> dict:
    return {
        "session_id": sid,
        "seq": seq,
        "type": "RULES_UPDATE",
        "ts": TS,
        "received_at": TS,
        "rules": ruleset,
    }


def test_http_422_on_failed_start_preserves_accounts_default_and_replays(tmp_path):
    db_file = str(tmp_path / "start422.db")
    bad_rules = {
        "version": "BAD-1",
        "default": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
        "rules": [{"id": "R-BAD", "priority": 10, "enabled": True, "text": "uncompilable nonsense"}],
    }
    start = _start_payload("S-BAD", bad_rules)

    app1 = main.create_app(db_file)
    try:
        with TestClient(app1) as c:
            r1 = c.post("/decide", json=start)
            assert (r1.status_code, r1.json()) == (422, {"error": "COMPILATION_FAILED"})

            # Duplicate replays exact 422 (seq 1 was consumed).
            r1_dup = c.post("/decide", json=start)
            assert (r1_dup.status_code, r1_dup.json()) == (422, {"error": "COMPILATION_FAILED"})

            # Session exists with accounts + default + empty rules.
            coord = app1.state.manager._coordinators["S-BAD"]
            assert coord.accounts == {"A-1": 50000}
            assert coord.compiled_rules == {
                "version": "BAD-1",
                "default": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
                "rules": [],
            }

            # Subsequent seq 2 works normally.
            r2 = c.post("/decide", json={"session_id": "S-BAD", "seq": 2, "type": "SESSION_END", "ts": TS, "received_at": TS})
            assert (r2.status_code, r2.json()) == (200, ACK)
    finally:
        app1.state.manager.close()

    # Restart preserves the 422 replay and empty ruleset with default.
    app2 = main.create_app(db_file)
    try:
        with TestClient(app2) as c:
            r1_after = c.post("/decide", json=start)
            assert (r1_after.status_code, r1_after.json()) == (422, {"error": "COMPILATION_FAILED"})
            assert app2.state.manager._coordinators["S-BAD"].compiled_rules["rules"] == []
            assert app2.state.manager._coordinators["S-BAD"].compiled_rules["default"] == {
                "decision": "HOLD",
                "reason": "ACCOUNT_TAKEOVER",
            }
    finally:
        app2.state.manager.close()


def test_http_rules_update_replaces_and_failed_update_keeps_prior_rules(tmp_path):
    db_file = str(tmp_path / "update.db")
    r1 = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-ORIG", "priority": 10, "enabled": True,
                   "text": "If the amount is 10000 or more, hold it as mule activity and keep checking the rest."}],
    }
    r2_bad = {
        "version": "R-2-BAD",
        "default": {"decision": "DECLINE", "reason": "CARD_TESTING"},
        "rules": [{"id": "R-BROKEN", "priority": 10, "enabled": True, "text": "no outcome here"}],
    }
    r3_good = {
        "version": "R-3",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-NEW", "priority": 5, "enabled": True,
                   "text": "If the rail is RTGS, decline it as an account takeover, freeze the account, and don't check any further rules."}],
    }

    app1 = main.create_app(db_file)
    try:
        with TestClient(app1) as c:
            assert (c.post("/decide", json=_start_payload("S-U", r1)).status_code) == 200
            upd_bad = _update_payload("S-U", 2, r2_bad)
            r_bad = c.post("/decide", json=upd_bad)
            assert (r_bad.status_code, r_bad.json()) == (422, {"error": "COMPILATION_FAILED"})

            # Prior ruleset stays in force after failed update.
            coord = app1.state.manager._coordinators["S-U"]
            assert [r["id"] for r in coord.compiled_rules["rules"]] == ["R-ORIG"]
            assert coord.compiled_rules["version"] == "R-1"

            # Duplicate of failed update replays 422.
            r_bad_dup = c.post("/decide", json=upd_bad)
            assert (r_bad_dup.status_code, r_bad_dup.json()) == (422, {"error": "COMPILATION_FAILED"})

            # Successful update replaces the entire ruleset atomically.
            r_good = c.post("/decide", json=_update_payload("S-U", 3, r3_good))
            assert (r_good.status_code, r_good.json()) == (200, ACK)
            assert [r["id"] for r in coord.compiled_rules["rules"]] == ["R-NEW"]
            assert coord.compiled_rules["version"] == "R-3"
    finally:
        app1.state.manager.close()

    # Restart restores R-3 and replays seq 2's 422.
    app2 = main.create_app(db_file)
    try:
        with TestClient(app2) as c:
            r_bad_re = c.post("/decide", json=_update_payload("S-U", 2, r2_bad))
            assert (r_bad_re.status_code, r_bad_re.json()) == (422, {"error": "COMPILATION_FAILED"})
            coord2 = app2.state.manager._coordinators["S-U"]
            assert [r["id"] for r in coord2.compiled_rules["rules"]] == ["R-NEW"]
            assert coord2.compiled_rules["version"] == "R-3"
    finally:
        app2.state.manager.close()
