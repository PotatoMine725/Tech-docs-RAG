"""U1 done-when (ADR-0011 D1): upload work never changes corpus 1. The hashes were recorded before it started
(dev cca44f1, 2026-12-22). Line endings are unified first, so a CRLF checkout passes too."""
import hashlib

import pytest

from knowledge_assistant.application.ingestion.normalize_corpus import write_jsonl
from knowledge_assistant.config import PROJECT_ROOT
from scripts.ingestion import build_chunks, normalize_corpus

NORMALIZED = PROJECT_ROOT / "data" / "processed" / "documents" / "normalized.jsonl"
CHUNKS = PROJECT_ROOT / "data" / "processed" / "chunks"
PINNED = {
    NORMALIZED: "a6db2f26954d77ddd4d52913f163572c174a113b48534a35420dea3bff19ae95",
    CHUNKS / "arm-a.jsonl": "9c3bcc6c9428d0746c6dddc5509eab79b84d9a2c4ba35bcbcf9dc45f5fcf229f",
    CHUNKS / "arm-b.jsonl": "2bde1a0e3b42374f03d725f3a7c2b31225c0d6115aa5dc510f49c49a7edb7f2c",
}


def _sha256(path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@pytest.mark.parametrize("path", PINNED, ids=lambda path: path.name)
def test_the_committed_files_are_the_recorded_ones(path):
    assert _sha256(path) == PINNED[path]


@pytest.mark.parametrize("path, records", [
    (NORMALIZED, lambda: normalize_corpus.build()),
    (CHUNKS / "arm-a.jsonl", lambda: build_chunks.build("A", "corpus1")[0]),
    (CHUNKS / "arm-b.jsonl", lambda: build_chunks.build("B", "corpus1")[0]),
], ids=["normalized", "arm-a", "arm-b"])
def test_a_rebuild_with_todays_code_gives_the_same_bytes(path, records, tmp_path):
    write_jsonl(records(), tmp_path / path.name)
    assert _sha256(tmp_path / path.name) == PINNED[path]
