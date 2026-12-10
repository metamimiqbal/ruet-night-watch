"""Fact and historical feature resolution for Night Watch (Rule Language §§1.5-1.6, §2)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from . import rules

MISSING = rules.MISSING

DHAKA_TZ = timezone(timedelta(hours=6))
_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=timezone.utc)

MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
OUT4 = MONEY_OUT_TYPES
GEO_MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT"})


def _is_int(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, int)


def _jtype(v: Any) -> str | None:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, str):
        return "str"
    return None


def _typed_eq(a: Any, b: Any) -> bool:
    ta = _jtype(a)
    return ta is not None and ta == _jtype(b) and a == b


def _parse_ts_sec(ts: str) -> int:
    dt = datetime.fromisoformat(ts).astimezone(timezone.utc)
    delta = dt - _EPOCH_UTC
    return delta.days * 86400 + delta.seconds


def _dhaka_dt(ts: str) -> datetime:
    return datetime.fromisoformat(ts).astimezone(DHAKA_TZ)


def _extract_key(event: dict[str, Any], key_name: str) -> Any:
    if key_name == "account_id":
        val = event.get("account_id")
    elif key_name == "customer.id":
        cust = event.get("customer")
        val = cust.get("id") if isinstance(cust, dict) else None
    elif key_name == "card_id":
        val = event.get("card_id")
    elif key_name == "device_id":
        val = event.get("device_id")
    elif key_name == "counterparty.account_id":
        cp = event.get("counterparty")
        val = cp.get("account_id") if isinstance(cp, dict) else None
    else:
        return MISSING
    return MISSING if _jtype(val) is None else val


def _extract_field(event: dict[str, Any], field_path: str) -> Any:
    if field_path == "amount":
        val = event.get("amount")
    elif field_path == "agent_id":
        val = event.get("agent_id")
    elif field_path == "account_id":
        val = event.get("account_id")
    elif field_path == "customer.id":
        cust = event.get("customer")
        val = cust.get("id") if isinstance(cust, dict) else None
    elif field_path == "device_id":
        val = event.get("device_id")
    elif field_path == "memo":
        val = event.get("memo")
    elif field_path == "method":
        val = event.get("method")
    elif field_path == "new_device_id":
        val = event.get("new_device_id")
    else:
        return MISSING
    return MISSING if _jtype(val) is None else val


def _pred_failed_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is False


def _pred_ok_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is True


def _pred_big_amount(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return _is_int(amt) and amt >= 10000


def _pred_small_amount(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return _is_int(amt) and amt <= 100


def _pred_new_cp(ev: dict[str, Any]) -> bool:
    cp = ev.get("counterparty")
    return isinstance(cp, dict) and cp.get("first_seen") is None


@dataclass(frozen=True)
class FeatureSpec:
    metric: str  # count | distinct | sum | max | latest_val | mins_since
    types: frozenset[str]
    key: str
    window_mins: int | None
    include_current: bool
    empty: Any
    value_field: str | None = None
    pred: Callable[[dict[str, Any]], bool] | None = None


_T = lambda *xs: frozenset(xs)

FEATURE_SPECS: dict[str, FeatureSpec] = {
    "f.agents_90m": FeatureSpec("distinct", _T("MFS_CASHOUT"), "account_id", 90, True, 0, "agent_id"),
    "f.bills_20m": FeatureSpec("count", _T("BILL_PAY"), "account_id", 20, False, 0),
    "f.card_30m": FeatureSpec("count", _T("CARD_TXN"), "card_id", 30, False, 0),
    "f.card_cnt_5m": FeatureSpec("count", _T("CARD_TXN"), "card_id", 5, False, 0),
    "f.card_count_10m": FeatureSpec("count", _T("CARD_TXN"), "card_id", 10, False, 0),
    "f.card_max_120m": FeatureSpec("max", _T("CARD_TXN"), "card_id", 120, True, MISSING, "amount"),
    "f.card_max_30m": FeatureSpec("max", _T("CARD_TXN"), "card_id", 30, False, MISSING, "amount"),
    "f.card_txn_15m": FeatureSpec("count", _T("CARD_TXN"), "card_id", 15, False, 0),
    "f.cash_count_60m": FeatureSpec("count", _T("MFS_CASHOUT"), "customer.id", 60, False, 0),
    "f.cash_max_45m": FeatureSpec("max", _T("MFS_CASHOUT"), "account_id", 45, False, MISSING, "amount"),
    "f.cashouts_10m": FeatureSpec("count", _T("MFS_CASHOUT"), "account_id", 10, False, 0),
    "f.cp_senders_30m": FeatureSpec("distinct", _T("TRANSFER"), "counterparty.account_id", 30, True, 0, "account_id"),
    "f.cust_amt_60m": FeatureSpec("sum", _T("TRANSFER", "LOGIN"), "customer.id", 60, False, 0, "amount"),
    "f.dev_big_60m": FeatureSpec("count", _T("TRANSFER", "MFS_CASHOUT"), "device_id", 60, False, 0, pred=_pred_big_amount),
    "f.dev_fail_30m": FeatureSpec("count", _T("LOGIN"), "device_id", 30, False, 0, pred=_pred_failed_login),
    "f.dev_people_60m": FeatureSpec("distinct", _T("LOGIN", "TRANSFER"), "device_id", 60, False, 0, "customer.id"),
    "f.devices_60m": FeatureSpec("distinct", _T("LOGIN"), "customer.id", 60, False, 0, "device_id"),
    "f.failed_25m": FeatureSpec("count", _T("LOGIN"), "customer.id", 25, False, 0, pred=_pred_failed_login),
    **{
        f"f.failed_logins_{n}m": FeatureSpec("count", _T("LOGIN"), "customer.id", n, False, 0, pred=_pred_failed_login)
        for n in (20, 30, 45, 60)
    },
    "f.last_memo": FeatureSpec("latest_val", _T("TRANSFER"), "account_id", None, False, MISSING, "memo"),
    "f.last_out_memo": FeatureSpec("latest_val", _T("TRANSFER", "MFS_CASHOUT"), "account_id", None, False, MISSING, "memo"),
    "f.last_reset_method": FeatureSpec("latest_val", _T("PASSWORD_RESET"), "customer.id", None, False, MISSING, "method"),
    "f.mins_since_device_change": FeatureSpec("mins_since", _T("DEVICE_CHANGE"), "customer.id", None, False, MISSING),
    "f.mins_since_fail": FeatureSpec("mins_since", _T("LOGIN"), "customer.id", None, False, MISSING, pred=_pred_failed_login),
    "f.mins_since_login": FeatureSpec("mins_since", _T("LOGIN"), "customer.id", None, False, MISSING, pred=_pred_ok_login),
    "f.mins_since_out": FeatureSpec("mins_since", OUT4, "account_id", None, False, MISSING),
    "f.mins_since_reset": FeatureSpec("mins_since", _T("PASSWORD_RESET"), "customer.id", None, False, MISSING),
    "f.mins_since_sim_swap": FeatureSpec("mins_since", _T("SIM_SWAP"), "customer.id", None, False, MISSING),
    "f.new_device": FeatureSpec("latest_val", _T("DEVICE_CHANGE"), "customer.id", None, False, MISSING, "new_device_id"),
    "f.out_cnt_60m": FeatureSpec("count", OUT4, "account_id", 60, False, 0),
    **{
        f"f.out_count_{n}m": FeatureSpec("count", OUT4, "account_id", n, False, 0)
        for n in (10, 15, 20, 25, 30)
    },
    "f.out_new_sum_90m": FeatureSpec("sum", _T("TRANSFER"), "account_id", 90, False, 0, "amount", pred=_pred_new_cp),
    "f.out_sum_30m_inc": FeatureSpec("sum", OUT4, "account_id", 30, True, 0, "amount"),
    **{
        f"f.out_sum_{n}m": FeatureSpec("sum", OUT4, "account_id", n, False, 0, "amount")
        for n in (15, 30, 60, 90)
    },
    "f.payers_60m": FeatureSpec("distinct", _T("TRANSFER"), "counterparty.account_id", 60, False, 0, "account_id"),
    "f.senders_15m": FeatureSpec("distinct", _T("TRANSFER"), "counterparty.account_id", 15, True, 0, "account_id"),
    "f.senders_to_cp_60m": FeatureSpec("distinct", _T("TRANSFER"), "counterparty.account_id", 60, True, 0, "account_id"),
    "f.small_card_10m": FeatureSpec("count", _T("CARD_TXN"), "card_id", 10, False, 0, pred=_pred_small_amount),
    "f.tr_max_60m": FeatureSpec("max", _T("TRANSFER"), "account_id", 60, False, MISSING, "amount"),
}


def derive_confirmed_fraud_payees(history: list[dict[str, Any]]) -> set[str]:
    """Payees of TRANSFERs that received an earlier FRAUD ANALYST_VERDICT."""
    transfers: dict[int, str] = {}
    confirmed: set[str] = set()
    for ev in sorted(history, key=lambda e: e.get("seq", 0)):
        etype = ev.get("type")
        if etype == "TRANSFER":
            cp = ev.get("counterparty")
            if isinstance(cp, dict) and isinstance(cp.get("account_id"), str):
                transfers[ev["seq"]] = cp["account_id"]
        elif etype == "ANALYST_VERDICT" and ev.get("verdict") == "FRAUD":
            payee = transfers.get(ev.get("ref_seq"))
            if payee is not None:
                confirmed.add(payee)
    return confirmed


class FactResolver:
    """Computes and caches event.*, built-in, and f.* facts for one event."""

    def __init__(
        self,
        event: dict[str, Any],
        history: list[dict[str, Any]],
        *,
        account_balance: int | None = None,
        confirmed_fraud_payees: set[str] | None = None,
    ) -> None:
        self.event = event
        curr_seq = event.get("seq")
        if isinstance(curr_seq, int) and not isinstance(curr_seq, bool):
            earlier = [
                ev for ev in history
                if isinstance(ev.get("seq"), int) and ev["seq"] < curr_seq
            ]
        else:
            earlier = list(history)
        earlier.sort(key=lambda e: e.get("seq", 0))

        self._earlier: list[tuple[dict[str, Any], int]] = [
            (ev, _parse_ts_sec(ev["ts"])) for ev in earlier
        ]
        self._curr_ts_sec = _parse_ts_sec(event["ts"])
        self._account_balance = account_balance
        self._fraud_payees = (
            confirmed_fraud_payees
            if confirmed_fraud_payees is not None
            else derive_confirmed_fraud_payees(earlier)
        )
        self._cache: dict[str, Any] = {}

    def get(self, keyword: str) -> Any:
        if keyword in self._cache:
            return self._cache[keyword]
        val = self._compute(keyword)
        self._cache[keyword] = val
        return val

    def echo(self, keywords: list[str]) -> dict[str, Any]:
        """Materialize facts dict for HTTP response (MISSING becomes None)."""
        out: dict[str, Any] = {}
        for kw in keywords:
            val = self.get(kw)
            out[kw] = None if val is MISSING else val
        return out

    def _compute(self, keyword: str) -> Any:
        if keyword in rules.EVENT_FIELDS:
            return rules.event_fact(self.event, keyword)
        if keyword in rules.BUILTINS:
            return self._builtin(keyword)
        spec = FEATURE_SPECS.get(keyword)
        if spec is not None:
            return self._feature(spec)
        return MISSING

    def _builtin(self, keyword: str) -> Any:
        etype = self.event.get("type")
        cust = self.event.get("customer")

        if keyword == "account.balance":
            if etype in MONEY_OUT_TYPES and _is_int(self._account_balance):
                return self._account_balance
            return MISSING

        if keyword == "txn.hour":
            if etype in MONEY_OUT_TYPES:
                return _dhaka_dt(self.event["ts"]).hour
            return MISSING

        if keyword == "txn.geo_is_home":
            if etype in GEO_MONEY_OUT_TYPES and isinstance(cust, dict):
                geo = self.event.get("geo")
                home = cust.get("home_geo")
                if isinstance(geo, str) and isinstance(home, str):
                    return geo == home
            return MISSING

        if keyword == "txn.amount_pct_of_monthly_avg":
            if etype in MONEY_OUT_TYPES and isinstance(cust, dict):
                amt = self.event.get("amount")
                avg = cust.get("avg_monthly_out")
                if _is_int(amt) and _is_int(avg):
                    return (amt * 100) // max(1, avg)
            return MISSING

        if etype != "TRANSFER":
            return MISSING
        cp = self.event.get("counterparty")
        if not isinstance(cp, dict):
            return MISSING

        if keyword == "counterparty.is_new":
            return cp.get("first_seen") is None

        if keyword == "counterparty.first_seen_days":
            fs = cp.get("first_seen")
            if isinstance(fs, str):
                return (_dhaka_dt(self.event["ts"]).date() - date.fromisoformat(fs)).days
            return MISSING

        if keyword == "counterparty.confirmed_fraud":
            acct = cp.get("account_id")
            if isinstance(acct, str):
                return acct in self._fraud_payees
            return MISSING

        if keyword == "counterparty.mins_since_beneficiary_add":
            if not isinstance(cust, dict):
                return MISSING
            cid = cust.get("id")
            payee = cp.get("account_id")
            if not isinstance(cid, str) or not isinstance(payee, str):
                return MISSING
            for ev, ts_sec in reversed(self._earlier):
                if ev.get("type") != "BENEFICIARY_ADD":
                    continue
                ecust = ev.get("customer")
                ebene = ev.get("beneficiary")
                if (
                    isinstance(ecust, dict)
                    and ecust.get("id") == cid
                    and isinstance(ebene, dict)
                    and ebene.get("account_id") == payee
                ):
                    return (self._curr_ts_sec - ts_sec) // 60
            return MISSING

        return MISSING

    def _feature(self, spec: FeatureSpec) -> Any:
        curr_key = _extract_key(self.event, spec.key)
        if curr_key is MISSING:
            return MISSING

        if spec.metric in ("latest_val", "mins_since"):
            for ev, ts_sec in reversed(self._earlier):
                if ev.get("type") not in spec.types:
                    continue
                if not _typed_eq(_extract_key(ev, spec.key), curr_key):
                    continue
                if spec.pred is not None and not spec.pred(ev):
                    continue
                if spec.metric == "mins_since":
                    return (self._curr_ts_sec - ts_sec) // 60
                assert spec.value_field is not None
                return _extract_field(ev, spec.value_field)
            return spec.empty

        assert spec.window_mins is not None
        lo = self._curr_ts_sec - spec.window_mins * 60
        hi = self._curr_ts_sec

        candidates: list[dict[str, Any]] = []
        for ev, ts_sec in self._earlier:
            if ts_sec < lo or ts_sec > hi:
                continue
            if ev.get("type") not in spec.types:
                continue
            if not _typed_eq(_extract_key(ev, spec.key), curr_key):
                continue
            if spec.pred is not None and not spec.pred(ev):
                continue
            candidates.append(ev)

        if spec.include_current:
            if (
                self.event.get("type") in spec.types
                and _typed_eq(_extract_key(self.event, spec.key), curr_key)
                and (spec.pred is None or spec.pred(self.event))
            ):
                candidates.append(self.event)

        if spec.metric == "count":
            return len(candidates)

        assert spec.value_field is not None
        if spec.metric == "distinct":
            seen: set[tuple[str, Any]] = set()
            for ev in candidates:
                v = _extract_field(ev, spec.value_field)
                if v is not MISSING:
                    jt = _jtype(v)
                    assert jt is not None
                    seen.add((jt, v))
            return len(seen)

        if spec.metric == "sum":
            total = 0
            for ev in candidates:
                v = _extract_field(ev, spec.value_field)
                if _is_int(v):
                    total += v
            return total

        if spec.metric == "max":
            nums = [
                v
                for ev in candidates
                for v in (_extract_field(ev, spec.value_field),)
                if _is_int(v)
            ]
            return max(nums) if nums else spec.empty

        return MISSING


def evaluate_with_facts(
    event: dict[str, Any],
    history: list[dict[str, Any]],
    compiled_rules: dict[str, Any],
    *,
    account_balance: int | None = None,
    confirmed_fraud_payees: set[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Evaluate compiled_rules for event against session history and echo referenced facts."""
    resolver = FactResolver(
        event,
        history,
        account_balance=account_balance,
        confirmed_fraud_payees=confirmed_fraud_payees,
    )
    outcome = rules.evaluate(compiled_rules, resolver.get)
    echoed = resolver.echo(rules.referenced_facts(compiled_rules))
    return outcome, echoed
