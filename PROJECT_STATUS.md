# Phase 2 review handoff

**State:** Phase 2 (HTTP boundary) implemented and awaiting team review. Phase 3 has not started. Do not begin it until the leader asks.

## What works (verified)

- `GET /health` → 200 `{"status":"ok"}`.
- `POST /decide` reads the raw body and validates all 15 event types ([app/validation.py](app/validation.py)) with strict JSON types: booleans are not integers, `5.0` is not an integer, `amount` must be a positive integer, timestamps must be real `YYYY-MM-DDTHH:MM:SS+06:00` values, enums are exact.
- 400 codes with body `{"error":CODE}`: `MALFORMED_JSON` (truncated, empty, invalid UTF-8, `NaN`, any non-object), `MISSING_FIELD` (absent or null), `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT` (money event account, and INTERNAL transfer destination only).
- `counterparty.first_seen`: key absent → `MISSING_FIELD`; explicit null or a valid date → accepted. `memo` may be absent, null or a string.
- Validation runs before any state is touched, so an invalid event consumes no seq. Tested: invalid SESSION_START (400) then corrected SESSION_START at seq 1 → 200 ACK; session store empty after the 400.
- Valid SESSION_START at seq 1 creates the session (account balances kept) and returns the ACK. Identical redelivery (any key order, type-aware) returns the same ACK; a changed payload returns 409 `PAYLOAD_MISMATCH`. The Night 0 seq 1 event returns the expected ACK.

## Commands run

| Command | Result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 106 passed (`tests/test_boundary.py`, in-process `TestClient`) |
| In-process script: health, Night 0 start, truncated JSON, array, unknown type, unknown session | all matched the contract |

## Limitations and open issues

- **Not run over a real socket.** I started uvicorn on port 8765 and the sandbox proxy answered `403 Port 8765 not allowed for HTTP`. I did not try to get around it. Please run `uvicorn app.main:app --port <port>` locally and curl it before relying on socket behavior.
- **Valid non-start events return 501 `{"error":"NOT_IMPLEMENTED"}`** after passing validation and session/account lookup. They are not real decisions; ordering, ACKs for non-money events, rules, facts and the ledger are Phases 3–6. 501 is not a contract status and must not ship.
- Session state is in memory only (SQLite is Phase 3). A restart loses sessions.
- Judgment calls not stated in the spec: SESSION_START with seq ≠ 1 → `INVALID_FIELD`; `hold_capacity_per_hour` and `gap_timeout_ms` must be ≥ 0; rule JSON shape is checked loosely (id, integer priority, boolean enabled, text, default decision in APPROVE/HOLD/DECLINE) though the spec says grader rulesets are always well-formed. Account/customer ownership, `ts` ordering, `received_at >= ts`, `night_start <= ts` and ANALYST_VERDICT `ref_seq` are not checked.
- A second SESSION_START for an existing session with a different payload is 409 here; Phase 3 should keep that behavior consistent with the replay cache.
- Multi-match policy, participant guidelines and the submission form remain unconfirmed (Phase 1 items). Nothing deployed.

## Run

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of Phase 2. Phase 3 (ordering and replay) starts only on the leader's instruction.
