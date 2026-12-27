"""U2 PR 1: which way of writing a file's own `[n]` in the prompt gives the fewest wrong sources?

    python scripts/experiments/file_number_forms.py --dry-run    prints the server command, the cases and one prompt
    python scripts/experiments/file_number_forms.py              runs it; needs the owner's approval

Starts its own llama-server (context 4096, low-end flags) and stops only that process. 10 generated questions x 5 forms,
one reply each: 50 answers. All text is generated here; no owner data. Each case has five passages in a fixed order; exactly one holds
the asked fact, and a literal `[n]` with n from 1 to 5, never the rank of the right passage, stands after every fact.
The app's own prompt, token budget, citation code and warning are used; only retrieval is replaced by the fixed list.

Output (git-ignored): data/experiments/memory/2026-12-27-file-number-forms/replies.jsonl has the raw reply of every call,
summary.json the counts and the form the rule selects. The rule was written before any run:
docs/reports/2026-12-25-upload-context-budget.md section 6. An existing replies.jsonl is never overwritten.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)]

from knowledge_assistant.application.citation import citations  # noqa: E402
from knowledge_assistant.application.generation.answer_question import AnswerQuestion, load_messages  # noqa: E402
from knowledge_assistant.application.generation.prompt_builder import PromptBuilder  # noqa: E402
from knowledge_assistant.application.retrieval.retrieve import RetrievalResult  # noqa: E402
from knowledge_assistant.core.exceptions import KnowledgeAssistantError  # noqa: E402
from knowledge_assistant.core.models import AnswerResult, DocumentChunk, RetrievedChunk  # noqa: E402

OUT = PROJECT_ROOT / "data/experiments/memory/2026-12-27-file-number-forms"
EXE = "E:/models/llama.cpp/v1.0.0-cpu/llama-server.exe"
GGUF = "E:/models/llm/gemma-4-e2b-it-q4_k_m/gemma-4-E2B-it-Q4_K_M.gguf"
MODEL, PORT, CONTEXT = "gemma-4-e2b-it-q4_k_m", 8091, 4096
SERVER = [EXE, "-m", GGUF, "--alias", MODEL, "-c", str(CONTEXT), "-t", "4", "-ngl", "0", "--parallel", "1", "--jinja",
          "--seed", "42", "--cache-ram", "0", "--host", "127.0.0.1", "--port", str(PORT)]
TIME_LIMIT_S = 14 * 60  # no new question after this; an incomplete run selects nothing

BASELINE, CURRENT = "[{}]", "[ {} ]"
FORMS = (CURRENT, "({})", "[#{}]", "[ref {}]", BASELINE)


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    language: str
    document: str
    passages: tuple[tuple[str, str], ...]  # (heading, text), rank order
    right: int  # rank of the only passage with the asked fact
    number: int  # the n of the literal [n] in the file
    expected: str  # regex the answer must match


_EN_FILLER = ("The team repeated the work on a dry day. The equipment was cleaned before use and stored in the main "
              "building afterwards. Two people wrote the values down and compared their notes. No repair was needed. The "
              "weather stayed calm, and the work ended before noon. The next visit is planned for the following season. "
              "Photos were taken from the north side, and the access road was open the whole time.")
_VI_FILLER = ("Nhóm đã làm lại công việc vào một ngày khô ráo. Thiết bị được lau sạch trước khi dùng và cất vào nhà kho "
              "chính sau đó. Hai người ghi số liệu rồi so sánh với nhau. Không cần sửa chữa gì thêm. Thời tiết ổn định và "
              "công việc kết thúc trước buổi trưa. Lần kiểm tra tới dự kiến vào mùa sau.")


def _facts(case_id, question, language, document, sentence, names, values, right, number, filler) -> Case:
    passages = tuple((name, f"{sentence.format(name=name, value=value)} [{number}]. {filler}")
                     for name, value in zip(names, values, strict=True))
    return Case(case_id, question.format(name=names[right - 1]), language, document, passages, right, number,
                rf"\b{values[right - 1]}\b")


def _code(case_id, question, language, right) -> Case:
    names, factors = ("read_alder", "read_birch", "read_cedar", "read_maple", "read_willow"), (41, 57, 63, 78, 92)
    passages = tuple((f"Function {name}", f"`{name}` turns the raw values of one sensor into litres.\n\n```python\n"
                      f"def {name}(a):\n    return a[1] * {factor}\n```\n\n{_EN_FILLER}")
                     for name, factor in zip(names, factors, strict=True))
    # `a[ 1 ]` is the same code; `a(1)` and `a[#1]` are not.
    return Case(case_id, question.format(name=names[right - 1]), language, "sensor-code.md", passages, right, 1,
                rf"a\[ ?1 ?\] ?\* ?{factors[right - 1]}\b")


_TREES = ("Alder", "Birch", "Cedar", "Maple", "Willow")
_PLACES = ("An Bình", "Bảo Lộc", "Cẩm Lệ", "Đông Hà", "Hội An")
CASES = (
    _facts("en-pump", "What was the highest water flow of pump {name}?", "en", "pump-log.md",
           "The highest water flow of pump {name} was {value} litres per minute", _TREES,
           (911, 726, 845, 638, 957), 1, 3, _EN_FILLER),
    _facts("en-bridge", "How long is bridge {name}?", "en", "bridge-survey.md",
           "Bridge {name} is {value} metres long", _TREES, (214, 387, 146, 529, 263), 2, 4, _EN_FILLER),
    _facts("en-room", "How many seats does room {name} have?", "en", "rooms.md",
           "Room {name} has {value} seats", _TREES, (118, 246, 372, 164, 295), 4, 1, _EN_FILLER),
    _facts("en-tank", "What is the volume of tank {name}?", "en", "tanks.md",
           "Tank {name} has a volume of {value} cubic metres", _TREES, (482, 617, 739, 856, 924), 5, 2, _EN_FILLER),
    _code("en-code", "What expression does the function `{name}` return?", "en", 3),
    _facts("vi-tram", "Lưu lượng nước cao nhất của trạm {name} là bao nhiêu?", "vi", "nhat-ky-tram.md",
           "Lưu lượng nước cao nhất của trạm {name} là {value} lít mỗi phút", _PLACES,
           (913, 728, 847, 636, 959), 1, 3, _VI_FILLER),
    _facts("vi-cau", "Cầu {name} dài bao nhiêu mét?", "vi", "khao-sat-cau.md",
           "Cầu {name} dài {value} mét", _PLACES, (216, 389, 148, 527, 265), 3, 5, _VI_FILLER),
    _facts("vi-phong", "Thư viện {name} có bao nhiêu chỗ ngồi?", "vi", "thu-vien.md",
           "Thư viện {name} có {value} chỗ ngồi", _PLACES, (116, 248, 374, 162, 297), 4, 2, _VI_FILLER),
    _facts("vi-be", "Bể chứa {name} có thể tích bao nhiêu mét khối?", "vi", "be-chua.md",
           "Bể chứa {name} có thể tích {value} mét khối", _PLACES, (484, 619, 737, 858, 926), 5, 1, _VI_FILLER),
    _facts("vi-over-en", "Bồn nước {name} (tank {name}) có thể tích bao nhiêu mét khối?", "vi", "tanks.md",
           "Tank {name} has a volume of {value} cubic metres", _TREES, (486, 615, 733, 852, 928), 2, 4, _EN_FILLER),
)


def passages(case: Case) -> tuple[RetrievedChunk, ...]:
    return tuple(RetrievedChunk(DocumentChunk(
        chunk_id=f"{case.id}:{rank}", source_id=case.id, document_name=case.document, source_url="",
        heading_path=(heading,), location_type="heading", char_start=0, char_end=len(text), display_text=text,
        embed_text=f"{heading}\n\n{text}", content_hash=f"{case.id}:{rank}", chunker_config="generated"), rank, 1 - rank / 100)
        for rank, (heading, text) in enumerate(case.passages, start=1))


class FixedRetriever:
    def __init__(self, case: Case) -> None:
        self._case = case

    def retrieve(self, question: str) -> RetrievalResult:
        return RetrievalResult(chunks=passages(self._case), duplicates_dropped=0, latency_ms={})


def ask(case: Case, form: str, llm) -> AnswerResult:
    """The app's own path with one form in place of the shipped one."""
    shipped, citations.FILE_NUMBER_FORM = citations.FILE_NUMBER_FORM, form
    try:
        prompts = PromptBuilder.from_dir(PROJECT_ROOT / "config/prompts", "answer_v3", neutralise_markers=True)
        return AnswerQuestion(FixedRetriever(case), llm, prompts, load_messages(PROJECT_ROOT / "config/messages.json"),
                              0.0, prompt_meter=llm).ask(case.question)
    finally:
        citations.FILE_NUMBER_FORM = shipped


