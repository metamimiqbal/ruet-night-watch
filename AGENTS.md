# Night Watch | RUET CSE Fest 2K27, Mission 01

**Current handoff — Phase 1 is at team review. Read [the handoff](PROJECT_STATUS.md) before starting work. Phase 2 awaits the team leader's instruction.** Work on one requested phase at a time. At its end, show the changed files, the checks actually run, the result, any open issue, and the commit message. Stop there so the team can review and explain the change.

The deliverable is a public HTTPS service that answers a stream of simulated banking events. The automated grader sees two HTTP routes. The section pages below are Markdown pages for the team and its GitHub repository. A teammate should be able to use them to trace one event from request to response and explain why its balance, rules and facts are correct.

## Read first

| Local source | What it settles |
| --- | --- |
| [Problem statement](problem_set/Night_Watch_Problem_Statement.pdf) | §§4–8 for timing, delivery and the wire contract. §§9–12 for the pipeline, scoring and limits. §§13–14 for submission and practice. |
| [Rule language](problem_set/Night_Watch_Rule_Language.pdf) | §§1.1–1.8 define the compiler, operators, wording and failure behavior. §2 is the vocabulary for event fields, built-ins, features and outcomes. |
| [Night 0](problem_set/Night_Watch_Night_0.json) | Seven deliveries with expected status and body, including a concurrent wave, a ruleset replacement and an observable money decision. Use it as a test fixture. |
| [Round announcement](problem_set/hackathonSystem.md) | Repository visibility, submission items, conduct, AI disclosure and the change freeze. |
| [Learning roadmap](problem_set/Hackathon%20Learning%20Roadmap.pdf) | Preparation notes for HTTP, tests, Git and hosting. The released Mission 01 documents govern the actual endpoints, ranking and submission. |
| [Custom agent instructions](agentic-system/AGENTS.md) and [workflow directory](agentic-system/.agents/workflows/) | Apply the discovery, architecture, incremental implementation, verification and release gates to the contest service. |

The statement references a separate *Night Watch Participant Guidelines* document and submission form. Neither is in this folder. In Phase 1 the leader should obtain both from the organizer channel, check for clarifications, and record any difference affecting the plan. The local announcement already gives enough information to plan the service.

## Section pages and workflow gates

Paths are relative to the contest repository. The organizer pack and custom workflow links above refer to local-only materials. Write each page when its phase begins and keep it short enough to use during the round.

| Page | First phase | What the page should let a teammate do |
| --- | --- | --- |
| `PRODUCT.md` | 1 | Identify the grader, two endpoints, nine scoring dimensions, deadlines and submission owner. Covers Gate 1. |
| `ARCHITECTURE.md` | 1 | Follow validation → sequencing → decision → atomic state change → cached reply. Record deployment topology, storage choice, failure cases and unresolved spec questions. Covers Gate 2. |
| `TASKS.md` and `PROJECT_STATUS.md` | 1 | Find the active phase, owner, acceptance checks, last verified commit and next action. Read these and the relevant section page at each handoff. |
| `docs/api.md` | 2 | Look up each event's required fields, nullable exceptions, exact response shape and status/error pair. |
| `docs/delivery.md` | 3 | Walk through two simultaneous requests, a duplicate in flight and an expired gap. Identify when each caller gets its reply. |
| `docs/rules.md` | 4 | Translate a previously unseen paraphrase, evaluate the resulting condition and explain rule ordering. |
| `docs/facts.md` | 5 | Look up every keyword and supported window, including its grouping key, filters, inclusion of the current event and empty result. |
| `docs/ledger.md` | 6 | Trace available balances through a hold, capacity overflow, freeze, internal transfer and analyst verdict. |
| `TESTING.md` | 7 | Reproduce the Night 0 replay and adversarial cases, with expected outputs and measured HTTP times. |
| `README.md`, `PRODUCTION.md` and `CHANGELOG.md` | 8 | Run the service, identify the AI tools used, locate the tested deployment and explain what shipped. |

Gate 3 (visual design) and the browser-specific parts of Gate 5 are inapplicable to this API-only submission. Gate 4 is the implementation sequence in Phases 2–6. Gate 5 uses real HTTP delivery, including concurrent clients. Gate 6 uses the release checklist below. Template setup reports describe the template itself. Use measurements from the contest service as evidence. The custom system keeps independent audits dormant during development and requires explicit authorization for an independent audit and for deployment.

## Proposed architecture

Use Python, FastAPI, one Uvicorn worker and pytest, drawing on the team's preparation. The custom workflow defaults to Flask but gives project requirements precedence. Async handlers let a request for seq 4 wait while seq 3 enters the same process. Use explicit JSON validation so the framework's default 422 body cannot leak into contest errors. Use a local deterministic rule compiler to keep network calls out of the eight-second deadline.

