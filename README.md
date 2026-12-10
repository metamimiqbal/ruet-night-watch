# Night Watch — RUET CSE Fest 2K27 (Mission 01)

Night Watch is a synchronous HTTP fraud-decision and bank-ledger API for simulated banking nights. Given concurrent, out-of-order, and retried streams of banking events across isolated sessions, the service reconstructs each session's exact sequence, compiles spoken-English fraud policies deterministically, computes historical facts from session history, and settles balances, holds, freezes, and analyst verdicts atomically.

> **Release status:** Implementation, final pre-lock audit, and local in-process verification (`180` pytest checks + Night 0 ASGI replay) are complete. Public HTTPS deployment URL, external live-socket verification, and the explanation video link will be added in a later release update before submission lock.

## API Overview

The service exposes two JSON endpoints ([docs/api.md](docs/api.md)):

| Method & Path | Purpose | Success / Error Codes |
| --- | --- | --- |
| `GET /health` | Liveness check | `200 {"status":"ok"}` |
| `POST /decide` | Validate, order, evaluate, and settle one event across all 15 event types | `200` decision/ACK, `400` validation/lookup error, `409` `PAYLOAD_MISMATCH` / `STALE_SEQ`, `422` `COMPILATION_FAILED` |

### Real Night 0 Decision (`S-014`, `seq 6`)

In Night 0 (`P-03`), `seq 1` starts the night with account `A-113` (`80000` Taka) and rule `R-ATO-02`. After a failed login (`seq 2`), an out-of-order wave sends `seq 4` (`SIM_SWAP`) before `seq 3` (second failed `LOGIN`); `seq 4` waits until `seq 3` arrives and commits. `seq 5` (`RULES_UPDATE`) replaces the ruleset with `R-ATO-02` and `R-ATO-03`. When `seq 6` (`TRANSFER` of `15000` Taka to new payee `X-771`) arrives, the service evaluates `R-ATO-02` and `R-ATO-03` against full pre-update history and returns:

```json
{
  "decision": "HOLD",
  "reason_codes": [
    "ACCOUNT_TAKEOVER"
  ],
  "matched_rules": [
    "R-ATO-03"
  ],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "counterparty.is_new": true,
    "f.failed_logins_45m": 2,
    "f.mins_since_sim_swap": 15,
    "f.out_count_10m": 0
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: counterparty.is_new=true, f.failed_logins_45m=2, f.mins_since_sim_swap=15, f.out_count_10m=0; balance_after=65000."
}
```

## Architecture and Design

The service runs as a single Python / FastAPI / Uvicorn async worker (`--workers 1`) backed by WAL-mode SQLite (`NIGHT_WATCH_DB`, default `night_watch.db`). Blocking database transactions run on a dedicated single-writer thread off the event loop, while each active session owns an isolated coordinator ([app/main.py](app/main.py)).

