# Team work and acceptance

## Current Sprint

Phase 7 (Night 0 replay client, 9-dimension verification, restart & timing checks) is at review; Phase 8 awaits leader review and explicit deployment authorization. Suggested team assignments below give each area a point of contact until the team confirms availability. Tamim owns integration and the final form.

| Owner | Area | Acceptance evidence in later phases |
| --- | --- | --- |
| Akib Swalehin Ayded | API and delivery | Exact endpoint/error matrix, out-of-order completion, cache replay, session isolation |
| Md. Ridowan Ahmed | Rules and facts | Typed rule trees, priority and stop order, complete keyword/window inventory |
| Md. Nura Nafiz Rahman | Ledger and tests | Reconciled balances, hold capacity, verdicts, Night 0 and concurrent withdrawals |
| Tamim Iqbal | Integration and release | Public health, measured deadlines, deployed SHA, video, submission and freeze |

- [x] Map all event types, successful response fields and graded errors to proposed checks in [the contract](docs/api.md).
- [x] Describe session ownership, atomic settlement, restart behavior and host requirements in [the architecture](ARCHITECTURE.md).
- [ ] Leader to confirm team assignments and hosting access/budget.
- [x] Organizer confirmed multi-match decision priority (`DECLINE > HOLD > APPROVE`), winning-decision `reason_codes` filtering (`matched_rules` keeps all matched rules), and `received_at`-insensitive duplicate detection; applied in `app/rules.py::resolve_matches` and `app/coordinator.py::canonical_json` (only repeated-reason deduplication within the winning decision remains provisional).
- [ ] Leader to confirm participant guidelines and submission form details.
- [x] Phase 1 reviewed; Phase 2 started on instruction.
- [x] Phase 2: `/health`, `/decide` validation for all 15 types, exact 400 codes, first_seen absent vs null, invalid events consume no seq, valid SESSION_START ACK. 106 pytest checks pass in-process.
- [ ] Phase 2 follow-up: run uvicorn locally and curl it (sandbox blocked port 8765).
- [x] Phase 2 reviewed; Phase 3 started on instruction.
- [x] Phase 3: per-session ordering, monotonic gap timer, multi-slot skip/`STALE_SEQ`, pending coalescing, `PAYLOAD_MISMATCH`, atomic SQLite persistence, and restart replay ([docs/delivery.md](docs/delivery.md)). 120 pytest checks pass (`tests/test_boundary.py` + `tests/test_delivery.py` via `ASGITransport`).
- [ ] Phase 3 follow-up: confirm local socket run with `uvicorn app.main:app --port 8000 --workers 1` outside the sandbox.
- [x] Phase 3 reviewed; Phase 4 started on instruction.
- [x] Phase 4: deterministic rule compiler, typed condition evaluator, priority/ID ordering, stop behavior, `SESSION_START`/`RULES_UPDATE` compilation and 422 handling, provisional multi-match policy isolated in `resolve_matches` ([docs/rules.md](docs/rules.md)). 131 pytest checks pass.
- [x] Phase 4 reviewed; Phase 5 started on instruction.
- [x] Phase 5: full keyword inventory ([docs/facts.md](docs/facts.md)), `FactResolver` across all 8 built-ins and 49 features ([app/facts.py](app/facts.py)), `store.load_history` preserving pre-update and declined events, Night 0 seq 6 facts + boundary/missing-key/inclusive tests ([tests/test_facts.py](tests/test_facts.py)). 141 pytest checks pass.
- [x] Phase 5 reviewed; Phase 6 started on instruction.
- [x] Phase 6: full §10 pipeline ([app/ledger.py](app/ledger.py)), durable `holds`/`hourly_hold_usage`/`confirmed_fraud_payees` ([app/store.py](app/store.py)), all 15 event types live ([app/coordinator.py](app/coordinator.py)), [docs/ledger.md](docs/ledger.md), and full Night 0 + ledger/concurrency/verdict tests ([tests/test_ledger.py](tests/test_ledger.py)). 149 pytest checks pass.
- [x] Phase 6 reviewed; Phase 7 started on instruction.
- [x] Phase 7: Night 0 HTTP replay client ([scripts/replay_night0.py](scripts/replay_night0.py)), 9-dimension & `NIGHT_WATCH_DB` restart suite ([tests/test_verification.py](tests/test_verification.py)), measured latencies recorded in [TESTING.md](TESTING.md) (slowest `/decide` `1503.07 ms`, 155 pytest checks pass).
- [ ] Phase 7 follow-up: run `.venv/bin/python -m scripts.replay_night0 --base-url <public_url>` after authorized deployment in Phase 8.
- [ ] Review Phase 7 with the leader. Authorize Phase 8 (deployment & submission) before proceeding.
