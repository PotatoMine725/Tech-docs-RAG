"""U2 PR 1 live checks. Starts its own llama-server twice (-c 4096, then -c 6144) and stops only that process.
    python run_live.py --dry-run     prints the commands, starts nothing
    python run_live.py               runs; needs the owner's approval"""
import json, os, subprocess, sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[3]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from scripts.benchmark.local_llm_bench import peak_memory_bytes, wait_until_ready  # noqa: E402

EXE = "E:/models/llama.cpp/v1.0.0-cpu/llama-server.exe"
GGUF = "E:/models/llm/gemma-4-e2b-it-q4_k_m/gemma-4-E2B-it-Q4_K_M.gguf"
MODEL, PORT = "gemma-4-e2b-it-q4_k_m", 8091
URL = f"http://127.0.0.1:{PORT}"
SIZES = {4096: ["2500", "3600"], 6144: ["2500", "3600", "5400"]}
QUESTION = "What was the highest water flow measured in pump test 5?"
DRY = "--dry-run" in sys.argv


def server(ctx):
    return [EXE, "-m", GGUF, "--alias", MODEL, "-c", str(ctx), "-t", "4", "-ngl", "0", "--parallel", "1", "--jinja",
            "--seed", "42", "--cache-ram", "0", "--host", "127.0.0.1", "--port", str(PORT)]


def bench(ctx):
    return [sys.executable, str(ROOT / "scripts/benchmark/local_llm_bench.py"), "--server-url", URL, "--prompt-tokens",
            *SIZES[ctx], "--context-file", str(ROOT / "corpus/sources/23-routing-in-asp-net-core-microsoft-learn.md"),
            "--label", f"dev-lowend-c{ctx}", "--out", str(OUT / f"bench-c{ctx}.json")]


def live_question(ctx):
    """A generated file (no owner data) in a throw-away project; the count must equal the answer's prompt_tokens."""
    os.environ.update(PROJECTS_DIR=str(OUT / "projects"), EMBEDDING_CACHE_PATH=str(OUT / "cache.sqlite"),
                      LLAMACPP_URL=URL, LOCAL_LLM_MODEL=MODEL, LOCAL_EMBEDDING_MODEL_DIR="E:/models/embeddinggemma/gemma1",
                      LOCAL_EMBEDDING_VARIANT="fp32", LOCAL_EMBEDDING_DIM="768")
    from knowledge_assistant import composition
    text = "# Pump test log\n\n" + "\n\n".join(
        f"## Pump test {n}\n\nPump test {n} measured the water flow of the pump. The highest flow of pump test {n} was "
        f"{900 + n} litres [3]. Readings: " + " ".join(f"{(n * 37 + i * 7919) % 99991}" for i in range(190))
        for n in range(1, 9))
    source = OUT / "pump-tests.md"
    source.write_text(text, encoding="utf-8")
    library = composition.create_upload_project(f"u2-live-{ctx}")
    with composition.open_upload_service(library) as service:
        added = service.add([source])[0].result
    with composition.open_project_answer_service(library) as service:
        if "--check-retrieval" in sys.argv:
            found = service._retriever.retrieve(QUESTION)
            return {"file": added, "gate_score": found.gate_score, "threshold": service.threshold,
                    "headings": [h.chunk.heading_path for h in found.chunks],
                    "chars": [len(h.chunk.display_text) for h in found.chunks]}
        sizes, measure = [], service._meter.measure
        service._meter.measure = lambda request: sizes.append(measure(request)) or sizes[-1]
        result = service.ask(QUESTION)
    return {"file": added, "gate_score": result.gate_score, "refusal": result.insufficient_reason,
            "counts": [[s.prompt_tokens, s.answer_reserve, s.context_tokens] for s in sizes],
            "prompt_tokens_reported": result.llm and result.llm.prompt_tokens,
            "count_equals_reported": bool(sizes and result.llm) and sizes[-1].prompt_tokens == result.llm.prompt_tokens,
            "sent": len(result.retrieved), "dropped": len(result.dropped_passages), "cut": result.answer_cut,
            "output_tokens": result.llm and result.llm.output_tokens, "latency_ms": result.latency_ms,
            "citations": [c.marker for c in result.citations], "answer": result.answer}


def free_ram():
    command = "[math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB,1)"
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True).stdout.strip()


def save(ctx, record):
    (OUT / f"result-c{ctx}.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")


def main():
    if "--check-retrieval" in sys.argv:  # no server
        print(json.dumps(live_question(4096), indent=1, ensure_ascii=False))
        return
    if not DRY and "llama-server" in subprocess.run(["tasklist"], capture_output=True, text=True).stdout:
        raise SystemExit("a llama-server is already running; not touching it")
    for ctx in SIZES:
        print(subprocess.list2cmdline(server(ctx)), "\n", subprocess.list2cmdline(bench(ctx)), sep="", flush=True)
        if DRY:
            continue
        record = {"context": ctx, "free_ram_gib_before": free_ram()}
        print(record, flush=True)
        with (OUT / f"server-c{ctx}.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(server(ctx), stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_until_ready(URL, process, 300)
                try:
                    record["live"] = live_question(ctx)
                except Exception as error:  # the measurements below must still run
                    record["live_error"] = f"{error!r} {getattr(error, 'provider_body', None)}"
                save(ctx, record)
                record["bench_exit_code"] = subprocess.run(bench(ctx)).returncode
                record["server_peak_ws_mib"] = round(peak_memory_bytes(process) / 2**20)
                save(ctx, record)
                print(json.dumps(record, indent=1, ensure_ascii=False), flush=True)
            finally:
                process.terminate()
                process.wait(timeout=30)


main()
