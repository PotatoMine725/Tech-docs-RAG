"""Upload project paths (ADR-0011 D1): generated safe ids, no traversal, never a corpus path."""
import pytest

from knowledge_assistant.config import (
    CORPORA,
    PROJECT_ROOT,
    get_chroma_path,
    get_chunks_dir,
    get_keyword_index_dir,
    get_normalized_path,
    get_project_paths,
    get_projects_dir,
    new_project_id,
)
from knowledge_assistant.core.exceptions import ConfigurationError

GOOD_ID = "p-0123456789ab"


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    for name in ("PROJECTS_DIR", "CHROMA_PATH", "CHUNKS_DIR", "KEYWORD_INDEX_DIR", "CORPUS"):
        monkeypatch.delenv(name, raising=False)


def test_projects_live_under_the_git_ignored_data_folder():
    assert get_projects_dir() == PROJECT_ROOT / "data" / "projects"
    assert get_project_paths(GOOD_ID).root == PROJECT_ROOT / "data" / "projects" / GOOD_ID


def test_every_project_file_is_inside_the_project_folder():
    paths = get_project_paths(GOOD_ID)
    inside = [paths.manifest, paths.lock, paths.library, paths.converted, paths.chroma, paths.keyword]
    assert all(path.parent == paths.root for path in inside)
    assert len(set(inside)) == len(inside)


def test_generated_ids_are_valid_and_unique():
    ids = {new_project_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(get_project_paths(project_id).project_id == project_id for project_id in ids)


@pytest.mark.parametrize("bad", [
    "", ".", "..", "../x", "p-0123456789ab/..", "p-0123456789ab/../../chroma", "..\\chroma", "C:\\Windows", "/etc",
    "p-0123456789AB", "p-0123456789ab\n", "p-0123456789abc", "corpus1", "corpus2", "My project", "p-0123456789ab ",
])
def test_an_id_the_app_did_not_generate_is_refused(bad):
    with pytest.raises(ConfigurationError, match="project id"):
        get_project_paths(bad)


@pytest.mark.parametrize("corpus", CORPORA)
def test_a_projects_dir_that_overlaps_a_corpus_index_is_refused(monkeypatch, corpus):
    for corpus_path in (get_chroma_path(corpus), get_keyword_index_dir(corpus), get_chunks_dir(corpus),
                        get_normalized_path(corpus).parent, PROJECT_ROOT / "corpus", PROJECT_ROOT / "corpus2"):
        monkeypatch.setenv("PROJECTS_DIR", str(corpus_path))
        with pytest.raises(ConfigurationError, match="PROJECTS_DIR"):
            get_project_paths(GOOD_ID)


def test_corpus_selection_does_not_move_projects(monkeypatch):
    before = get_project_paths(GOOD_ID)
    monkeypatch.setenv("CORPUS", "corpus2")
    assert get_project_paths(GOOD_ID) == before


def test_projects_dir_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path))
    assert get_project_paths(GOOD_ID).root == tmp_path / GOOD_ID
