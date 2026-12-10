"""Deterministic compiler for spoken Night Watch rules, and the condition evaluator.

Rule Language §1: each rule text becomes
    {"id", "priority", "enabled", "when": condition,
     "then": {"decision", "reason", "freeze"}, "stop"}
with condition = {"fact","op","value"} | {"all":[...]} | {"any":[...]} | {"not": c}.

No network, no fraud heuristics: the compiler only maps published phrasing to
published keywords. A phrase that names something the keyword table does not
define compiles to an "unknown:" fact, which always reads as missing (§1.6 item 5).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable

# ===================================================================== keywords

EVENT_FIELDS = frozenset("""
event.type event.amount event.account_id event.customer.id event.customer.segment
event.customer.age_band event.customer.account_age_days event.customer.last_active_days
event.customer.avg_monthly_out event.customer.home_geo event.geo event.device_id event.rail
event.memo event.counterparty.account_id event.counterparty.bank event.counterparty.name
event.counterparty.first_seen event.agent_id event.card_id event.merchant.id
event.merchant.category event.merchant.country event.entry_mode event.biller_category
event.source event.source_country event.success event.old_device_id event.new_device_id
event.method event.beneficiary.account_id event.beneficiary.bank event.beneficiary.name
event.ref_seq event.verdict
""".split())

BUILTINS = frozenset("""
account.balance txn.hour txn.geo_is_home txn.amount_pct_of_monthly_avg
counterparty.is_new counterparty.first_seen_days counterparty.confirmed_fraud
counterparty.mins_since_beneficiary_add
""".split())

FEATURES = frozenset(
    """
    f.agents_90m f.bills_20m f.card_30m f.card_cnt_5m f.card_count_10m f.card_max_120m
    f.card_max_30m f.card_txn_15m f.cash_count_60m f.cash_max_45m f.cashouts_10m
    f.cp_senders_30m f.cust_amt_60m f.dev_big_60m f.dev_fail_30m f.dev_people_60m
    f.devices_60m f.failed_25m f.last_memo f.last_out_memo f.last_reset_method
    f.mins_since_device_change f.mins_since_fail f.mins_since_login f.mins_since_out
    f.mins_since_reset f.mins_since_sim_swap f.new_device f.out_cnt_60m f.out_new_sum_90m
    f.out_sum_30m_inc f.payers_60m f.senders_15m f.senders_to_cp_60m f.small_card_10m
    f.tr_max_60m
    """.split()
    + [f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)]
    + [f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)]
    + [f"f.out_sum_{n}m" for n in (15, 30, 60, 90)]
)

KNOWN_FACTS = EVENT_FIELDS | BUILTINS | FEATURES

DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASON_WORDS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
}

KIND_NAMES = [  # (regex, event type) — plain names from the keyword table
    (r"mfs\s+cash[\s-]?outs?|cash[\s-]?outs?", "MFS_CASHOUT"),
    (r"card\s+payments?|card\s+transactions?", "CARD_TXN"),
    (r"bill\s+payments?", "BILL_PAY"),
    (r"salary\s+credits?", "SALARY_CREDIT"),
    (r"incoming\s+remittances?|remittances?", "REMITTANCE_IN"),
    (r"analyst\s+verdicts?", "ANALYST_VERDICT"),
    (r"password\s+resets?", "PASSWORD_RESET"),
    (r"beneficiary\s+adds?", "BENEFICIARY_ADD"),
    (r"device\s+changes?", "DEVICE_CHANGE"),
    (r"sim\s+swaps?", "SIM_SWAP"),
    (r"log[\s-]?ins?", "LOGIN"),
    (r"transfers?", "TRANSFER"),
]
OUT4 = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


class CompileError(Exception):
    pass


# ================================================================ preprocessing

_KIND_ALT = (
    r"(?:mfs\s+cash[\s-]?outs?|cash[\s-]?outs?|card\s+payments?|card\s+transactions?|"
    r"bill\s+payments?|transfers?|log[\s-]?ins?)"
)
_KIND_LIST_RE = re.compile(
    rf"(?:\ban?\s+)?{_KIND_ALT}(?:\s*,\s*(?:an?\s+)?{_KIND_ALT})*\s*,?\s*(?:or|and)\s+(?:an?\s+)?{_KIND_ALT}",
    re.I,
)

_ENUM_LIT = (
    r"(?:NPSB|BEFTN|RTGS|INTERNAL|ONLINE|POS|FRAUD|LEGIT|"
    r"STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL|"
    r"LOGIN|DEVICE_CHANGE|SIM_SWAP|PASSWORD_RESET|BENEFICIARY_ADD|"
    r"TRANSFER|MFS_CASHOUT|CARD_TXN|BILL_PAY|SALARY_CREDIT|REMITTANCE_IN|ANALYST_VERDICT)"
)
_ITEM = (
    rf"(?:(?i:the\s+number)\s+-?\d+|(?i:the\s+string)\s+qv\d+|qv\d+|kd\d+|"
    rf"-?\d+(?:\s*-\s*\d+)?\+?|(?i:true|false|null)|{_ENUM_LIT}|"
    r"(?i:students?|salaried|business(?:\s+customers?)?|elderly(?:\s+customers?)?|"
    r"expat(?:riate)?\s+famil(?:y|ies)|general(?:\s+customers?)?|online|point\s+of\s+sale|"
    r"internal|legit(?:imate)?|fraud))"
)
_LIST_INTRO = {
    "contains_any": r"(?i:(?:contains?|includes?|has)\s+any\s+of(?:\s+these|\s+the\s+following)?(?:\s+(?:words|strings|texts|phrases))?\s*,?\s*(?:when\s+)?(?:ignoring|regardless\s+of|without\s+regard\s+to)\s+(?:upper\s+and\s+lower\s+)?case\s*:?)",
    "not_in": r"(?i:(?:(?:is|are|was|were)\s+)?(?:none\s+of|not\s+one\s+of|not\s+any\s+of)(?:\s+these|\s+the\s+following)?(?:\s+values)?\s*:?)",
    "in": r"(?i:(?:(?:is|are|was|were)\s+)?(?:one\s+of|any\s+of|among)(?:\s+these|\s+the\s+following)?(?:\s+values)?\s*:?)",
}
_EMPTY_VALUES_RE = re.compile(
    r"(?P<intro>contains?\s+any\s+of|(?:is\s+)?none\s+of|(?:is\s+)?one\s+of|(?:is\s+)?any\s+of)\s+an\s+empty\s+list(?:\s+of\s+(?:values|words|strings))?"
    r"(?:\s*,?\s*which\s+is\s+(?:never|always)\s+true)?",
    re.I,
)
_EMPTY_GROUP_RE = re.compile(
    r"(?P<kind>all|any(?:\s+one)?|at\s+least\s+one|none)\s+of\s+an\s+empty\s+list\s+of\s+conditions[^,.;]*?(?:\s*,?\s*which\s+is\s+(?:always|never)\s+true)",
    re.I,
)


class _Ctx:
    def __init__(self) -> None:
        self.quotes: list[str] = []
        self.parens: list[str] = []
        self.kinds: list[str] = []
        self.lists: list[tuple[str, list[str]]] = []

    def expand(self, s: str) -> str:
        """Replace paren/kind placeholders with their text (for fact matching)."""
        s = re.sub(r"\bpz(\d+)\b", lambda m: " " + self.parens[int(m.group(1))] + " ", s)
        s = re.sub(r"\bkd(\d+)\b", lambda m: " " + self.kinds[int(m.group(1))] + " ", s)
        return s


def _protect(text: str, ctx: _Ctx) -> str:
    s = unicodedata.normalize("NFC", text)
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = s.replace("\u2014", " - ").replace("\u2013", "-")

    def q(m: re.Match) -> str:
        ctx.quotes.append(m.group(1) if m.group(1) is not None else m.group(2))
        return f" qv{len(ctx.quotes) - 1} "

    s = re.sub(r'"([^"]*)"|\u201c([^\u201d]*)\u201d', q, s)

    def p(m: re.Match) -> str:
        inner = m.group(1)
        if re.search(r"analyst", inner, re.I):
            return " "
        ctx.parens.append(inner)
        return f" pz{len(ctx.parens) - 1} "

    s = re.sub(r"\(([^()]*)\)", p, s)
    s = re.sub(r"\bfor\s+(?:the\s+)?(?:bank'?s?\s+)?analysts?(?:'\s*review|\s+to\s+review)?", " ", s, flags=re.I)
    s = re.sub(r",?\s*\bboth\s+ends(?:\s+of\s+the\s+window)?\s+included\b\s*,?", " bothends ", s, flags=re.I)
    s = re.sub(r"\bboth\s+ends\b", "bothends", s, flags=re.I)
    s = re.sub(r",?\s*\brounded\s+down\b\s*,?", " ", s, flags=re.I)
    s = re.sub(r",?\s*\bwhen\s+this\s+event\s+happened\b\s*,?", " ", s, flags=re.I)
    s = re.sub(r"\bcity\s+or\s+district\b", "cityordistrict", s, flags=re.I)
    s = re.sub(
        r",?\s*(?:\b(?:where|and|with)\s+)?\b(?:(?:the\s+current|this)\s+(?:one|event|transfer|payment|cash[\s-]?out|card\s+payment|bill\s+payment)\s+"
        r"(?:included|too|also\s+counts?(?:\s+if\s+it\s+qualifies)?|counts\s+too|counts(?:\s+if\s+it\s+qualifies)?)|"
        r"(?:including|counting)\s+(?:this|the\s+current|the\s+present)(?:\s+(?:one|event|transfer|payment|cash[\s-]?out|card\s+payment|bill\s+payment))?)\s*,?",
        " incself ",
        s,
        flags=re.I,
    )
    s = re.sub(r",\s*\bwhose\b", " whose", s, flags=re.I)
    s = re.sub(r"\b(?:on\s+top\s+of|in\s+addition\s+to)\s+(?:both\s+of\s+)?(?:those|these|that|this|them)\b", " ", s, flags=re.I)
    s = re.sub(r"\bmissing\s+or\s+null\b", "missingornull", s, flags=re.I)
    s = re.sub(r"\bor\s+(?:more|greater|higher)\b", "ormore", s, flags=re.I)
    s = re.sub(r"\bor\s+(?:less|fewer|lower)\b", "orless", s, flags=re.I)
    s = re.sub(r"\b(?:60|sixty)\s+or\s+older\b", "60+", s, flags=re.I)

    def k(m: re.Match) -> str:
        ctx.kinds.append(m.group(0))
        return f" kd{len(ctx.kinds) - 1} "

    s = _KIND_LIST_RE.sub(k, s)

    def eg(m: re.Match) -> str:
        kind = m.group("kind").lower()
        return " egany " if kind.startswith(("any", "at")) else (" egnone " if kind == "none" else " egall ")

    s = _EMPTY_GROUP_RE.sub(eg, s)

    def ev(m: re.Match) -> str:
        intro = m.group("intro").lower()
        op = "contains_any" if intro.startswith("contain") else ("not_in" if "none" in intro else "in")
        ctx.lists.append((op, []))
        return f" ls{len(ctx.lists) - 1} "

    s = _EMPTY_VALUES_RE.sub(ev, s)
    for op, intro in _LIST_INTRO.items():
        pat = re.compile(
            rf"\b{intro}\s*(?P<items>{_ITEM}(?:\s*(?:,|;)\s*(?:(?i:and|or)\s+)?{_ITEM})*(?:\s*,?\s*(?i:and|or)\s+{_ITEM})?)"
        )

        def lst(m: re.Match, op: str = op) -> str:
            items = re.findall(_ITEM, m.group("items"))
            ctx.lists.append((op, items))
            return f" ls{len(ctx.lists) - 1} "

        s = pat.sub(lst, s)
    return re.sub(r"\s+", " ", s).strip()


# ================================================================== outcome

_DECISION_RE = re.compile(
    r"\b(?:(?P<a>approve|approves|approving|approved)|(?P<h>hold|holds|holding|held|put\s+it\s+on\s+hold)|"
    r"(?P<d>decline|declines|declining|declined))\b"
    r"(?:\s+(?:it|this|that|the\s+(?:event|payment|transaction|transfer)))?",
    re.I,
)
_REASON_RE = re.compile(
    r"(?:\b(?:as|for|with|citing|under|because\s+of|marked\s+as|labelled\s+as|labeled\s+as)\s+)?(?:\b(?:an?|the)\s+)?"
    r"\b(?P<r>account\s+takeover|mule\s+activity|social\s+engineering\s+scam|card\s+testing|dormant\s+reactivation)\b",
    re.I,
)
_NONE_RE = re.compile(r"(?:\b(?:with|for|giving|citing|and)\s+)?\bno\s+fraud\s+reason\b", re.I)
_FREEZE_RE = re.compile(
    r"(?:(?:\band\b|,)\s*)?(?:\balso\s+)?\b(?:freez\w*|froze\w*)\s+(?:the|their|this|that|its)?\s*(?:customer'?s?\s+)?account\b"
    r"|(?:(?:\band\b|,)\s*)?\bthe\s+account\s+(?:is\s+|gets\s+|should\s+be\s+|must\s+be\s+)?frozen\b",
    re.I,
)
_STOP_RE = re.compile(
    r"(?:(?:\band\b|,)\s*)?\b(?:do\s+not|don't|dont|never|then\s+don't)\s+(?:check|evaluate|look\s+at|consider|run|apply)\s+any\s+(?:further|more|other|later)\s+rules?\b"
    r"|(?:(?:\band\b|,)\s*)?\bno\s+(?:further|more|other|later)\s+rules?\s+(?:are|is|should\s+be|get|will\s+be)\s+(?:checked|evaluated)\b",
    re.I,
)
_CONT_RE = re.compile(
    r"(?:(?:\band\b|,)\s*)?\b(?:keep|continue|carry\s+on|go\s+on)\s+(?:checking|to\s+check)(?:\s+(?:the\s+)?rest(?:\s+of\s+the\s+rules)?|\s+(?:the\s+)?(?:other|remaining|later|further)\s+rules)?",
    re.I,
)
_FILLER_RE = re.compile(
    r"\b(?:once|if|when|after|as\s+soon\s+as)\s+(?:that|this|it|the\s+rule)\s+(?:matches|applies|happens|fires|is\s+matched)\b|\bin\s+that\s+case\b",
    re.I,
)


def _pick_decision_match(s: str, decisions: list[re.Match]) -> re.Match:
    if len(decisions) == 1:
        return decisions[0]

    def _score(m: re.Match) -> int:
        sc = 0
        matched = m.group(0).lower()
        after = s[m.end():].lstrip()
        before = s[: m.start()].rstrip()
        # "these hold:" or "account holds" inside a condition is not an outcome verb
        if after.startswith(":"):
            sc -= 10
        if re.fullmatch(r"holds|approved|declined|held", matched):
            sc -= 4
        if re.search(r"\b(?:it|this|that|the\s+(?:event|payment|transaction|transfer))$", matched):
            sc += 5
        if re.match(
            r"^(?:as\b|with\s+no\s+fraud\s+reason\b|and\s+(?:freeze|don't|do\s+not|keep|continue)\b|,\s*(?:freeze|and)\b)",
            after,
            re.I,
        ):
            sc += 6
        if not before or re.search(r"(?:\bthen|,|\.)\s*$", before, re.I):
            sc += 3
        return sc

    return max(decisions, key=_score)


def _split_outcome(s: str) -> tuple[dict[str, Any], str, bool]:
    decisions = list(_DECISION_RE.finditer(s))
    if not decisions:
        raise CompileError("no decision")
    m = _pick_decision_match(s, decisions)
    decision = "APPROVE" if m.group("a") else ("HOLD" if m.group("h") else "DECLINE")
    s = s[: m.start()] + " " + s[m.end():]

    reason = None
    rm = _REASON_RE.search(s)
    if rm:
        reason = REASON_WORDS[re.sub(r"\s+", " ", rm.group("r").lower())]
        s = s[: rm.start()] + " " + s[rm.end():]
    nm = _NONE_RE.search(s)
    if nm:
        if reason is None:
            reason = "NONE"
        s = s[: nm.start()] + " " + s[nm.end():]
    if reason is None:
        reason = "NONE"

    freeze = False
    fm = _FREEZE_RE.search(s)
    if fm:
        freeze = True
        s = s[: fm.start()] + " " + s[fm.end():]

    stop = False
    sm = _STOP_RE.search(s)
    if sm:
        stop = True
        s = s[: sm.start()] + " " + s[sm.end():]
    else:
        cm = _CONT_RE.search(s)
        if cm:
            s = s[: cm.start()] + " " + s[cm.end():]
    s = _FILLER_RE.sub(" ", s)
    return {"decision": decision, "reason": reason, "freeze": freeze and decision == "DECLINE"}, _clean_condition(s), stop


_LEAD_RE = re.compile(
    r"^(?:\s|,|;|:|-|\b(?:and|then|also|so|but|if|when|whenever|only\s+if|only\s+when|in\s+case|provided\s+that|"
    r"where(?!\s+(?:this|the|it)\b)|should|this\s+applies\s+(?:when|if)|do\s+(?:this|so)\s+(?:when|if)|it\s+applies\s+(?:when|if))\b)+",
    re.I,
)
_TRAIL_RE = re.compile(r"(?:\s|,|;|:|-|\.|\b(?:and|then|also|so)\b)+$", re.I)
_CONTENT_RE = re.compile(r"[a-z0-9]{2,}", re.I)
_JUNK_WORDS = {"and", "then", "also", "so", "it", "once", "that", "this", "matches", "if", "when", "the", "rule"}


def _clean_condition(s: str) -> str:
    sentences = re.split(r"[.!?](?:\s+|$)", s)
    kept = []
    for sent in sentences:
        sent = _TRAIL_RE.sub("", _LEAD_RE.sub("", sent.strip()))
        words = [w.lower() for w in _CONTENT_RE.findall(sent)]
        if words and any(w not in _JUNK_WORDS for w in words):
            kept.append(sent)
    return " , and ".join(kept)


# ================================================================== structure

_CONNECTORS = {"and", "or", ",", ";", "but", "plus"}
_NOT_RE = re.compile(r"^(?:it\s+is|it's|it\s+isn't|it\s+was|that\s+it\s+is)\s+not\s+(?:the\s+case|true)\s+that\b|^it\s+isn't\s+(?:the\s+case|true)\s+that\b|^not\s+the\s+case\s+that\b", re.I)
_TERM_FILLER_RE = re.compile(r"^(?:and|also|that|then|plus|additionally|in\s+addition|as\s+well\s+as|at\s+the\s+same\s+time|moreover|furthermore|both\s+of\s+(?:those|these|them))\b\s*", re.I)


def _tokenize(s: str) -> list[str]:
    return re.findall(r"[,;:]|[^\s,;:]+", s)


class _Parser:
    def __init__(self, tokens: list[str], ctx: _Ctx):
        self.t = tokens
        self.i = 0
        self.ctx = ctx

    def _peek(self, k: int = 0) -> str | None:
        j = self.i + k
        return self.t[j].lower() if j < len(self.t) else None

    def _rest_text(self) -> str:
        return " ".join(self.t[self.i:])

    def _skip_filler(self) -> None:
        while True:
            rest = self._rest_text()
            m = _TERM_FILLER_RE.match(rest)
            if not m or m.end() == 0:
                return
            consumed = len(_tokenize(rest[: m.end()]))
            self.i += max(consumed, 1)

    def _read_connector(self) -> str | None:
        conn = None
        moved = False
        while self._peek() in _CONNECTORS:
            tok = self._peek()
            if tok in ("and", "but", "plus"):
                conn = "and"
            elif tok == "or":
                conn = "or"
            elif conn is None:
                conn = ","
            self.i += 1
            moved = True
        return conn if moved else None

    def parse_expr(self) -> dict:
        items = [self.parse_term()]
        conns: list[str] = []
        while self.i < len(self.t):
            conn = self._read_connector()
            if conn is None:  # stray token (e.g. ':'), skip it
                self.i += 1
                continue
            if self.i >= len(self.t):
                break
            items.append(self.parse_term())
            conns.append(conn)
        return _combine(items, conns)

    def parse_term(self) -> dict:
        self._skip_filler()
        rest = self._rest_text()
        m = _NOT_RE.match(rest)
        if m:
            self.i += len(_tokenize(rest[: m.end()]))
            return {"not": self.parse_term()}
        tok = self._peek()
        if tok in ("egall", "egany", "egnone"):
            self.i += 1
            return {"all": []} if tok == "egall" else ({"any": []} if tok == "egany" else {"not": {"any": []}})
        if tok == "both" and self._peek(1) not in ("of",):
            self.i += 1
            left = self.parse_term()
            self._read_connector()
            right = self.parse_term()
            return {"all": [left, right]}
        if tok == "either":
            self.i += 1
            parts = [self.parse_term()]
            while self._has_upcoming_or():
                self._read_connector()
                parts.append(self.parse_term())
            return {"any": parts}
        group = self._list_intro()
        if group is not None:
            kind, limit = group
            items = [self.parse_term()]
            while self.i < len(self.t) and (limit is None or len(items) < limit):
                if self._next_conn_breaks_group(kind):
                    break
                if self._read_connector() is None or self.i >= len(self.t):
                    break
                items.append(self.parse_term())
            if kind == "none":
                return {"not": {"any": items}}
            return {kind: items}
        return self._leaf()

    def _has_upcoming_or(self) -> bool:
        if self._peek() == "or" or (self._peek() == "," and self._peek(1) == "or"):
            return True
        if self._peek() != ",":
            return False
        # Support "either A, B, or C": scan ahead before ';' for a matching 'or' before any 'and'.
        for k in range(1, len(self.t) - self.i):
            w = self._peek(k)
            if w == ";":
                return False
            if w == "or":
                return True
            if w in ("and", "but", "plus"):
                return False
        return False

    def _next_conn_breaks_group(self, kind: str) -> bool:
        # Look at the upcoming connector sequence without consuming it.
        k = 0
        saw_semi = False
        explicit = None
        while self._peek(k) in _CONNECTORS:
            tok = self._peek(k)
            if tok == ";":
                saw_semi = True
            elif tok in ("and", "but", "plus"):
                explicit = "and"
            elif tok == "or":
                explicit = "or"
            k += 1
        if k == 0:
            return True
        if kind == "all" and explicit == "or":
            return True
        if kind in ("any", "none") and explicit == "and":
            return True
        if saw_semi and explicit is not None and (
            (kind == "all" and explicit != "and") or (kind in ("any", "none") and explicit != "or")
        ):
            return True
        return False

    def _list_intro(self) -> tuple[str, int | None] | None:
        _COUNTS = {"two": 2, "2": 2, "three": 3, "3": 3, "four": 4, "4": 4, "five": 5, "5": 5}
        for k in range(1, 16):
            tok = self._peek(k)
            if tok is None or tok in ("and", "or", ",", ";"):
                return None
            if tok == ":":
                intro = " ".join(self.t[self.i:self.i + k]).lower()
                if not re.search(r"\b(?:things|conditions|of\s+these|the\s+following|following)\b", intro):
                    return None
                self.i += k + 1
                limit = None
                cm = re.search(r"\b(two|three|four|five|[2-5])\s+(?:things|conditions)\b", intro)
                if cm:
                    limit = _COUNTS[cm.group(1)]
                if re.search(r"\bnone\b", intro):
                    return "none", limit
                if re.search(r"\b(?:any|at\s+least\s+one|one\s+or\s+more|either)\b", intro):
                    return "any", limit
                return "all", limit
        return None

    def _leaf(self) -> dict:
        start = self.i
        while self.i < len(self.t) and self._peek() not in _CONNECTORS and self._peek() != ":":
            self.i += 1
        text = " ".join(self.t[start:self.i])
        if not text:
            raise CompileError("empty condition")
        return interpret_leaf(text, self.ctx)


def _combine(items: list[dict], conns: list[str]) -> dict:
    if len(items) == 1:
        return items[0]
    explicit = [c for c in conns if c != ","]
    if "and" in explicit and "or" in explicit:  # never said by the desk; and binds tighter
        groups, cur = [], [items[0]]
        for c, it in zip(conns, items[1:]):
            if c == "or":
                groups.append(cur)
                cur = [it]
            else:
                cur.append(it)
        groups.append(cur)
        return {"any": [g[0] if len(g) == 1 else {"all": g} for g in groups]}
    kind = "any" if explicit and explicit[-1] == "or" else "all"
    return {kind: items}


# ===================================================================== leaves

_WINDOW_RE = re.compile(
    r"\b(?:in|within|during|over|across|from)\s+the\s+(?:last\s+|past\s+|previous\s+|preceding\s+|prior\s+)?(\d+)\s+minutes?\b"
    r"(?:\s+(?:before|prior\s+to|preceding|leading\s+up\s+to|ahead\s+of)\s+(?:this|the\s+current|the\s+present)"
    r"(?:\s+(?:one|event|payment|transaction|transfer|cash[\s-]?out|card\s+payment|bill\s+payment|login|time))?)?",
    re.I,
)
_INC_RE = re.compile(
    r"\bincself\b|\b(?:including\s+(?:this|the\s+current|the\s+present)|this\s+(?:one|event|transfer|payment|cash[\s-]?out)\s+(?:included|too|also\s+counts|counts\s+too|counts)|"
    r"counting\s+(?:this|the\s+current)|also\s+counts?|as\s+well\s+as\s+this|plus\s+this|current\s+(?:one|event|transfer|payment)\s+(?:included|counts))",
    re.I,
)
_BOUND_RES = [
    ("lte", re.compile(r"\b(?:no\s+more\s+than|not\s+more\s+than|at\s+most)\s+(?:the\s+number\s+)?(-?\d+)\b", re.I)),
    ("gte", re.compile(r"\b(?:at\s+least|no\s+less\s+than|not\s+less\s+than|no\s+fewer\s+than)\s+(?:the\s+number\s+)?(-?\d+)\b", re.I)),
    ("gte", re.compile(r"(?<![\w-])(-?\d+)(?:\s+[a-z'%]+){0,3}?\s+ormore\b", re.I)),
    ("lte", re.compile(r"(?<![\w-])(-?\d+)(?:\s+[a-z'%]+){0,3}?\s+orless\b", re.I)),
    ("gt", re.compile(r"\b(?:more|greater|higher|larger|bigger)\s+than\s+(?:the\s+number\s+)?(-?\d+)\b", re.I)),
    ("lt", re.compile(r"\b(?:less|fewer|lower|smaller)\s+than\s+(?:the\s+number\s+)?(-?\d+)\b", re.I)),
]
_NEQ_RE = re.compile(r"\b(?:is|are|was|were)\s+not\s+equal\s+to\b|\b(?:is|are|was|were)\s+something\s+other\s+than\b|\bdoes\s+not\s+equal\b|\bdoesn't\s+equal\b|\bis\s+different\s+from\b|\bis\s+not\b|\bisn't\b|\bother\s+than\b", re.I)

_SEGMENTS = [
    (r"\bstudents?\b", "STUDENT"), (r"\bsalaried\b", "SALARIED"), (r"\bbusiness\b", "BUSINESS"),
    (r"\belderly\b", "ELDERLY"), (r"\bexpat(?:riate)?[\s_]+famil(?:y|ies)\b|\bexpat_family\b", "EXPAT_FAMILY"),
    (r"\bgeneral\b", "GENERAL"),
]
_AGE_BANDS = [
    (r"\b60\s*\+|\b60\s+ormore\b|\b60\s+(?:and|or)\s+(?:over|above|older)\b", "60+"),
    (r"\b18\s*(?:-|to)\s*25\b", "18-25"), (r"\b26\s*(?:-|to)\s*35\b", "26-35"),
    (r"\b36\s*(?:-|to)\s*45\b", "36-45"), (r"\b46\s*(?:-|to)\s*59\b", "46-59"),
]
_RAILS = [(r"\bnpsb\b", "NPSB"), (r"\bbeftn\b", "BEFTN"), (r"\brtgs\b", "RTGS"), (r"\binternal\b|\bwithin\s+the\s+bank\b|\bthis\s+bank\b", "INTERNAL")]
_ENTRY = [(r"\bonline\b", "ONLINE"), (r"\bpoint\s+of\s+sale\b|\bpos\b|\bin\s+person\b|\bin\s+store\b", "POS")]
_VERDICTS = [(r"\bfraud\b", "FRAUD"), (r"\blegit(?:imate)?\b", "LEGIT")]

ENUM_TABLES = {
    "event.customer.segment": _SEGMENTS,
    "event.customer.age_band": _AGE_BANDS,
    "event.rail": _RAILS,
    "event.entry_mode": _ENTRY,
    "event.verdict": _VERDICTS,
    "event.type": [(rf"\b(?:{rx})\b", et) for rx, et in KIND_NAMES],
}


def _kinds_in(text: str) -> set[str]:
    found = set()
    t = text
    for rx, et in KIND_NAMES:
        if re.search(rf"\b(?:{rx})\b", t, re.I):
            found.add(et)
            t = re.sub(rf"\b(?:{rx})\b", " ", t, flags=re.I)
    if re.search(r"\boutgoing\s+payments?\b", text, re.I):
        found |= OUT4
    if re.search(r"\bfail\w*\s+to\s+log\s+in\b|\blog(?:ged)?\s+in\b", text, re.I):
        found.add("LOGIN")
    return found


def _has(t: str, pattern: str) -> bool:
    return re.search(pattern, t, re.I) is not None


def _unknown(text: str) -> str:
    return "unknown:" + re.sub(r"\s+", " ", text.strip().lower())[:80]


def _feature(t: str, window: int | None, inc: bool) -> str | None:
    """Return a feature/builtin keyword for history-style phrases, or None."""
    kinds = _kinds_in(t)
    failed = _has(
        t,
        r"\bfail\w*|\bunsuccessful|\bnot\s+successful|\bdid\s*n[o']t\s+(?:succeed|work)|"
        r"\b(?:success|succeeded|worked)\s+(?:equals?|is|was)\s+false\b",
    )
    # ---- minutes since ...
    if window is None and (
        _has(t, r"\bminutes?\b.*\b(?:ago|since|from|have\s+passed|had\s+passed|passed|elapsed|earlier)\b")
        or _has(t, r"\bhow\s+(?:many\s+minutes|long\s+ago)\b")
    ):
        if _has(t, r"\bsim\b"):
            return "f.mins_since_sim_swap"
        if _has(t, r"\bbeneficiary\b|\b(?:added|saved)\s+(?:this|the)\s+payee\b|\bsaved\s+as\s+a\s+payee\b"):
            return "counterparty.mins_since_beneficiary_add"
        if _has(t, r"\bdevice\s+change|\bchanged\s+(?:their|the|his|her)?\s*device|\bmoved\s+.*\bdevice|\bswitched\s+.*\bdevice|\bnew\s+device\b"):
            return "f.mins_since_device_change"
        if _has(t, r"\bpassword\b|\breset\b"):
            return "f.mins_since_reset"
        if "LOGIN" in kinds and failed:
            return "f.mins_since_fail"
        if "LOGIN" in kinds:
            return "f.mins_since_login"
        if kinds & OUT4:
            return "f.mins_since_out" if kinds >= OUT4 else None
        return None
    # ---- latest value of ...
    if _has(t, r"\b(?:latest|last|most\s+recent|previous|earlier|prior)\b") and window is None:
        if _has(t, r"\bmemo\b|\bnote\b"):
            return "f.last_out_memo" if "MFS_CASHOUT" in kinds else "f.last_memo"
        if _has(t, r"\bmethod\b|\bhow\b.*\bpassword\b.*\breset\b|\bpassword\s+reset\b"):
            return "f.last_reset_method"
        if _has(t, r"\bnew\s+device\b|\bdevice\b.*\b(?:changed|moved|switched)\s+to\b|\bdevice\s+change\b"):
            return "f.new_device"
    if window is None:
        return None
    # ---- windowed aggregates
    if _has(t, r"\b(?:different|distinct|unique|separate)\b"):
        if _has(t, r"\bagents?\b"):
            return f"f.agents_{window}m" if window == 90 else None
        if _has(t, r"\bdevices\b") and "LOGIN" in kinds:
            return "f.devices_60m" if window == 60 else None
        if _has(t, r"\b(?:customers|people|persons|users)\b"):
            return "f.dev_people_60m" if window == 60 else None
        if _has(t, r"\b(?:accounts|senders|payers)\b") or _has(t, r"\bpayee\b"):
            if window == 15:
                return "f.senders_15m"
            if window == 30:
                return "f.cp_senders_30m"
            if window == 60:
                return "f.senders_to_cp_60m" if inc else "f.payers_60m"
        return None
    if _has(t, r"\b(?:total|sum|combined|added\s+up|add\s+up|altogether|in\s+all)\b"):
        if "LOGIN" in kinds and "TRANSFER" in kinds:
            return "f.cust_amt_60m" if window == 60 else None
        if _has(
            t,
            r"\bnever\s+paid|\bnew\s+payees?\b|\bpayees?\s+(?:they|the\s+customer|this\s+customer)\s+(?:had|has)\s+never|"
            r"\bfirst\s+time\b|\bfirst[\s_-]*(?:seen|paid)\b.*\b(?:missingornull|null|missing)\b",
        ):
            return "f.out_new_sum_90m" if window == 90 else None
        if kinds >= OUT4:
            if window == 30 and inc:
                return "f.out_sum_30m_inc"
            return f"f.out_sum_{window}m" if window in (15, 30, 60, 90) else None
        return None
    if _has(t, r"\b(?:largest|biggest|highest|maximum|max|most\s+expensive|single\s+largest)\b"):
        if kinds == {"CARD_TXN"}:
            if window == 120:
                return "f.card_max_120m"
            return "f.card_max_30m" if window == 30 else None
        if kinds == {"MFS_CASHOUT"}:
            return "f.cash_max_45m" if window == 45 else None
        if kinds == {"TRANSFER"}:
            return "f.tr_max_60m" if window == 60 else None
        return None
    # counts
    if "LOGIN" in kinds and failed:
        if _has(t, r"\bdevice\b"):
            return "f.dev_fail_30m" if window == 30 else None
        if window == 25:
            return "f.failed_25m"
        return f"f.failed_logins_{window}m" if window in (20, 30, 45, 60) else None
    if kinds == {"BILL_PAY"}:
        return "f.bills_20m" if window == 20 else None
    if kinds == {"CARD_TXN"}:
        if _has(t, r"\b100\b"):
            return "f.small_card_10m" if window == 10 else None
        return {30: "f.card_30m", 5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m"}.get(window)
    if kinds == {"MFS_CASHOUT"}:
        says_cust = _has(t, r"\b(?:same|this|the)\s+customer\b")
        says_acct = _has(t, r"\b(?:same|this|the)\s+account\b")
        if window == 60 and not says_acct:
            return "f.cash_count_60m"
        if window == 10 and not says_cust:
            return "f.cashouts_10m"
        return None
    if kinds == {"TRANSFER", "MFS_CASHOUT"} and _has(t, r"\b10000\b"):
        return "f.dev_big_60m" if window == 60 else None
    if kinds >= OUT4:
        if window == 60:
            return "f.out_cnt_60m"
        return f"f.out_count_{window}m" if window in (10, 15, 20, 25, 30) else None
    return None


def _event_or_builtin(t: str, has_value: bool) -> str | None:
    """Current-event fields and built-in facts."""
    if _has(t, r"\bkind\s+of\s+event\b|\bevent\s+type\b|\btype\s+of\s+event\b"):
        return "event.type"
    if _has(
        t,
        r"^(?:it|this|the\s+(?:current\s+)?event)(?:'s|\s+is(?:\s+not|\s+something\s+other\s+than)?|\s+isn't|\s+was(?:\s+not)?)\s+"
        r"(?:an?\s+)?(?:login|device\s+change|sim\s+swap|password\s+reset|beneficiary\s+add|transfer|"
        r"mfs\s+cash[\s-]?out|cash[\s-]?out|card\s+payment|card\s+transaction|bill\s+payment|"
        r"salary\s+credit|incoming\s+remittance|remittance|analyst\s+verdict)\s*$",
    ):
        return "event.type"
    if _has(t, r"\bnever\s+paid|\bnot\s+paid\s+before|\bhasn't\s+paid|\bnew\s+payee\b|\bpayee\s+is\s+new\b|\bpayee\b.*\bis\s+new\b|\bfirst\s+time\b.*\bpa(?:y|id)"):
        return "counterparty.is_new"
    if _has(t, r"\bconfirmed\b") and _has(t, r"\bfraud"):
        return "counterparty.confirmed_fraud"
    if _has(t, r"\bfirst\s+paid\b|\bfirst\s+sent\b"):
        return "counterparty.first_seen_days" if _has(t, r"\bdays?\b") else "event.counterparty.first_seen"
    if _has(t, r"\bpercent|%|\bpercentage\b"):
        return "txn.amount_pct_of_monthly_avg" if _has(t, r"\bmonthly|\baverage\b") else None
    if _has(t, r"\bbalance\b|\bcould\s+still\s+spend\b|\bavailable\b"):
        return "account.balance"
    if _has(t, r"\bhour\b|\bo'clock\b|\bclock\b"):
        return "txn.hour"
    home = _has(t, r"\b(?:usual|home)\s+(?:city|district|cityordistrict|place|town|area|geo|location)|\bhome\b")
    where = _has(t, r"\bwhere\b|\bmade\s+(?:from|in)\b|\bplace\b|\blocation\b|\bcity\s+it\s+was\b|\bwas\s+made\b|\bfrom\s+(?:the\s+)?customer's\b")
    has_quote = _has(t, r"\bqv\d+\b")
    if home and (where or (not has_value and not has_quote)):
        return "txn.geo_is_home"
    if home:
        return "event.customer.home_geo"
    if _has(t, r"\baverage\s+monthly|\bmonthly\s+average|\bmonthly\s+outgoing"):
        return "event.customer.avg_monthly_out"
    if _has(t, r"\bsegment\b"):
        return "event.customer.segment"
    if _has(t, r"\bage\s+band\b|\baged\b|\byears?\s+old\b|\bage\s+group\b"):
        return "event.customer.age_band"
    if _has(t, r"\baccount\b.*\b(?:opened|old)\b|\baccount\s+age\b|\bsince\s+(?:the\s+)?account\s+was\s+opened"):
        return "event.customer.account_age_days"
    if _has(t, r"\blast\s+active\b|\binactive\b|\blast\s+activity\b"):
        return "event.customer.last_active_days"
    if _has(t, r"\bverdict\b"):
        return "event.ref_seq" if _has(t, r"\b(?:refers?|about|seq|number)\b") and not _has(t, r"\bfraud|\blegit") else "event.verdict"
    if _has(t, r"\bmemo\b|\bnote\b|\bmessage\b|\bwrote\b"):
        return "event.memo"
    if _has(t, r"\bbeneficiary\b|\bsaved\s+payee\b|\bpayee\s+(?:being\s+)?saved\b|\baccount\s+saved\b"):
        if _has(t, r"\bbank\b"):
            return "event.beneficiary.bank"
        if _has(t, r"\bname\b|\bcalled\b"):
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if _has(t, r"\bpayee\b|\bcounterparty\b|\brecipient\b|\breceiving\b"):
        if _has(t, r"\bbank\b"):
            return "event.counterparty.bank"
        if _has(t, r"\bname\b|\bcalled\b|\bnamed\b"):
            return "event.counterparty.name"
        if _has(t, r"\baccount\b"):
            return "event.counterparty.account_id"
    if _has(t, r"\bmerchant\b|\bshop\b|\bstore\b"):
        if _has(t, r"\bcategory\b|\bsells\b|\bkind\s+of\b|\btype\s+of\b"):
            return "event.merchant.category"
        if _has(t, r"\bcountry\b"):
            return "event.merchant.country"
        return "event.merchant.id"
    if _has(t, r"\bbill(?:er)?\b"):
        return "event.biller_category"
    if _has(t, r"\bremittance\b") and _has(t, r"\bcountry\b|\bcame\s+from\b|\bfrom\b"):
        return "event.source_country"
    if _has(t, r"\bsalary\b|\bemployer\b"):
        return "event.source"
    if _has(t, r"\bagent\b"):
        return "event.agent_id"
    if _has(t, r"\bentry\s+mode\b|\bhow\s+the\s+card\s+was\s+used\b|\bonline\b|\bpoint\s+of\s+sale\b|\bin\s+person\b"):
        return "event.entry_mode"
    if _has(t, r"\bcard\b"):
        return "event.card_id"
    if _has(t, r"\brail\b|\bsent\s+(?:by|over|via|through)\b|\bnpsb\b|\bbeftn\b|\brtgs\b"):
        return "event.rail"
    if _has(t, r"\b(?:old|previous|former)\s+device\b|\bdevice\s+before\b"):
        return "event.old_device_id"
    if _has(t, r"\bnew\s+device\b|\bdevice\s+after\b"):
        return "event.new_device_id"
    if _has(t, r"\bmethod\b|\bhow\b.*\bpassword\b.*\breset\b"):
        return "event.method"
    if _has(t, r"\bdevice\b"):
        return "event.device_id"
    if _has(t, r"\blog(?:in|ged)?\b|\bsign(?:ed)?\s+in\b") and _has(t, r"\b(?:succe\w*|worked|work|fail\w*|true|false)\b"):
        return "event.success"
    if _has(t, r"\bwhere\b|\bplace\b|\blocation\b|\bcity\b|\bdistrict\b|\bcityordistrict\b|\bwas\s+made\b|\bmade\s+(?:from|in)\b"):
        return "event.geo"
    if _has(t, r"\bamount\b|\btaka\b|\bfor\s+-?\d+\b"):
        return "event.amount"
    if _has(t, r"\bown\s+account\b|\baccount\s+(?:id|number)\b|\bthe\s+account\s+is\b"):
        return "event.account_id"
    if _has(t, r"^(?:it|this|the\s+(?:current\s+)?event)(?:'s|\s+is|\s+was)\s+(?:a|an)\b"):
        return "event.type"
    if _has(t, r"\bcustomer\b") and has_value:
        for rx, _ in _SEGMENTS:
            if _has(t, rx):
                return "event.customer.segment"
        return "event.customer.id"
    for rx, _ in _SEGMENTS:
        if _has(t, rx + r"\s*(?:customers?)?"):
            return "event.customer.segment"
    return None


def _value_token(tok: str, ctx: _Ctx, fact: str) -> list[Any]:
    """Turn one list item / value phrase into typed value(s)."""
    tok = tok.strip()
    m = re.fullmatch(r"(?:the\s+string\s+)?qv(\d+)", tok, re.I)
    if m:
        return [ctx.quotes[int(m.group(1))]]
    m = re.fullmatch(r"kd(\d+)", tok, re.I)
    if m:
        txt = ctx.kinds[int(m.group(1))]
        return [et for rx, et in KIND_NAMES if re.search(rf"\b(?:{rx})\b", txt, re.I)]
    m = re.fullmatch(r"(?:the\s+number\s+)?(-?\d+)", tok, re.I)
    if m and fact not in ("event.customer.age_band",):
        return [int(m.group(1))]
    low = tok.lower()
    if low in ("true", "false"):
        return [low == "true"]
    if low == "null":
        return [None]
    for rx, val in ENUM_TABLES.get(fact, []):
        if re.search(rx, tok, re.I):
            return [val]
    if re.fullmatch(r"[A-Z][A-Z0-9_+\-]*", tok):
        return [tok]
    return [tok]


def _scalar_value(t: str, ctx: _Ctx, fact: str) -> tuple[bool, Any]:
    """Find the comparison value in leaf text t. Returns (found, value)."""
    m = re.search(r"\bthe\s+string\s+qv(\d+)\b", t, re.I)
    if m:
        return True, ctx.quotes[int(m.group(1))]
    m = re.search(r"\bthe\s+number\s+(-?\d+)\b", t, re.I)
    if m:
        return True, int(m.group(1))
    m = re.search(r"\bqv(\d+)\b", t, re.I)
    if m:
        return True, ctx.quotes[int(m.group(1))]
    m = re.search(r"\b(true|false)\b", t, re.I)
    if m:
        return True, m.group(1).lower() == "true"
    if re.search(r"\bnull\b", t, re.I):
        return True, None
    for rx, val in ENUM_TABLES.get(fact, []):
        if re.search(rx, t, re.I):
            return True, val
    m = re.search(r"(?<![\w-])(-?\d+)(?![\w-])", t)
    if m:
        return True, int(m.group(1))
    return False, None


def interpret_leaf(raw: str, ctx: _Ctx) -> dict:
    text = ctx.expand(raw)
    text = re.sub(r"\bbothends\b", "both ends", text)
    wm = _WINDOW_RE.search(text)
    window = int(wm.group(1)) if wm else None
    body = text[: wm.start()] + " " + text[wm.end():] if wm else text
    inc = bool(_INC_RE.search(body))
    lm = re.search(r"\bls(\d+)\b", body)
    has_value = bool(lm) or bool(re.search(r"\bqv\d+\b|\b(?:true|false|null)\b", body, re.I))

    fact = _feature(body, window, inc)
    if fact is None and window is not None:
        fact = _unknown(text)  # a window the table does not define, or an unknown measure
    if fact is None:
        fact = _event_or_builtin(body.strip(), has_value)
    if fact is None:
        fact = _unknown(text)

    # feature filters that look like thresholds or inner predicates (Rule Language §2)
    if fact == "f.dev_big_60m":
        body = re.sub(r"(?:at\s+least\s+10000|10000(?:\s+[a-z']+){0,2}?\s+ormore)", " ", body, count=1, flags=re.I)
    if fact == "f.small_card_10m":
        body = re.sub(r"(?:(?:at\s+most|no\s+more\s+than)\s+100|100(?:\s+[a-z']+){0,2}?\s+orless)\b", " ", body, count=1, flags=re.I)
    if fact == "f.out_new_sum_90m":
        body = re.sub(r"\bwhose\b[^,;]*?\b(?:missingornull|is\s+missing|is\s+null)\b", " ", body, count=1, flags=re.I)
    if fact in ("f.dev_fail_30m", "f.failed_25m", "f.mins_since_fail", "f.mins_since_login") or fact.startswith("f.failed_logins_"):
        body = re.sub(r"\bwhose\b[^,;]*?\b(?:success|succeeded|worked)\s+(?:equals?|is|was)\s+(?:true|false)\b", " ", body, count=1, flags=re.I)

    # ---- operator and value
    if lm:
        op, items = ctx.lists[int(lm.group(1))]
        values: list[Any] = []
        for it in items:
            values.extend(_value_token(it, ctx, fact))
        return {"fact": fact, "op": op, "value": values}
    if re.search(r"\bmissingornull\b|\bis\s+missing\b|\bis\s+absent\b", body, re.I):
        return {"fact": fact, "op": "is_missing", "value": None}
    if fact == "event.customer.age_band":
        for rx, band in _AGE_BANDS:
            if re.search(rx, body, re.I):
                return {"fact": fact, "op": "neq" if _NEQ_RE.search(body) else "eq", "value": band}
    for op, rx in _BOUND_RES:
        m = rx.search(body)
        if m:
            return {"fact": fact, "op": op, "value": int(m.group(1))}
    neg = bool(_NEQ_RE.search(body))
    found, value = _scalar_value(body, ctx, fact)
    if not found:
        # natural boolean phrasing ("a payee they have never paid before")
        if fact in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "event.success"):
            positive = True
            if fact == "event.success" and re.search(r"\bfail\w*|\bunsuccessful|\bdid\s*n[o']t\s+work", body, re.I):
                positive = False
            if fact == "txn.geo_is_home" and re.search(r"\bother\s+than\b|\bnot\b|\boutside\b|\baway\s+from\b", body, re.I):
                positive, neg = False, False
            if fact == "counterparty.confirmed_fraud" and re.search(r"\bnot\b|\bnever\b", body, re.I):
                positive, neg = False, False
            return {"fact": fact, "op": "neq" if neg else "eq", "value": positive}
        return {"fact": fact, "op": "eq", "value": True if not fact.startswith("unknown:") else None}
    if fact == "counterparty.is_new":
        neg = False if not re.search(r"\b(?:is|are|was)\s+not\s+equal|\bsomething\s+other\s+than|\bdoes\s*n[o']t\s+equal", body, re.I) else True
    return {"fact": fact, "op": "neq" if neg else "eq", "value": value}


# =================================================================== compile

def compile_text(text: str) -> tuple[dict, dict, bool]:
    """Compile one rule text into (when, then, stop). Raises CompileError."""
    if not isinstance(text, str) or not text.strip():
        raise CompileError("empty text")
    ctx = _Ctx()
    s = _protect(text, ctx)
    then, cond_text, stop = _split_outcome(s)
    if not cond_text:
        raise CompileError("no condition")
    parser = _Parser(_tokenize(cond_text), ctx)
    when = parser.parse_expr()
    return when, then, stop


def compile_ruleset(ruleset: dict) -> dict:
    """Compile a whole ruleset. Raises CompileError if any enabled rule fails."""
    compiled = []
    for rule in ruleset["rules"]:
        entry = {"id": rule["id"], "priority": rule["priority"], "enabled": rule["enabled"]}
        try:
            when, then, stop = compile_text(rule["text"])
        except CompileError:
            if rule["enabled"]:
                raise
            when, then, stop = None, None, False  # disabled rules are skipped entirely
        entry.update(when=when, then=then, stop=stop)
        compiled.append(entry)
    return {"version": ruleset["version"], "default": dict(ruleset["default"]), "rules": compiled}


def empty_ruleset(ruleset: dict) -> dict:
    """Active state after a failed SESSION_START: config default, no rules (§1.8)."""
    return {"version": ruleset.get("version"), "default": dict(ruleset["default"]), "rules": []}


# ================================================================== evaluate

class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()


def _jtype(v: Any) -> str | None:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, str):
        return "str"
    return None


def _nfc_lower(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact_value: Any, op: str, value: Any) -> bool:
    if op == "is_missing":
        return fact_value is MISSING or fact_value is None
    if fact_value is MISSING or fact_value is None:
        return False
    ft = _jtype(fact_value)
    if ft is None:
        return False
    if op in ("eq", "neq"):
        if _jtype(value) != ft:
            return False
        return (fact_value == value) if op == "eq" else (fact_value != value)
    if op in ("gt", "gte", "lt", "lte"):
        if ft != "int" or _jtype(value) != "int":
            return False
        return {"gt": fact_value > value, "gte": fact_value >= value,
                "lt": fact_value < value, "lte": fact_value <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_jtype(v) == ft and v == fact_value for v in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if ft != "str" or not isinstance(value, list):
            return False
        hay = _nfc_lower(fact_value)
        return any(isinstance(v, str) and _nfc_lower(v) in hay for v in value)
    return False


def eval_condition(cond: dict, get_fact: Callable[[str], Any]) -> bool:
    if "all" in cond:
        return all(eval_condition(c, get_fact) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, get_fact) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], get_fact)
    fact = cond["fact"]
    value = get_fact(fact) if fact in KNOWN_FACTS else MISSING
    return eval_leaf(value, cond["op"], cond.get("value"))


def ordered_rules(compiled: dict) -> list[dict]:
    """Enabled rules by ascending priority, then id in code-point order."""
    return sorted((r for r in compiled["rules"] if r["enabled"]), key=lambda r: (r["priority"], r["id"]))


def condition_facts(cond: dict | None, out: set[str]) -> set[str]:
    if cond is None:
        return out
    if "all" in cond or "any" in cond:
        for c in cond.get("all", cond.get("any", [])):
            condition_facts(c, out)
    elif "not" in cond:
        condition_facts(cond["not"], out)
    else:
        out.add(cond["fact"])
    return out


def referenced_facts(compiled: dict) -> list[str]:
    """Built-ins and features read by any enabled rule (Problem Statement §8.2 facts)."""
    seen: set[str] = set()
    for r in ordered_rules(compiled):
        condition_facts(r["when"], seen)
    return sorted(f for f in seen if f in BUILTINS or f in FEATURES)


# ----------------------------------------------------------- outcome policy
# CONFIRMED by organizer:
# - Strictest matched decision wins (DECLINE > HOLD > APPROVE).
# - reason_codes includes only reasons from matched rules whose decision equals
#   the winning decision (in evaluation order); matched_rules keeps all matched rules.
# - When multiple reason codes include NONE, NONE is omitted (if NONE is the
#   only selected reason, ["NONE"] is returned).
# PROVISIONAL (unsettled): repeated identical non-NONE reasons among winning-
# decision rules are deduplicated on first occurrence.
DECISION_STRENGTH = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def resolve_matches(matched: list[dict], default: dict) -> dict:
    if not matched:
        return {"decision": default["decision"], "reason_codes": [default["reason"]],
                "matched_rules": [], "freeze": False}
    decision = max((r["then"]["decision"] for r in matched), key=DECISION_STRENGTH.__getitem__)
    reasons: list[str] = []
    for r in matched:
        if r["then"]["decision"] != decision:
            continue
        if r["then"]["reason"] not in reasons:
            reasons.append(r["then"]["reason"])
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    freeze = decision == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched)
    return {"decision": decision, "reason_codes": reasons,
            "matched_rules": [r["id"] for r in matched], "freeze": freeze}
# ----------------------------------------------------------------------------


def evaluate(compiled: dict, get_fact: Callable[[str], Any]) -> dict:
    """Run the live ruleset (Rule Language §1.2): order, match, stop, resolve."""
    matched = []
    for rule in ordered_rules(compiled):
        if eval_condition(rule["when"], get_fact):
            matched.append(rule)
            if rule["stop"]:
                break
    return resolve_matches(matched, compiled["default"])


def event_fact(event: dict, keyword: str) -> Any:
    """Resolve an event.<path> keyword; absent or null is MISSING."""
    if keyword not in EVENT_FIELDS:
        return MISSING
    cur: Any = event
    for part in keyword[len("event."):].split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    if cur is None or isinstance(cur, (dict, list)):
        return MISSING
    return cur
