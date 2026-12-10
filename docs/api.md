# HTTP contract and acceptance cases

Source of truth: Night Watch Problem Statement §§5–10 and Rule Language §§1–2. Each row below is a planned check. The grader compares parsed JSON fields and ordered arrays.

| Request | Success | Timing |
| --- | --- | --- |
| GET /health | 200 with exactly `{"status":"ok"}` | Ready within 90 seconds of the first call |
| POST /decide | One JSON event per call. Return its final result in the same HTTP response. | Within 8 seconds including compilation and waiting for a gap |

## Input shared by all events

Require string session_id, positive integer seq, string type, and ts and received_at in whole-second YYYY-MM-DDTHH:MM:SS+06:00 format. The first seq is SESSION_START and the last is SESSION_END. ts increases with seq. received_at can be out of order and is at least ts. Ignore unlisted fields. Compare booleans and integers as distinct JSON types. A 400 leaves a slot available for a corrected delivery.

Customer carries id, segment, age_band, avg_monthly_out, home_geo, account_age_days and last_active_days. The three numerical profile values are integers. The six segments are STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY and GENERAL. Age bands are 18-25, 26-35, 36-45, 46-59 and 60+. Amount is a positive whole number of Taka. Counterparty carries account_id, bank, name and first_seen (date or explicit null). Beneficiary carries account_id, bank and name. Merchant carries id, category and country. Require listed fields unless a row specifies an exception.

| Event type | Fields in addition to the envelope | Acceptance case |
| --- | --- | --- |
| SESSION_START | config with night_start, night_end, hold_capacity_per_hour, gap_timeout_ms, accounts and rules | Seq 1 ACK initializes each account_id/customer_id/balance and installs rules before the next event. |
| LOGIN | customer, device_id, geo, success (boolean) | Failed login ACKs and appears in the next matching history window. |
| DEVICE_CHANGE | customer, old_device_id, new_device_id | ACK and expose latest new device for that customer. |
| SIM_SWAP | customer | ACK and expose elapsed whole minutes at the next payment. |
| PASSWORD_RESET | customer, device_id, method | ACK and preserve the exact open-string method. |
| BENEFICIARY_ADD | customer, beneficiary | ACK and associate add time with that customer and payee. |
| SALARY_CREDIT | customer, account_id, amount, source | Credit a frozen account, APPROVE and return the increased balance. |
| REMITTANCE_IN | customer, account_id, amount, source_country | Credit exactly once on retry and bypass outgoing rules. |
| TRANSFER | customer, account_id, amount, rail, device_id, geo, counterparty, optional nullable memo | Exercise NPSB, BEFTN, RTGS and INTERNAL. Immediate internal credit on approval, delayed credit after a legitimate hold. |
| MFS_CASHOUT | customer, account_id, amount, agent_id, geo, optional nullable memo | A missing memo is valid. Check debit and distinct-agent history. |
| CARD_TXN | customer, account_id, amount, card_id, merchant, entry_mode | Test ONLINE and POS and group historical payments by card. |
| BILL_PAY | customer, account_id, amount, biller_category | Debit the source and count qualifying earlier bills. |
| RULES_UPDATE | rules | Replace the whole ruleset. A newly referenced feature sees earlier history. |
| ANALYST_VERDICT | ref_seq, verdict (FRAUD or LEGIT) | Resolve an open hold once. A FRAUD verdict on a processed transfer identifies the payee regardless of original decision. |
| SESSION_END | Envelope only | ACK. A later duplicate of a processed seq receives the original answer. |

Rulesets contain version, default {decision, reason} and rules, each with id, integer priority, boolean enabled and English text. SESSION_START carries the initial ruleset inside config. RULES_UPDATE carries its replacement at the top level.

## Successful response fields

| Field | Check |
| --- | --- |
| decision | Non-money events ACK. Incoming money APPROVE. Outgoing money APPROVE, HOLD or DECLINE. |
| reason_codes | Ordered array of reasons from matched rules whose decision equals the winning rule-engine decision (evaluation order), or one pipeline code. Ordinary ACK or credit gives ["NONE"]. Check all fraud families and pipeline overrides separately. |
| matched_rules | IDs in evaluation order, empty when bypassed or no match. An exhausted hold bucket preserves matched IDs. |
| actions | Empty array or exactly one object with type FREEZE and the source account_id. |
| balance_after | Available integer balance after a money event. Absent or null for non-money events. |
| facts | Every known built-in or feature read by any enabled rule, including rules after a stop. Missing values are null. Exclude event fields and disabled-only dependencies. On bypass omit facts or return an empty object. |
| explanation | Faithful readable string on every money event, including credits and early declines. Wording is ungraded. |

Fraud reasons are ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING and DORMANT_REACTIVATION. Pipeline reasons are ACCOUNT_FROZEN, INSUFFICIENT_FUNDS and HOLD_CAPACITY_EXCEEDED. A plain ACK has reason_codes ["NONE"], matched_rules [] and actions [].

## Errors and replay

Return an object with the single key error and its string code. The invalid grader cases each contain one problem.

| HTTP | error | Distinguishing check |
| --- | --- | --- |
| 400 | MALFORMED_JSON | Send a truncated object or a valid JSON array. |
| 400 | MISSING_FIELD | Remove a required key or give it null. Check first_seen absent versus explicitly null. |
| 400 | INVALID_FIELD | Wrong type, nonpositive amount, unknown rail or malformed timestamp. |
| 400 | UNKNOWN_TYPE | Use an unrecognized event type. |
| 400 | UNKNOWN_SESSION | Send a valid money event for a night that has never started. |
| 400 | UNKNOWN_ACCOUNT | Use an unknown source or an unknown internal destination. |
| 409 | PAYLOAD_MISMATCH | Reuse a known seq with a changed payload (excluding top-level `received_at`, which may differ on duplicates). Preserve the original response and effects. |
| 409 | STALE_SEQ | Let a gap expire, process later work, then send the skipped slot. |
| 422 | COMPILATION_FAILED | Start or update only. Consume seq and replay the same 422 on retry. Failed start retains accounts and default. Failed update keeps the prior rules. |

## Practice replay

Send start alone. In the supplied wave launch seq 4 before 3 without waiting for 4 to finish. After the replacement at seq 5, seq 6 holds 15000, leaving 65000. The sole matching rule is R-ATO-03 and the four facts are f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0 and f.failed_logins_45m=2. Test actual event bodies; the fixture's expected responses and wave metadata belong to the replay client.
