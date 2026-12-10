# Session architecture

## Technology Stack Justification

Use one Python service, FastAPI with explicit body validation, one async Uvicorn worker, SQLite on a persistent local volume, and pytest. The grader's workload is several small, concurrent nights. One worker can accept seq 3 while seq 4 waits. One coordinator per session gives a single owner for order-sensitive state. A single persistent database makes the response and its effects recoverable together. The worker count and replica count are both one. Revisit coordination before increasing either.

## From request to reply

1. The HTTP boundary decodes one object, checks the type-specific fields and resolves the session and any required accounts. It translates failures to the exact [wire contract](docs/api.md). Use explicit status handling for the framework's default validation responses.
2. The coordinator serializes admission for each session, including two concurrent starts. For a committed seq, return its stored status and body if its parsed payload matches. Return the mismatch error for a different payload. For an identical pending delivery, attach the caller to the existing result. Reject a recorded skipped slot as stale.
3. Queue a higher seq and release the lock while its caller waits. The earliest evidence of a gap starts a monotonic 1500 ms deadline. A predecessor can wake the queue immediately. On expiry, mark the missing range up to the lowest waiting seq and drain contiguous work. Later arrivals cannot extend the existing deadline. Event time comes from ts. Wall time only determines how long a caller has waited.
4. At the head of the queue, apply the current ruleset to the state just before that seq. A local compiler maps spoken rules to typed condition trees on start/update, preserves quoted literals and extracts dependencies from every enabled rule. Sort by ascending priority then code-point ID and honor stop on match. The facts evaluator uses full history for the session, including pre-update and declined events. Each feature specifies its key, inclusive time window and whether the current event counts. Missing is distinct from false, zero and the empty string.
5. For money events, credit incoming money first. Otherwise check freeze, then available funds, then rules. Convert a final HOLD to APPROVE if the Dhaka hourly capacity is exhausted. Emit a freeze only on a final DECLINE with a matching freezing DECLINE rule. Settle the amount and any internal credit, then produce the response. For an analyst verdict, release or capture an open hold once. Mark a confirmed fraudulent transfer payee independently of hold resolution.
6. In one short write transaction persist the state change, history, original request, exact status/body and advanced cursor. Wake callers after commit. Roll back the entire transition on failure. Perform compilation, gap waiting and HTTP writes outside database write transactions. Serialize each session's decision through commit so a concurrent event cannot spend the same balance twice. Offload blocking database work so a busy write cannot stall unrelated waiting callers on the event loop.

## State and recovery

| Owner or key | Durable record | Recovery or acceptance check |
| --- | --- | --- |
| Session ID | Config, cursor, active ruleset/default, closed flag and skipped ranges | Restore before accepting new work. Ended nights still replay duplicates. |
| Session ID + seq | Original typed payload, response status/body, history and verdict reference | A crash after commit but before reply returns the committed answer on retry. Object key order is immaterial. Array order and types matter. |
| Session ID + account ID | Available Taka and frozen status | Credit frozen accounts and avoid negative outgoing balances. Sender and internal recipient share the transaction. |
| Session ID + held seq | Open/resolved reservation, source, amount and optional recipient | LEGIT completes the debit already reserved. FRAUD refunds it. |
| Session ID + local date/hour or payee ID | Consumed hold count or confirmed-fraud flag | Resolving a hold leaves its hourly usage intact. Payee confirmation applies across senders within the night. |
| In-memory coordinator | Futures for waiting clients, pending payloads and monotonic deadline | On process loss sockets close. Retried uncommitted events re-enter admission. Committed events replay from storage. |

Index history by session and seq. Start with a scan of the relevant night and add keyed indexes only if measured latency requires them. Keep database, WAL and shared-memory files on the same persistent mount. A process restart recovers committed work; it cannot preserve an open HTTP connection. Release tests must include both sides of the commit boundary.

## Hosting decision for review

Candidate: a single paid Render web service with a persistent disk, public TLS endpoint, port from PORT bound on 0.0.0.0, and database files under /var/data. The service documentation confirms public routing and port configuration. Disk documentation confirms persistence across restarts and one attached service instance. The leader still owns account availability, cost approval and the power-on window through 14 December at 22:00 Dhaka. No resource has been purchased or provisioned. [Render web services](https://render.com/docs/web-services) · [Persistent disks](https://render.com/docs/disks)

Acceptance on the selected host requires external health within 90 seconds, concurrent reversed-wave delivery, a burst of about 30, each decide response within eight seconds, and a restart that preserves old replies. Record the deployed commit and disable automatic deployments before lock.

## Confirmed rulings and remaining open interpretations

| Question | Policy | Test to verify or distinguish |
| --- | --- | --- |
| Which decision wins when multiple rules match and continue? | **Confirmed by organizer:** strictest matched decision wins (`DECLINE > HOLD > APPROVE`). `reason_codes` includes reasons only from matched rules whose decision equals the winning decision (in evaluation order); `matched_rules` keeps all matched rules in evaluation order. | `tests/test_rules.py::TestMultiMatchPolicy` covers mixed `APPROVE`/`HOLD`/`DECLINE` matches in both orders and multiple distinct winning reasons. |
| How are duplicates compared when `received_at` differs? | **Confirmed by organizer:** a duplicate has the same `session_id`, `seq`, and payload even when top-level `received_at` differs; `canonical_json` ignores top-level `received_at` while any other field change returns `409 PAYLOAD_MISMATCH`. | `tests/test_delivery.py::test_received_at_change_is_duplicate_across_lifecycle` covers `SESSION_START`, pending coalescing, completed money events, post-`RULES_UPDATE`, and post-`SESSION_END`. |
| How are repeated reasons among winning-decision rules emitted? | **Confirmed in part:** when multiple winning-decision reasons include `NONE`, `NONE` is omitted (returning `["NONE"]` only when it is the sole selected reason). **Provisional (unsettled):** repeated identical non-`NONE` reasons are deduplicated on first occurrence in evaluation order. | `tests/test_rules.py::TestMultiMatchPolicy` pins `["NONE"]` alone, `["NONE", "MULE_ACTIVITY"]`, losing-reason exclusion, and `[A, B]` vs `[A, B, A]`. |
| What if several adjacent seqs never arrive? | One observed gap deadline skips the missing range up to the smallest buffered event. | Drop seqs 2–4, deliver 5, then send 3 late. Check bounded completion and a stale response. |

The organizer clarified strictest-decision multi-match, winning-decision reason filtering, omitting `NONE` when paired with other reasons, and `received_at`-insensitive duplicate detection. Only repeated non-`NONE` reason deduplication within the winning decision remains provisional (isolated in `app/rules.py::resolve_matches`).
