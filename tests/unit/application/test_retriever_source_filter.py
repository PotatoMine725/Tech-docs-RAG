"""ADR-0011 D1: one source filter for the dense search, the keyword search and therefore the gate score."""
import pytest

from knowledge_assistant.application.retrieval.retrieve import Retriever
from knowledge_assistant.core.exceptions import RetrievalError
from tests.fakes import FakeEmbedder, InMemoryKeywordIndex, InMemoryVectorStore, make_chunk

OFF = [make_chunk("off", i, f"kestrel body {i}") for i in range(20)]
ON = [make_chunk("on", 0, "kestrel enabled")]
SCORES = {**{c.chunk_id: 0.9 for c in OFF}, ON[0].chunk_id: 0.3}


def _parts():
    store, keywords = InMemoryVectorStore(SCORES), InMemoryKeywordIndex()
    store.upsert(OFF + ON, [[1.0, 0.0]] * 21)
    keywords.upsert(OFF + ON)
    return store, keywords


@pytest.mark.parametrize("mode", ["dense", "sparse", "hybrid"])
def test_only_enabled_sources_are_retrieved_and_they_set_the_gate_score(mode):
    store, keywords = _parts()
    result = Retriever(FakeEmbedder(), store, keyword_index=keywords, mode=mode, source_ids={"on"}).retrieve("kestrel")
    assert [hit.chunk.source_id for hit in result.chunks] == ["on"]
    assert result.gate_score == pytest.approx(0.3)  # not the disabled files' 0.9
    assert result.duplicates_dropped == 0


def test_without_a_filter_every_source_is_searched():
    store, keywords = _parts()
    result = Retriever(FakeEmbedder(), store, keyword_index=keywords, mode="hybrid").retrieve("kestrel")
    assert result.gate_score == pytest.approx(0.9)


def test_an_empty_filter_is_reported_and_embeds_nothing():
    store, keywords = _parts()
    embedder = FakeEmbedder()
    with pytest.raises(RetrievalError, match="no searchable source"):
        Retriever(embedder, store, keyword_index=keywords, mode="hybrid", source_ids=frozenset()).retrieve("kestrel")
    assert embedder.calls == []