Use one service instance with a coordinator per session. Each coordinator owns its next seq, waiting callers and gap deadline. Store committed session state and responses together on durable storage (proposed SQLite on a persistent volume). Key records by session and seq. Include opening config, active rules, history, balances, reservations, freezes, hourly usage, confirmed payees, skipped slots and original payloads/replies. Keep transactions short. Wait for gaps outside the database transaction and release the session lock while waiting. Restore committed state on restart. Verify the chosen host supports this topology before depending on it. Multiple independent workers with private queues would require a shared coordinator.

## Phase plan

The target times are planning checkpoints for 10 December 2026 in Dhaka (UTC+06). The **22:00 submission lock** is fixed. Protect the release buffer if a phase overruns. See PROJECT_STATUS.md for current progress.

### Phase 0 — Record the plan

**Deliverable:** this root guide. **Exit check:** every supplied problem-set file has an identified purpose, all scoring dimensions have a test owner in the phase plan, and each phase has a reviewable outcome. Suggested planning commit when the contest repository exists: `docs(plan): map Night Watch requirements to delivery phases`.

### Phase 1 — Agree on the contract and release path | target 18:25

Use the custom discovery and architecture workflow. Assign an owner for API/delivery, rules/facts, ledger/tests and release coordination. The leader owns the final form. Create a fresh private contest repository after problem release. Keep the existing nested `agentic-system/.git` and prewritten blueprints outside the submitted source. Use that folder for working instructions. Keep personal preparation materials, credentials and the organizer pack out of the public submission. Do not use a blanket `git add .` from this workspace.

Map every event and graded field to a test. Confirm hosting supports public HTTPS, persistent state, concurrent requests, a configurable port and the evaluation window. Check the organizer channel for the **multi-match policy**. The supplied PDFs give priority order, stop behavior and ordered reasons but leave the winning decision for conflicting continued matches and handling repeated reasons unclear. Night 0 has only one match. Record the organizer's wording and a discriminating test, or record a provisional team interpretation and its risk before implementing that case.

**Exit check:** the team can identify the two routes, state owner, host plan and submission owner. The contract matrix links each unresolved assumption to the affected test.
**Commit:** `docs(spec): define the API contract and session architecture`.

### Phase 2 — Serve the contract and reject invalid deliveries | target 18:45

Plan `GET /health` → HTTP 200 with `{"status":"ok"}` and `POST /decide` → one synchronous JSON response per event. Cover all 15 event types in §7.3. Read the common envelope (`session_id`, `seq`, `type`, `ts`, `received_at`) and each type's required nested fields. Use whole positive Taka, strict JSON types and the specified whole-second +06:00 timestamps. Ignore unlisted fields. Handle absent/null memo and required-but-nullable `counterparty.first_seen`. Treat customer text as data.

| Status | Contract |
| --- | --- |
| 200 | Successful non-money events ACK with `["NONE"]`, empty matched rules and actions. Money events carry decision, ordered reasons and matches, actions, available balance and a faithful explanation. Rule-evaluated events also carry facts. |
| 400 | `{"error":"CODE"}` with `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION` or `UNKNOWN_ACCOUNT`. Include internal destination-account lookup. A 400 consumes no seq and changes no state. |
| 409 | `PAYLOAD_MISMATCH` for a different payload at a known seq, `STALE_SEQ` for a slot already skipped. |
| 422 | `COMPILATION_FAILED` only for a valid start/update the compiler cannot translate. This consumes the seq and the original 422 replays on duplicate delivery. |

**Exit check:** run health, one good start/ACK, raw malformed JSON, non-object JSON, each 400 case, and an invalid-then-corrected delivery at the same seq. Check exact status and body. Once deployment is authorized, exercise health at the intended public host early enough to fix hosting issues.
**Commit:** `feat(api): validate Night Watch deliveries and return contract errors`.

### Phase 3 — Order deliveries and make retries safe | target 19:10

Start a night at seq 1. Buffer higher seqs and complete each HTTP call with its own result. Start a monotonic gap timer when a later valid event exposes a missing slot. At the configured 1500 ms deadline advance past the missing slot(s) to buffered work, record the skips, and wake waiters. A continuing stream of later arrivals must not reset the original deadline. Process business time from `ts`, ordering from `seq` and elapsed waits from the monotonic clock. The `received_at` field has no role in decisions.

Coalesce identical pending deliveries. Compare JSON payloads with type-aware equality. Replay the first committed HTTP status **and body**, including old facts, balance and explanation after a rule change or session end. Commit response, money effect, history and cursor atomically before replying. Store completed sessions long enough to replay their duplicates. Keep sessions independent even when account IDs, rule IDs and seqs coincide.

