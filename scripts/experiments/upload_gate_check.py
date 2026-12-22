"""Gate check for upload projects: the same questions with the gate off and at 0.5417 (docs/plans/upload-gate-check.md).

    python scripts/experiments/upload_gate_check.py <project> --questions Q.json --sha256 HASH --out OUT.json

Q.json is a list of {"id", "question", ...} and must match the confirmed hash. OUT.json holds file contents, so it must be
outside the repository. The console shows ids and scores only. Every question is asked once per setting: starting again
with the same OUT.json asks only what has no result yet, so a technical failure can be repeated and an answer cannot.
No product default changes: the threshold is set on the opened service, for this process only.

Exit codes: 0 valid run, 1 the run is incomplete or breaks the plan's fixed conditions (listed).
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)]

from knowledge_assistant.application.generation.answer_question import RETRIEVAL_GATE  # noqa: E402
from knowledge_assistant.composition import open_project_answer_service, open_upload_library  # noqa: E402
from knowledge_assistant.config import GATE_THRESHOLDS  # noqa: E402
from knowledge_assistant.core.exceptions import (  # noqa: E402
    EvaluationError,
    GenerationError,
    LLMError,
    LLMUnavailableError,
)

GATE = GATE_THRESHOLDS["embeddinggemma"]
GATE_OFF = float("-inf")
SETTINGS = (("off", GATE_OFF), (str(GATE), GATE))


def load_questions(path: Path, sha256: str) -> list[dict]:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256.lower():
        raise EvaluationError("the question file is not the confirmed one: its SHA-256 differs")
    return json.loads(data)


def output_path(path: Path) -> Path:
    path = Path(path).resolve()
    if path.is_relative_to(PROJECT_ROOT):
        raise EvaluationError("the output holds file contents: choose a path outside the repository")
    return path


def _passages(chunks) -> list[dict]:
    return [{"rank": h.rank, "score": h.score, "chunk_id": h.chunk.chunk_id, "document": h.chunk.document_name,
             "text": h.chunk.display_text} for h in chunks]


def ask(service, question: dict, setting: str) -> dict:
    record = {"id": question["id"], "setting": setting, "technical_failure": None, "unusable_reply": None}
    start = time.perf_counter()
    try:
        result = service.ask(question["question"])
    except LLMUnavailableError as error:
        record["technical_failure"] = f"{type(error).__name__}: {error}"
    except (GenerationError, LLMError) as error:
        retrieval = service._retriever.retrieve(question["question"])  # no model call; the failed ask returned nothing
        record.update(unusable_reply=f"{type(error).__name__}: {error}", raw_reply=getattr(error, "raw_text", None),
                      gate_score=retrieval.gate_score, insufficient_reason=None, retrieved=_passages(retrieval.chunks))
    else:
        record.update(
            language=result.language, prompt_version=result.prompt_version, gate_score=result.gate_score,
            insufficient=result.insufficient, insufficient_reason=result.insufficient_reason, answer=result.answer,
            missing_information=result.missing_information,
            cited=[{"marker": c.marker, "document": c.document_name, "chunk_id": c.chunk_id} for c in result.citations],
            raw_reply=result.llm.text if result.llm else None,
            model=result.llm.model_used if result.llm else None,
            prompt_tokens=result.llm.prompt_tokens if result.llm else None,
            output_tokens=result.llm.output_tokens if result.llm else None,
            retry_count=result.llm.retry_count if result.llm else None,
            retrieved=_passages(result.retrieved))
    record["seconds"] = round(time.perf_counter() - start, 2)
    return record


def run(service, questions: list[dict], out: Path) -> list[dict]:
    records = json.loads(out.read_text(encoding="utf-8")) if out.exists() else []
    done = {(r["setting"], r["id"]) for r in records if not r["technical_failure"]}
    opened_with = service.threshold
    try:
        for setting, threshold in SETTINGS:
            service.threshold = threshold
            for question in questions:
                if (setting, question["id"]) in done:
                    continue
                record = ask(service, question, setting)
                records.append(record)
                out.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
                state = "TECHNICAL FAILURE" if record["technical_failure"] else (
                    "unusable reply" if record["unusable_reply"] is not None else
                    record["insufficient_reason"] or "answered")
                print(f"{setting:>6} {record['id']:<4} gate_score={record.get('gate_score') or 0:.4f} {state} "
                      f"{record['seconds']}s", flush=True)
    finally:
        service.threshold = opened_with
    return records


def problems(records: list[dict], questions: list[dict]) -> list[str]:
    """What makes the run incomplete or invalid (plan section 2); empty = valid."""
    found = []
    results = {(r["id"], r["setting"]): r for r in records if not r["technical_failure"]}
    for question in questions:
        name = question["id"]
        pair = [results.get((name, setting)) for setting, _ in SETTINGS]
        found += [f"{name} {setting}: no result" for (setting, _), r in zip(SETTINGS, pair) if r is None]
        pair = [r for r in pair if r]
        if len(pair) == 2:
            if pair[0]["gate_score"] != pair[1]["gate_score"]:
                found.append(f"{name}: gate score differs between the settings")
            if [h["chunk_id"] for h in pair[0]["retrieved"]] != [h["chunk_id"] for h in pair[1]["retrieved"]]:
                found.append(f"{name}: retrieved chunks differ between the settings")
        for r in pair:
            expected = r["gate_score"] < dict(SETTINGS)[r["setting"]]
            if (r["insufficient_reason"] == RETRIEVAL_GATE) != expected:
                found.append(f"{name} {r['setting']}: gate refusal {'missing' if expected else 'not expected'}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project")
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    questions, out = load_questions(args.questions, args.sha256), output_path(args.out)
    with open_project_answer_service(open_upload_library(args.project)) as service:
        records = run(service, questions, out)
    found = problems(records, questions)
    print(f"unusable replies: {sum(r['unusable_reply'] is not None for r in records)}, "
          f"technical failures: {sum(r['technical_failure'] is not None for r in records)}")
    print("\n".join(["INVALID OR INCOMPLETE:", *found]) if found else "valid: all fixed conditions hold")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
