"""Strict, framework-free validation of one /decide request body.

Every failure raises ApiError carrying the exact wire code from docs/api.md.
Rules used throughout:
  * a required key that is absent OR null  -> MISSING_FIELD
  * a present value of the wrong type/value -> INVALID_FIELD
  * booleans are never integers; floats (even 5.0) are never integers
Unlisted fields are ignored.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Callable

MALFORMED_JSON = "MALFORMED_JSON"
MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"
UNKNOWN_SESSION = "UNKNOWN_SESSION"
UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"


class ApiError(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def _missing() -> ApiError:
    return ApiError(MISSING_FIELD)


def _invalid() -> ApiError:
    return ApiError(INVALID_FIELD)


# ---------------------------------------------------------------- parsing

def _reject_constant(_name: str):
    raise ValueError("non-standard JSON constant")


def parse_body(raw: bytes) -> dict:
    """Decode bytes to a JSON object or raise MALFORMED_JSON."""
    try:
        text = raw.decode("utf-8")
        value = json.loads(text, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ApiError(MALFORMED_JSON)
    if not isinstance(value, dict):
        raise ApiError(MALFORMED_JSON)
    return value


# ------------------------------------------------------------ primitives

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _get(obj: dict, key: str) -> Any:
    """Required key: absent or null is MISSING_FIELD."""
    if key not in obj or obj[key] is None:
        raise _missing()
    return obj[key]


def string(obj: dict, key: str) -> str:
    v = _get(obj, key)
    if not isinstance(v, str):
        raise _invalid()
    return v


def integer(obj: dict, key: str, minimum: int | None = None) -> int:
    v = _get(obj, key)
    if isinstance(v, bool) or not isinstance(v, int):
        raise _invalid()
    if minimum is not None and v < minimum:
        raise _invalid()
    return v


def boolean(obj: dict, key: str) -> bool:
    v = _get(obj, key)
    if not isinstance(v, bool):
        raise _invalid()
    return v


def enum(obj: dict, key: str, allowed: tuple[str, ...]) -> str:
    v = string(obj, key)
    if v not in allowed:
        raise _invalid()
    return v


def timestamp(obj: dict, key: str) -> str:
    v = string(obj, key)
    if not _TS_RE.match(v):
        raise _invalid()
    try:
        datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise _invalid()
    return v


def block(obj: dict, key: str) -> dict:
    v = _get(obj, key)
    if not isinstance(v, dict):
        raise _invalid()
    return v


def array(obj: dict, key: str) -> list:
    v = _get(obj, key)
    if not isinstance(v, list):
        raise _invalid()
    return v


# ---------------------------------------------------------------- blocks

SEGMENTS = ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL")
AGE_BANDS = ("18-25", "26-35", "36-45", "46-59", "60+")
RAILS = ("NPSB", "BEFTN", "RTGS", "INTERNAL")
ENTRY_MODES = ("ONLINE", "POS")
VERDICTS = ("FRAUD", "LEGIT")
DECISIONS = ("APPROVE", "HOLD", "DECLINE")


def check_customer(obj: dict) -> None:
    c = block(obj, "customer")
    string(c, "id")
    enum(c, "segment", SEGMENTS)
    enum(c, "age_band", AGE_BANDS)
    integer(c, "account_age_days", 0)
    integer(c, "last_active_days", 0)
    integer(c, "avg_monthly_out", 0)
    string(c, "home_geo")


def check_counterparty(obj: dict) -> dict:
    c = block(obj, "counterparty")
    string(c, "account_id")
    string(c, "bank")
    string(c, "name")
    # first_seen: the KEY is required, its value may be an explicit null.
    if "first_seen" not in c:
        raise _missing()
    fs = c["first_seen"]
    if fs is not None:
        if not isinstance(fs, str) or not _DATE_RE.match(fs):
            raise _invalid()
        try:
            date.fromisoformat(fs)
        except ValueError:
            raise _invalid()
    return c


def check_beneficiary(obj: dict) -> None:
    b = block(obj, "beneficiary")
    string(b, "account_id")
    string(b, "bank")
    string(b, "name")


def check_merchant(obj: dict) -> None:
    m = block(obj, "merchant")
    string(m, "id")
    string(m, "category")
    string(m, "country")


def check_optional_memo(obj: dict) -> None:
    """memo may be absent or null; if present it must be a string."""
    if obj.get("memo") is not None and not isinstance(obj["memo"], str):
        raise _invalid()


def check_ruleset(rs: Any) -> None:
    """Shape only. Compiling the English text is Phase 4."""
    if not isinstance(rs, dict):
        raise _invalid()
    string(rs, "version")
    d = block(rs, "default")
    enum(d, "decision", DECISIONS)
    string(d, "reason")
    for rule in array(rs, "rules"):
        if not isinstance(rule, dict):
            raise _invalid()
        string(rule, "id")
        integer(rule, "priority")
        boolean(rule, "enabled")
        string(rule, "text")


def check_config(obj: dict) -> None:
    cfg = block(obj, "config")
    timestamp(cfg, "night_start")
    timestamp(cfg, "night_end")
    integer(cfg, "hold_capacity_per_hour", 0)
    integer(cfg, "gap_timeout_ms", 0)
    for acct in array(cfg, "accounts"):
        if not isinstance(acct, dict):
            raise _invalid()
        string(acct, "account_id")
        string(acct, "customer_id")
        integer(acct, "balance", 0)
    check_ruleset(_get(cfg, "rules"))


# ------------------------------------------------------- per-type checks

def _money(obj: dict) -> None:
    check_customer(obj)
    string(obj, "account_id")
    integer(obj, "amount", 1)


def _transfer(obj: dict) -> None:
    _money(obj)
    enum(obj, "rail", RAILS)
    string(obj, "device_id")
    string(obj, "geo")
    check_counterparty(obj)
    check_optional_memo(obj)


def _mfs(obj: dict) -> None:
    _money(obj)
    string(obj, "agent_id")
    string(obj, "geo")
    check_optional_memo(obj)


def _card(obj: dict) -> None:
    _money(obj)
    string(obj, "card_id")
    check_merchant(obj)
    enum(obj, "entry_mode", ENTRY_MODES)


def _bill(obj: dict) -> None:
    _money(obj)
    string(obj, "biller_category")


def _salary(obj: dict) -> None:
    _money(obj)
    string(obj, "source")


def _remit(obj: dict) -> None:
    _money(obj)
    string(obj, "source_country")


def _login(obj: dict) -> None:
    check_customer(obj)
    string(obj, "device_id")
    string(obj, "geo")
    boolean(obj, "success")


def _device_change(obj: dict) -> None:
    check_customer(obj)
    string(obj, "old_device_id")
    string(obj, "new_device_id")


def _sim_swap(obj: dict) -> None:
    check_customer(obj)


def _password_reset(obj: dict) -> None:
    check_customer(obj)
    string(obj, "device_id")
    string(obj, "method")


def _beneficiary_add(obj: dict) -> None:
    check_customer(obj)
    check_beneficiary(obj)


def _rules_update(obj: dict) -> None:
    check_ruleset(_get(obj, "rules"))


def _verdict(obj: dict) -> None:
    integer(obj, "ref_seq", 1)
    enum(obj, "verdict", VERDICTS)


def _nothing(obj: dict) -> None:
    return None


TYPE_CHECKS: dict[str, Callable[[dict], None]] = {
    "SESSION_START": check_config,
    "LOGIN": _login,
    "DEVICE_CHANGE": _device_change,
    "SIM_SWAP": _sim_swap,
    "PASSWORD_RESET": _password_reset,
    "BENEFICIARY_ADD": _beneficiary_add,
    "SALARY_CREDIT": _salary,
    "REMITTANCE_IN": _remit,
    "TRANSFER": _transfer,
    "MFS_CASHOUT": _mfs,
    "CARD_TXN": _card,
    "BILL_PAY": _bill,
    "RULES_UPDATE": _rules_update,
    "ANALYST_VERDICT": _verdict,
    "SESSION_END": _nothing,
}

MONEY_TYPES = frozenset(
    {"SALARY_CREDIT", "REMITTANCE_IN", "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
)


def validate_event(obj: dict) -> str:
    """Validate envelope + type fields (no session lookups). Returns type."""
    etype = _get(obj, "type")
    if not isinstance(etype, str):
        raise _invalid()
    if etype not in TYPE_CHECKS:
        raise ApiError(UNKNOWN_TYPE)
    string(obj, "session_id")
    integer(obj, "seq", 1)
    timestamp(obj, "ts")
    timestamp(obj, "received_at")
    if etype == "SESSION_START":
        check_config(obj)
    else:
        TYPE_CHECKS[etype](obj)
    return etype
