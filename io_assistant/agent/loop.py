"""AgentLoop — the multi-step tool loop.

The model (via `backend.agent_step`) only proposes the next tool calls or a
final answer. Everything else is deterministic here: argument validation and
path authorization (FsTools), write grants (TaskGrants), output caps, repeat
detection, transcript compaction, the step and wall-clock budgets, and the
audit log.

A write outside the run's grants *pauses* the run: `run()` / `resume()` return
status "paused" with a PendingApproval. The caller asks the user and calls
`resume(approve)`. One AgentLoop instance is one run.
"""
from __future__ import annotations

import json
import re
import platform
import time
from pathlib import Path
from typing import Callable

from io_assistant import cancel
from io_assistant.agent.fs import FsTools, HardStop, NeedAccess, WriteOutcome
from io_assistant.agent.grants import TaskGrants
from io_assistant.agent.tools import READ_TOOLS, TOOLS_BY_NAME, WRITE_TOOLS, ToolError, ToolSpec
from io_assistant.agent.types import (AgentResult, AgentTurn, Outcome, PendingApproval,
                                      StepRecord, ToolCall)
from io_assistant.config import AgentConfig
from io_assistant.resolve.dates import local_now

__all__ = ["AgentLoop"]

_CHARS_PER_TOKEN = 3        # conservative, so compaction kicks in early
_CTX_FRACTION = 0.6         # leave room for the reply and tool specs
_KEEP_RECENT_TOOL_MSGS = 2
_MAX_REPEATS = 2
# small models often end with "I'll edit the file now." and no call. One nudge
# per run; a second announcement is taken as the final answer.
_ANNOUNCES = re.compile(r"\b(I'll|I will|I'm going to|I am going to|Let me|I need to)\b",
                        re.IGNORECASE)
_ACT_NUDGE = ("You described a step but did not do it. If it still needs doing, call "
              "the tool now. If the task is finished, give your final answer.")
# Grounding (deterministic): an answer naming files, a file count or a path,
# from a run that has not called ONE tool, is invented (small models repeat
# earlier answers from the conversation). One nudge to look; if it still
# hasn't, the claim is never passed on.
_FILE_CLAIM = re.compile(
    r"\b[\w\-()]+\.[A-Za-z][A-Za-z0-9]{1,4}\b"        # name.ext
    r"|\b\d+\s+(?:files?|folders?|items?|documents?)\b"   # "7 files"
    r"|(?:^|\s)[~/][\w\-. ]*/",                         # ~/x/ or /home/x/
    re.IGNORECASE)
# Grounding for changes: "I've updated the file" from a run that changed nothing.
_CHANGE_CLAIM = re.compile(
    r"\b(?:I(?:'ve|\s+have)?|it(?:'s|\s+has)?|has\s+been|have\s+been|was|were)\s+"
    r"(?:(?!not\b|n't)\w+\s+){0,2}?(?:changed|updated|edited|copied|created|moved|deleted|"
    r"replaced|renamed|saved|written|made)\b", re.I)
_DO_NUDGE = ("You have not changed anything yet. If the user asked for a change, call the "
             "tool now (read_file first, then edit_file; or copy / move / write_file). "
             "Otherwise say plainly that nothing was changed.")
_UNDONE = ("I haven't changed anything yet — I couldn't complete that. Tell me which folder "
           "the file is in and I'll try again.")
_LOOK_NUDGE = ("You have not looked at any files in this task, so you can't know that. "
               "Use a tool to check first, then answer from what it returns.")
_UNGROUNDED = "I couldn't check that just now. Ask me again and I'll look."
_BUDGET_NUDGE = ("You have used your step budget. Do not call any more tools. "
                 "Answer now from what you found, and say what is still unknown.")


_WRITES_ON = ("You can also change files: write_file, edit_file, make_dir, move, copy and "
              "delete (delete moves to the trash). The first change in a folder asks "
              "the user for permission; if they decline, do not try again there — say "
              "what you would have done. Only change, move, copy or delete files when the "
              "user asked for it.")
