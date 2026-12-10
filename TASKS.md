# Team work and acceptance

## Current Sprint

Phase 6 (bank ledger, holds, freezes, hourly capacity, and analyst verdicts) is at review; Phase 7 awaits the leader. Suggested team assignments below give each area a point of contact until the team confirms availability. Tamim owns integration and the final form.

| Owner | Area | Acceptance evidence in later phases |
| --- | --- | --- |
| Akib Swalehin Ayded | API and delivery | Exact endpoint/error matrix, out-of-order completion, cache replay, session isolation |
| Md. Ridowan Ahmed | Rules and facts | Typed rule trees, priority and stop order, complete keyword/window inventory |
| Md. Nura Nafiz Rahman | Ledger and tests | Reconciled balances, hold capacity, verdicts, Night 0 and concurrent withdrawals |
| Tamim Iqbal | Integration and release | Public health, measured deadlines, deployed SHA, video, submission and freeze |

- [x] Map all event types, successful response fields and graded errors to proposed checks in [the contract](docs/api.md).
- [x] Describe session ownership, atomic settlement, restart behavior and host requirements in [the architecture](ARCHITECTURE.md).
- [ ] Leader to confirm team assignments and hosting access/budget.
- [ ] Leader to check Discord for the participant guidelines, submission form and cited ruling on multi-match outcomes/repeated reasons. See the discriminating tests in the architecture.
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
- [ ] Review Phase 6 with the leader. Begin Phase 7 only on instruction.
