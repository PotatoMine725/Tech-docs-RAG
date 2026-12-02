"""Whole-app memory probe, fully local config (memory Phase 0, review 2026-12-02 §3). Measures; changes no default.

Runs the real desktop app (offscreen Qt, the production `wiring.build_real_port`) through one fixed scenario and
records the memory of the app process, and of `llama-server` when one is started, at every stage:

    start -> imports -> window -> first_query -> after_N_queries -> idle

Each scenario runs in its own child process, so its peaks are its own. Scenarios:
- `local`: EMBEDDING_PROVIDER=embeddinggemma, LLM_PROVIDER=llamacpp, RERANK_PROVIDER=none.
- `local-rerank`: the same with RERANK_PROVIDER=cross-encoder (needs RERANK_MODEL_DIR).
The embedding cache is a fresh file per scenario in the output folder: a warm cache would answer the questions
without loading the embedder and hide its memory.

Answer model: with `--llama-model` the probe starts `llama-server` with the fixed runtime of the local-LLM benchmark
(`-c 4096 -t 4 -ngl 0 --parallel 1 --jinja --seed 42 --cache-ram 0`, docs/plans/gate-calibration-v3.md) and stops
it afterwards. Without it, the answer call goes to an offline stub that always answers "insufficient": the app side
is then complete (retrieval, rerank, prompt, GUI) but the LLM server is not measured, and the report says so.

    python scripts/benchmark/app_memory_probe.py run --out data/experiments/memory/<stamp> \
        [--scenarios local local-rerank] [--llama-exe E:/models/llama.cpp/.../llama-server.exe \
         --llama-model E:/models/llm/.../model.gguf --llama-alias <id>] [--questions-count 10] [--idle-s 300]
    python scripts/benchmark/app_memory_probe.py report --out DIR

In a worktree, point CHROMA_PATH (and KEYWORD_INDEX_DIR in hybrid mode) at the main checkout's data. Windows only
(process counters); elsewhere the numbers are missing.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

from knowledge_assistant.core.interfaces.llm import LLMRequest, LLMResponse  # noqa: E402 - light (dataclasses)
from scripts.benchmark.golden_outputs import read_json, read_questions, run_meta, write_json  # noqa: E402
from scripts.benchmark.process_memory import memory_mb  # noqa: E402 - ctypes only

COMMON_ENV = {"EMBEDDING_PROVIDER": "embeddinggemma", "LLM_PROVIDER": "llamacpp"}
SCENARIOS = {
    "local": {"RERANK_PROVIDER": "none"},
    "local-rerank": {"RERANK_PROVIDER": "cross-encoder"},
}
DEFAULT_QUESTIONS = REPO_ROOT / "data/evaluation/questions/dev-v3.jsonl"
SERVER_CONTEXT = 4096  # the fixed runtime of the local-LLM benchmark and gate calibration


# ---------------------------------------------------------------------------------------------- pure helpers

def llama_server_command(exe: str, model: str, alias: str, port: int, threads: int = 4,
                         context: int = SERVER_CONTEXT) -> list[str]:
    """The fixed local-LLM runtime (ADR-0010 D1a: `--cache-ram 0`)."""
    return [exe, "-m", model, "-c", str(context), "-t", str(threads), "-ngl", "0", "--parallel", "1", "--jinja",
            "--seed", "42", "--cache-ram", "0", "--alias", alias, "--host", "127.0.0.1", "--port", str(port)]


class StubLLM:
    """Offline answer model: always "insufficient", in the format the prompt asks for. No network, no memory."""

    model = "stub"

    def generate(self, request: LLMRequest) -> LLMResponse:
        if request.response_schema is not None:
            text = json.dumps({"insufficient": True, "answer": "", "cited_passages": [],
                               "missing_information": "memory probe stub"})
        else:
            text = "[[INSUFFICIENT]] memory probe stub"
        return LLMResponse(text=text, model_used="stub", retry_count=0, fallback_used=False, prompt_tokens=None,
                           output_tokens=None, latency_ms=0.0)


def sync_executor(fn, on_ok, on_err) -> None:
    """The view-model's executor, run on the calling thread (the probe asks one question at a time)."""
    try:
        result = fn()
    except Exception as error:  # noqa: BLE001 - forwarded, as the Qt executor does
        on_err(error)
    else:
        on_ok(result)


def take_questions(questions: list[str], count: int) -> list[str]:
    return [questions[i % len(questions)] for i in range(count)]


def _mb(counters: dict | None, key: str) -> str:
    return str(round(counters[key])) if counters and key in counters else "—"


