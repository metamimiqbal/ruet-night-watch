# Night Watch product brief

## Core Problem

The grader sends events from several simulated banking nights at once. One delayed event can change what every later decision should be. For each delivery, the bank needs one synchronous answer that follows the rules active at that sequence, explains money decisions and leaves the correct balance for the next event.

## Target Audience

The primary client is the automated grader. Team members need to reproduce decisions before submission and explain them to judges. The team leader, Tamim Iqbal, owns integration, the public base URL, the repository link, the video and the submission form.

## Scope and acceptance

The service exposes GET /health and POST /decide over HTTPS. It validates the event, reconstructs each night's sequence, compiles rule changes, computes facts, settles the ledger and replays the original answer on retries. The wire contract and test cases are in [docs/api.md](docs/api.md).

| Graded dimension | Marks | Evidence required before release |
| --- | ---: | --- |
| Facts and features | 18 | Values for all enabled rule dependencies, including pre-update history |
| Rule engine | 14 | Paraphrases, nesting, types, ordering and stopping |
| Concurrency | 12 | About 30 simultaneous requests, competing withdrawals and overlapping sessions |
| Out-of-order handling | 12 | Reversed wave and an expired gap with a late arrival |
| Consequences | 12 | Follow-up decisions on the actual night, verdicts and Taka saved |
| Ledger | 10 | Balanced debits, credits, holds and internal settlements |
| Idempotency | 9 | Duplicate during processing and exact replay after a ruleset change |
| Validation | 7 | Exact HTTP status and error code, then correction at the same seq |
| Isolation | 6 | Reused identifiers across nights without state leakage |

Ties use total Taka saved and then the explanation video. Before release, replay all seven Night 0 events through HTTP and cover the remaining dimensions with team-authored cases.

## Release window

All dates are December 2026, Dhaka time. The leader submits the base URL, repository URL and video before 22:00 on the 10th. Keep the repo private until 22:00 and change visibility to public by 22:05. The grader's 48-hour window ends at 22:00 on the 12th. The announcement requires the service live and unchanged through the finalist announcement at 22:00 on the 14th. Freeze commits and deployments at submission lock. Disclose the AI assistants actually used in the release README.

## Explicit Non-Goals

Frontend screens, account administration, discretionary fraud heuristics and live model calls are outside the planned submission. The published rules define the answer even when a different decision might appear safer.