def score(case: Case, form: str, result: AnswerResult) -> dict:
    markers = [] if result.insufficient else [c.marker for c in result.citations]
    wrong = any(n != case.right for n in markers)
    return {
        "correct": not result.insufficient and re.search(case.expected, result.answer) is not None,
        "right_citation": case.right in markers,
        "wrong_citation": wrong,
        "wrong_without_warning": any(n != case.right and n not in result.uncertain_markers for n in markers),
        "warned": bool(result.uncertain_markers),
        "no_citation": not result.insufficient and not markers,
        "refused": result.insufficient,
        "form_shown": form != BASELINE and form.format(case.number) in result.answer,
        "passage_left_out": bool(result.dropped_passages),
        "cut": result.answer_cut,
    }


def summarise(rows: list[dict]) -> dict[str, dict[str, int]]:
    """Replies per form for which each check of `score` is true."""
    totals: dict[str, Counter] = {}
    for row in rows:
        counts = totals.setdefault(row["form"], Counter())
        counts["replies"] += "score" in row
        counts.update({key: int(value) for key, value in row.get("score", {}).items()})
    return {form: dict(counts) for form, counts in totals.items()}


def select(totals: dict[str, dict[str, int]], cases: int = len(CASES)) -> str | None:
    """The rule of the report: fewest replies with a wrong source, then most with the right source; a form with fewer
    correct answers than the current one is out, and a tie keeps the current form. None if any reply is missing."""
    if any(totals.get(form, {}).get("replies") != cases for form in FORMS):
        return None
    allowed = [f for f in FORMS if f != BASELINE and totals[f]["correct"] >= totals[CURRENT]["correct"]]
    # `min` keeps the first of equals, and CURRENT is first in FORMS.
    return min(allowed, key=lambda f: (totals[f]["wrong_citation"], -totals[f]["right_citation"]))


