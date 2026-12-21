# Design: system access — a gated, multi-step tool loop

Status: phase 1 (read-only loop) implemented 2026-12-12; phase 2 (writes,
grants, undo — CLI surface) implemented 2026-12-13; phases 3-4 pending. Phase 2
notes: undo journal lives in `agent_steps.undo` (migration 0012), cards moved
to phase 4 with the service, `[agent].writes` turns write tools off. Supersedes the "agentic exploration loop" listed as
deferred in `2026-09-08-io-phase-2-file-index-design.md` §13.

## The ask

Let IO explore, read and write files, and run shell commands, as the steps of
a multi-step task — the way Claude Code works: the model picks a tool, IO runs
it, the result goes back to the model, repeat until the task is done.

Decisions taken with the user (2026-12-12):

| question | decision |
|---|---|
| when does IO ask before writing? | **Session grant** — the user approves writes to a folder *for this task*; inside that grant writes run freely until the task ends. |
| what can the loop reach? | **Allowlist + registered** — the existing `AccessGate` (`[files].allowlist_roots` + registered paths, deny by default, `exclude_globs`, no symlink escape). |
| shell? | **Included, gated** — a `run_command` tool; every command is shown and approved before it runs. |

## The LLM boundary, extended (needs a rules change)

`rules/llm-boundaries.md` today: the model may only route / extract / plan /
phrase. A tool loop is **planning** (choosing the next tool call) plus
**phrasing** (the final answer), with one genuinely new output: the model now
**authors file content and shell command text**. The rule gains a clause:

> In the agent loop the model may *propose* tool calls, including file content
> and command text. Every proposal is schema-validated, path-checked by
> `AccessGate`, and authorized by a user grant/approval in Python before it runs.
> The model still never touches the datastore: no agent tool reads or writes
> IO's database, and none can register files or change config.

What stays deterministic Python: path resolution and authorization, grant
bookkeeping, the read-before-edit check, exact-match editing, output
truncation, the step/time budget, the audit log, undo.

A weaker local model proposes worse steps; it cannot write outside a granted
folder, run an unapproved command, or touch the life-memory tables.

## Shape

```
user turn ──► decide/route ──► action "agent_task" {goal}
                                   │
                         AgentLoop.run(goal)  ◄────────────── resume(approval)
                                   │
          ┌──────── backend.agent_step(messages, tools) ────────┐
          │                                                     │
     tool_calls?  ── no ──► final text ──► phrase/return        │
          │ yes                                                 │
     validate (schema) ─► AccessGate ─► authorize ─► execute ───┘
                                          │
                              needs grant / approval
                                          │
                              pause: PendingAgent + card ──► user
```

New package `io_assistant/agent/`:

| module | role |
|---|---|
| `tools.py` | `Tool` specs (name, JSON-schema args, `kind`: read / write / shell) and the registry; renders the backend tool list. |
| `fs.py` | deterministic implementations of the file tools, every path through `AccessGate.resolve` + `assert_allowed`. |
| `shell.py` | `run_command` executor: cwd inside an allowed root, timeout, output cap, scrubbed env, network off by default. |
| `grants.py` | `TaskGrants` — per-run write grants (folder roots) and one-shot command approvals. Pure. |
| `loop.py` | `AgentLoop` — the step loop, budgets, pause/resume, transcript compaction. |
| `audit.py` | writes `agent_runs` / `agent_steps`; undo from pre-images. |
| `cards.py` | `AgentCard` (steps so far), `GrantRequestCard`, `CommandApprovalCard`, `DiffCard`. |

## Tools (v1)

| tool | kind | notes |
|---|---|---|
| `list_dir(path, depth≤3)` | read | bounded; excluded dirs pruned (reuse `walk.py`). |
| `glob(pattern, root)` | read | bounded result count. |
| `grep(pattern, root, glob?)` | read | Python `re`, size-capped files, first N matches with line numbers. |
| `read_file(path, offset?, limit?)` | read | text via `files/extract.read_document` (pdf/docx too); line-numbered; capped. Records the file's hash as *seen*. |
| `stat(path)` | read | size, mtime, kind. |
| `write_file(path, content)` | write | new file, or overwrite of a file **read this run and unchanged since** (hash check) — Claude Code's read-before-write rule. |
| `edit_file(path, old, new)` | write | `old` must occur exactly once; same read-before-edit check. |
| `make_dir(path)` | write | |
| `move(src, dst)` | write | both ends inside a grant. |
| `delete(path)` | write | moves to the XDG trash (`~/.local/share/Trash`, Recycle Bin on Windows), never unlinks. |
| `run_command(cmd, cwd)` | shell | see Shell. |

The system prompt states the real home directory, OS and allowed roots
(benchmark: the 4B model invented `/home/user/...`); `~` is expanded in
Python, and a path outside every root is refused with the allowed roots listed
so the model can retry.

Tool results go back to the model truncated to `[agent].tool_output_chars`
(default 8000) with an explicit `…[truncated N chars]` marker.

## Authorization

- **Reads** — `AccessGate` only. Implicit access, exactly as today: inside an
  allowlist root or a registered path. The loop cannot register a path
  (registration self-authorizes; only the user does it).
- **Writes** — the target must pass `AccessGate` *and* lie under a folder in
  the run's `TaskGrants`. No grant ⇒ the loop pauses with a
  `GrantRequestCard {folder, why, first_action}`; the model proposes the
  folder, Python widens it to the nearest sensible root (the target's parent
  dir, never above an allowlist root). Approve ⇒ the grant lasts until the run
  ends; a later run asks again. Every write's pre-image is kept for undo.
