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

**Mail (`io_assistant/mail/`).** Deterministic first: mail requests are
recognised by patterns + the people table (`mail/intent.py`), Gmail queries are
built in Python (`mail/client.build_query`), answers / counts / "nothing
found" / gate wording are templates (`mail/turn.py`). The model writes an
email's text (`compose_mail`, user's voice, no persona) or summarises bodies
(`summarize_mail`), one call each. A *question about mail content* ("what was
the last update from X regarding Y") runs a small read-only tool loop
(`mail/agent.py`, user decision 2026-12-13): Python seeds the first search,
the model may `search_mail` (validated fields → `build_query`) or `read_mail`
(only ids a search returned), within Python step/read budgets; no mail found at
all ⇒ a template, not the model's guess. The model never picks a recipient, a
reply subject, or whether to send.

**Persona and grounding.** IO's voice (`prompts/persona.txt`) is phrasing only and
is prepended to the voiced prompts (respond, acknowledge, file_answer,
agent_system), never to route / extract / plan / decide. Grounding is enforced
in Python: an agent answer that names files, a file count or a path from a run
with no tool call gets one "look first" nudge, then is replaced with an honest
"couldn't check" (`agent/loop.py` `_FILE_CLAIM`).
