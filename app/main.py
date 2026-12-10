"""Night Watch HTTP boundary (Phase 2).

Implemented: GET /health, POST /decide validation for all 15 event types,
and the minimum session behavior to ACK a valid SESSION_START.
Not implemented yet (see PROJECT_STATUS.md): ordering, replay storage,
rule compilation, facts, ledger. A valid non-start event therefore returns
501 NOT_IMPLEMENTED so nothing pretends to be a real decision.
"""
from __future__ import annotations

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .validation import (
    MONEY_TYPES,
    UNKNOWN_ACCOUNT,
    UNKNOWN_SESSION,
    ApiError,
    parse_body,
    validate_event,
)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

# session_id -> {"payload": dict, "accounts": {account_id: balance}, "response": dict}
# In-memory only in Phase 2; durable storage arrives with Phase 3.
SESSIONS: dict[str, dict] = {}


def _canon(obj: dict) -> str:
    """Type-aware, key-order-independent form (True != 1, 1 != 1.0)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    # No awaits after the body is read, so one request is handled atomically
    # on the single event loop (no state is touched before validation passes).
    raw = await request.body()
    try:
        event = parse_body(raw)
        etype = validate_event(event)
        return _handle(event, etype)
    except ApiError as e:
        return _error(e.status, e.code)


def _handle(event: dict, etype: str) -> JSONResponse:
    sid = event["session_id"]

    if etype == "SESSION_START":
        if event["seq"] != 1:
            raise ApiError("INVALID_FIELD")
        existing = SESSIONS.get(sid)
        if existing is not None:
            if _canon(existing["payload"]) == _canon(event):
                return JSONResponse(existing["response"])
            raise ApiError("PAYLOAD_MISMATCH", 409)
        SESSIONS[sid] = {
            "payload": event,
            "accounts": {a["account_id"]: a["balance"] for a in event["config"]["accounts"]},
            "response": ACK,
        }
        return JSONResponse(ACK)

    session = SESSIONS.get(sid)
    if session is None:
        raise ApiError(UNKNOWN_SESSION)

    if etype in MONEY_TYPES:
        accounts = session["accounts"]
        if event["account_id"] not in accounts:
            raise ApiError(UNKNOWN_ACCOUNT)
        if etype == "TRANSFER" and event["rail"] == "INTERNAL":
            if event["counterparty"]["account_id"] not in accounts:
                raise ApiError(UNKNOWN_ACCOUNT)

    # Valid and resolvable, but sequencing/rules/ledger are later phases.
    return _error(501, "NOT_IMPLEMENTED")
