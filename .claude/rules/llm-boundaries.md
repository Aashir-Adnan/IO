# Rule: LLM boundaries

The model (local or cloud) is called ONLY for: route, extract, plan, phrase.
It must never: emit SQL, do date arithmetic, filter data, rank data, decide
entity identity. All of that is deterministic Python (resolve/, persist/,
query/, resolve/dates.py). This boundary is what makes the local/cloud backend
swap safe — a weaker model extracts less well but cannot corrupt the datastore.

**Agent loop (system access, `io_assistant/agent/`).** Choosing the next tool
call is planning; the final reply is phrasing. The model may *propose* tool
calls — and, from phase 2, file content and command text — but never runs
anything: every call is schema-validated (`agent/tools.py`), path-checked by
`AccessGate` (`agent/fs.py`), and, for writes/commands, authorized by a user
grant or approval in Python before it executes. No agent tool touches IO's
database, registers paths, or changes config; IO's own checkout and data dir
are unreachable. Budgets, truncation, repeat detection and the audit log are
deterministic.