1. **Strict boundary validation** ([app/validation.py](app/validation.py)): Parses raw request bytes without framework-default 422 leakage, enforces strict JSON types (`bool != int`, `5.0 != 5`, positive integer Taka, whole-second `+06:00` timestamps, absent vs. explicit `null` `counterparty.first_seen`), ignores unlisted fields, and rejects invalid requests (`400`) without consuming any sequence slot.
2. **Per-session ordering, gap deadlines, and replay** ([app/coordinator.py](app/coordinator.py), [app/store.py](app/store.py), [docs/delivery.md](docs/delivery.md)): Higher `seq` arrivals buffer in memory and release the coordinator lock while waiting on an `asyncio.Event`. The earliest missing slot starts a non-resetting monotonic timer (`config.gap_timeout_ms`, `1500` ms); on expiry, missing ranges persist to `skipped_ranges` so late copies return `409 STALE_SEQ`. Identical in-flight retries (ignoring top-level `received_at`) coalesce onto one execution; committed deliveries (`200` and `422`) persist alongside state transitions in one `BEGIN IMMEDIATE ... COMMIT` transaction and replay verbatim across rule updates, verdicts, `SESSION_END`, and restarts. Changed payloads (any field other than `received_at`) at a known `seq` return `409 PAYLOAD_MISMATCH`.
3. **Deterministic spoken-rule compiler and evaluator** ([app/rules.py](app/rules.py), [docs/rules.md](docs/rules.md)): Compiles English rules locally with zero external or LLM calls into typed `all`/`any`/`not`/leaf trees (up to 5 nesting levels), supporting all 10 operators, exact quoted/Bangla strings, Unicode NFC + lowercase `contains_any`, strict JSON types, unknown facts/windows as missing, ascending `(priority, code-point id)` order, disabled-rule skipping, `stop` flags, and strictest-decision multi-match resolution (`DECLINE > HOLD > APPROVE`, `reason_codes` from winning-decision matches only, `matched_rules` across all matched rules). Compilation runs outside SQLite transactions; failed `SESSION_START` retains accounts and `default` (`rules: []`) while replaying `422`, and failed `RULES_UPDATE` keeps the prior live ruleset while replaying `422`. No ad-hoc fraud heuristics are added beyond the published rules.
4. **Complete facts and history inventory** ([app/facts.py](app/facts.py), [docs/facts.md](docs/facts.md)): Resolves all 36 `event.*` fields, 8 built-in facts, and 49 concrete historical features from every earlier committed event in the session (including pre-`RULES_UPDATE` and declined events; excluding `400`s, duplicates, and skipped slots). Uses inclusive `[t - W*60, t]` integer-second windows, floored whole minutes, Dhaka (`+06:00`) clock hour and calendar days, integer floor division with `max(1, avg_monthly_out)`, `null` for missing grouping keys, and echoes only built-ins and features read by any enabled rule (including rules after a `stop`, excluding `event.*` and disabled-only dependencies).
5. **Bank ledger and analyst verdicts** ([app/ledger.py](app/ledger.py), [docs/ledger.md](docs/ledger.md)): Executes the §10.2 decision pipeline atomically in order: incoming credit (`SALARY_CREDIT`/`REMITTANCE_IN`, even to frozen accounts) → frozen source (`ACCOUNT_FROZEN`) → insufficient funds (`INSUFFICIENT_FUNDS`) → live rules → Dhaka `YYYY-MM-DDTHH` hourly hold capacity (`HOLD_CAPACITY_EXCEEDED`, never restored on resolution) → `FREEZE` action on freezing `DECLINE` → balance settlement (immediate `INTERNAL` credit on `APPROVE`; reserved hold without recipient credit on `HOLD`). `ANALYST_VERDICT` resolves open holds at most once (`FRAUD` refunds sender; `LEGIT` captures debit and credits `INTERNAL` recipient) and marks `counterparty.confirmed_fraud` across senders for any processed `TRANSFER` receiving `FRAUD`.

## Local Setup, Run, and Verification

Requires Python 3.12+ (tested on Python 3.14.5) and dependencies from [requirements.txt](requirements.txt).

```sh
# 1. Create virtual environment and install pinned dependencies
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. Run the full verification suite (180 checks across all 9 scoring dimensions)
.venv/bin/python -m pytest -q

# 3. Replay Night 0 in-process over ASGI HTTP (seq 4 sent 30 ms before seq 3)
.venv/bin/python -m scripts.replay_night0

# 4. Run the local HTTP server (single worker required for per-session coordination)
NIGHT_WATCH_DB=night_watch.db .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1

# 5. Replay Night 0 against a running local or deployed server
.venv/bin/python -m scripts.replay_night0 --base-url http://127.0.0.1:8000
```

