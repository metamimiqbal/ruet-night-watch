# Team work and acceptance

## Current Sprint

Phase 2 (API boundary) is at review; Phase 3 awaits the leader. Suggested team assignments below give each area a point of contact until the team confirms availability. Tamim owns integration and the final form.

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
- [ ] Review Phase 2 with the leader. Begin Phase 3 only on instruction.
