# Phase 7 review handoff

**State:** Phase 7 (Night 0 replay client, 9-dimension verification suite, latency measurements, and restart recovery check) is complete and awaiting team review. Phase 8 (deployment, README/video, submission, and visibility/freeze) has not started and requires explicit leader authorization for deployment.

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
| `.venv/bin/python -m pytest -q` | 155 passed (`0` failed, `0` skipped; `11.71 s`) |
| `.venv/bin/python -m scripts.replay_night0` | `Night P-03 OK \| health=0.70 ms \| max_decide=31.73 ms` |
| Latency benchmark script (`TESTING.md`) | `health=0.51ms 10rule_start=8.66ms burst30_max=8.26ms gap1500=1503.07ms` |

## Limitations and remaining risks

- **No live TCP/HTTPS socket verification yet:** all Phase 7 HTTP checks ran in-process via `TestClient` / `httpx.ASGITransport` because the sandbox restricts local HTTP ports. External HTTPS health (`< 90 s`), Render cold start, persistent disk `/var/data`, and external `scripts.replay_night0 --base-url <url>` must be verified in Phase 8 upon deployment authorization.
- **Phase 1 open items remain:** organizer Discord confirmation on multi-match outcome/reason handling (provisional policy isolated in `app/rules.py::resolve_matches`), participant guidelines, and submission form access.

## Run

```sh
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m scripts.replay_night0
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of Phase 7. Phase 8 (README, video, authorized public HTTPS deployment, form submission, and freeze) starts only on the leader's instruction.
