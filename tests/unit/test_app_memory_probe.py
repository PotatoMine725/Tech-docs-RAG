"""Memory Phase 0: `scripts/benchmark/app_memory_probe.py` and `process_memory.py`. Offline: no model, no server."""
import os
import sys

import pytest

from knowledge_assistant.application.generation.answer_question import (
    INSUFFICIENT_SENTINEL,
    parse_answer_json,
    parse_answer_text,
)
from knowledge_assistant.core.interfaces.llm import LLMRequest
from scripts.benchmark import app_memory_probe as probe
from scripts.benchmark import process_memory


def test_the_server_command_pins_the_fixed_runtime_including_cache_ram_0():
    cmd = probe.llama_server_command("llama-server.exe", "m.gguf", alias="qwen", port=8123, threads=4)
    joined = " ".join(cmd)
    assert cmd[0] == "llama-server.exe"
    for flags in ("--cache-ram 0", "-c 4096", "-t 4", "-ngl 0", "--parallel 1", "--seed 42",
                  "--alias qwen", "--port 8123", "--host 127.0.0.1", "-m m.gguf"):
        assert flags in joined
    assert "--jinja" in cmd


def test_the_stub_llm_answers_insufficient_in_both_answer_formats():
    stub = probe.StubLLM()
    as_json = stub.generate(LLMRequest(prompt="p", response_schema={"type": "object"}))
    as_text = stub.generate(LLMRequest(prompt="p"))
    assert parse_answer_json(as_json.text)["insufficient"] is True
    assert as_text.text.startswith(INSUFFICIENT_SENTINEL)
    assert parse_answer_text(as_text.text)["insufficient"] is True
    assert as_json.model_used == "stub"


def test_the_sync_executor_delivers_results_and_errors():
    got = []
    probe.sync_executor(lambda: 41 + 1, got.append, lambda e: got.append(("err", e)))
    boom = ValueError("x")

    def fail():
        raise boom

    probe.sync_executor(fail, got.append, lambda e: got.append(("err", e)))
    assert got == [42, ("err", boom)]


def test_summary_table_has_one_row_per_stage_and_dashes_without_a_server():
    results = [
        {"scenario": "local", "llm": "stub", "samples": [
            {"stage": "start", "python": {"working_set": 20.4, "private": 10.0, "peak_working_set": 21.0}, "llama": None},
            {"stage": "first_query", "python": {"working_set": 600.6, "private": 590.0, "peak_working_set": 850.0},
             "llama": {"working_set": 1500.0, "private": 1400.0, "peak_working_set": 1600.0}},
        ]},
    ]
    table = probe.summary_table(results)
    lines = table.splitlines()
    assert lines[0].startswith("| Scenario | LLM | Stage |")
    assert "| local | stub | start | 20 | 10 | 21 | — | — | — | 20 |" in lines
    assert "| local | stub | first_query | 601 | 590 | 850 | 1500 | 1400 | 1600 | 2101 |" in lines


def test_question_list_cycles_when_more_are_asked_than_exist():
    assert probe.take_questions(["a", "b"], 5) == ["a", "b", "a", "b", "a"]


@pytest.mark.skipif(os.name != "nt", reason="Windows process counters")
def test_process_memory_reads_this_process_by_handle_and_by_pid():
    own = process_memory.memory_mb()
    by_pid = process_memory.memory_mb(os.getpid())
    assert set(own) == {"working_set", "peak_working_set", "private", "peak_private"}
    assert own["working_set"] > 0 and own["peak_working_set"] >= own["working_set"]
    assert abs(by_pid["working_set"] - own["working_set"]) < 50


@pytest.mark.skipif(os.name != "nt", reason="Windows process counters")
def test_process_memory_of_a_process_that_does_not_exist_is_empty():
    assert process_memory.memory_mb(2**31 - 3) == {}


@pytest.mark.skipif(os.name == "nt", reason="non-Windows fallback")
def test_process_memory_is_empty_off_windows():  # pragma: no cover - CI is Windows today
    assert process_memory.memory_mb() == {} and sys.platform != "win32"
