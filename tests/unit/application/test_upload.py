"""ADR-0011 D1-D4, D9, D10: the upload use case over core interfaces. Real library on disk, everything else doubled."""
import hashlib
from dataclasses import replace

import pytest

from knowledge_assistant.application.ingestion import upload
from knowledge_assistant.application.ingestion.upload import (
    LOCAL_SETTINGS,
    UploadFiles,
    assign_source_id,
    ensure_local,
    needs_reindex,
    project_name,
    searchable_sources,
)
from knowledge_assistant.config import get_project_paths, new_project_id
from knowledge_assistant.core.exceptions import (
    ConfigurationError,
    ConversionError,
    EmbeddingError,
    NeedsOcrError,
    UploadCancelledError,
    UploadError,
    UploadRejectedError,
)
from knowledge_assistant.core.interfaces.upload_converter import ConversionResult
from knowledge_assistant.core.models import ParsedDocument
from knowledge_assistant.core.models.upload import FileStatus, UploadProject
from knowledge_assistant.infrastructure.parsing.upload_validator import FileUploadValidator
from knowledge_assistant.infrastructure.persistence.upload_library import JsonUploadLibrary
from tests.fakes import FakeEmbedder, InMemoryKeywordIndex, InMemoryVectorStore, make_chunk
from tests.upload_fixtures import write


class FakeConverter:
    """Reads the file as text. A text starting with FAIL / OCR / CANCEL raises that error."""

    def __init__(self) -> None:
        self.calls = 0
        self.warnings = ()

    def convert(self, path, extension, cancelled):
        self.calls += 1
        text = path.read_text(encoding="utf-8")
        if text.startswith("FAIL"):
            raise ConversionError("damaged")
        if text.startswith("OCR"):
            raise NeedsOcrError("needs OCR")
        if text.startswith("PASSWORD"):
            raise UploadRejectedError("encrypted", "needs a password")
        if text.startswith("CANCEL") or cancelled():
            raise UploadCancelledError("cancelled")
        return ConversionResult(text, 0.5, 80.0, self.warnings)

    def to_document(self, document, text):
        return ParsedDocument(document=document, text=text, document_name=document.name)


class LineChunker:
    """One chunk per non-empty line."""

    def chunk(self, document):
        lines = [line for line in document.text.split("\n") if line]
        return [make_chunk(document.source_id, i, line, document_name=document.document_name)
                for i, line in enumerate(lines)]


class Bench:
    """One project with doubled indexes; `stores` holds one vector store per embedding model id."""

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.library = JsonUploadLibrary.create(get_project_paths(new_project_id()), "p", LOCAL_SETTINGS)
        self.keywords, self.stores = InMemoryKeywordIndex(), {}
        self.embedder, self.converter = FakeEmbedder(), FakeConverter()
        self.events, self.cancel = [], False
        self.on_event = lambda event: None

    def open_store(self, model_id, create):
        if create:
            self.stores.setdefault(model_id, InMemoryVectorStore())
        return self.stores.get(model_id)

    def _progress(self, event):
        self.events.append(event)
        self.on_event(event)

    @property
    def use_case(self) -> UploadFiles:
        return UploadFiles(self.library, FileUploadValidator(), self.converter, LineChunker(), self.keywords,
                           self.open_store, self.embedder, on_progress=self._progress, cancelled=lambda: self.cancel)

    def add(self, name, text):
        return self.use_case.add([write(self.tmp_path, name, text)])[0]

    @property
    def files(self):
        return self.library.load().files

    def indexed(self) -> set[str]:
        """Chunk ids in the two indexes, which must agree."""
        dense = set().union(*(store.get_ids() for store in self.stores.values())) if self.stores else set()
        assert dense == self.keywords.get_ids()
        return dense


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    return Bench(tmp_path)


# --- add ------------------------------------------------------------------------------------------------------------

