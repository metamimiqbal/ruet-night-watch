# Service boundary

## Secret Management

Use the hosting environment for deployment credentials. Keep tokens, environment files and the SQLite volume outside Git. The two grader routes accept the documented requests over public HTTPS. Repository credentials are used only for source control.

## Input and isolation

Treat memos, names and quoted rule values as data. Parse the rule language into supported operations. Use bound SQL parameters for stored values. Scope account lookups, verdict references, caches, rules and replay records by session. Log timing, status and event identity for diagnosis while keeping full event bodies and credentials out of logs. Confirm these properties during the relevant implementation phases.
