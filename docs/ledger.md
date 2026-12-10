# Bank ledger, holds, freezes and analyst verdicts

Implementation: [app/ledger.py](../app/ledger.py), persisted atomically in [app/store.py](../app/store.py) (`accounts`, `holds`, `hourly_hold_usage`, `confirmed_fraud_payees`), and wired via [app/coordinator.py](../app/coordinator.py).

## Money pipeline (§10.2)

Every valid new money event executes inside one `BEGIN IMMEDIATE ... COMMIT` SQLite transaction after per-session ordering:

1. **Incoming money (`SALARY_CREDIT`, `REMITTANCE_IN`)**: credits `account_id` unconditionally (including frozen accounts), returns `APPROVE`, `["NONE"]`, `matched_rules: []`, `actions: []`, `balance_after`, and `explanation`. Rules are bypassed.
2. **Frozen source**: if `accounts.frozen == 1`, returns `DECLINE` with `["ACCOUNT_FROZEN"]` and unchanged `balance_after`.
3. **Insufficient funds**: if `available_balance < amount`, returns `DECLINE` with `["INSUFFICIENT_FUNDS"]` and unchanged `balance_after`.
4. **Rule engine**: calls `facts.evaluate_with_facts(...)` using complete session history and `confirmed_fraud_payees`, producing `decision`, `reason_codes`, `matched_rules`, `freeze`, and `facts`.
5. **Hourly hold capacity**: if `decision == "HOLD"`, inspects `hourly_hold_usage` for the Dhaka local `YYYY-MM-DDTHH` bucket of `event.ts`. If `used_count >= config.hold_capacity_per_hour`, overrides to `APPROVE` with `["HOLD_CAPACITY_EXCEEDED"]` while keeping `matched_rules` unchanged; otherwise increments `used_count` (never returned on later verdict).
6. **Freeze action**: if the final decision is `DECLINE` and `freeze` is true, sets `accounts.frozen = 1` for `account_id` and emits `[{"type": "FREEZE", "account_id": account_id}]`. Freezes persist until `SESSION_END`.
7. **Settlement**:
   - `APPROVE`: debits `account_id`; if `TRANSFER` with `rail == "INTERNAL"`, immediately credits `counterparty.account_id`.
   - `HOLD`: reserves `amount` from `account_id` (lowering `balance_after`) and inserts an `OPEN` row in `holds` (with optional internal `recipient_account_id`). Does not credit an internal recipient until `LEGIT`.
   - `DECLINE`: leaves balances unchanged.

## Analyst verdicts (§10.4)

`ANALYST_VERDICT` always returns the plain `ACK` and updates state inside the transaction:

- If `holds` has `(session_id, ref_seq)` with `status == "OPEN"`:
  - `FRAUD`: refunds `amount` back to `source_account_id` and marks the hold `FRAUD`.
  - `LEGIT`: keeps the reserved debit on `source_account_id`, credits `recipient_account_id` if present (internal transfer), and marks the hold `LEGIT`.
- Otherwise (already resolved, non-`HOLD`, non-money, missing, skipped, or future `ref_seq`): no balance change.
- Independently, if `verdict == "FRAUD"` and `events` has a processed `TRANSFER` at `ref_seq`, records `counterparty.account_id` in `confirmed_fraud_payees` (across all senders in the session), regardless of whether that transfer was held, approved, or declined.
