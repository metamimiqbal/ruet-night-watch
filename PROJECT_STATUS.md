# Phase 4 review handoff

**State:** Phase 4 (deterministic spoken-rule compiler, typed condition evaluator, `SESSION_START`/`RULES_UPDATE` compilation and 422 handling) is implemented and awaiting team review. Phase 5 (facts and history computation) has not started. Do not begin it until the leader asks.

## What works (verified)

- **Rule compiler & evaluator** ([app/rules.py](app/rules.py)):
  - Deterministic local compilation of spoken English into typed condition trees (`all`, `any`, `not`, leaf `{fact, op, value}`), outcomes (`decision`, `reason`, `freeze`), and `stop` flag. No network calls and no extra fraud heuristics.
  - Matches both Night 0 phrasings (`R-1` at seq 1 and `R-2` at seq 5) against the published condition trees in Rule Language §1.7, and evaluates Night 0 seq 6 to `HOLD` / `ACCOUNT_TAKEOVER` / `["R-ATO-03"]`.
  - Handles outcome-first/last phrasing, nested groups up to 5 levels, all 10 operators (`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any`, `is_missing`), quoted open values (preserving case, spacing, punctuation, empty string, and Bangla), NFC + lowercase substring matching, strict JSON types (`bool != int != str`), large integers, empty lists/groups, unknown facts/windows as missing, ascending `(priority, code-point id)` order, disabled rule exclusion, and `stop` behavior.
  - `referenced_facts(compiled)` returns the union of built-ins and features read by all enabled rules (including rules after a stop; excluding `event.*`, unknown facts, and disabled-only facts).
- **Session integration** ([app/coordinator.py](app/coordinator.py), [app/store.py](app/store.py)):
  - Compilation runs outside the SQLite write transaction.
  - `SESSION_START` installs compiled rules into SQLite `sessions.rules_json`. On `CompileError`, it consumes `seq=1`, returns `422 {"error":"COMPILATION_FAILED"}`, preserves `accounts` and the supplied `default` with no active rules, and replays the exact `422` on retry and across restarts.
  - `RULES_UPDATE` atomically replaces the live ruleset on success (`200 ACK`). On `CompileError`, it consumes its `seq`, returns/replays `422`, and keeps the previous ruleset in force.
- **Provisional multi-match policy**: no organizer ruling was available locally or via Discord. The provisional policy (strongest decision `DECLINE > HOLD > APPROVE`; reasons deduplicated in first-seen order dropping `NONE` when paired with a fraud reason) is isolated in `app/rules.py::resolve_matches` and pinned by `tests/test_rules.py::TestMultiMatchPolicy`.

## Commands run

| Command | Result |
| --- | --- |
| `.venv/bin/python -m pytest -v` | 131 passed (`tests/test_boundary.py` 106 + `tests/test_delivery.py` 14 + `tests/test_rules.py` 11) |

## Limitations and remaining risks

- **Money events and `ANALYST_VERDICT` still return 501 `NOT_IMPLEMENTED`** until Phases 5–6 implement feature computation from session history and the bank decision/ledger pipeline.
- **Multi-match ruling still unconfirmed** (Phase 1 open item). If the organizer Discord specifies first-match, last-match, or un-deduplicated reasons, update `app/rules.py::resolve_matches` and `TestMultiMatchPolicy`.
- **Natural-language paraphrase surface**: while tested on Night 0 and unfamiliar paraphrases across §2 keywords, unusual phrasing combinations on hidden nights could still expose edge cases; add any newly observed phrasing patterns to `tests/test_rules.py`.
- **No live-socket uvicorn run in this sandbox** (port restrictions from Phase 2); run `.venv/bin/uvicorn app.main:app --port 8000 --workers 1` locally to confirm socket behavior.

## Run

```sh
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m pytest -q
```

**Next authorized action:** team review of Phase 4. Phase 5 (facts and historical features) starts only on the leader's instruction.
