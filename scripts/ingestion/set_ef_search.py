"""Set Chroma's HNSW `ef_search` on every collection of one corpus to the configured value (CHROMA_EF_SEARCH).

    python scripts/ingestion/set_ef_search.py [--corpus corpus1|corpus2] [--dry-run]

Run it ONCE per Chroma directory after upgrading to the version that pins `ef_search` (owner decision 2026-12-02,
option a; docs/reports/2026-12-02-chroma-retrieval-reproducibility.md). Until then the app and the scripts refuse to
open a collection that still searches with Chroma's default 100. Collections already at the configured value are
left alone, so a second run changes nothing. The vectors and documents are not touched; only the search depth is.

It changes retrieval results (that is its purpose: exact top-k instead of approximate), so do not run it while an
evaluation runs against the same Chroma directory; runs before and after are not directly comparable.
--dry-run lists what would change and writes nothing.
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from knowledge_assistant.config import CORPORA, get_chroma_ef_search, get_chroma_path, get_corpus  # noqa: E402
from knowledge_assistant.infrastructure.vector_store.chromadb.chroma_store import set_ef_search_all  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", choices=CORPORA, help="default: CORPUS from the environment, else corpus1")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    load_dotenv(PROJECT_ROOT / ".env")
    if args.corpus:
        os.environ["CORPUS"] = args.corpus

    path, ef_search = get_chroma_path(), get_chroma_ef_search()
    if not path.exists():
        print(f"{get_corpus()}: no Chroma directory at {path}; nothing to do")
        return 0
    changes = set_ef_search_all(path, ef_search, dry_run=args.dry_run)
    verb = "would set" if args.dry_run else "set"
    for name, old, new in changes:
        print(f"{verb} {name}: ef_search {old} -> {new}")
    print(f"{get_corpus()} ({path}): {len(changes)} collection(s) {'to change' if args.dry_run else 'changed'}, "
          f"target ef_search={ef_search}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