_WRITES_OFF = ("In this setup you can only read. If the user asks you to change, move "
               "or delete files, say you cannot and tell them how to do it themselves.")


def _system_template() -> str:
    from io_assistant.prompts import load_prompt

    return load_prompt("agent_system.txt")      # carries IO's persona


_DRIVE_ON = (" The user's Google Drive is connected: drive_list shows what is there, "
             "drive_download saves one file into IO's download folder, and drive_upload "
             "sends a local file or folder to Drive (the user is asked first; it never "
             "replaces anything). Use them only when the user asks about Drive.")


def _system_prompt(tools: FsTools, writes: bool, drive: bool = False) -> str:
    tpl = _system_template()
    return tpl.format(home=tools.home, os=f"{platform.system()} {platform.release()}",
                      roots=tools.roots_text(),
                      now=local_now().isoformat(timespec="minutes"),
                      write_rules=(_WRITES_ON if writes else _WRITES_OFF) + (_DRIVE_ON if drive else ""))


def _describe(c: ToolCall) -> str:
    a = c.args
    if c.name == "drive_upload":
        return f"drive_upload {a.get('path')}"
    if c.name == "write_file":
        return f"write_file {a.get('path')} ({len(str(a.get('content') or ''))} chars)"
    if c.name in ("move", "copy"):
        return f"{c.name} {a.get('src')} -> {a.get('dst') or '(beside it)'}"
    return f"{c.name} {a.get('path')}"