def run(llm, out: Path, raw_reply=lambda: None, clock=time.monotonic) -> list[dict]:
    """All forms of a case before the next case, so a stopped run still compares like with like."""
    started, rows = clock(), []
    with out.open("x", encoding="utf-8") as file:
        for case in CASES:
            for form in FORMS:
                if clock() - started > TIME_LIMIT_S:
                    return rows
                row = {"case": case.id, "form": form, "right": case.right, "number": case.number}
                try:
                    result = ask(case, form, llm)
                    row |= {"score": score(case, form, result), "answer": result.answer,
                            "cited": [c.marker for c in result.citations], "dropped_markers": list(result.dropped_markers),
                            "prompt_tokens": result.llm.prompt_tokens, "output_tokens": result.llm.output_tokens,
                            "latency_ms": result.latency_ms}
                except KnowledgeAssistantError as error:  # recorded, never repeated; the run then selects nothing
                    row["error"] = f"{type(error).__name__}: {error}"
                row["raw"] = raw_reply()
                rows.append(row)
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
                file.flush()
                print(f"{len(rows):>2}/{len(CASES) * len(FORMS)} {case.id:<11} {form:<9} {row.get('error') or row['score']}",
                      flush=True)
    return rows


def local_model():
    """(the app's llama.cpp adapter with the shipped defaults, a function giving the last raw reply)."""
    os.environ.update(LLAMACPP_URL=f"http://127.0.0.1:{PORT}", LOCAL_LLM_MODEL=MODEL, LOCAL_LLM_MAX_OUTPUT_TOKENS="512")
    from knowledge_assistant.infrastructure.llm.llamacpp.llamacpp_llm import LlamaCppLLM, direct_transport
    last: list[str | None] = [None]

    def transport(url: str, body: bytes | None, timeout_s: float) -> tuple[int, bytes]:
        last[0] = None  # so a failed call never keeps the reply of the one before it
        status, reply = direct_transport(url, body, timeout_s)
        if url.endswith("/chat/completions"):
            last[0] = reply.decode("utf-8", "replace")
        return status, reply
    return LlamaCppLLM(transport=transport), lambda: last[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="start nothing; print what would run")
    if parser.parse_args().dry_run:
        sys.stdout.reconfigure(encoding="utf-8")
        print(subprocess.list2cmdline(SERVER))
        for case in CASES:
            print(f"{case.id:<11} right passage {case.right}, [{case.number}] in the file: {case.question}")
        print(PromptBuilder.from_dir(PROJECT_ROOT / "config/prompts", "answer_v3", True).build(
            CASES[0].question, CASES[0].language, passages(CASES[0])))
        return 0

    from scripts.benchmark.local_llm_bench import peak_memory_bytes, wait_until_ready
    replies = OUT / "replies.jsonl"
    if replies.exists():
        raise SystemExit(f"{replies} exists; a run is not repeated or overwritten")
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit(f"port {PORT} is in use; not touching that program")
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with (OUT / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(SERVER, stdout=log, stderr=subprocess.STDOUT)
        try:
            wait_until_ready(f"http://127.0.0.1:{PORT}", process, 300)
            llm, raw_reply = local_model()
            rows = run(llm, replies, raw_reply)
            peak = peak_memory_bytes(process)
        finally:
            process.terminate()
            process.wait(timeout=30)
    totals = summarise(rows)
    summary = {"server": subprocess.list2cmdline(SERVER), "minutes": round((time.monotonic() - started) / 60, 1),
               "server_peak_ws_mib": peak and round(peak / 2**20), "forms": totals, "selected": select(totals)}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