def test_an_added_file_is_ready_in_both_indexes_under_its_hash_id(bench):
    outcome = bench.add("ghi chú.txt", "một\nhai\nba")
    sha = hashlib.sha256("một\nhai\nba".encode()).hexdigest()
    (file,) = bench.files
    assert outcome.file == file and outcome.result == "ready"
    assert (file.source_id, file.sha256, file.original_name) == (f"u-{sha[:12]}", sha, "ghi chú.txt")
    assert (file.status, file.chunk_count, file.embedding_model_id) == (FileStatus.READY, 3, "fake-embedder@8")
    assert bench.indexed() == {f"u-{sha[:12]}:header-1600:{i:04d}" for i in range(3)}
    assert bench.library.read_converted(file) == "một\nhai\nba"
    assert (outcome.seconds, outcome.peak_memory_mb) == (0.5, 80.0)


def test_ready_is_written_last(bench):
    """The commit point (D9): while chunks are being written the manifest must not say ready."""
    seen = []
    bench.on_event = lambda event: seen.append((event.stage, bench.files[0].status if bench.files else None))
    bench.add("a.txt", "\n".join(str(i) for i in range(40)))
    assert [s for stage, s in seen if stage == "embedding"] == [FileStatus.INDEXING] * 3
    assert seen[-1] == ("ready", FileStatus.READY)


def test_keywords_come_first_then_small_embedding_batches_with_progress(bench):
    bench.add("a.txt", "\n".join(str(i) for i in range(40)))
    assert [len(texts) for texts, _ in bench.embedder.calls] == [16, 16, 8]
    stages = [(e.stage, e.done, e.total) for e in bench.events]
    assert stages.index(("keywords", 40, 40)) < stages.index(("embedding", 16, 40))
    assert ("embedding", 40, 40) in stages


def test_the_same_bytes_are_not_added_twice(bench):
    bench.add("a.txt", "x")
    again = bench.add("copy.md", "x")
    assert again.result == "duplicate" and again.file.original_name == "a.txt"
    assert len(bench.files) == 1 and bench.converter.calls == 1
    assert len(list(bench.library.paths.library.iterdir())) == 1  # the .md copy is gone


def test_a_duplicate_of_an_unfinished_file_points_to_reingest(bench):
    bench.add("a.txt", "FAIL")
    assert "reingest" in bench.add("b.txt", "FAIL").message


def test_a_refused_file_leaves_nothing_and_the_others_continue(bench):
    paths = [write(bench.tmp_path, "a.doc", "x"), write(bench.tmp_path, "b.txt", "ok")]
    outcomes = bench.use_case.add(paths)
    assert [(o.result, o.code) for o in outcomes] == [("refused", "legacy_office"), ("ready", None)]
    assert [f.original_name for f in bench.files] == ["b.txt"]
    assert len(list(bench.library.paths.library.iterdir())) == 1


@pytest.mark.parametrize("text, status", [("FAIL", FileStatus.FAILED), ("OCR", FileStatus.NEEDS_OCR)])
def test_a_file_that_cannot_be_converted_is_listed_with_the_reason_and_not_indexed(bench, text, status):
    outcome = bench.add("a.txt", text)
    assert outcome.file.status is status and outcome.file.reason
    assert bench.indexed() == set() and bench.embedder.calls == []


def test_a_file_without_any_chunk_fails_instead_of_being_ready(bench, monkeypatch):
    monkeypatch.setattr(LineChunker, "chunk", lambda self, document: [])
    assert bench.add("a.md", "# only a heading").file.status is FileStatus.FAILED


def test_an_embedding_failure_removes_the_partial_chunks(bench, monkeypatch):
    real, calls = bench.embedder.embed, []

    def second_call_fails(texts, task):
        calls.append(1)
        if len(calls) == 2:
            raise EmbeddingError("model failed")
        return real(texts, task)
    monkeypatch.setattr(bench.embedder, "embed", second_call_fails)
    outcome = bench.add("a.txt", "\n".join(str(i) for i in range(40)))
    assert outcome.file.status is FileStatus.FAILED and "model failed" in outcome.file.reason
    assert bench.indexed() == set()


