# Agent loop — system access (phase 1 read-only 2026-12-12; phase 2 writes 2026-12-13)

Spec: `docs/superpowers/specs/2026-12-12-system-access-agent-loop-design.md`.
Rule: `rules/llm-boundaries.md` (agent clause). Config `[agent]` (off by
default in code; `config.toml` turns it on).

## Modules (`io_assistant/agent/`)

| module | role |
|---|---|
| `types.py` | `ToolCall`, `AgentTurn`, `StepRecord`, `PendingApproval`, `AgentResult` (status done/budget/failed/**paused**, `pending`, `grants`); the neutral transcript shape. |
| `tools.py` | `ToolSpec`/`Param` (`allow_empty` for content/new), `READ_TOOLS` (list_dir, glob, grep, read_file, stat), `WRITE_TOOLS` (write_file, edit_file, make_dir, move, delete), `validate_args`, `ToolError`/`ToolArgError`. |
| `fs.py` | `FsTools` — the read tools. `resolve()`: `~` → real home, relative → home, `.resolve()` (so `..`/symlink escapes land outside roots), hard-denied: IO checkout, `~/.local/share/io`, the undo stash, the trash, browser profiles, keyrings, `.ssh`/`.gnupg`/`.aws`; then `AccessGate.assert_allowed`. Errors name the allowed roots. `glob_regex` = pathlib semantics (`**/` zero+ dirs). `read_file` records the file's sha256 as *seen*. |
| `write.py` | `WriteMixin` (mixed into FsTools): read-before-write (sha must match what read_file saw), `edit_file` exact-once match (hints when the model pastes line numbers), atomic writes, no pdf/docx/rtf, pre-image stash per run, `delete` → XDG trash (`~/.local/share/Trash` + `.trashinfo`; not yet on Windows), `move` never overwrites, roots can't be moved/deleted. Each returns `WriteOutcome(text, undo)`. `write_folders()` = the folders a call needs granted. |
| `grants.py` | `TaskGrants` (per-run folders, recursive) + `grant_folder` (nearest existing parent of the target, if reachable; else the target). Pure. |
| `undo.py` | `undo_run(session, run_id)` walks journaled steps newest-first; skips + reports anything the user changed since (hash/path checks); sets `agent_runs.undone_at`. `prune_undo` drops stashes older than `[agent].undo_keep_days`. |
| `wire.py` | neutral transcript ⇄ Ollama `/api/chat` tools / Anthropic tool_use. `parse_ollama` recovers a call written as text (`<tool_call>{…}</tool_call>` or bare JSON) only if it names a real tool. |
| `loop.py` | `AgentLoop.run(goal)` / `.resume(approve)` — one instance = one run. A write whose folder isn't in `self.grants` returns status `paused` with a `PendingApproval(kind="grant", folder, call, detail)`; approve adds the grant and runs the call, deny feeds "user declined" back. Paused time doesn't count toward `max_wall_s`. Step + wall budgets (budget ⇒ one tool-less "answer now" call), output cap, same-call-3× refusal, one "you described a step but didn't do it" nudge per run, transcript compaction (old tool results → one-line digest past ~60% of `num_ctx`), audit, `on_step`. `[agent].writes = false` offers read tools only. |
| `audit.py` | `AgentAudit` → `agent_runs` / `agent_steps` (migrations 0011 + 0012: `agent_steps.undo` journal JSONB with `none_as_null`, `pre_image_path`, `agent_runs.undone_at`, `grants`). Not in `SYNCED_CLASSES`. |
| `__init__.build_agent(config, session, backend, on_step=)` | the one wiring point (CLI now, service later). |

`Backend.agent_step(messages, tools) -> AgentTurn` on Local (num_ctx =
`[agent].num_ctx`, `think: false`), Anthropic, Hybrid (→ cloud), FakeBackend
(`set_agent_turns`).

## Surfaces
`io agent "<goal>"` prints each step, asks y/N per folder grant (`--yes`
approves all), prints the answer and `io agent-undo <id>` when it changed
files. `io agent-runs` lists recent runs; `io agent-undo <id>` reverses one.
Not yet routed from chat (no `agent_task` capability) and no service endpoint
— phase 4 (the service will hold the paused `AgentLoop` like `PendingStore`).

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
- Writes (phase 2): it sometimes ends with "I'll add it now." and no call —
  hence the one-time action nudge in the loop. It renamed a note into the
  parent folder until `move`'s description said a rename keeps the folder.
  It calls `make_dir` on folders that exist; that's a no-op needing no grant.
  Live write cases: 15/15 over 3 runs after those fixes.
- Running the 16k agent context beside a GPU Whisper can OOM on load
  (6 GB card): see `model-backends.md`.

## Next phases
3 gated shell (`run_command`, per-command approval = a second
`PendingApproval.kind`), 4 chat routing + service endpoints + UI cards/diff.

## Phase 4 — the agent in chat (2026-12-13)
`Orchestrator._dispatch_step` routes deterministically: an `unknown` plan step,
or a `file` step the file index can't satisfy (`HandleResult.miss`: folder not
found / no hits), runs `_agent_turn` when `[agent].enabled`. The run has its own
session; a folder grant pauses it as a chat gate (`intent="agent"`,
`kind="gate"`, `PendingAgent` held in `app.state.pending` under the
pending_token) and the reply resumes it ("yes"/"allow"… approves, anything
else declines). The chat shows Allow / Don't allow; finished runs that changed
files end with the `io agent-undo <run>` hint. Agent steps emit progress
("Reading your files" = researching for Nexus). Tests:
tests/test_orchestrator_agent.py. Not yet: an Undo button in chat, phase 3
shell (system settings).

## Persona + grounding (2026-12-13)
IO's voice lives in ONE file, `io_assistant/prompts/persona.txt` (female,
direct, concise; a few example exchanges — keep them free of file facts, the
small model copies examples). `prompts.load_prompt` prepends it to the voiced
prompts only (respond, acknowledge, file_answer, agent_system); route /
extract / plan / decide stay neutral. Both backends and the agent load through
it. Grounding is enforced in Python (`loop._FILE_CLAIM`): a final answer that
names files / a file count / a path from a run with ZERO tool calls gets one
"look first" nudge, then is replaced by an honest "couldn't check". The agent's
goal puts recent conversation first, marked context-only, with the user's
message last. Embedder is `builtin` (same nomic vectors on CPU, cosine 1.0 vs
Ollama) so Ollama only ever holds the instruct model.
