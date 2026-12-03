"""scripts/ingestion/set_ef_search.py against a real Chroma in tmp_path (offline)."""
from scripts.ingestion import set_ef_search
from knowledge_assistant.infrastructure.vector_store.chromadb.chroma_store import ChromaVectorStore


def test_dry_run_lists_then_the_real_run_updates_and_a_second_run_changes_nothing(tmp_path, monkeypatch, capsys):
    path = tmp_path / "chroma"
    ChromaVectorStore(path, "header-1600", "m@8", ef_search=100)
    monkeypatch.setenv("CHROMA_PATH", str(path))
    monkeypatch.setenv("CHROMA_EF_SEARCH", "1000")
    monkeypatch.delenv("CORPUS", raising=False)

    set_ef_search.main(["--dry-run"])
    assert "would set kb_header-1600_m-8: ef_search 100 -> 1000" in capsys.readouterr().out
    assert ChromaVectorStore(path, "header-1600", "m@8", ef_search=100, create=False).index_ef_search == 100

    set_ef_search.main([])
    assert "1 collection(s) changed" in capsys.readouterr().out
    assert ChromaVectorStore(path, "header-1600", "m@8", create=False).index_ef_search == 1000

    set_ef_search.main([])
    assert "0 collection(s) changed" in capsys.readouterr().out