**Exit check:** send 4 before 3 without awaiting 4, duplicate a pending and a completed delivery, change a known payload, drop a slot then deliver it late, and interleave two nights. Assert each caller's response, progress of the other session, and exactly one state transition for each accepted seq.
**Commit:** `feat(delivery): order session events and replay original responses`.

### Phase 4 — Compile spoken rules and evaluate conditions | target 19:55

Compile `config.rules` on start and atomically replace the entire ruleset on a successful update. Translate phrases by the keyword table. Recognize outcome-first and condition-first wording, paraphrases, digit thresholds, quoted open values, enums, explicit types and groups nested up to five levels. Preserve quoted case, spacing and Bangla. Represent leaves, all/any/not groups, decision, reason, optional freeze and stop explicitly. Unknown fact meanings and unsupported windows yield missing facts. Use the previous rules after a failed update. A failed start still initializes accounts and uses the supplied default with no active rules.

Evaluate enabled rules in ascending priority, then ascending rule ID by code point. Stop only on a matching stop rule. Preserve evaluation order for matched IDs. Use the default decision and reason when none match. Cover `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any` and `is_missing`. Missing/null or incompatible values make ordinary comparisons false, including negative operators. Keep booleans distinct from numbers, support large integers, and normalize both sides to NFC and lowercase for substring matching only.

**Exit check:** compare both Night 0 phrasings against the published condition tree. Exercise outcome placement, equal priorities, stop/continue, disabled rules, empty lists/groups, group negation, missing vs empty string, mixed types and quoted Bangla. Test 422 on start, update and duplicate. Use fresh IDs, values and wording in additional cases.
**Commit:** `feat(rules): compile spoken policies and evaluate typed conditions`.

### Phase 5 — Compute every fact from the correct history | target 20:25

Build the feature inventory directly from Rule Language §2, one row per concrete keyword after expanding only the listed windows. Cover event paths, all eight built-ins and every historical feature. Include counts, sums, distinct values, maxima, latest values and elapsed minutes. Retain every valid processed event once, including declined transactions and events before a rule update. Exclude invalid, skipped and duplicate deliveries. Use inclusive event-time windows and floored elapsed minutes. A missing current grouping key makes the feature missing. Use each row's specified empty result and current-event inclusion.

Compute the union of built-ins and features referenced by **all enabled rules** before evaluation, even for unmatched rules, short-circuited branches and rules after a stop. Return null for missing known values. Exclude raw event paths and disabled-only facts from the echo. Compute account balance before the debit, calendar-day differences in Dhaka and the amount percentage with integer arithmetic and a denominator of at least one.

**Exit check:** cross-check the inventory against every §2 row. Test the exact lower window boundary and one second outside it, missing keys, empty history, denied historical events, same payee across senders, and a feature first used after an update. Compare current-inclusive and earlier-only features on the same event.
**Commit:** `feat(facts): resolve rule facts from complete session history`.

### Phase 6 — Apply the bank's decision pipeline | target 20:55

Apply §10 in this order. (1) Credit salary/remittance even into a frozen account. (2) Decline frozen outgoing accounts with `ACCOUNT_FROZEN`. (3) Decline insufficient available funds with `INSUFFICIENT_FUNDS`. (4) Evaluate the live rules. (5) If hourly hold capacity is exhausted, convert HOLD to APPROVE with `HOLD_CAPACITY_EXCEEDED` and preserve matched IDs. (6) Emit one source-account FREEZE only for a final DECLINE with a matched freezing DECLINE rule. (7) Apply effects and cache the complete reply. Include a human-readable explanation on every money path.

An approval debits the sender and immediately credits an INTERNAL recipient. A hold reserves the amount and consumes one session-wide slot in its Dhaka clock hour. Capacity does not return on resolution. A FRAUD verdict releases the reservation. LEGIT captures it without a second debit and then credits an INTERNAL recipient. A FRAUD verdict on any processed transfer marks the payee as confirmed fraud regardless of the original decision. Repeated verdicts have no additional effect. Missing, future or inapplicable references have no money effect. A freeze lasts to night end.

**Exit check:** reconcile both accounts through approval, HOLD→LEGIT and HOLD→FRAUD. Test exact funds, a frozen account receiving money, an hour boundary, capacity overflow, repeat verdicts and two concurrent withdrawals whose sum exceeds the balance. Verify later decisions use the actual earlier outcome when a payee returns.
**Commit:** `feat(ledger): settle payments, holds, freezes and analyst verdicts`.

### Phase 7 — Verify what the grader will observe | target 21:20

Replay all seven Night 0 deliveries through HTTP in a fresh session. Read wave metadata separately from the event body. Send wave seq 4 then 3 concurrently with at most 100 ms stagger. Compare statuses, enum spelling, ordered arrays, balances and each fact. Check the explanation for presence and fidelity; the grader does not score its wording. At seq 6 expect HOLD, `ACCOUNT_TAKEOVER`, only `R-ATO-03`, no action, and balance **65000**. The four facts are 15 minutes since SIM swap, new payee true, zero outgoing payments in 10 minutes and two failed logins in 45 minutes. All six other deliveries ACK. A different account or threshold must work without any fixture-specific branch.