def test_a_setup_problem_stops_the_whole_job_and_keeps_the_file_queued(bench, monkeypatch):
    def no_model(texts, task):
        raise ConfigurationError("LOCAL_EMBEDDING_MODEL_DIR is not set")
    monkeypatch.setattr(bench.embedder, "embed", no_model)
    with pytest.raises(ConfigurationError):
        bench.add("a.txt", "x")
    assert bench.files[0].status is FileStatus.QUEUED and bench.indexed() == set()


def test_the_wrong_number_of_vectors_is_a_failure(bench, monkeypatch):
    monkeypatch.setattr(bench.embedder, "embed", lambda texts, task: [])
    assert bench.add("a.txt", "x").file.status is FileStatus.FAILED


def test_the_chunk_warning_does_not_block(bench, monkeypatch):
    monkeypatch.setattr(upload, "CHUNK_WARNING", 3)
    assert bench.add("a.txt", "1\n2").warnings == ()
    outcome = bench.add("b.txt", "3")
    assert outcome.result == "ready" and "3 chunks" in outcome.warnings[0]


def _nothing_stored(bench) -> bool:
    paths = bench.library.paths
    return (bench.files == () and not list(paths.library.iterdir()) and not list(paths.converted.iterdir())
            and bench.indexed() == set())


def test_a_file_refused_while_converting_leaves_nothing_and_the_others_continue(bench):
    outcomes = bench.use_case.add([write(bench.tmp_path, "locked.txt", "PASSWORD"), write(bench.tmp_path, "b.txt", "ok")])
    assert [(o.result, o.code, o.file is None) for o in outcomes] == [("refused", "encrypted", True), ("ready", None, False)]
    assert outcomes[0].message == "locked.txt: needs a password"
    bench.use_case.delete(bench.files[0].source_id)
    assert _nothing_stored(bench)
    assert (bench.tmp_path / "locked.txt").exists()


def test_a_cancelled_file_refused_on_reingest_leaves_nothing(bench):
    bench.cancel = False
    bench.on_event = lambda event: setattr(bench, "cancel", event.stage == "converting")
    real = bench.converter.convert
    bench.converter.convert = lambda path, extension, cancelled: (_ for _ in ()).throw(UploadCancelledError("cancelled"))
    assert bench.add("locked.txt", "PASSWORD").result == "cancelled"
    bench.converter.convert, bench.on_event, bench.cancel = real, lambda event: None, False
    assert bench.files[0].status is FileStatus.QUEUED and bench.indexed() == set()
    assert bench.use_case.reingest(bench.files[0].source_id).result == "refused"
    assert _nothing_stored(bench)


def test_quality_warnings_are_saved_shown_and_replaced_by_reingest(bench, monkeypatch):
    monkeypatch.setattr(upload, "CHUNK_WARNING", 1)
    bench.converter.warnings = ("1 image skipped",)
    outcome = bench.add("a.txt", "a")
    assert bench.files[0].warnings == ("1 image skipped",)  # the project warning is not about this file
    assert outcome.warnings[0] == "1 image skipped" and len(outcome.warnings) == 2
    bench.converter.warnings = ()
    bench.use_case.reingest(outcome.file.source_id)
    assert bench.files[0].warnings == ()


def test_a_chunk_without_a_heading_is_stored_with_its_position(bench, monkeypatch):
    chunks = [make_chunk("x", 0, "a", heading_path=()), make_chunk("x", 1, "b")]
    monkeypatch.setattr(LineChunker, "chunk", lambda self, document: chunks)
    seen, real = [], bench.keywords.upsert
    monkeypatch.setattr(bench.keywords, "upsert", lambda batch: seen.extend(batch) or real(batch))
    bench.add("a.txt", "a\nb")
    assert [c.location_type for c in seen] == ["position", "heading"]
    assert seen[0] == replace(chunks[0], location_type="position") and seen[1] == chunks[1]


