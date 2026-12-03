"""Chroma HNSW search settings against exact search (Phase 0 finding, owner decision 2026-12-02: option a, ef_search).

Two recordings of unchanged code returned different dense lists for identical query vectors
(docs/reports/2026-12-02-chroma-retrieval-reproducibility.md). This sweep measures, per HNSW setting, how often
Chroma's top-k equals the exact cosine top-k, and whether fresh processes agree with each other.

It NEVER touches the live index: every setting runs on its own copy of `--source`, because `collection.modify`
persists the setting into that copy's chroma.sqlite3.

    python scripts/benchmark/chroma_ef_sweep.py --source <main>/data/chroma \
        --golden data/experiments/memory/20261202-phase0/golden-baseline-run1.json \
        --work data/experiments/memory/20261202-phase0/ef-sweep --ef 100 200 500 1000 --runs 3
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

SETTINGS_KW = {"anonymized_telemetry": False}


def agreement(exact: list[str], got: list[str]) -> dict[str, bool]:
    """Top-1 equal, and the whole list equal in order."""
    return {"top1": bool(exact) and bool(got) and exact[0] == got[0], "list": exact == got}


def summarize(exact: dict[str, dict[str, list[str]]], runs: list[dict[str, dict[str, list[str]]]]) -> dict:
    """Per arm: questions whose top-1 / whole list matched exact search in EVERY run, and questions whose list was
    the same in every run (whether or not it was exact)."""
    out = {}
    for arm, questions in exact.items():
        top1 = lists = stable = 0
        for qid, ids in questions.items():
            got = [run[arm][qid] for run in runs]
            top1 += all(agreement(ids, g)["top1"] for g in got)
            lists += all(agreement(ids, g)["list"] for g in got)
            stable += all(g == got[0] for g in got)
        out[arm] = {"n": len(questions), "top1_exact_all_runs": top1, "list_exact_all_runs": lists,
                    "same_list_all_runs": stable}
    return out


def _client(path: Path):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(path=str(path), settings=Settings(**SETTINGS_KW))


def child(args: argparse.Namespace) -> None:
    """One fresh process: query every golden question on every collection of the copy."""
    queries = json.loads(args.golden.read_text(encoding="utf-8"))["query_embeddings"]
    client = _client(args.path)
    result = {}
    for col in client.list_collections():
        collection = client.get_collection(col.name)
        result[col.name] = {
            qid: collection.query(query_embeddings=[vec], n_results=args.k, include=[])["ids"][0]
            for qid, vec in queries.items()
        }
    args.out.write_text(json.dumps(result), encoding="utf-8")


def configure(path: Path, ef: int, threads: int | None) -> dict:
    from chromadb.api.collection_configuration import UpdateCollectionConfiguration, UpdateHNSWConfiguration

    client = _client(path)
    applied = {}
    for col in client.list_collections():
        collection = client.get_collection(col.name)
        hnsw = {"ef_search": ef} | ({"num_threads": threads} if threads else {})
        collection.modify(configuration=UpdateCollectionConfiguration(hnsw=UpdateHNSWConfiguration(**hnsw)))
        applied[col.name] = client.get_collection(col.name).configuration_json.get("hnsw")
    return applied


def exact_lists(path: Path, golden: Path, k: int) -> dict[str, dict[str, list[str]]]:
    import numpy as np

    queries = json.loads(golden.read_text(encoding="utf-8"))["query_embeddings"]
    client = _client(path)
    out = {}
    for col in client.list_collections():
        data = client.get_collection(col.name).get(include=["embeddings"])
        if not data["ids"]:
            continue  # an empty collection has nothing to compare
        ids, matrix = data["ids"], np.asarray(data["embeddings"], dtype=np.float32)
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        out[col.name] = {}
        for qid, vec in queries.items():
            q = np.asarray(vec, dtype=np.float32)
            scores = matrix @ (q / np.linalg.norm(q))
            out[col.name][qid] = [ids[i] for i in np.argsort(-scores, kind="stable")[:k]]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path)
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--ef", type=int, nargs="+", default=[100, 200, 500, 1000])
    parser.add_argument("--threads", type=int, nargs="+", default=[0], help="HNSW num_threads; 0 = leave as is")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--k", type=int, default=15, help="the dense fetch depth: top_k 5 + overfetch 10")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--path", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--out", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        child(args)
        return 0

    args.work.mkdir(parents=True, exist_ok=True)
    report = []
    for threads in args.threads:
        for ef in args.ef:
            copy = args.work / f"chroma-ef{ef}-t{threads}"
            if copy.exists():
                shutil.rmtree(copy)
            shutil.copytree(args.source, copy)
            applied = configure(copy, ef, threads or None)
            runs = []
            for r in range(args.runs):
                out = args.work / f"ef{ef}-t{threads}-run{r}.json"
                subprocess.run([sys.executable, __file__, "--child", "--golden", str(args.golden), "--path", str(copy),
                                "--out", str(out), "--k", str(args.k)], check=True)
                runs.append(json.loads(out.read_text(encoding="utf-8")))
            summary = summarize(exact_lists(copy, args.golden, args.k), runs)
            report.append({"ef_search": ef, "num_threads": threads or "default", "applied": applied,
                           "runs": args.runs, "k": args.k, "summary": summary})
            print(json.dumps(report[-1]["summary"] | {"ef": ef, "threads": threads}), flush=True)
    (args.work / "sweep.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"index copies left in {args.work} (this process holds them open on Windows); delete them afterwards",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
