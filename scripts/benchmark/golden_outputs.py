"""Equality harness for memory work (memory Phase 0, review 2026-12-02 §3). Measures; changes no default.

Memory changes in Phases 1-4 (ORT arena off, lazy imports, idle unload, ...) must leave every model output
unchanged. This script records the outputs once, BEFORE a change, and compares a later recording against it.

    python scripts/benchmark/golden_outputs.py record --out data/experiments/memory/golden-before.json
    python scripts/benchmark/golden_outputs.py record --out data/experiments/memory/golden-after.json
    python scripts/benchmark/golden_outputs.py compare BEFORE.json AFTER.json [--tol 0]

Sections (fully local config only: EMBEDDING_PROVIDER=embeddinggemma; a Gemini run would spend quota for nothing):
- `query_embeddings`: every question of the question file, one `embed` call per question, as the app embeds them.
- `doc_embeddings`: the first `--docs` chunks of arm A in ONE `embed` call, as indexing batches them.
- `retrieval`: per arm, the production retriever (`composition.create_retriever`, the configured RETRIEVAL_MODE and
  RERANK_PROVIDER) for every question: chunk ids in rank order, scores, gate score.
- `rerank_scores` (`--rerank`): for the first `--rerank-questions` questions, the cross-encoder score of each of the
  arm-A dense top `--rerank-k` passages, in candidate order. None when not asked for (reported skipped).
The embedder is used WITHOUT the embedding cache: a cache hit would replay stored vectors and hide any change.

Pass rule: chunk ids identical and in the same order; every float within `--tol` (default 0: bitwise). Floats are
float32 values held as doubles, which JSON round-trips exactly.

Chroma's HNSW search is approximate and NOT deterministic across processes: two recordings of unchanged code
(2026-12-02) differed on 3 of 40 retrieval lists, one with a different dense top-1. So the gate for a memory change is
the embeddings plus the rerank scores on PINNED candidates (`record --rerank-candidates-from BASE`), and retrieval is
compared with `--retrieval-advisory` (shown, never failing):

    record --rerank --out BEFORE.json
    record --rerank --rerank-candidates-from BEFORE.json --out AFTER.json
    compare BEFORE.json AFTER.json --retrieval-advisory
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))  # this checkout's code, also when run from a worktree

VECTOR_SECTIONS = ("query_embeddings", "doc_embeddings")
RANKING_SECTIONS = ("rerank_scores",)
ARMS = ("A", "B")
DEFAULT_QUESTIONS = REPO_ROOT / "data/evaluation/questions/dev-v3.jsonl"


# ------------------------------------------------------------------------------------------------------- file io

def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------------------------------- comparison

def _max_diff(a: list[float], b: list[float]) -> float:
    return max((abs(x - y) for x, y in zip(a, b)), default=0.0)


def compare_vectors(base: dict[str, list[float]], new: dict[str, list[float]], tol: float) -> dict:
    """{n, bitwise_equal, max_abs_diff, problems, passed} over the keys of `base`."""
    problems, equal, worst = [], 0, 0.0
    for key, vector in base.items():
        other = new.get(key)
        if other is None:
            problems.append(f"{key}: missing from the new run")
            continue
        if len(other) != len(vector):
            problems.append(f"{key}: length {len(vector)} -> {len(other)}")
            continue
        if other == vector:
            equal += 1
            continue
        diff = _max_diff(vector, other)
        worst = max(worst, diff)
        if diff > tol:
            problems.append(f"{key}: max abs diff {diff:.3g} > tol {tol:g}")
    return {"n": len(base), "bitwise_equal": equal, "max_abs_diff": worst, "problems": problems,
            "passed": not problems}


def compare_rankings(base: dict[str, dict], new: dict[str, dict], tol: float) -> dict:
    """Per question: the same chunk ids in the same order, scores (and the gate score) within `tol`."""
    problems, same_order, worst = [], 0, 0.0
    for key, ranking in base.items():
        other = new.get(key)
        if other is None:
            problems.append(f"{key}: missing from the new run")
            continue
        if other["chunk_ids"] != ranking["chunk_ids"]:
            problems.append(f"{key}: chunk order differs")
            continue
        same_order += 1
        scores = list(ranking["scores"]) + [ranking.get("gate_score") or 0.0]
        other_scores = list(other["scores"]) + [other.get("gate_score") or 0.0]
        diff = _max_diff(scores, other_scores)
        worst = max(worst, diff)
        if diff > tol:
            problems.append(f"{key}: max score diff {diff:.3g} > tol {tol:g}")
    return {"n": len(base), "identical_order": same_order, "max_abs_diff": worst, "problems": problems,
            "passed": not problems}


def _section(name: str, base_value, new: dict, compare_fn, tol: float) -> dict:
    if base_value is None:
        return {"skipped": True, "passed": True}
    new_value = new.get(name)
    if new_value is None:
        return {"problems": ["section missing from the new run"], "passed": False}
    return compare_fn(base_value, new_value, tol)


def compare(base: dict, new: dict, tol: float, retrieval_advisory: bool = False) -> dict:
    """Every section recorded in `base` (a None section was skipped there and is reported so).

    `retrieval_advisory`: retrieval sections are reported but never fail the check. Chroma's HNSW search is
    approximate and not deterministic across processes (two runs of unchanged code differed on 3 of 40 questions,
    2026-12-02), so retrieval order cannot be the equality gate; embeddings and pinned rerank scores can."""
    sections: dict[str, dict] = {}
    for name in VECTOR_SECTIONS:
        if name in base:
            sections[name] = _section(name, base[name], new, compare_vectors, tol)
    for name in RANKING_SECTIONS:
        if name in base:
            sections[name] = _section(name, base[name], new, compare_rankings, tol)
    if "retrieval" in base:
        new_arms = new.get("retrieval") or {}
        for arm, ranking in (base["retrieval"] or {}).items():
            section = _section(arm, ranking, new_arms, compare_rankings, tol)
            if retrieval_advisory:
                section["advisory"] = True
            sections[f"retrieval/{arm}"] = section
    passed = all(s["passed"] or s.get("advisory") for s in sections.values())
    return {"tol": tol, "passed": passed, "sections": sections}


def format_report(report: dict) -> str:
    lines = [f"Equality check (tol {report['tol']:g}): {'PASS' if report['passed'] else 'FAIL'}", ""]
    for name, s in report["sections"].items():
        if s.get("skipped"):
            lines.append(f"- {name}: skipped in the baseline")
            continue
        detail = ", ".join(f"{k}={s[k]:.3g}" if isinstance(s[k], float) else f"{k}={s[k]}"
                           for k in ("n", "bitwise_equal", "identical_order", "max_abs_diff") if k in s)
        verdict = "pass" if s["passed"] else ("differs (advisory, not gating)" if s.get("advisory") else "FAIL")
        lines.append(f"- {name}: {verdict} ({detail})")
        lines += [f"    {p}" for p in s.get("problems", [])[:10]]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------------ recording

def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def run_meta(extra: dict) -> dict:
    keys = ("CORPUS", "EMBEDDING_PROVIDER", "RETRIEVAL_MODE", "RERANK_PROVIDER", "RERANK_VARIANT", "TOP_K",
            "LOCAL_EMBEDDING_VARIANT", "LOCAL_EMBEDDING_THREADS", "RERANK_THREADS", "OPENBLAS_NUM_THREADS")
    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
        "python": platform.python_version(),
        "versions": {p: _version(p) for p in ("onnxruntime", "tokenizers", "numpy", "chromadb")},
        "env": {k: os.environ.get(k) for k in keys},
        **extra,
    }


def pinned_candidates(path: Path) -> dict[str, list[str]]:
    """{question id: candidate chunk ids} of an earlier recording's `rerank_scores`, to rerank the same passages."""
    return {qid: entry["chunk_ids"] for qid, entry in (read_json(path).get("rerank_scores") or {}).items()}


