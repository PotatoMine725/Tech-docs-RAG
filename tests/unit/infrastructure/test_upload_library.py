"""ADR-0011 D2/D3: the app's own copy, the JSON manifest (atomic) and the project lock."""
import hashlib
import json
import os
from dataclasses import replace

import pytest

from knowledge_assistant.config import get_project_paths, new_project_id
from knowledge_assistant.core.exceptions import UploadError
from knowledge_assistant.core.models.upload import FileStatus, LibraryFile, ProjectSettings
from knowledge_assistant.infrastructure.persistence import upload_library
from knowledge_assistant.infrastructure.persistence.project_lock import project_lock
from knowledge_assistant.infrastructure.persistence.upload_library import JsonUploadLibrary, list_project_ids
from tests.upload_fixtures import write

SETTINGS = ProjectSettings(embedding_provider="embeddinggemma", llm_provider="llamacpp", chunker_config="header-1600",
                           retrieval_mode="hybrid", prompt_version="answer_v3_data")


@pytest.fixture
def library(monkeypatch, tmp_path):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    return JsonUploadLibrary.create(get_project_paths(new_project_id()), "Môn học: AI / kỳ 1", SETTINGS)


def _entry(sha: str = "a" * 64, **changes) -> LibraryFile:
    values = dict(source_id=f"u-{sha[:12]}", sha256=sha, extension=".txt", original_name="ghi chú.txt", size=3,
                  added_at="2026-12-22T00:00:00+00:00", status=FileStatus.QUEUED)
    return LibraryFile(**{**values, **changes})


def test_the_typed_name_is_only_in_the_manifest(library):
    project = library.load()
    assert project.name == "Môn học: AI / kỳ 1"
    assert project.settings == SETTINGS
    assert project.files == ()
    assert library.paths.root.name == project.project_id
    assert list_project_ids() == [project.project_id]


def test_create_never_overwrites_an_existing_project(library):
    with pytest.raises(UploadError):
        JsonUploadLibrary.create(library.paths, "again", SETTINGS)
    assert library.load().name == "Môn học: AI / kỳ 1"


def test_every_manifest_field_round_trips(library):
    entry = _entry(status=FileStatus.FAILED, enabled=False, embedding_model_id="m@8", reason="vì lỗi", chunk_count=7,
                   warnings=("w1", "w2"))
    library.save_file(entry)
    assert JsonUploadLibrary(library.paths).load().files == (entry,)
    library.save_file(replace(entry, status=FileStatus.READY))
    assert [f.status for f in library.load().files] == [FileStatus.READY]  # replaced, not added twice


def test_import_copies_the_bytes_under_their_hash_and_leaves_the_original(library, tmp_path):
    original = write(tmp_path, "../weird name.txt".replace("../", ""), "xin chào")
    sha, size = library.import_file(original, ".txt")
    assert sha == hashlib.sha256("xin chào".encode()).hexdigest() and size == original.stat().st_size
    copy = library.library_path(_entry(sha))
    assert copy == library.paths.library / f"{sha}.txt"
    assert copy.read_bytes() == original.read_bytes()
    assert original.read_text(encoding="utf-8") == "xin chào"
    assert [p.name for p in library.paths.library.iterdir()] == [copy.name]  # no temporary file left


def test_a_failed_copy_leaves_nothing(library, tmp_path, monkeypatch):
    def broken(*_):
        raise OSError("disk full")
    monkeypatch.setattr(upload_library.os, "replace", broken)
    with pytest.raises(OSError):
        library.import_file(write(tmp_path, "a.txt", "x"), ".txt")
    assert list(library.paths.library.iterdir()) == []


def test_a_failed_manifest_write_keeps_the_old_manifest(library, monkeypatch):
    library.save_file(_entry())
    before = library.paths.manifest.read_bytes()

    def broken(*_):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setattr(upload_library.os, "replace", broken)
        with pytest.raises(OSError):
            library.save_file(_entry(status=FileStatus.READY))
    assert library.paths.manifest.read_bytes() == before


def test_a_briefly_locked_manifest_is_retried(library, monkeypatch):
    """Windows refuses the replace while another process reads the file (a second CLI, an antivirus)."""
    real, failures = os.replace, [PermissionError(), PermissionError()]

    def flaky(a, b):
        if failures:
            raise failures.pop()
        real(a, b)
    monkeypatch.setattr(upload_library.os, "replace", flaky)
    library.save_file(_entry())
    assert len(library.load().files) == 1


def test_converted_text_round_trips_exactly(library):
    text = "Dòng một\nDòng hai\x0c\u2028hết\n"
    library.write_converted(_entry(), text)
    assert library.read_converted(_entry()) == text
    assert library.converted_path(_entry()).read_bytes() == text.encode("utf-8")  # LF, no BOM


def test_delete_content_then_entry(library, tmp_path):
    sha, _ = library.import_file(write(tmp_path, "a.txt", "x"), ".txt")
    entry = _entry(sha)
    library.save_file(entry)
    library.write_converted(entry, "x")
    library.delete_content(entry)
    library.delete_content(entry)  # a repeated delete after a crash is fine
    library.remove_file(entry.source_id)
    assert not list(library.paths.library.iterdir()) and not list(library.paths.converted.iterdir())
    assert library.load().files == ()


def test_orphans_from_a_crash_are_removed_and_known_files_kept(library, tmp_path):
    kept_sha, _ = library.import_file(write(tmp_path, "a.txt", "keep"), ".txt")
    library.save_file(_entry(kept_sha))
    library.write_converted(_entry(kept_sha), "keep")
    library.import_file(write(tmp_path, "b.txt", "orphan"), ".txt")
    write(library.paths.library, ".incoming-x.tmp", "half")
    library.remove_orphans()
    assert [p.name for p in library.paths.library.iterdir()] == [f"{kept_sha}.txt"]
    assert [p.name for p in library.paths.converted.iterdir()] == [f"{kept_sha}.md"]


@pytest.mark.parametrize("change", [
    {"sha256": "../../evil"}, {"extension": "/../x"}, {"status": "nonsense"}, {"source_id": "01"},
])
def test_a_tampered_manifest_is_refused(library, change):
    library.save_file(_entry())
    data = json.loads(library.paths.manifest.read_text(encoding="utf-8"))
    data["files"][0].update(change)
    library.paths.manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(UploadError, match="manifest"):
        library.load()


def test_a_missing_or_broken_manifest_is_a_clear_error(library):
    library.paths.manifest.write_text("{", encoding="utf-8")
    with pytest.raises(UploadError, match="manifest"):
        library.load()
    with pytest.raises(UploadError, match="no project"):
        JsonUploadLibrary(get_project_paths(new_project_id())).load()


def test_one_writer_at_a_time(library):
    with project_lock(library.paths.lock):
        with pytest.raises(UploadError, match="another"):
            with project_lock(library.paths.lock):
                pass
    with project_lock(library.paths.lock):
        pass
