# Delivery ordering, gap deadlines and replay

Implementation: [app/coordinator.py](../app/coordinator.py) and [app/store.py](../app/store.py).

## Two simultaneous requests (4 before 3)

1. `seq=4` arrives while `next_seq=3`. It passes validation, session lookup and account checks, then enters `pending[4]` with `arrived_at = time.monotonic()` and starts a monotonic timer for `config.gap_timeout_ms` (1500 ms). The HTTP handler releases `_op_lock` and awaits `slot.done.wait()`.
2. `seq=3` arrives before the deadline. It enters `pending[3]`, which matches `next_seq`. The coordinator cancels the gap timer and starts `_drain_loop()`.
3. `_drain_loop()` runs `seq=3` inside one `BEGIN IMMEDIATE ... COMMIT` SQLite transaction, caches its status/body in `deliveries[3]`, advances `next_seq=4`, and sets `slot(3).done`. The `seq=3` caller gets its reply right after step 3 commits.
4. The next loop iteration processes `seq=4` atomically, advances `next_seq=5`, and sets `slot(4).done`. The `seq=4` caller gets its own reply immediately after step 4 commits without waiting for the 1500 ms timer.

## Duplicate in flight

- A duplicate of `seq=4` arrives while `seq=4` is waiting in `pending[4]` (or currently committing at the head of the queue).
- `_admit()` compares the type-aware canonical JSON (`canonical_json`).
- If identical, the duplicate attaches to the same `PendingSlot` and awaits `slot.done.wait()`. The processor executes `seq=4` once, and both callers receive the exact same status and body after the single commit.
- If different, the duplicate immediately receives `409 {"error":"PAYLOAD_MISMATCH"}` without disturbing the pending slot.

## Expired gap and late delivery

1. `seq=5` arrives while `next_seq=2` (seqs 2–4 missing). The gap timer is armed once for `arrived_at + gap_timeout_ms`. Later arrivals (`seq=6`, `seq=7`) do not reset or extend the active deadline.
2. When the timer fires, `_expire_gap()` records `(2, 4)` in SQLite `skipped_ranges` and advances `next_seq=5` in one transaction, then drains contiguous buffered work (`5`, `6`, `7`) and wakes their callers.
3. If `seq=3` arrives later (including after `SESSION_END` or a process restart), `3 < next_seq` and `3 not in deliveries`, so it immediately receives `409 {"error":"STALE_SEQ"}`.
4. Committed deliveries (`deliveries` table) survive restarts and replay their exact original HTTP status and body (including `422` once Phase 4 is wired) regardless of later rule updates or session end.