- **Shell** — every `run_command` pauses with a `CommandApprovalCard {cmd, cwd,
  network: off}`; nothing auto-approves, even inside a write grant. "Approve" runs
  that exact string once. (A later phase may add "always allow this exact
  command in this folder".)
- **Never reachable** — IO's own checkout, `config*.toml`, `.env`, `~/.ssh`,
  `~/.gnupg`, keyrings, browser profiles: added to a hard deny list in
  `AccessGate` for the agent path, on top of `exclude_globs`.

## Shell

- Runs through `/bin/sh -c` (PowerShell on Windows), since real commands use
  pipes and redirects. The approval card shows the exact string; that
  approval is the safety boundary, not argument parsing.
- cwd must resolve inside an allowed root; timeout `[agent].shell_timeout_s`
  (default 60, killed process group); stdout+stderr capped.
- Env scrubbed of `ANTHROPIC_*`, `SONIOX_*`, `IO_*`, `*_TOKEN`, `*_KEY`.
- **Network off by default**: on Linux wrap in `bwrap --unshare-net` (bubblewrap)
  when present, else `unshare -rn`; the card says "network: off". The user can
  flip "allow network" on the card per command. If no isolation tool exists the
  card says "network: not isolated" in warning style.

## Local-first

New case for `rules/local-first.md`: **12. Commands the user approved** — an
approved `run_command` with "allow network" ticked may open sockets; IO itself
adds no traffic. With network off (default) it opens none. Read/write tools are
filesystem-only.

When `[backend].provider` is `anthropic`/`hybrid`, file text read by the loop
goes to `api.anthropic.com` (same notice as `[files]`). On `local` nothing leaves
the machine.

## Backend interface

```python
class Backend(Protocol):
    def agent_step(self, messages: list[AgentMessage],
                   tools: list[ToolSpec]) -> AgentTurn: ...
# AgentTurn = { text: str, tool_calls: list[ToolCall{id, name, args: dict}] }
```

- **LocalBackend** — Ollama `/api/chat` with `tools=[…]` (native tool calling;
  Qwen3 supports it), `think: false`, `num_ctx = [agent].num_ctx` (default
  16384; fits a 4B Q4 model + q8 KV cache in 6 GB). Malformed calls → one
  repair retry, then the loop ends with an explanation.
- **AnthropicBackend** — Messages API tool use.
- **FakeBackend** (tests) — a scripted list of `AgentTurn`s.

## Loop

- Budgets: `[agent].max_steps` (default 24), `max_wall_s` (300), per-step
  timeout. Hitting one ends the run with a summary of what was done.
- Transcript compaction: once messages exceed ~60% of `num_ctx`, older tool
  results are replaced by one-line digests (`read_file a.md → 120 lines`).
- Pause/resume: a gate returns `HandleResult` with `PendingAgent {run_id,
  messages, grants, pending_call}` held by the service (like `PendingStore`);
  the next confirm/deny reply resumes. Deny ⇒ the tool result is "user declined"
  and the model continues (may try another way or stop).
- Progress: each step emits a breadcrumb through `progress.py`
  (`Reading notes/plan.md`, `Waiting for approval`).

## Data (migration 0011)

- `agent_runs` — id, goal, status (running/paused/done/failed/cancelled),
  started_at, ended_at, grants (jsonb), model.
- `agent_steps` — id, run_id, seq, tool, args (jsonb), result_digest,
  approved_by_user (bool/null), pre_image_path, created_at.

Not life-memory: never synced, never embedded. Pre-images live under
`~/.local/share/io/agent-undo/<run_id>/`, pruned after 7 days. "Undo run" walks
the steps backwards (restore pre-images, remove created files, restore from
trash).

## Surfaces

- Registry: `agent_task` capability ("do a multi-step job on the user's files
  or computer — organise, rename, edit, summarise into a file, run a
  command"), `requires_agent=True` (only offered when `[agent].enabled`).
- Service: `POST /agent/approve`, `POST /agent/deny`, `POST /agent/cancel`,
  `GET /agent/runs`, `POST /agent/runs/{id}/undo`.
- Frontend: an `agent` card that streams steps (collapsible like the
  "Thought for Ns" status), with inline grant / command approval rows and a
  diff view for writes.
- CLI: `io agent "<goal>"` with y/n prompts for gates.

## Config

```toml
[agent]
enabled = false
max_steps = 24
max_wall_s = 300
num_ctx = 16384
tool_output_chars = 8000
shell_enabled = true
shell_timeout_s = 60
shell_network = false        # default for the approval card's toggle
```

## Phasing

1. **Read-only loop** — tools.py, fs.py read tools, loop.py, `agent_step` on
   Local + Fake + Anthropic, audit tables, CLI. Useful already: "find every
   note that mentions the lease and tell me the renewal date".
2. **Writes** — grants, write/edit/move/delete, pre-images, undo, cards.
3. **Shell** — shell.py, isolation, approval card.
4. **UI** — streaming agent card, diff view, runs list.

## Testing

TDD per module. File tools against real `tmp_path` trees; audit against the
real `io_test` database (never mocked); the loop driven by FakeBackend scripts
(grant pause → resume, deny path, budget exhaustion, read-before-edit refusal,
path escape refusal via `..` and symlink); shell tests run `echo`/`false`/
`sleep` with tiny timeouts and assert network isolation with a socket probe
when bwrap is present. An opt-in `IO_OLLAMA_TESTS` suite runs three canned
tasks end-to-end on the configured local model as a quality signal.

## Open questions

- Should a grant optionally persist ("always let IO edit ~/Notes")? Not in v1.
- Windows shell isolation has no bwrap equivalent; v1 shows "not isolated".
