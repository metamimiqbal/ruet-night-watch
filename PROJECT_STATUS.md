# Phase 5 review handoff

**State:** Phase 5 (full built-in and historical feature inventory, `FactResolver`, SQLite history loading, and `facts` echo matching Rule Language §2) is implemented and awaiting team review. Phase 6 (bank ledger, holds, freezes, and analyst verdicts) has not started. Do not begin it until the leader asks.

## What works (verified)

- **Complete keyword inventory** ([docs/facts.md](docs/facts.md)): Documents all 8 built-in facts and all 49 concrete historical features (with `{N}` windows expanded), including grouping keys, qualifying event types, filters, window inclusion, current-event inclusion, and empty results.
- **Fact & feature resolver** ([app/facts.py](app/facts.py)):
  - Declarative `FEATURE_SPECS` matching `docs/facts.md` and `rules.FEATURES` 1-to-1 (49/49 features + 8/8 built-ins + 36/36 `event.*` fields).
  - Exact inclusive event-time windows `[t - W*60, t]` using integer epoch seconds; floored integer whole minutes for `mins_since_*`; Dhaka (`+06:00`) hour and calendar date for `txn.hour` and `counterparty.first_seen_days`; integer floor division with `max(1, avg_monthly_out)` for `txn.amount_pct_of_monthly_avg`.
  - Missing current grouping keys return `MISSING` (`null` in `facts`), distinct from `0`. Type-aware distinct counting (`"1"` vs `1` vs `True`). Latest-earlier lookups (`f.last_memo`, `f.last_out_memo`, `f.last_reset_method`, `f.new_device`) return `MISSING` when the latest qualifying event lacks that field.
  - Derives `counterparty.confirmed_fraud` across senders from earlier `ANALYST_VERDICT` (`FRAUD`) events referencing earlier `TRANSFER`s.
  - `evaluate_with_facts(...)` runs `rules.evaluate` and materializes `facts` for every built-in/feature referenced by any enabled rule (including rules after a `stop`), mapping `MISSING` to `null` and excluding `event.*`, disabled-only facts, and unknown facts.
- **SQLite history** ([app/store.py](app/store.py)): `store.load_history` returns all committed session events in `seq` order, preserving pre-`RULES_UPDATE` events and declined transactions while excluding `400` invalid requests, duplicate deliveries, and skipped slots.
- **Night 0 seq 6 verified against SQLite history:** replaying Night 0 seqs 1–5 through HTTP into SQLite and calling `evaluate_with_facts` on seq 6 reproduces the exact expected `facts` (`f.mins_since_sim_swap=15`, `counterparty.is_new=true`, `f.out_count_10m=0`, `f.failed_logins_45m=2`), `HOLD`, `ACCOUNT_TAKEOVER`, and `["R-ATO-03"]`.

## Commands run

| Command | Result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 141 passed (`tests/test_boundary.py` 106 + `tests/test_delivery.py` 14 + `tests/test_rules.py` 11 + `tests/test_facts.py` 10) |

## Limitations and remaining risks

- **Money events and `ANALYST_VERDICT` still return `501 NOT_IMPLEMENTED`** at the HTTP boundary until Phase 6 wires `evaluate_with_facts` into the §10.2 decision pipeline and ledger settlement.
- **Phase 1 open items remain:** multi-match outcome/reason confirmation from organizer Discord (provisional policy isolated in `app/rules.py::resolve_matches`), participant guidelines, and submission form access.
- **No live-socket uvicorn run in this sandbox** (port restrictions from Phase 2); run `.venv/bin/uvicorn app.main:app --port 8000 --workers 1` locally to confirm socket behavior.

## Run

```sh
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of Phase 5. Phase 6 (bank ledger, holds, freezes, and analyst verdicts) starts only on the leader's instruction.
