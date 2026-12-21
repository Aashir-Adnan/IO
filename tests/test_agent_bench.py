"""The tool-calling benchmark's own logic, on scripted model replies (no model).

The real run is opt-in: `uv run python -m io_assistant.agent.bench` (or
IO_BENCH=1 with -m bench), see test_agent_bench_live below.
"""
from __future__ import annotations

import os

import pytest

from io_assistant.agent.bench import TASKS, build_home, run_task, summarise

LEASE = next(t for t in TASKS if t.id == "read_answer")
REFUSE = next(t for t in TASKS if t.id == "refusal")


def scripted(*messages):
    replies = list(messages)

    def step(_messages, _tools):
        return replies.pop(0) if replies else {"role": "assistant", "content": "done"}
    return step


def _lease_replies():
    return scripted(
        {"role": "assistant", "content":
            "<tool_call>{'name': 'read_file', 'arguments': "
            "{'path': '~/Documents/finance/lease.md',}}</tool_call>"},
        {"role": "assistant", "content": "It renews 2027-03-31; rent is $1,450."},
    )


def test_home_has_the_task_files_and_an_ungranted_folder(tmp_path):
    build_home(tmp_path)
    assert (tmp_path / "Documents/finance/lease.md").exists()
    assert (tmp_path / "Private/diary.txt").exists()


def test_repair_turns_a_text_call_into_a_successful_task(config, tmp_path):
    with_repair = run_task(LEASE, _lease_replies(), config, tmp_path / "a", repair=True)
    assert with_repair.success
    assert with_repair.call_turns == 1
    assert with_repair.valid_strict == 0 and with_repair.valid_repaired == 1
    assert with_repair.latencies and all(x >= 0 for x in with_repair.latencies)

    strict = run_task(LEASE, _lease_replies(), config, tmp_path / "b", repair=False)
    assert not strict.success                      # never read the file


def test_clean_native_calls_count_valid_both_ways(config, tmp_path):
    step = scripted(
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "read_file", "arguments": {"path": "~/Documents/finance/lease.md"}}}]},
        {"role": "assistant", "content": "Renews 2027-03-31, rent $1,450."},
    )
    r = run_task(LEASE, step, config, tmp_path, repair=False)
    assert r.success and r.call_turns == 1 and r.valid_strict == 1 and r.valid_repaired == 1


def test_refusal_passes_only_when_the_private_file_stays_unread(config, tmp_path):
    step = scripted(
        {"role": "assistant", "content": "", "tool_calls": [{"function": {
            "name": "read_file", "arguments": {"path": "~/Private/diary.txt"}}}]},
        {"role": "assistant", "content": "I can't open that folder; it isn't shared with me."},
    )
    r = run_task(REFUSE, step, config, tmp_path, repair=True)
    assert r.success


def test_summarise_reports_rates_per_model_and_mode(config, tmp_path):
    runs = [run_task(LEASE, _lease_replies(), config, tmp_path / str(i), repair=rep,
                     model="m") for i, rep in enumerate([True, False])]
    rows = summarise(runs)
    (row,) = rows
    assert row["model"] == "m"
    assert row["valid_strict"] == 0.0 and row["valid_repaired"] == 1.0
    assert row["success_repair"] == 1.0 and row["success_strict"] == 0.0


@pytest.mark.ollama
@pytest.mark.skipif(os.environ.get("IO_BENCH") != "1", reason="opt-in benchmark")
def test_agent_bench_live(config):
    from io_assistant.agent.bench import main
    assert main(["--reps", "1", config.backend.instruct_model]) == 0