Verified local results (in-process `TestClient` / `httpx.ASGITransport` with SQLite WAL):
- `.venv/bin/python -m pytest -q`: **180 passed** (`0` failed, `0` skipped) covering validation, delivery ordering, rule compilation/evaluation, all 57 non-event facts, ledger settlement, 30-request concurrency burst, `1500 ms` gap expiry + `4.05 s` late `STALE_SEQ`, session isolation, and `NIGHT_WATCH_DB` restart recovery.
- `.venv/bin/python -m scripts.replay_night0`: **Night P-03 OK** across all 7 deliveries (`GET /health` `< 1 ms`, `seq 4` waking on `seq 3` in `~32 ms`, `seq 6` `HOLD` with `balance_after=65000` and all 4 expected `facts`).
- Slowest measured `/decide` call (including a full `1500 ms` gap wait): `1503.07 ms` (within the `8,000 ms` per-request limit). See [TESTING.md](TESTING.md) for full timings and per-dimension coverage.
- Note: live-socket replay (`--base-url`) is intended for a local host or deployed server outside the restricted build sandbox.

## Documentation Map

- [PRODUCT.md](PRODUCT.md) — Grader scope, nine scoring dimensions, and release window
- [ARCHITECTURE.md](ARCHITECTURE.md) — Pipeline flow, SQLite recovery model, and hosting topology
- [TESTING.md](TESTING.md) — Night 0 replay instructions, 9-dimension coverage matrix, and measured latencies
- [docs/api.md](docs/api.md) — Wire schema for all 15 event types and exact `400`/`409`/`422` error contract
- [docs/delivery.md](docs/delivery.md) — Walkthrough of out-of-order waves, in-flight duplicates, and expired gaps
- [docs/rules.md](docs/rules.md) — Spoken-rule compiler stages, operator typing, and `422` failure semantics
- [docs/facts.md](docs/facts.md) — Complete inventory of all 8 built-in facts and 49 historical features
- [docs/ledger.md](docs/ledger.md) — Money settlement order, holds, hourly capacity, freezes, and analyst verdicts
- [PROJECT_STATUS.md](PROJECT_STATUS.md) & [TASKS.md](TASKS.md) — Phase handoff log and team ownership
- [SECURITY.md](SECURITY.md) — Security boundaries and operational handling

## AI Coding Assistant Disclosure

Per contest rules:
- **Assistants used:** Google Antigravity (using Gemini and Claude models) assisted with phased planning, drafting Python modules, writing tests, and documentation.
- **Runtime behavior:** The Night Watch service itself is **100% deterministic Python** and makes no LLM or external API calls at runtime.
- **Team verification:** Every phase was checked against the official Problem Statement and Rule Language PDFs, validated with `180` automated pytest checks across all 9 scoring dimensions plus [scripts/replay_night0.py](scripts/replay_night0.py) and unfamiliar rule paraphrases, and reviewed via `git diff` prior to each phase commit.

## Known Limitations

- **Deployment, live-socket checks, and storage persistence:** Local HTTP testing in this environment ran in-process via `TestClient` and `httpx.ASGITransport` because the build sandbox restricts local HTTP ports. External HTTPS `/health` readiness, cold-start latency, `--base-url` live replay, and the explanation video remain pending until Phase 8 deployment and submission. On Render Free tier, container restarts wipe ephemeral local disk (`night_watch.db`), losing committed sessions across spins/restarts; retaining SQLite state across restarts requires attaching a persistent disk (e.g. Render Starter `/var/data` with `NIGHT_WATCH_DB=/var/data/night_watch.db`).
- **Single-worker deployment constraint:** Per-session pending queues and monotonic gap timers live in process memory; the service must run with `--workers 1` and a single replica attached to its SQLite volume.
- **Repeated-reason deduplication detail:** Strictest-decision multi-match (`DECLINE > HOLD > APPROVE`), winning-decision `reason_codes` filtering (`matched_rules` keeping all matched rules), and omitting `NONE` when multiple winning reasons exist are confirmed by the organizer; only whether repeated non-`NONE` reasons among winning-decision rules are deduplicated remains unsettled, and is provisionally deduplicated on first occurrence in `app/rules.py::resolve_matches` and pinned by [tests/test_rules.py](tests/test_rules.py) (`TestMultiMatchPolicy`).
- **Natural-language rule surface:** The deterministic rule compiler is verified against Night 0 and tested paraphrases across all §2 keywords, but unforeseen phrasing variants in hidden rulesets remain an inherent parsing risk.
