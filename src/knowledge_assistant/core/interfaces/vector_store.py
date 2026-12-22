from collections.abc import Collection
from typing import Protocol

from knowledge_assistant.core.models import DocumentChunk, RetrievedChunk


class VectorStore(Protocol):
    """One collection of chunk vectors (one per experiment arm, ADR-0003 D7)."""

    def upsert(self, chunks: list[DocumentChunk], embeddings: list[list[float]]) -> None:
        """Insert or replace chunks by `chunk_id`; `embeddings[i]` belongs to `chunks[i]`."""
        ...

    def delete_source(self, source_id: str) -> int:
        """Remove every chunk of one source document; returns how many were removed."""
        ...

    def search(
        self, embedding: list[float], top_k: int, source_ids: Collection[str] | None = None
    ) -> list[RetrievedChunk]:
        """The `top_k` most similar chunks, rank 1 first. `source_ids` (ADR-0011 D1)
        keeps only chunks of those sources, applied inside the search so other sources never use up result slots;
        None = no filter, an empty collection matches nothing."""
        ...

    def count(self) -> int: ...

    def get_ids(self) -> set[str]: ...