def summary_table(results: list[dict]) -> str:
    """One markdown row per (scenario, stage): app process, llama-server, and their working sets together (MB)."""
    lines = ["| Scenario | LLM | Stage | App WS | App private | App peak WS | Server WS | Server private | "
             "Server peak WS | Total WS |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for result in results:
        for s in result["samples"]:
            py, srv = s.get("python") or {}, s.get("llama") or {}
            total = py.get("working_set", 0.0) + srv.get("working_set", 0.0)
            lines.append(f"| {result['scenario']} | {result['llm']} | {s['stage']} | {_mb(py, 'working_set')} | "
                         f"{_mb(py, 'private')} | {_mb(py, 'peak_working_set')} | {_mb(srv, 'working_set')} | "
                         f"{_mb(srv, 'private')} | {_mb(srv, 'peak_working_set')} | {round(total)} |")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------- child: the app

def child(args: argparse.Namespace) -> None:
    server_pid = int(os.environ.get("PROBE_LLAMA_PID") or 0) or None
    start = time.perf_counter()
    samples: list[dict] = []

    def sample(stage: str) -> None:
        samples.append({"stage": stage, "t_s": round(time.perf_counter() - start, 2), "python": memory_mb(),
                        "llama": memory_mb(server_pid) if server_pid else None})
        print(f"[{args.scenario}] {stage}: app WS {_mb(samples[-1]['python'], 'working_set')} MB", file=sys.stderr)

    sample("start")
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))  # never overrides the scenario's variables (override=False)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from knowledge_assistant.presentation.desktop import wiring
    from knowledge_assistant.presentation.desktop.viewmodels.ask_viewmodel import AskViewModel
    from knowledge_assistant.presentation.desktop.windows.main_window import MainWindow

    sample("imports")
    if server_pid is None:
        wiring.create_llm = lambda *_, **__: StubLLM()  # the only change to the production wiring: no server
    port, sources = wiring.build_real_port(), wiring.load_source_titles()
    app = QApplication(sys.argv[:1])
    vm = AskViewModel(port, sync_executor, sources)
    window = MainWindow(vm)
    window.show()
    app.processEvents()
    sample("window")

    questions = take_questions([text for _, text in read_questions(args.questions)], args.questions_count)
    turns = []
    vm.set_arm(args.arm)
    for i, question in enumerate(questions):
        asked = time.perf_counter()
        vm.submit(question)
        app.processEvents()
        turn = vm.turns[-1]
        turns.append({"i": i, "state": turn.state.value, "seconds": round(time.perf_counter() - asked, 2),
                      "model": turn.result.model_used if turn.result else None, "error": turn.error_message[:300]})
        if i == 0:
            sample("first_query")
    sample(f"after_{len(questions)}_queries")

    idle_end = time.perf_counter() + args.idle_s
    while time.perf_counter() < idle_end:
        app.processEvents()
        time.sleep(0.5)
    sample("idle")
    window.close()
    app.processEvents()

    write_json(args.out, {
        "scenario": args.scenario,
        "llm": os.environ.get("LOCAL_LLM_MODEL") if server_pid else "stub",
        "meta": run_meta({"arm": args.arm, "questions_count": len(questions), "idle_s": args.idle_s,
                          "server_pid": server_pid}),
        "samples": samples,
        "turns": turns,
    })


# ------------------------------------------------------------------------------- parent: one child per scenario

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_healthy(port: int, process: subprocess.Popen, timeout_s: float = 300.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if process.poll() is not None:
            raise SystemExit(f"llama-server exited with code {process.returncode}; see its log")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    raise SystemExit(f"llama-server not healthy after {timeout_s:.0f} s")


def run(args: argparse.Namespace) -> None:
    args.out.mkdir(parents=True, exist_ok=True)
    results = []
    for scenario in args.scenarios:
        env = {**os.environ, **COMMON_ENV, **SCENARIOS[scenario]}
        cache = args.out / f"embedding-cache-{scenario}.sqlite"
        cache.unlink(missing_ok=True)  # cold cache: the embedder must load, as for a new question
        env["EMBEDDING_CACHE_PATH"] = str(cache.resolve())
        server = log = None
        if args.llama_model:
            port = free_port()
            log = (args.out / f"llama-server-{scenario}.log").open("w", encoding="utf-8")
            server = subprocess.Popen(
                llama_server_command(str(args.llama_exe), str(args.llama_model), args.llama_alias, port,
                                     args.llama_threads),
                stdout=log, stderr=subprocess.STDOUT)
            wait_healthy(port, server)
            env.update(LLAMACPP_URL=f"http://127.0.0.1:{port}", LOCAL_LLM_MODEL=args.llama_alias,
                       PROBE_LLAMA_PID=str(server.pid))
        else:
            env.pop("PROBE_LLAMA_PID", None)
            env.setdefault("LOCAL_LLM_MODEL", "stub")  # read by the settings; the stub replaces the client
        path = args.out / f"{scenario}.json"
        try:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "child", "--scenario", scenario,
                            "--out", str(path), "--questions", str(args.questions), "--questions-count",
                            str(args.questions_count), "--idle-s", str(args.idle_s), "--arm", args.arm],
                           env=env, check=True)
        finally:
            if server is not None:
                server.terminate()
                server.wait(timeout=60)
                log.close()
        results.append(read_json(path))
    table = summary_table(results)
    (args.out / "summary.md").write_text(table + "\n", encoding="utf-8")
    print(table)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "child"):
        p = sub.add_parser(name)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
        p.add_argument("--questions-count", type=int, default=10)
        p.add_argument("--idle-s", type=float, default=300.0)
        p.add_argument("--arm", default="A", choices=("A", "B"))
    run_p = sub.choices["run"]
    run_p.add_argument("--scenarios", nargs="+", default=list(SCENARIOS), choices=list(SCENARIOS))
    run_p.add_argument("--llama-exe", type=Path)
    run_p.add_argument("--llama-model", type=Path)
    run_p.add_argument("--llama-alias", default="local-llm")
    run_p.add_argument("--llama-threads", type=int, default=4)
    sub.choices["child"].add_argument("--scenario", required=True, choices=list(SCENARIOS))
    rep = sub.add_parser("report")
    rep.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "run":
        if args.llama_model and not args.llama_exe:
            parser.error("--llama-model needs --llama-exe")
        run(args)
    elif args.command == "child":
        child(args)
    else:
        results = [read_json(args.out / f"{name}.json") for name in SCENARIOS if (args.out / f"{name}.json").exists()]
        print(summary_table(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
