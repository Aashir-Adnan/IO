"""AgentLoop — the multi-step tool loop.

The model (via `backend.agent_step`) only proposes the next tool calls or a
final answer. Everything else is deterministic here: argument validation and
path authorization (FsTools), output caps, repeat detection, transcript
compaction, the step and wall-clock budgets, and the audit log.
"""
from __future__ import annotations

import json
import platform
import time
from importlib import resources
from typing import Callable

from io_assistant.agent.fs import FsTools
from io_assistant.agent.tools import READ_TOOLS, ToolError, ToolSpec
from io_assistant.agent.types import AgentResult, AgentTurn, StepRecord, ToolCall
from io_assistant.config import AgentConfig
from io_assistant.resolve.dates import local_now

__all__ = ["AgentLoop"]

_CHARS_PER_TOKEN = 3        # conservative, so compaction kicks in early
_CTX_FRACTION = 0.6         # leave room for the reply and tool specs
_KEEP_RECENT_TOOL_MSGS = 2
_MAX_REPEATS = 2
_BUDGET_NUDGE = ("You have used your step budget. Do not call any more tools. "
                 "Answer now from what you found, and say what is still unknown.")


def _system_prompt(tools: FsTools) -> str:
    tpl = resources.files("io_assistant.prompts").joinpath("agent_system.txt").read_text()
    return tpl.format(home=tools.home, os=f"{platform.system()} {platform.release()}",
                      roots=tools.roots_text(),
                      now=local_now().isoformat(timespec="minutes"))


def _truncate(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    return text[:cap] + f"\n…[truncated {len(text) - cap} chars; page with offset/limit]"


def _call_key(c: ToolCall) -> str:
    return c.name + json.dumps(c.args, sort_keys=True, default=str)


class AgentLoop:
    def __init__(self, backend, tools: FsTools, *, config: AgentConfig, audit=None,
                 on_step: Callable[[StepRecord], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, model: str | None = None):
        self._backend = backend
        self._tools = tools
        self._cfg = config
        self._audit = audit
        self._on_step = on_step
        self._clock = clock
        self._model = model
        self._specs: list[ToolSpec] = list(READ_TOOLS)

    def run(self, goal: str) -> AgentResult:
        run = self._audit.start(goal, model=self._model) if self._audit else None
        messages: list[dict] = [
            {"role": "system", "content": _system_prompt(self._tools)},
            {"role": "user", "content": goal},
        ]
        steps: list[StepRecord] = []
        seen: dict[str, int] = {}
        t0 = self._clock()
        status, answer = "budget", ""
        try:
            while True:
                if len(steps) >= self._cfg.max_steps or self._clock() - t0 > self._cfg.max_wall_s:
                    answer = self._forced_answer(messages)
                    status = "budget"
                    break
                self._compact(messages)
                turn: AgentTurn = self._backend.agent_step(messages, self._specs)
                messages.append({"role": "assistant", "content": turn.text or "",
                                 "tool_calls": list(turn.tool_calls)})
                if not turn.tool_calls:
                    status, answer = "done", (turn.text or "").strip() or "(no answer)"
                    break
                for c in turn.tool_calls:
                    if len(steps) >= self._cfg.max_steps:
                        messages.append(self._tool_msg(c, "error: step budget reached"))
                        continue
                    steps.append(self._execute(c, messages, seen, run))
        except Exception as e:  # backend down / unparseable: end cleanly
            status, answer = "failed", f"I couldn't finish that: {e}"
        if self._audit and run is not None:
            self._audit.finish(run, status=status, answer=answer)
        return AgentResult(status=status, answer=answer, steps=steps,
                           run_id=run.id if run is not None else None)

    # --- pieces ----------------------------------------------------------
    def _execute(self, c: ToolCall, messages: list[dict], seen: dict[str, int], run) -> StepRecord:
        key = _call_key(c)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > _MAX_REPEATS:
            ok, out = False, ("error: you already made this exact call; its result is "
                              "above. Use it, or try something different.")
        else:
            try:
                out, ok = self._tools.run(c.name, c.args), True
            except ToolError as e:
                out, ok = f"error: {e}", False
            except Exception as e:  # a tool bug must not kill the run
                out, ok = f"error: {type(e).__name__}: {e}", False
        out = _truncate(out, self._cfg.tool_output_chars)
        messages.append(self._tool_msg(c, out))
        rec = StepRecord(name=c.name, args=c.args, ok=ok,
                         summary=out.splitlines()[0][:160] if out else "")
        if self._audit and run is not None:
            self._audit.step(run, tool=c.name, args=c.args, ok=ok, result=out)
        if self._on_step:
            self._on_step(rec)
        return rec

    @staticmethod
    def _tool_msg(c: ToolCall, content: str) -> dict:
        return {"role": "tool", "tool_call_id": c.id, "name": c.name, "content": content}

    def _forced_answer(self, messages: list[dict]) -> str:
        messages.append({"role": "user", "content": _BUDGET_NUDGE})
        self._compact(messages)
        turn = self._backend.agent_step(messages, [])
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