| Scoring dimension | Marks | Evidence to collect |
| --- | ---: | --- |
| Facts & features | 18 | Phase 5 keyword coverage and pre-update history |
| Rule engine | 14 | Phase 4 paraphrase, typing, grouping and rule-order tests |
| Concurrency | 12 | About 30 simultaneous requests, same-account contention and overlapping nights, measured at HTTP boundary |
| Out-of-order handling | 12 | Reversed and missing seqs, gap expiry and a copy at least four seconds after abandonment |
| Consequences (Taka) | 12 | Branched nights with follow-up activity, decisions grounded in live rules and the service's actual prior responses |
| Ledger | 10 | Phase 6 sender, recipient, reservation and hourly capacity reconciliation |
| Idempotency | 9 | Parallel retry and exact historical replay after update, verdict and end |
| Validation | 7 | Phase 2 errors, mismatch and stale cases, corrected input at the same seq |
| Isolation | 6 | Reuse identifiers across concurrent sessions and prove balances, facts, freezes and responses remain separate |

Measure worst observed latency including gap waits and compilation. Each decide call has an eight-second limit and health has 90 seconds at first contact. Include restart/replay against the planned production topology. Record exact commands, results and any uncovered cases. The grader ranks total score, then Taka saved, then video. Taka saved is fraud held or declined minus 1.5 times legitimate money held or declined. Follow the official rules even when a different fraud heuristic looks attractive.

**Exit check:** Night 0 passes, each scoring dimension has a recorded result, and the team can reproduce the slowest timing case. Escalate remaining failures to the leader before release.
**Commit:** `test(replay): verify Night 0, concurrent nights and delivery deadlines`.

### Phase 8 — Ship, submit and observe the freeze | deploy by 21:40, submit by 21:50

1. Finish the README with local and hosted run instructions, architecture and AI-assistant disclosure. Every member should be able to explain the implementation. Keep the problem and solution within the team during the contest.
2. Record a short explanation video. Show seq 4 waiting for 3, the later ruleset using both earlier logins, and why the resulting hold lowers the balance from 80000 to 65000. Add a brief ledger or retry test and identify the deployed revision.
3. Obtain deployment authorization per the custom workflow. Commit release materials, push the reviewed revision to the **private** contest repository, and deploy that exact commit to stable public HTTPS. Record its SHA in the handoff outside that commit. Verify health, a fresh practice session, persistence and response latency from outside the host. Disable automatic deployments and scheduled changes before lock.
4. The team leader submits the **base URL**, **GitHub repository link** and **accessible explanation video** through the organizer form before **22:00 on 10 December**. Verify the links as the intended recipient and keep the submission receipt. The 21:50 target leaves ten minutes for a form or access problem.
5. Keep the GitHub repository private until 22:00 and make it public by **22:05** as directed by the announcement. Change repository visibility only. The formal evaluation runs through **22:00 on 12 December**. The announcement asks for the service to remain live and unchanged through finalist announcements at **22:00 on 14 December**. Observe the longer window. After lock, use read-only monitoring and preserve the deployed revision and repository history. No commits or redeploys during the freeze.

**Exit check:** deployed SHA matches the reviewed revision, external checks pass, all three form items are submitted, and the leader owns the visibility change and uptime window.
**Final pre-lock commit:** `docs(release): document the verified API and submission handoff`. Only describe steps as completed after verifying them.

## Git routine for every phase

A **commit** records a local snapshot. A **push** sends committed history to GitHub. The hackathon root is the contest Git repository. The repository under `agentic-system/` belongs to the workflow template. Make contest commits only in the designated contest repository.

1. Inspect `git status --short --branch` and `git diff`. Stage only the files for the finished change using `git add -- <paths>`. For the planning snapshot, the only path is `AGENTS.md`.
2. Read `git diff --cached`. Run the phase's acceptance checks. Record the real commands, outcome and remaining limitations in the handoff.
3. Use the suggested phase subject if it describes the actual staged change. Use `type(scope): imperative description`. In the commit body explain the observable behavior, why the change matters, and what verified it. Split a phase into small commits if that makes changes easier to understand. Keep incomplete work labeled accurately.
4. Check `git log -1 --oneline` and the working tree. Push to the team's private remote during the build window. Review the result with the team leader before starting the next phase.

Example planning commit, for use after the guide is staged in the fresh contest repository:

```sh
git commit -m "docs(plan): map Night Watch requirements to delivery phases" \
  -m "Trace the API, rule language, delivery ordering and ledger requirements to phase checks. Record the Night 0 replay, submission deadlines and release freeze."
```
