# Claude Code handoff — "I want <work> done on <project>" (2026-12-21)

IO hands coding work on one of the user's own git projects to Claude Code,
running headless against a **local** model, in an isolated worktree. IO shows
progress, reports the result (summary, diff stat, branch) and merges only when
the user says so.

Off by default: `[coding] enabled = false`.

## Decisions (orchestrator brief)

- **Route A**: IO runs `claude -p "<task>" --output-format stream-json
  --verbose` with `ANTHROPIC_BASE_URL` pointed at Ollama's
  Anthropic-compatible API (`/v1/messages`, local server, no key check;
  `ANTHROPIC_AUTH_TOKEN=ollama`, `ANTHROPIC_API_KEY=""`).
- **Route B** (claude-code-local proxy on llama.cpp) is the fallback if A is
  slow or unreliable. The model server is one setting,
  `[coding] server = "ollama"` + `base_url`; B later = a new `server` value and
  a launcher. Not built.

## What is deterministic (Python) and what is the model

| step | who |
|---|---|
| recognising a handoff request (`coding/intent.py`) | regex shapes |
| finding the project folder (`coding/projects.py`) | walk of the folders IO may already read (`[files].allowlist_roots` + registered paths) for git repos whose folder name matches, case/separator-insensitive. 0 → "not found", 2+ → "which one?" gate (answer by number or path). The model never picks a folder. |
| worktree + branch `io/<slug>` (`coding/gitops.py`) | git |
| permissions (`coding/launch.py`) | fixed CLI flags + a settings JSON |
| which test/build commands are allowed (`coding/launch.py`) | detected from project files (pyproject/package.json/Cargo.toml/go.mod/Makefile) + `[coding].extra_commands` |
| progress (`coding/events.py`) | parse of stream-json events |
| commit, diff stat, merge, cancel | git / signals |
| **the coding itself** | the model, inside Claude Code |

No IO model call is added. The IO chat model is not consulted for any of it.

## Isolation and permissions

Each handoff gets `git worktree add -b io/<slug> <data>/coding/worktrees/<repo>-<slug> HEAD`
— outside the user's checkout, which is never touched until a merge.

Claude Code is launched with:

- `--bare` (local mode): no CLAUDE.md/hooks/plugins/keychain, auth only from
  env; keeps the prompt small for a small model.
- `--restricted`: ignores user/project/local settings files (a repo's own
  `.claude/settings.json` can't widen permissions), confines file tools to the
  working directory, refuses bypassPermissions.
- `--tools Read,Edit,Write,Glob,Grep,Bash`, `--permission-mode acceptEdits`,
  `--permission-prompts none` (anything that would prompt is denied — there
  is no one to ask), `--allowedTools` = file tools + `Bash(<cmd>*)` for each
  detected test/build command, `--disallowedTools` WebFetch, WebSearch, git
  push/remote, curl/wget.
- `--settings <json>` written to IO's data dir (not the worktree): the same
  permissions, plus `sandbox.enabled = true`,
  `allowUnsandboxedCommands = false` — Bash runs inside bubblewrap with writes
  limited to the worktree and no network. Needed because an allowed test
  command runs code the model can write (a test file is code).
- `--no-session-persistence`, `--model [coding].model`.

Environment: `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_TELEMETRY=1`,
`DISABLE_AUTOUPDATER=1`, `DISABLE_ERROR_REPORTING=1`,
`CLAUDE_CODE_DISABLE_TERMINAL_TITLE=1`; `ANTHROPIC_DEFAULT_HAIKU_MODEL` and
`CLAUDE_CODE_SUBAGENT_MODEL` = the same local model so background calls stay
local. The user's `ANTHROPIC_API_KEY` is dropped from the child env.

**Opt-in "real Claude"**: `[coding] real_claude = true` drops the base-URL
override and `--bare`, so Claude Code uses the user's own login. This is the
one path where project code leaves the machine (to Anthropic). Default off.

IO never bundles Claude Code. Missing `claude` → a message with the install
command.

## Running

`HandoffManager` (one job at a time — one model fits the GPU):

1. `backend.release()` (IO's chat model out of VRAM).
2. spawn `claude` in its own process group, read stdout lines in a thread,
   fold each event into a `JobView` (current step, files touched, tool calls,
   elapsed) and append the raw line to `<data>/coding/jobs/<id>.jsonl`.
3. on exit: `git add -A && git commit` in the worktree (IO commits, Claude
   has no git), diff stat vs the base commit, final summary = the `result`
   text. Unload the coding model (`keep_alive: 0`), then `backend.warm()` in
   the background.
4. cancel = SIGTERM to the group, SIGKILL after 5 s; the worktree is kept.
5. wall limit `[coding].max_minutes` → cancel with status `timeout`.

Merge ("merge it" → confirm gate → yes): in the user's checkout, refuse if
tracked files are modified; `git merge --no-ff --no-edit io/<slug>`; on
conflict `git merge --abort` and say so. Success removes the worktree and the
branch. **Never push.**

Jobs live in memory (lost on restart; the branch and worktree stay on disk).

## Surfaces

- Chat: the precheck starts the job and answers with a `coding` card; the
  card polls `GET /coding/jobs/{id}` and shows step / files / elapsed, a Cancel
  button while running, summary + diff stat + branch + "Merge" when done.
- "cancel it" / "stop the coding job" → cancel (deterministic).
- "merge it" → confirm gate → merge.
- Routes: `GET /coding/jobs`, `GET /coding/jobs/{id}`,
  `POST /coding/jobs/{id}/cancel`.

## Known limits

- A chat turn while a job runs reloads IO's chat model and evicts the coding
  model (Ollama holds one); both get slower. Not gated.
- Small local models: see the e2e numbers in `.claude/knowledge/coding-handoff.md`.
