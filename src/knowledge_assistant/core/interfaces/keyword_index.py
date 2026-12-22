"""Keyword (sparse) index contract: BM25-style search over chunk text (ADR-0007). Separate from `VectorStore`: it
needs no embedding, so one keyword index per arm serves every embedding provider."""
from collections.abc import Collection
from typing import Protocol

from knowledge_assistant.core.models import DocumentChunk, RetrievedChunk


class KeywordIndex(Protocol):
    """One index of chunk texts (one per experiment arm, keyed by the chunker config like the vector collection)."""

    def upsert(self, chunks: list[DocumentChunk]) -> None:
        """Insert or replace chunks by `chunk_id`."""
        ...

    def delete_source(self, source_id: str) -> int:
        """Remove every chunk of one source document; returns how many were removed."""
        ...

    def search(self, query: str, top_k: int, source_ids: Collection[str] | None = None) -> list[RetrievedChunk]:
        """The `top_k` best keyword matches for the raw question, rank 1 first; `score` is higher = better and only
        comparable within one call. No match returns an empty list. `source_ids` (ADR-0011 D1)
        keeps only chunks of those sources, applied inside the search so other sources never use up result slots;
        None = no filter, an empty collection matches nothing."""
        ...

    def count(self) -> int: ...

    def get_ids(self) -> set[str]: ...
