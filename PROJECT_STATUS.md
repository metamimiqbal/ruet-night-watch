# Phase 3 review handoff

**State:** Phase 3 (per-session sequence ordering, gap handling, duplicate coalescing, atomic SQLite persistence, and exact replay) is implemented and awaiting team review. Phase 4 has not started. Do not begin it until the leader asks.

## What works (verified)

- **Durable SQLite store** ([app/store.py](app/store.py)): WAL mode, dedicated single-writer DB thread off the event loop, and explicit `BEGIN IMMEDIATE ... COMMIT/ROLLBACK` transactions across `sessions`, `accounts`, `deliveries`, `skipped_ranges`, and `events`. Default DB path is `NIGHT_WATCH_DB` (or `night_watch.db`).
- **Per-session coordinator** ([app/coordinator.py](app/coordinator.py)):
  - Serializes admission and single-step commits with `_op_lock` while releasing the lock whenever a caller waits on `slot.done`.
  - Out-of-order arrivals (`seq > next_seq`) buffer in `pending`, arm a single monotonic deadline from `config.gap_timeout_ms`, and wake in order as soon as predecessors arrive. Later arrivals never extend an already-armed deadline; partial drains preserve the earliest pending arrival's deadline.
  - On gap expiry, records `(next_seq, min_pending - 1)` in `skipped_ranges` and drains contiguous buffered events. Late arrivals for skipped slots return `409 {"error":"STALE_SEQ"}`.
  - Identical in-flight duplicates coalesce onto the same `PendingSlot` (`asyncio.Event`, resilient to an individual client disconnect/cancel) so the step runs once. Different payloads for pending or committed seqs return `409 {"error":"PAYLOAD_MISMATCH"}`.
  - Committed deliveries replay their exact stored HTTP status and JSON body (including across `RULES_UPDATE`, `SESSION_END`, and process restart).
  - Concurrent sessions stay isolated even when `account_id`, `customer.id`, and `seq` collide.
- **Event handling in Phase 3**: `SESSION_START` and the six pure non-money events (`LOGIN`, `DEVICE_CHANGE`, `SIM_SWAP`, `PASSWORD_RESET`, `BENEFICIARY_ADD`, `SESSION_END`) execute, commit atomically, and return `200 ACK`. Money events, `RULES_UPDATE`, and `ANALYST_VERDICT` enter the ordering queue and return `501 {"error":"NOT_IMPLEMENTED"}` without consuming `seq` until Phases 4–6.

## Commands run

| Command | Result |
| --- | --- |
| `.venv/bin/python -m pytest -v` | 120 passed (`tests/test_boundary.py` 106 + `tests/test_delivery.py` 14 via `TestClient` and `httpx.ASGITransport`) |

Tests in [tests/test_delivery.py](tests/test_delivery.py) cover: `4` before `3` without awaiting `4`, Night 0 wave seqs `1–4`, pending duplicate coalescing and mismatch, completed replay (with custom `balance_after` and `422`) after later state changes and `SESSION_END`, multi-slot gap expiry and `STALE_SEQ`, non-resetting deadline under continuing arrivals, default `1500 ms` gap wait, partial drain remaining deadline, in-flight coalescing during DB execution, client cancellation safety, concurrent isolated sessions + 10-session burst, atomic rollback on failure, concurrent `SESSION_START` serialization, and full restart recovery from SQLite.

## Limitations and remaining risks

- **Money events, `RULES_UPDATE`, and `ANALYST_VERDICT` still return 501 `NOT_IMPLEMENTED`** (uncommitted) until Phases 4–6 implement compilation, facts, and the ledger. Replay of non-ACK `balance_after`/`422` bodies and rollback atomicity were verified using an injected test processor.
- **No live-socket uvicorn run in this sandbox** (port restrictions seen in Phase 2); all Phase 3 HTTP tests ran through `httpx.ASGITransport` / `TestClient` in-process. Run `.venv/bin/uvicorn app.main:app --port 8000 --workers 1` locally to confirm socket behavior.
- **Single-worker assumption:** in-memory coordinator state (`pending`, `gap_timer`) requires `--workers 1` and one service instance as planned in [ARCHITECTURE.md](ARCHITECTURE.md).
- **Phase 1 open items remain:** multi-match outcome/reason confirmation from Discord, participant guidelines, and submission form access.

## Run

```sh
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of Phase 3. Phase 4 (rule compiler and evaluation) starts only on the leader's instruction.
