# Facts and historical features inventory

Source of truth: Rule Language §§1.5–1.6 and §2, Problem Statement §§8.2 & 10.4. Implemented in [app/facts.py](../app/facts.py).

## Resolution rules

- **History**: every valid, non-duplicate event processed earlier in the same session (`seq` order), including pre-`RULES_UPDATE` events and declined money events, and excluding `400` invalid requests, duplicates, and skipped slots.
- **Grouping key**: an earlier event counts only when it carries the exact same typed value at the feature's grouping key as the current event. If the current event lacks that key (or it is `null`), the feature is missing (`null` in `facts`).
- **Time window**: inclusive `[t - W * 60, t]` in event time (`ts`), whole seconds. "Minutes since" is `floor((t_curr - t_prev) / 60)` as an integer.
- **Echoed `facts`**: every built-in and feature referenced by any enabled rule in the live ruleset (including rules after a `stop` rule), with missing values emitted as `null`. `event.*` fields, disabled-only dependencies, and unknown/unsupported keywords are excluded from `facts`.

## Built-in facts (8)

| Keyword | Type | Scope | Definition | Missing when |
| --- | --- | --- | --- | --- |
| `account.balance` | int | Money-out only | Available balance of `account_id` just before this event | Non-money-out event |
| `txn.hour` | int | Money-out only | Dhaka clock hour (`0–23`) of `ts` | Non-money-out event |
| `txn.geo_is_home` | bool | `TRANSFER`, `MFS_CASHOUT` | `event.geo == customer.home_geo` (exact string match) | Other event types or missing `geo`/`home_geo` |
| `txn.amount_pct_of_monthly_avg` | int | Money-out only | `(amount * 100) // max(1, avg_monthly_out)` | Non-money-out event |
| `counterparty.is_new` | bool | `TRANSFER` only | `counterparty.first_seen is null` | Non-`TRANSFER` |
| `counterparty.first_seen_days` | int | `TRANSFER` only | Dhaka calendar days from `counterparty.first_seen` to `ts` date | Non-`TRANSFER` or `first_seen is null` |
| `counterparty.confirmed_fraud` | bool | `TRANSFER` only | `true` if any earlier `ANALYST_VERDICT` (`FRAUD`) referenced an earlier `TRANSFER` to the same `counterparty.account_id` (across senders), else `false` | Non-`TRANSFER` |
| `counterparty.mins_since_beneficiary_add` | int | `TRANSFER` only | Floored whole minutes since latest earlier `BENEFICIARY_ADD` of the same `customer.id` with `beneficiary.account_id == counterparty.account_id` | Non-`TRANSFER` or never added |

## Historical features (49 concrete keywords)

Every window `W` is `[t - W*60, t]` inclusive. "All earlier" has no minute bound. Distinct counts treat different JSON types as distinct.