# --- cancel and crash -----------------------------------------------------------------------------------------------

def test_cancel_while_embedding_queues_the_file_and_removes_its_chunks(bench):
    bench.add("kept.txt", "kept")
    kept = bench.indexed()

    def cancel(event):
        bench.cancel = bench.cancel or (event.stage == "embedding" and event.done == 16)
    bench.on_event = cancel
    paths = [write(bench.tmp_path, "a.txt", "\n".join(str(i) for i in range(40))), write(bench.tmp_path, "b.txt", "b")]
    outcomes = bench.use_case.add(paths)
    assert [o.result for o in outcomes] == ["cancelled", "not_added"]
    assert [(f.original_name, f.status) for f in bench.files] == [("kept.txt", FileStatus.READY),
                                                                  ("a.txt", FileStatus.QUEUED)]
    assert bench.indexed() == kept


def test_cancel_while_converting(bench):
    assert bench.add("a.txt", "CANCEL").result == "cancelled"
    assert bench.files[0].status is FileStatus.QUEUED


@pytest.mark.parametrize("stage", ["converting", "keywords", "embedding"])
def test_a_crash_is_cleaned_up_at_the_next_start(bench, stage):
    def crash(event):
        if event.stage == stage and event.done:
            raise KeyboardInterrupt  # not an Exception: like a killed process, no clean-up code runs
        if event.stage == stage == "converting":
            raise KeyboardInterrupt
    bench.on_event = crash
    with pytest.raises(KeyboardInterrupt):
        bench.add("a.txt", "\n".join(str(i) for i in range(40)))
    assert bench.files[0].status in (FileStatus.CONVERTING, FileStatus.INDEXING)
    bench.on_event = lambda event: None
    bench.use_case.recover()
    assert bench.files[0].status is FileStatus.QUEUED and "interrupted" in bench.files[0].reason
    assert bench.indexed() == set()
    assert bench.use_case.reingest(bench.files[0].source_id).result == "ready"
    assert len(bench.indexed()) == 40


# --- delete, re-ingest, enable --------------------------------------------------------------------------------------

def test_delete_removes_chunks_copies_and_entry_but_not_the_original(bench):
    bench.add("a.txt", "a")
    bench.add("b.txt", "b")
    first, second = bench.files
    bench.use_case.delete(first.source_id)
    assert bench.files == (second,)
    assert bench.indexed() == {f"{second.source_id}:header-1600:0000"}
    assert len(list(bench.library.paths.library.iterdir())) == len(list(bench.library.paths.converted.iterdir())) == 1
    assert (bench.tmp_path / "a.txt").read_text() == "a"


@pytest.mark.parametrize("action", ["delete", "reingest"])
def test_the_file_leaves_ready_before_any_chunk_is_removed(bench, action, monkeypatch):
    bench.add("a.txt", "a")
    seen, real = [], bench.keywords.delete_source
    monkeypatch.setattr(bench.keywords, "delete_source",
                        lambda source: seen.append(bench.files[0].status) or real(source))
    getattr(bench.use_case, action)(bench.files[0].source_id)
    assert seen and FileStatus.READY not in seen


def test_reingest_keeps_the_identity_and_the_library_copy(bench):
    bench.add("a.txt", "a\nb")
    before = bench.files[0]
    bench.use_case.set_enabled(before.source_id, False)
    (bench.tmp_path / "a.txt").unlink()  # the app works on its own copy
    outcome = bench.use_case.reingest(before.source_id)
    assert outcome.file == replace(before, enabled=False)
    assert bench.converter.calls == 2 and len(bench.indexed()) == 2


