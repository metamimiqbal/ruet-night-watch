# Phase 8 (README) review handoff

**State:** Root [README.md](README.md) for the hackathon submission is written and verified against the codebase and test results, awaiting team review. Public HTTPS deployment, live-socket external verification, explanation video recording/link, and form submission remain pending leader instruction and deployment authorization.

## What works (verified)

- **Night 0 HTTP replay client** ([scripts/replay_night0.py](scripts/replay_night0.py)): Reads `waves` metadata separately from event payloads, sends `seq 4` before `seq 3` concurrently, checks `GET /health` and all 7 deliveries (`status`, `decision`, ordered `reason_codes`/`matched_rules`/`actions`, `balance_after`, strict-typed `facts`, and `explanation` presence), and reports measured HTTP times.
- **9 scoring dimensions & adversarial suite** ([tests/test_verification.py](tests/test_verification.py) + existing suites):
  - Night 0 replay + unbranched variant (`amount=60000` triggering `R-ATO-02` `DECLINE` + `FREEZE` under fresh IDs).
  - 30 simultaneous `/decide` requests across 5 sessions with out-of-order arrivals and same-account contention.
  - `1500 ms` gap timeout expiry + late copy `4.05 s` after abandonment (`409 STALE_SEQ`).
  - Branched consequences night (`HOLD` → `ANALYST_VERDICT FRAUD` → `counterparty.confirmed_fraud` → `DECLINE` + `FREEZE` → `ACCOUNT_FROZEN`, `40,000` Taka saved).
  - Full isolation across concurrent sessions reusing identical account, customer, device, payee, rule IDs, and `seq`s, plus idempotent replay after `RULES_UPDATE`, `ANALYST_VERDICT`, `SESSION_END`, and restart.
  - Persistent-storage restart check via `NIGHT_WATCH_DB` (preserving `200` `HOLD` replay, `422` replay, `409 STALE_SEQ`, and resuming live hold refunds).
- **Slowest observed `/decide` timing**: `1503.07 ms` (1500 ms gap wait), well inside the `8,000 ms` limit; 10-rule compilation `8.66 ms`; 30-request burst max `8.26 ms`; `GET /health` `0.51–0.70 ms`.

## Commands run

| Command | Result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 180 passed (`0` failed, `0` skipped; `11.77 s`) |
| `.venv/bin/python -m scripts.replay_night0` | `Night P-03 OK \| health=0.70 ms \| max_decide=31.73 ms` |
| Latency benchmark script (`TESTING.md`) | `health=0.51ms 10rule_start=8.66ms burst30_max=8.26ms gap1500=1503.07ms` |

## Limitations and remaining risks

- **No live TCP/HTTPS socket verification yet:** all Phase 7 HTTP checks ran in-process via `TestClient` / `httpx.ASGITransport` because the sandbox restricts local HTTP ports. External HTTPS health (`< 90 s`), Render cold start, persistent disk `/var/data`, and external `scripts.replay_night0 --base-url <url>` must be verified in Phase 8 upon deployment authorization.
- **Organizer clarification applied:** strictest multi-match decision (`DECLINE > HOLD > APPROVE`), `reason_codes` filtered to matched rules with the winning decision (keeping all `matched_rules` in evaluation order), omitting `NONE` when multiple winning reasons exist (returning `["NONE"]` if sole reason), and duplicate replay ignoring top-level `received_at` across `SESSION_START`, pending, completed, post-`RULES_UPDATE`, and post-`SESSION_END` deliveries. Only repeated non-`NONE` reason deduplication among winning-decision rules remains provisional (`app/rules.py::resolve_matches`). Participant guidelines and submission form access remain leader items.

## Phase 8 — README documentation check

- **Deliverable:** [README.md](README.md) (overview, `GET /health` & `POST /decide` endpoints, verified Night 0 `S-014` `seq 6` JSON decision, plain-language summary of validation/delivery/rules/facts/ledger, setup & run commands, tracked-doc links, AI coding assistant disclosure, and known limitations).
- **Link & git-tracking audit:** Python check verified all `21` relative markdown links in `README.md` exist on disk and are tracked by git (zero links to gitignored `problem_set/` or `agentic-system/`).
- **Command checks run after writing `README.md`:**
  - `.venv/bin/uvicorn --version` → `Running uvicorn 0.56.0 with CPython 3.14.5 on Darwin`
  - `.venv/bin/python -c "import uvicorn; from app.main import app; assert app is not None; print('ASGI entry point OK')"` → `ASGI entry point OK`
  - `.venv/bin/pip check` → `No broken requirements found.`
  - `.venv/bin/python -m pytest -q` → `180 passed, 1 warning in 11.77s`
- **Final pre-lock audit fixes applied:** resolved spoken-rule compiler edge cases found by independent §1/§2 probes (`hold:`/`holds` verb disambiguation, comma-delimited `"where the current event also counts if it qualifies"`, `"city or district"` noun-phrase protection, leading `"where this event was made"`, `"success equals/is false"` login filters, non-adjacent `"minutes ... from/since"`, `"first-paid date is missing or null"` in `f.out_new_sum_90m`, `event.type` phrasing precedence, 3-branch `either A, B, or C`, and colon-grouped sub-expressions `either all of these: ... or ...` / `any one of these: ...; and ...`) plus `minimum=0` validation on `account_age_days`, `last_active_days`, `avg_monthly_out`, and opening `accounts[].balance` ([tests/test_audit.py](tests/test_audit.py)).
  - `.venv/bin/python -m scripts.replay_night0` → `Night P-03 OK | health=0.68 ms | max_decide=31.74 ms`
- **Still pending (not started):** live-socket uvicorn / external HTTPS URL check (`--base-url`), persistent-disk Render deployment, explanation video link, and organizer form submission.

## Run

```sh
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m scripts.replay_night0
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of [README.md](README.md). Remaining Phase 8 items (explanation video, authorized public HTTPS deployment, external URL verification, README URL/video update, form submission, and visibility freeze) await leader instruction.
