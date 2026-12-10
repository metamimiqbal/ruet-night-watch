# Testing and Verification Evidence

All tests below were run in-process against the FastAPI/Starlette HTTP boundary (`TestClient` and `httpx.AsyncClient` with `ASGITransport`) backed by SQLite WAL storage. Live-socket testing against a deployed HTTPS host remains for Phase 8 once hosting/deployment is authorized.

## Reproducing Night 0 Replay

```sh
# In-process ASGI HTTP replay (with 30 ms ooo wave stagger, seq 4 sent before seq 3)
.venv/bin/python -m scripts.replay_night0

# Against a live local or deployed HTTPS host
.venv/bin/python -m scripts.replay_night0 --base-url https://<host>
```

Observed output (`scripts.replay_night0`):
- `GET /health`: `200 {"status":"ok"}` (`0.70 ms`)
- `seq=1 SESSION_START`: `200 ACK` (`7.57 ms`)
- `seq=2 LOGIN`: `200 ACK` (`0.36 ms`)
- `seq=3 LOGIN` (`wave=ooo`): `200 ACK` (`0.42 ms`)
- `seq=4 SIM_SWAP` (`wave=ooo`, sent 30 ms before `seq=3`): `200 ACK` (`31.73 ms`)
- `seq=5 RULES_UPDATE`: `200 ACK` (`1.21 ms`)
- `seq=6 TRANSFER`: `200 HOLD`, `reason_codes=["ACCOUNT_TAKEOVER"]`, `matched_rules=["R-ATO-03"]`, `actions=[]`, `balance_after=65000`, `facts={"f.mins_since_sim_swap":15,"counterparty.is_new":true,"f.out_count_10m":0,"f.failed_logins_45m":2}`, non-empty `explanation` (`0.60 ms`)
- `seq=7 SESSION_END`: `200 ACK` (`0.32 ms`)

A parameterized Night 0 variant (`tests/test_verification.py::test_night0_replay_client_and_parameterized_variant`) swaps `session_id`, `account_id`, `customer.id`, and raises `amount` to `60000` (with `balance=100000`), verifying `R-ATO-02` `DECLINE` + `FREEZE` without any fixture-specific branch.

## Full Test Suite and 9 Scoring Dimensions

```sh
.venv/bin/python -m pytest -q
```

Result: **180 passed** (`0` failed, `0` skipped) in `11.77 s` (including [tests/test_audit.py](tests/test_audit.py)).