def read_questions(path: Path) -> list[tuple[str, str]]:
    with path.open(encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    return [(row["id"], row["question"]) for row in rows]


def record(args: argparse.Namespace) -> dict:
    from knowledge_assistant.application.ingestion.build_chunks import load_chunks
    from knowledge_assistant.application.retrieval.retrieve import Retriever, rerank_passage
    from knowledge_assistant.composition import create_embedder, create_retriever, open_vector_store
    from knowledge_assistant.config import (
        get_chunks_dir,
        get_embedding_provider,
        get_rerank_settings,
        get_retrieval_settings,
    )
    from knowledge_assistant.core.interfaces.embedding import EmbeddingTask

    if get_embedding_provider() != "embeddinggemma":
        raise SystemExit("golden outputs are for the fully local config: set EMBEDDING_PROVIDER=embeddinggemma")
    questions = read_questions(args.questions)
    embedder = create_embedder()  # no cache: every vector is computed by this run

    print(f"query embeddings: {len(questions)} questions", file=sys.stderr)
    query_embeddings = {qid: embedder.embed([text], EmbeddingTask.QUERY)[0] for qid, text in questions}

    with (get_chunks_dir() / "arm-a.jsonl").open(encoding="utf-8") as f:
        chunks = [json.loads(line) for line in f if line.strip()][: args.docs]
    print(f"doc embeddings: {len(chunks)} arm-A chunks in one call", file=sys.stderr)
    vectors = embedder.embed([c["embed_text"] for c in chunks], EmbeddingTask.DOCUMENT)
    doc_embeddings = {c["chunk_id"]: v for c, v in zip(chunks, vectors)}

    retrieval: dict[str, dict] = {}
    for arm in ARMS:
        print(f"retrieval: arm {arm}", file=sys.stderr)
        retriever = create_retriever(arm, embedder)
        retrieval[arm] = {}
        for qid, text in questions:
            result = retriever.retrieve(text)
            retrieval[arm][qid] = {"chunk_ids": [h.chunk.chunk_id for h in result.chunks],
                                   "scores": [h.score for h in result.chunks], "gate_score": result.gate_score}

    rerank_scores = None
    if args.rerank:
        from knowledge_assistant.infrastructure.rerank.onnx_cross_encoder import OnnxCrossEncoderReranker

        reranker = OnnxCrossEncoderReranker(get_rerank_settings())
        pinned = pinned_candidates(args.rerank_candidates_from) if args.rerank_candidates_from else None
        by_id = {c.chunk_id: c for c in load_chunks(get_chunks_dir() / "arm-a.jsonl")} if pinned else {}
        dense = Retriever(embedder, open_vector_store("A"), top_k=args.rerank_k,
                          overfetch=get_retrieval_settings().overfetch)
        rerank_scores = {}
        for qid, text in questions[: args.rerank_questions]:
            print(f"rerank: {qid}", file=sys.stderr)
            # pinned: the exact passages of the earlier recording, so Chroma's run-to-run variation stays out
            candidates = [by_id[i] for i in pinned[qid]] if pinned else [h.chunk for h in dense.retrieve(text).chunks]
            rerank_scores[qid] = {"chunk_ids": [c.chunk_id for c in candidates],
                                  "scores": reranker.score(text, [rerank_passage(c) for c in candidates])}

    return {
        "meta": run_meta({"questions_file": str(args.questions), "docs": len(chunks),
                          "embedding_model_id": embedder.model_id,
                          "rerank_model_id": get_rerank_settings().model_id if args.rerank else None,
                          "label": args.label}),
        "query_embeddings": query_embeddings,
        "doc_embeddings": doc_embeddings,
        "retrieval": retrieval,
        "rerank_scores": rerank_scores,
    }


# ------------------------------------------------------------------------------------------------------------ cli

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record", help="record the outputs of the current code")
    rec.add_argument("--out", type=Path, required=True)
    rec.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    rec.add_argument("--docs", type=int, default=50)
    rec.add_argument("--rerank", action="store_true", help="also record cross-encoder scores (needs RERANK_MODEL_DIR)")
    rec.add_argument("--rerank-questions", type=int, default=10)
    rec.add_argument("--rerank-k", type=int, default=10)
    rec.add_argument("--rerank-candidates-from", type=Path,
                     help="rerank the candidates of this earlier recording instead of a fresh dense search")
    rec.add_argument("--label", default="")
    cmp = sub.add_parser("compare", help="compare two recordings; exit 1 on any difference beyond --tol")
    cmp.add_argument("base", type=Path)
    cmp.add_argument("new", type=Path)
    cmp.add_argument("--tol", type=float, default=0.0)
    cmp.add_argument("--retrieval-advisory", action="store_true",
                     help="report retrieval differences without failing (Chroma HNSW varies across processes)")
    args = parser.parse_args(argv)

    if args.command == "record":
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True))
        write_json(args.out, record(args))
        print(f"wrote {args.out}", file=sys.stderr)
        return 0
    report = compare(read_json(args.base), read_json(args.new), args.tol, args.retrieval_advisory)
    print(format_report(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
