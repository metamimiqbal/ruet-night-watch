# Rule compilation and evaluation

Implementation: [app/rules.py](../app/rules.py), wired into `SESSION_START` and `RULES_UPDATE` in [app/coordinator.py](../app/coordinator.py) and persisted in [app/store.py](../app/store.py).

## Translating spoken rules

1. **Protect literals and phrases (`_protect`)**: double-quoted strings (exact case, spacing, punctuation, Bangla), parenthetical kind lists, empty-list/empty-group clauses, value lists (`one of`, `none of`, `contains any of ... ignoring case`), and comma-delimited inclusion phrases (`including this event`) are captured before splitting on connectors.
2. **Extract outcome (`_split_outcome`)**: locates the decision (`approve`, `hold`, `decline`), fraud reason (or `no fraud reason` → `NONE`), optional `freeze the account` (only on `DECLINE`), and stop flag (`don't check any further rules` vs `keep checking the rest`). Outcome-first, outcome-last, and two-sentence phrasings are all stripped cleanly to leave the condition text.
3. **Parse structure (`_Parser`)**: parses `it is not the case that ...` (`not`), `both ... and ...` (`all`), `either ... or ...` (`any`), spoken colon lists (`all of these:`, `any one of these:`, `three things:`), and flat `and`/`or` chains up to 5 levels deep.
4. **Map leaves (`interpret_leaf`)**: maps each clause to one keyword from Rule Language §2 (`event.*`, built-ins, or `f.*` with supported windows), operator (`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any`, `is_missing`), and strictly typed JSON value. Anything not defined in the §2 keyword table (or using an unsupported window) compiles to an `unknown:*` fact that always reads as missing.

## Evaluating conditions and rule order

- **Strict types & missing values**: booleans, integers, and strings never coerce across types (`True != 1`, `7000 != "7000"`). Any missing/null fact or type mismatch makes every operator except `is_missing` return `False` (including `neq` and `not_in`); a surrounding `not` flips that `False` to `True`. Empty string `""` is present. `contains_any` normalizes both sides to Unicode NFC and lowercase.
- **Ordering & stop**: enabled rules run in ascending `priority`, then ascending `id` by code-point order. Disabled rules are skipped completely and excluded from `referenced_facts`. A matching rule with `stop: true` halts evaluation; a non-matching stop rule has no effect. `referenced_facts` still collects built-ins and features from every enabled rule, including rules after a stop.
- **422 failure handling (§1.8)**: compilation runs outside the SQLite write transaction. On `CompileError`, `SESSION_START` commits `422 {"error":"COMPILATION_FAILED"}` at `seq=1` while keeping `accounts` and the supplied `default` with no active rules; `RULES_UPDATE` commits `422` at its `seq` while preserving the previous live ruleset. Both replay the exact `422` on duplicate delivery and across restarts.
- **Provisional multi-match policy**: isolated in `app/rules.py::resolve_matches` (`DECLINE > HOLD > APPROVE`; reasons deduplicated in first-seen evaluation order, dropping `NONE` when combined with a fraud reason). Update only that function if an organizer ruling differs; `tests/test_rules.py::TestMultiMatchPolicy` pins the current behavior.