def test_reingest_with_another_embedder_leaves_no_old_vectors(bench):
    bench.add("a.txt", "a")
    bench.embedder = FakeEmbedder(model_id="new@8")
    file = bench.files[0]
    assert needs_reindex(file, "new@8") and searchable_sources(bench.library.load(), "new@8") == frozenset()
    bench.use_case.reingest(file.source_id)
    assert bench.stores["fake-embedder@8"].count() == 0 and bench.stores["new@8"].count() == 1
    assert searchable_sources(bench.library.load(), "new@8") == {file.source_id}


def test_delete_uses_the_model_the_file_was_indexed_with(bench):
    bench.add("a.txt", "a")
    bench.embedder = FakeEmbedder(model_id="new@8")
    bench.use_case.delete(bench.files[0].source_id)
    assert bench.stores["fake-embedder@8"].count() == 0
    assert "new@8" not in bench.stores  # nothing created just to delete


def test_reingest_without_the_library_copy_changes_nothing(bench):
    bench.add("a.txt", "a")
    file = bench.files[0]
    bench.library.library_path(file).unlink()
    with pytest.raises(UploadError, match="copy"):
        bench.use_case.reingest(file.source_id)
    assert bench.files == (file,) and len(bench.indexed()) == 1


def test_only_ready_enabled_files_are_searchable(bench):
    for name, text in (("a.txt", "a"), ("b.txt", "b"), ("c.txt", "FAIL")):
        bench.add(name, text)
    a, b, _ = bench.files
    bench.use_case.set_enabled(b.source_id, False)
    assert searchable_sources(bench.library.load(), "fake-embedder@8") == {a.source_id}
    bench.use_case.set_enabled(b.source_id, True)
    assert searchable_sources(bench.library.load(), "fake-embedder@8") == {a.source_id, b.source_id}


@pytest.mark.parametrize("action", ["delete", "reingest"])
def test_an_unknown_file_is_a_clear_error(bench, action):
    with pytest.raises(UploadError, match="no file"):
        getattr(bench.use_case, action)("u-000000000000")


# --- ids, names, providers ------------------------------------------------------------------------------------------

def test_a_colliding_id_gets_a_longer_prefix_and_the_old_id_stays(bench):
    bench.add("a.txt", "a")
    old = bench.files[0]
    other = old.sha256[:14] + "f" * 50
    assert assign_source_id(other, (old,)) == f"u-{old.sha256[:12]}{other[12]}" != old.source_id
    longer = replace(old, source_id=f"u-{other[:13]}", sha256=other)
    third = other[:15] + "0" * 49
    assert assign_source_id(third, (old, longer)) == f"u-{third[:14]}"


def test_a_collision_end_to_end_keeps_both_files_searchable(bench, monkeypatch):
    bench.add("a.txt", "a")
    fake = bench.files[0].sha256[:12] + "e" * 52
    real = bench.library.import_file

    def colliding(path, extension):
        sha, size = real(path, extension)
        (bench.library.paths.library / f"{sha}{extension}").rename(bench.library.paths.library / f"{fake}{extension}")
        return fake, size
    monkeypatch.setattr(bench.library, "import_file", colliding)
    bench.add("b.txt", "b")
    assert len({f.source_id for f in bench.files}) == 2 and len(bench.indexed()) == 2


@pytest.mark.parametrize("name", ["", "   ", "a\nb", "x" * 101])
def test_unusable_project_names_are_refused(name):
    with pytest.raises(UploadError):
        project_name(name)


def test_project_names_are_trimmed_and_free_text():
    assert project_name("  Môn: AI / kỳ 1  ") == "Môn: AI / kỳ 1"


@pytest.mark.parametrize("change", [{"embedding_provider": "gemini"}, {"llm_provider": "gemini"},
                                    {"llm_provider": "other"}])
def test_a_project_that_is_not_local_is_refused(change):
    ensure_local(UploadProject("p-0123456789ab", "p", "", LOCAL_SETTINGS))
    with pytest.raises(ConfigurationError, match="local"):
        ensure_local(UploadProject("p-0123456789ab", "p", "", replace(LOCAL_SETTINGS, **change)))