| Dimension | Marks | Test files & verified cases |
| --- | ---: | --- |
| Facts & features | 18 | [tests/test_facts.py](tests/test_facts.py): 1-to-1 inventory cross-check (`8` built-ins, `49` features vs `docs/facts.md`), `[t-W*60, t]` exact bounds, Dhaka midnight calendar/hour, missing grouping keys, current-inclusive vs earlier-only, pre-`RULES_UPDATE` + declined history, `stop`/disabled/`event.*` echo rules. |
| Rule engine | 14 | [tests/test_rules.py](tests/test_rules.py), [tests/test_audit.py](tests/test_audit.py): Night 0 `R-1`/`R-2` trees, §2 published-wording paraphrases, 3-branch `either` & colon-subexpression nesting, outcome-verb disambiguation (`hold:`/`holds`), strict types (`bool != int != str`), NFC lowercase `contains_any`, `(priority, code-point id)` ordering, `stop`, `422` start/update handling, confirmed multi-match winning-decision & `NONE`-omission rules (`TestMultiMatchPolicy`). |
| Concurrency | 12 | [tests/test_verification.py](tests/test_verification.py), [tests/test_delivery.py](tests/test_delivery.py): 30 simultaneous `/decide` requests across 5 sessions with out-of-order arrivals and same-account contention (`balance=1000`, competing `600` withdrawals); exact final balance reconciliation. |
| Out-of-order handling | 12 | [tests/test_delivery.py](tests/test_delivery.py), [tests/test_verification.py](tests/test_verification.py): `4` before `3`, multi-slot skip (`2–4`), non-resetting deadline under continuing stream, `1500 ms` gap expiry, and late copy `4.05 s` after abandonment returning `409 STALE_SEQ`. |
| Consequences (Taka) | 12 | [tests/test_verification.py](tests/test_verification.py): branched night where `HOLD` → `ANALYST_VERDICT` (`FRAUD`) marks `counterparty.confirmed_fraud`, causing follow-up transfer from another account to `DECLINE` + `FREEZE` and subsequent attempt to fail `ACCOUNT_FROZEN` (`40,000` Taka saved). |
| Ledger | 10 | [tests/test_ledger.py](tests/test_ledger.py): incoming credits to frozen accounts, frozen vs funds precedence, `APPROVE`/`HOLD`/`DECLINE` settlement, `INTERNAL` immediate vs `HOLD -> LEGIT`/`FRAUD` credits, Dhaka hourly hold capacity + midnight rollover, repeated/invalid verdicts. |
| Idempotency | 9 | [tests/test_delivery.py](tests/test_delivery.py), [tests/test_verification.py](tests/test_verification.py): in-flight coalescing, client cancel safety, `received_at`-insensitive duplicate replay across `SESSION_START`, pending, completed money, `RULES_UPDATE`, and `SESSION_END`, plus exact historical replay of `HOLD` (`balance_after`, `facts`, `explanation`) and `422` after restart. |
| Validation | 7 | [tests/test_boundary.py](tests/test_boundary.py), [tests/test_audit.py](tests/test_audit.py): all 15 event types, `MALFORMED_JSON`, `MISSING_FIELD` (including `first_seen` absent vs null), `INVALID_FIELD` (including negative customer day/monthly integers and negative opening balances), `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT` (incl. `INTERNAL` dest), `409` mismatch/stale, corrected delivery at same `seq`. |
| Isolation | 6 | [tests/test_verification.py](tests/test_verification.py): overlapping concurrent sessions reusing identical `account_id`, `customer.id`, `device_id`, `counterparty.account_id`, rule IDs, and `seq`s with distinct balances, freezes, and replays. |

## Measured HTTP Timings & Restart Recovery

Measured in-process (`httpx.AsyncClient` + `ASGITransport`, SQLite WAL):
- `GET /health`: `0.51 ms` – `0.70 ms` (limit: `90,000 ms`)
- 10-rule `SESSION_START` compilation + SQLite commit: `8.66 ms`
- 30-request concurrent burst (5 sessions × 6 out-of-order/contended calls): `8.26 ms` max individual `/decide`, `9.32 ms` total wall time
- **Slowest observed `/decide` response (`1500 ms` gap wait)**: `1503.07 ms` (limit: `8,000 ms`)
- **Deployment-topology restart check** (`test_deployment_storage_restart_and_worst_case_latency`): configured `NIGHT_WATCH_DB` in a simulated `/var/data` mount, committed `HOLD`, skipped slot (`1500 ms`), and `422`, closed `SessionManager`, recreated `create_app()` against the same DB file, verified `GET /health`, exact `200`/`422` replays, `409 STALE_SEQ` for the skipped slot, and resumed live ledger verdicts (`HOLD -> FRAUD` refunding to `20000`).

## Remaining Uncovered Cases & Risks

- **No live TCP/TLS socket test in this sandbox** (sandbox blocks local port HTTP; external HTTPS latency, Render cold-start timing, and TLS termination will be verified during Phase 8 deployment).
- **Repeated-reason deduplication detail** within winning-decision rules (repeated identical non-`NONE` codes) remains provisional (`app/rules.py::resolve_matches`); strictest decision (`DECLINE > HOLD > APPROVE`), winning-decision reason filtering, omitting `NONE` when paired with other reasons, and `received_at`-insensitive duplicate replay are confirmed by the organizer.
