# Phase 6 review handoff

**State:** Phase 6 (§10 bank decision pipeline, ledger settlement, holds, freezes, hourly capacity, and analyst verdicts) is implemented for all 15 event types and awaiting team review. Phase 7 (end-to-end grader verification, timing benchmarks, and adversarial replay) has not started. Do not begin it until the leader asks.

## What works (verified)

- **All 15 event types are now implemented** — zero `501 NOT_IMPLEMENTED` responses remain.
- **Decision pipeline in §10.2 order** ([app/ledger.py](app/ledger.py)):
  1. Incoming money (`SALARY_CREDIT`, `REMITTANCE_IN`) credits immediately (even into a frozen account), bypasses rules, and returns `APPROVE`, `["NONE"]`, `balance_after`, and `explanation`.
  2. Frozen source account declines with `ACCOUNT_FROZEN` before checking funds or rules.
  3. Insufficient available funds (`balance < amount`) declines with `INSUFFICIENT_FUNDS`.
  4. Live ruleset + `facts` evaluation via `facts.evaluate_with_facts`.
  5. Dhaka local `YYYY-MM-DDTHH` hold capacity (`hold_capacity_per_hour`) overrides `HOLD` to `APPROVE` with `["HOLD_CAPACITY_EXCEEDED"]` while preserving `matched_rules`; consumed hold capacity is never returned on resolution.
  6. Freezing `DECLINE` rules set `actions = [{"type": "FREEZE", "account_id": ...}]` and persist `accounts.frozen = 1`.
  7. `APPROVE` debits sender (and immediately credits `INTERNAL` recipient); `HOLD` reserves sender balance in `holds` without crediting internal recipient; `DECLINE` changes no balance. Every money event returns `balance_after` and a faithful `explanation`, and commits atomically with `deliveries`, `events`, and `next_seq`.
- **`ANALYST_VERDICT` (§10.4)**: resolves open `HOLD`s once (`FRAUD` refunds sender; `LEGIT` captures debit and credits `INTERNAL` recipient). Missing, future, skipped, non-money, non-hold, and repeated verdicts have zero balance effect. A `FRAUD` verdict on any processed `TRANSFER` (approved, held, or declined) marks `counterparty.confirmed_fraud` for all senders in the session.
- **Full Night 0 HTTP replay passes**: all 7 deliveries (including concurrent `4` before `3`, `RULES_UPDATE` at seq 5, seq 6 `HOLD` with `balance_after=65000` and exact 4 `facts`, `SESSION_END` at seq 7, and duplicate replay after `SESSION_END`).

## Commands run

| Command | Result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 149 passed (`tests/test_boundary.py` 106 + `tests/test_delivery.py` 14 + `tests/test_rules.py` 11 + `tests/test_facts.py` 10 + `tests/test_ledger.py` 8) |

## Limitations and remaining risks

- **Phase 1 open items remain:** multi-match outcome/reason ruling from organizer Discord (provisional policy isolated in `app/rules.py::resolve_matches`), participant guidelines, and submission form access.
- **No live-socket uvicorn run in this sandbox** (port restrictions from Phase 2); run `.venv/bin/uvicorn app.main:app --port 8000 --workers 1` locally to confirm socket behavior.
- **High-concurrency burst & latency benchmarks (`~30` simultaneous requests, restart replay with live ledger, worst-case timing under 8 s)** are Phase 7 (`TESTING.md`).

## Run

```sh
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of Phase 6. Phase 7 (grader verification and timing benchmarks) starts only on the leader's instruction.