| Keyword | Metric | Event types | Grouping key | Filter | Window | Current counts | Empty result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `f.agents_90m` | distinct `agent_id` | `MFS_CASHOUT` | `account_id` | — | 90m | Yes | `0` |
| `f.bills_20m` | count | `BILL_PAY` | `account_id` | — | 20m | No | `0` |
| `f.card_30m` | count | `CARD_TXN` | `card_id` | — | 30m | No | `0` |
| `f.card_cnt_5m` | count | `CARD_TXN` | `card_id` | — | 5m | No | `0` |
| `f.card_count_10m` | count | `CARD_TXN` | `card_id` | — | 10m | No | `0` |
| `f.card_max_120m` | max `amount` | `CARD_TXN` | `card_id` | — | 120m | Yes | `null` |
| `f.card_max_30m` | max `amount` | `CARD_TXN` | `card_id` | — | 30m | No | `null` |
| `f.card_txn_15m` | count | `CARD_TXN` | `card_id` | — | 15m | No | `0` |
| `f.cash_count_60m` | count | `MFS_CASHOUT` | `customer.id` | — | 60m | No | `0` |
| `f.cash_max_45m` | max `amount` | `MFS_CASHOUT` | `account_id` | — | 45m | No | `null` |
| `f.cashouts_10m` | count | `MFS_CASHOUT` | `account_id` | — | 10m | No | `0` |
| `f.cp_senders_30m` | distinct `account_id` | `TRANSFER` | `counterparty.account_id` | — | 30m | Yes | `0` |
| `f.cust_amt_60m` | sum `amount` | `TRANSFER`, `LOGIN` | `customer.id` | skip without `amount` | 60m | No | `0` |
| `f.dev_big_60m` | count | `TRANSFER`, `MFS_CASHOUT` | `device_id` | `amount >= 10000` | 60m | No | `0` |
| `f.dev_fail_30m` | count | `LOGIN` | `device_id` | `success == false` | 30m | No | `0` |
| `f.dev_people_60m` | distinct `customer.id` | `LOGIN`, `TRANSFER` | `device_id` | — | 60m | No | `0` |
| `f.devices_60m` | distinct `device_id` | `LOGIN` | `customer.id` | — | 60m | No | `0` |
| `f.failed_25m` | count | `LOGIN` | `customer.id` | `success == false` | 25m | No | `0` |
| `f.failed_logins_20m` | count | `LOGIN` | `customer.id` | `success == false` | 20m | No | `0` |
| `f.failed_logins_30m` | count | `LOGIN` | `customer.id` | `success == false` | 30m | No | `0` |
| `f.failed_logins_45m` | count | `LOGIN` | `customer.id` | `success == false` | 45m | No | `0` |
| `f.failed_logins_60m` | count | `LOGIN` | `customer.id` | `success == false` | 60m | No | `0` |
| `f.last_memo` | latest `memo` | `TRANSFER` | `account_id` | — | All earlier | No | `null` |
| `f.last_out_memo` | latest `memo` | `TRANSFER`, `MFS_CASHOUT` | `account_id` | — | All earlier | No | `null` |
| `f.last_reset_method` | latest `method` | `PASSWORD_RESET` | `customer.id` | — | All earlier | No | `null` |
| `f.mins_since_device_change` | mins since latest | `DEVICE_CHANGE` | `customer.id` | — | All earlier | No | `null` |
| `f.mins_since_fail` | mins since latest | `LOGIN` | `customer.id` | `success == false` | All earlier | No | `null` |
| `f.mins_since_login` | mins since latest | `LOGIN` | `customer.id` | `success == true` | All earlier | No | `null` |
| `f.mins_since_out` | mins since latest | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | All earlier | No | `null` |
| `f.mins_since_reset` | mins since latest | `PASSWORD_RESET` | `customer.id` | — | All earlier | No | `null` |
| `f.mins_since_sim_swap` | mins since latest | `SIM_SWAP` | `customer.id` | — | All earlier | No | `null` |
| `f.new_device` | latest `new_device_id` | `DEVICE_CHANGE` | `customer.id` | — | All earlier | No | `null` |
| `f.out_cnt_60m` | count | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 60m | No | `0` |
| `f.out_count_10m` | count | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 10m | No | `0` |
| `f.out_count_15m` | count | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 15m | No | `0` |
| `f.out_count_20m` | count | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 20m | No | `0` |
| `f.out_count_25m` | count | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 25m | No | `0` |
| `f.out_count_30m` | count | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 30m | No | `0` |
| `f.out_new_sum_90m` | sum `amount` | `TRANSFER` | `account_id` | `counterparty.first_seen` missing or `null` | 90m | No | `0` |
| `f.out_sum_30m_inc` | sum `amount` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 30m | Yes | `0` |
| `f.out_sum_15m` | sum `amount` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 15m | No | `0` |
| `f.out_sum_30m` | sum `amount` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 30m | No | `0` |
| `f.out_sum_60m` | sum `amount` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 60m | No | `0` |
| `f.out_sum_90m` | sum `amount` | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | `account_id` | — | 90m | No | `0` |
| `f.payers_60m` | distinct `account_id` | `TRANSFER` | `counterparty.account_id` | — | 60m | No | `0` |
| `f.senders_15m` | distinct `account_id` | `TRANSFER` | `counterparty.account_id` | — | 15m | Yes | `0` |
| `f.senders_to_cp_60m` | distinct `account_id` | `TRANSFER` | `counterparty.account_id` | — | 60m | Yes | `0` |
| `f.small_card_10m` | count | `CARD_TXN` | `card_id` | `amount <= 100` | 10m | No | `0` |
| `f.tr_max_60m` | max `amount` | `TRANSFER` | `account_id` | — | 60m | No | `null` |
