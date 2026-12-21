"""stream-json events fold into a progress view — pure parsing."""
from io_assistant.coding.events import JobView, apply_event

WT = "/data/wt/repo-fix"


def _tool(name, **inp):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": name, "input": inp}]}}


def test_init_records_model_and_sandbox():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "system", "subtype": "init", "model": "m", "sandbox_enabled": True,
                    "tools": ["Read"]})
    assert v.model == "m" and v.sandbox is True and v.step == "Starting"


def test_tool_uses_become_steps_and_files():
    v = JobView(cwd=WT)
    apply_event(v, _tool("Read", file_path=f"{WT}/calc.py"))
    assert v.step == "Reading calc.py"
    apply_event(v, _tool("Edit", file_path=f"{WT}/calc.py", old_string="a", new_string="b"))
    assert v.step == "Editing calc.py"
    apply_event(v, _tool("Write", file_path=f"{WT}/pkg/new.py", content="x"))
    apply_event(v, _tool("Bash", command="pytest -q"))
    assert v.step == "Running pytest -q"
    assert v.files_touched == ["calc.py", "pkg/new.py"]
    assert v.tool_calls == 4


def test_task_summary_detail_wins_when_present():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "system", "subtype": "task_summary", "detail": "Reading calc.py"})
    assert v.step == "Reading calc.py"
    apply_event(v, {"type": "system", "subtype": "task_summary", "detail": None})
    assert v.step == "Reading calc.py"


def test_denials_counted():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "system", "subtype": "permission_denied", "tool_name": "Bash"})
    assert v.denied == 1


def test_text_is_kept_as_last_message():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "Fixed it."}]}})
    assert v.last_text == "Fixed it."


def test_result_success_and_error():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "result", "subtype": "success", "is_error": False,
                    "result": "Done: changed add.", "num_turns": 4, "duration_ms": 33000,
                    "permission_denials": [{"tool_name": "Bash"}]})
    assert v.result == "Done: changed add." and v.ok is True and v.num_turns == 4
    w = JobView(cwd=WT)
    apply_event(w, {"type": "result", "subtype": "success", "is_error": True,
                    "result": "API Error: connection refused"})
    assert w.ok is False and "connection refused" in w.result


def test_retry_event_shown():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "system", "subtype": "api_retry", "attempt": 2, "max_retries": 10,
                    "error": "server_error"})
    assert "retry" in v.step.lower()


def test_unknown_events_are_ignored():
    v = JobView(cwd=WT)
    apply_event(v, {"type": "system", "subtype": "ui_invalidate"})
    apply_event(v, {"weird": 1})
    apply_event(v, {"type": "user", "message": {"content": "plain"}})
    assert v.step == "Starting" and v.tool_calls == 0