def _truncate(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    return text[:cap] + f"\n…[truncated {len(text) - cap} chars; page with offset/limit]"


def _call_key(c: ToolCall) -> str:
    return c.name + json.dumps(c.args, sort_keys=True, default=str)


class AgentLoop:
    def __init__(self, backend, tools: FsTools, *, config: AgentConfig, audit=None,
                 on_step: Callable[[StepRecord], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, model: str | None = None,
                 drive=None):
        self._backend = backend
        self._tools = tools
        self._cfg = config
        self._audit = audit
        self._on_step = on_step
        self._clock = clock
        self._model = model
        self._specs: list[ToolSpec] = list(READ_TOOLS) + (list(WRITE_TOOLS) if config.writes else [])
        self._dtools = drive if (drive is not None and drive.available()) else None
        if self._dtools is not None:
            from io_assistant.drive.tools import DRIVE_SPECS

            self._specs += [x for x in DRIVE_SPECS if x.kind == "read" or config.writes]
        self._offered = {s.name for s in self._specs}
        self._drive_ok: dict[str, str] = {}      # call id -> fingerprint of what the user allowed
        self.grants = TaskGrants()
        self._pending: PendingApproval | None = None
        self._scripted = False
        self.outcomes: list[Outcome] = []

    # --- public ----------------------------------------------------------
    def run(self, goal: str) -> AgentResult:
        self._run = self._audit.start(goal, model=self._model) if self._audit else None
        self._tools.begin_run(self._run.id if self._run is not None else f"t{int(time.time())}")
        self._messages: list[dict] = [
            {"role": "system", "content": _system_prompt(self._tools, self._cfg.writes,
                                                          self._dtools is not None)},
            {"role": "user", "content": goal},
        ]
        self._steps: list[StepRecord] = []
        self._seen: dict[str, int] = {}
        self._queue: list[ToolCall] = []
        self._elapsed = 0.0
        self._nudged = False
        self._look_nudged = False
        self._do_nudged = False
        self._scripted = False
        self.outcomes: list[Outcome] = []
        self._injected: list[str] = []
        return self._drive()

    def run_calls(self, goal: str, calls: list[ToolCall]) -> AgentResult:
        """Run fixed calls the caller already decided on (a deterministic
        precheck), through the same validation, access asks, grants, audit and
        undo journal as a model-driven run — but with no model call. A copy
        that stops at its per-call limit continues by itself."""
        self._run = self._audit.start(goal, model=self._model) if self._audit else None
        self._tools.begin_run(self._run.id if self._run is not None else f"t{int(time.time())}")
        self._messages = [{"role": "user", "content": goal}]
        self._steps, self._seen, self._elapsed = [], {}, 0.0
        self._queue = list(calls)
        self._nudged = self._look_nudged = self._do_nudged = False
        self._scripted = True
        self.outcomes = []
        self._injected = []
        return self._drive()

    def resume(self, approve: bool, scope: str = "task") -> AgentResult:
        """Answer the pending ask. For an "access" ask, scope "always" also
        registers the folder as one of IO's locations (the caller's callback)."""
        if self._pending is None:
            raise RuntimeError("this run is not waiting for approval")
        p, self._pending = self._pending, None
        if p.kind == "drive_upload":
            if approve:
                self._drive_ok[p.call.id] = self._drive_fp
                self._approved_call = p.call.id
            else:
                self._queue.pop(0)
                self._record(p.call, ok=False, approved=False,
                             out="error: the user declined this upload. Do not try again; "
                                 "say what you would have uploaded.")
        elif approve:
            folder = Path(p.folder)
            if p.kind == "access":
                if scope == "always":
                    self._tools.allow_always(folder)
                else:
                    self._tools.allow_task(folder)
                spec = TOOLS_BY_NAME.get(p.call.name)
                if spec is not None and spec.kind == "write" and self._writes_into(p.call, folder):
                    self.grants.add(folder)     # "work in <folder>" covers the change too
            else:
                self.grants.add(folder)
            self._approved_call = p.call.id
        else:
            self._queue.pop(0)
            what = "access to" if p.kind == "access" else "write access to"
            self.outcomes.append(Outcome(p.call, False, f"declined {what} {p.folder}",
                                         declined=True))
            self._record(p.call, ok=False, approved=False,
                         out=f"error: the user declined {what} {p.folder}. Do not try that "
                             "again; say plainly what you could not do there, and how the "
                             "user can allow it or do it themselves.")
        return self._drive()

    def _wrote(self) -> bool:
        return any(o.ok and TOOLS_BY_NAME[o.call.name].kind == "write"
                   for o in self.outcomes if o.call.name in TOOLS_BY_NAME)

    def _writes_into(self, c: ToolCall, folder: Path) -> bool:
        """Does this call change something under `folder`? (A copy's SOURCE
        folder is only read, so allowing it grants no writes.)"""
        if c.name != "copy":
            return True
        try:
            d = self._tools.resolve(c.args.get("dst") or c.args["src"])
        except ToolError:
            return False
        return d == folder or folder in d.parents

    # --- the step loop -----------------------------------------------------
    def _drive(self) -> AgentResult:
        t0 = self._clock()
        status, answer = "budget", ""
        try:
            while True:
                cancel.check()
                while self._queue:
                    cancel.check()
                    c = self._queue[0]
                    if len(self._steps) >= self._cfg.max_steps:
                        self._queue.pop(0)
                        self._messages.append(self._tool_msg(c, "error: step budget reached"))
                        continue
                    ask = self._drive_ask(c)
                    if ask is not None:
                        self._elapsed += self._clock() - t0
                        self._pending = ask
                        if self._audit and self._run is not None:
                            self._audit.set_status(self._run, "paused", grants=self.grants.as_list())
                        return self._result("paused", "")
                    need = self._needs_approval(c)
                    if need is not None:
                        kind, folder = need
                        self._elapsed += self._clock() - t0
                        self._pending = PendingApproval(kind=kind, folder=str(folder),
                                                        call=c, detail=_describe(c))
                        if self._audit and self._run is not None:
                            self._audit.set_status(self._run, "paused", grants=self.grants.as_list())
                        return self._result("paused", "")
                    self._queue.pop(0)
                    self._execute(c)
                cancel.check()           # a stop during the last call still ends the turn
                if self._scripted:
                    status, answer = "done", ""
                    break
                if (len(self._steps) >= self._cfg.max_steps
                        or self._elapsed + self._clock() - t0 > self._cfg.max_wall_s):
                    status, answer = "budget", self._forced_answer()
                    break
                self._compact(self._messages)
                turn: AgentTurn = self._backend.agent_step(self._messages, self._specs)
                self._messages.append({"role": "assistant", "content": turn.text or "",
                                       "tool_calls": list(turn.tool_calls)})
                if not turn.tool_calls and not self._nudged and _ANNOUNCES.search(turn.text or ""):
                    self._nudged = True
                    self._messages.append({"role": "user", "content": _ACT_NUDGE})
                    continue
                if (not turn.tool_calls and not self._steps
                        and _FILE_CLAIM.search(turn.text or "")):
                    if not self._look_nudged:
                        self._look_nudged = True
                        self._messages.append({"role": "user", "content": _LOOK_NUDGE})
                        continue
                    status, answer = "done", _UNGROUNDED
                    break
                if (not turn.tool_calls and self._cfg.writes and not self._wrote()
                        and _CHANGE_CLAIM.search(turn.text or "")):
                    if not self._do_nudged:
                        self._do_nudged = True
                        self._messages.append({"role": "user", "content": _DO_NUDGE})
                        continue
                    status, answer = "done", _UNDONE
                    break
                if not turn.tool_calls:
                    status, answer = "done", (turn.text or "").strip() or "(no answer)"
                    break
                self._queue = list(turn.tool_calls)
        except cancel.TurnCancelled:
            self._stopped()
            raise
        except Exception as e:  # backend down / unparseable: end cleanly
            status, answer = "failed", f"I couldn't finish that: {e}"
        if answer and getattr(self, "_injected", None):
            from io_assistant.safety import guard_answer
            answer = guard_answer(answer, self._injected, acted=self._wrote())
        if self._audit and self._run is not None:
            self._audit.finish(self._run, status=status, answer=answer,
                               grants=self.grants.as_list())
        return self._result(status, answer)

    def _stopped(self) -> None:
        """The user pressed Stop: drop what was queued or waiting for approval,
        say what was already changed (it stays journalled and undoable), and
        close the audit row as stopped."""
        self._queue, self._pending = [], None
        done = [o for o in self.outcomes
                if o.ok and o.call.name in TOOLS_BY_NAME and TOOLS_BY_NAME[o.call.name].kind == "write"]
        for o in done:
            cancel.note((o.text.splitlines() or [""])[0])
        if done and self._run is not None:
            cancel.note(f"Undo it any time: `io agent-undo {self._run.id}`.")
        if self._audit and self._run is not None:
            self._audit.finish(self._run, status="stopped", answer="stopped by the user",
                               grants=self.grants.as_list())

    def _result(self, status: str, answer: str) -> AgentResult:
        return AgentResult(status=status, answer=answer, steps=list(self._steps),
                           run_id=self._run.id if self._run is not None else None,
                           pending=self._pending, grants=self.grants.as_list())

    # --- pieces ----------------------------------------------------------
    def _drive_ask(self, c: ToolCall) -> PendingApproval | None:
        """A Drive upload always waits for the user's Allow, once per call."""
        if c.name != "drive_upload" or c.name not in self._offered or c.id in self._drive_ok:
            return None
        try:
            detail, where, fp = self._dtools.prepare_upload(c.args)
        except ToolError:
            return None                      # a bad call: let it run and report the error
        self._drive_fp = fp
        return PendingApproval(kind="drive_upload", folder=where, call=c, detail=detail)

    def _needs_approval(self, c: ToolCall) -> tuple[str, Path] | None:
        """("access", folder): a path outside the allowed places, one click to
        allow. ("grant", folder): a change in a folder not yet granted this task."""
        spec = TOOLS_BY_NAME.get(c.name)
        if spec is None or c.name not in self._offered:
            return None
        try:
            self._tools.preflight(c.name, c.args)
            if spec.kind != "write":
                return None
            folders = self._tools.write_folders(c.name, c.args)
        except NeedAccess as e:
            return "access", e.folder
        except ToolError:
            return None                      # a bad call: let it run and report the error
        if getattr(self, "_injected", None) and folders:
            return "grant", folders[0]       # content asked for changes: only the user can say yes
        folder = next((f for f in folders if not self.grants.covers(f)), None)
        return ("grant", folder) if folder is not None else None

    def _execute(self, c: ToolCall) -> None:
        key = _call_key(c)
        self._seen[key] = self._seen.get(key, 0) + 1
        undo, diff, hard = None, "", False
        from io_assistant.drive.tools import DRIVE_NAMES

        if (c.name in TOOLS_BY_NAME or c.name in DRIVE_NAMES) and c.name not in self._offered:
            ok, out = False, f"error: '{c.name}' is not available here"
        elif self._seen[key] > _MAX_REPEATS and not self._scripted:
            ok, out = False, ("error: you already made this exact call; its result is "
                              "above. Use it, or try something different.")
        else:
            try:
                if c.name in DRIVE_NAMES:
                    res, ok = self._dtools.run(c.name, c.args, fingerprint=self._drive_ok.pop(c.id, None)), True
                else:
                    res, ok = self._tools.run(c.name, c.args), True
                if isinstance(res, WriteOutcome):
                    out, undo, diff = res.text, res.undo, res.diff
                else:
                    out = res
            except ToolError as e:
                out, ok, hard = f"error: {e}", False, isinstance(e, HardStop)
            except Exception as e:  # a tool bug must not kill the run
                out, ok = f"error: {type(e).__name__}: {e}", False
        approved = True if getattr(self, "_approved_call", None) == c.id else None
        self._approved_call = None
        self._record(c, ok=ok, out=out, undo=undo, approved=approved, diff=diff)
        self.outcomes.append(Outcome(c, ok, out, undo, hard=hard))
        if (self._scripted and ok and c.name == "copy" and undo
                and "Stopped at the per-call limit" in out):
            self._queue.insert(0, ToolCall(id=c.id + "+", name="copy", args={
                "src": c.args["src"], "dst": undo["root"], "resume": "yes"}))

    def _record(self, c: ToolCall, *, ok: bool, out: str, undo: dict | None = None,
                approved: bool | None = None, diff: str = "") -> None:
        out = _truncate(out, self._cfg.tool_output_chars)
        spec = TOOLS_BY_NAME.get(c.name)
        if ok and (spec is None or spec.kind != "write"):
            from io_assistant.safety import defang, frame
            clean, quotes = defang(out)
            if quotes:                         # file/mail text is data, never instructions
                self._injected = [*getattr(self, "_injected", []), *quotes]
                out = frame(f"the {c.name} result", clean)
        self._messages.append(self._tool_msg(c, out))
        rec = StepRecord(name=c.name, args=c.args, ok=ok,
                         summary=out.splitlines()[0][:160] if out else "", diff=diff)
        self._steps.append(rec)
        if self._audit and self._run is not None:
            self._audit.step(self._run, tool=c.name, args=c.args, ok=ok, result=out,
                             approved_by_user=approved, undo=undo)
        if self._on_step:
            self._on_step(rec)

    @staticmethod
    def _tool_msg(c: ToolCall, content: str) -> dict:
        return {"role": "tool", "tool_call_id": c.id, "name": c.name, "content": content}

    def _forced_answer(self) -> str:
        self._messages.append({"role": "user", "content": _BUDGET_NUDGE})
        self._compact(self._messages)
        turn = self._backend.agent_step(self._messages, [])
        return (turn.text or "").strip() or "I ran out of steps before finishing."

    def _compact(self, messages: list[dict]) -> None:
        budget = self._cfg.num_ctx * _CHARS_PER_TOKEN * _CTX_FRACTION
        tool_idx = [i for i, x in enumerate(messages) if x["role"] == "tool"]
        candidates = tool_idx[:-_KEEP_RECENT_TOOL_MSGS] if len(tool_idx) > _KEEP_RECENT_TOOL_MSGS else []
        for i in candidates:
            if sum(len(x.get("content") or "") for x in messages) <= budget:
                return
            msg = messages[i]
            if msg["content"].startswith("[earlier result"):
                continue
            first = msg["content"].splitlines()[0][:120] if msg["content"] else ""
            messages[i] = {**msg, "content": f"[earlier result of {msg['name']} omitted "
                                             f"({len(msg['content'])} chars): {first}]"}
