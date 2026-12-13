# Agent loop — system access (phase 1: read-only, 2026-12-12)

Spec: `docs/superpowers/specs/2026-12-12-system-access-agent-loop-design.md`.
Rule: `rules/llm-boundaries.md` (agent clause). Config `[agent]` (off by
default in code; `config.toml` turns it on).

## Modules (`io_assistant/agent/`)

| module | role |
|---|---|
| `types.py` | `ToolCall`, `AgentTurn`, `StepRecord`, `AgentResult`; the neutral transcript shape. |
| `tools.py` | `ToolSpec`/`Param`, `READ_TOOLS` (list_dir, glob, grep, read_file, stat), `validate_args`, `ToolError`/`ToolArgError`. |
| `fs.py` | `FsTools` — the read tools. `resolve()`: `~` → real home, relative → home, `.resolve()` (so `..`/symlink escapes land outside roots), IO checkout + `~/.local/share/io` hard-denied, then `AccessGate.assert_allowed`. Errors name the allowed roots. `glob_regex` = pathlib semantics (`**/` zero+ dirs). |
| `wire.py` | neutral transcript ⇄ Ollama `/api/chat` tools / Anthropic tool_use. `parse_ollama` recovers a call written as text (`<tool_call>{…}</tool_call>` or bare JSON) only if it names a real tool. |
| `loop.py` | `AgentLoop.run(goal)` — step + wall budgets (budget ⇒ one tool-less "answer now" call), output cap, same-call-3× refusal, transcript compaction (old tool results → one-line digest past ~60% of `num_ctx`), audit, `on_step`. |
| `audit.py` | `AgentAudit` → `agent_runs` / `agent_steps` (migration 0011; not in `SYNCED_CLASSES`). |
| `__init__.build_agent(config, session, backend, on_step=)` | the one wiring point (CLI now, service later). |

`Backend.agent_step(messages, tools) -> AgentTurn` on Local (num_ctx =
`[agent].num_ctx`, `think: false`), Anthropic, Hybrid (→ cloud), FakeBackend
(`set_agent_turns`).

## Surfaces
`io agent "<goal>"` prints each step then the answer. Not yet routed from
chat (no `agent_task` capability) and no service endpoint — phase 4.

## Tuning lessons (qwen3:4b-instruct-2507)
- It assumes extensions ("notes are .txt") and filters grep — so a filtered
  grep with zero hits re-runs unfiltered and shows those matches (Python, not
  prompt; the prompt line alone was ignored).
- It treats glob "(no matches)" as "no file mentions X" unless tool
  descriptions say plainly glob = names only, grep = inside files.
- It sometimes answers from a grep line without read_file; prompt asks it to
  read first. `tests/test_agent_live.py` (IO_OLLAMA_TESTS=1) asserts a ≥75%
  pass rate over 4 canned tasks for this reason.
- It invents `/home/user`; the system prompt states the real home.
- Running the 16k agent context beside a GPU Whisper can OOM on load
  (6 GB card): see `model-backends.md`.

## Next phases
2 writes + per-task grants + undo, 3 gated shell, 4 chat routing + UI cards.
