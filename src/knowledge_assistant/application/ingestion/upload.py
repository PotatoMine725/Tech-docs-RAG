"""Upload use case (ADR-0011): put the user's own files into one project and keep its two indexes in step.

    add: validate -> copy -> convert -> store the text -> chunk -> keyword index -> embeddings in small batches -> ready

Rules this module keeps:
- `ready` in the manifest is the commit point (D9). It is written last when a file is indexed, and taken away first when
  a file is deleted or re-ingested, so a crash can never leave a searchable file with missing chunks.
- A file refused by the converter (a PDF that needs a password) leaves nothing: no copy, no entry, no chunks.
- A stopped or failed file leaves no chunks. A cancelled or crashed one goes back to `queued` (provisional, U4).
- Ids are read from the manifest after they are assigned, never computed again (D3).
- Old vectors are removed from the collection of the model that made them, which may not be the active one (D10).

The caller holds the project lock around everything here: `recover` treats a file in `converting`/`indexing` as a dead
job, which is only true when no other process is working on the project.
"""
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from knowledge_assistant.config import UPLOAD_PROMPT_VERSION
from knowledge_assistant.core.exceptions import (
    ConfigurationError,
    ConversionError,
    EmbeddingError,
    NeedsOcrError,
    UploadCancelledError,
    UploadError,
    UploadRejectedError,
)
from knowledge_assistant.core.interfaces.chunker import Chunker
from knowledge_assistant.core.interfaces.embedding import Embedder, EmbeddingTask
from knowledge_assistant.core.interfaces.keyword_index import KeywordIndex
from knowledge_assistant.core.interfaces.upload_converter import ConversionResult, UploadConverter
from knowledge_assistant.core.interfaces.upload_library import UploadLibrary
from knowledge_assistant.core.interfaces.upload_validator import UploadValidator
from knowledge_assistant.core.interfaces.vector_store import VectorStore
from knowledge_assistant.core.models import Document, DocumentChunk
from knowledge_assistant.core.models.upload import FileStatus, LibraryFile, ProjectSettings, UploadProject

CHUNK_WARNING = 3000  # per project: warn, never block (ADR-0011 D4, provisional)
EMBED_BATCH = 16  # chunks between two progress events and cancel checks
KEYWORD_BATCH = 500
NAME_LIMIT = 100
SOURCE_ID_DIGITS = 12

# A new project is local (ADR-0011 D14). gemma with the upload prompt: docs/reports/2027-01-02-upload-u2a-safe-answers.md
LOCAL_SETTINGS = ProjectSettings(embedding_provider="embeddinggemma", llm_provider="llamacpp",
                                 chunker_config="header-1600", retrieval_mode="hybrid", prompt_version=UPLOAD_PROMPT_VERSION)

# (embedding model id, create it when missing) -> the project's vector store for that model, or None
OpenStore = Callable[[str, bool], VectorStore | None]


@dataclass(frozen=True)
class UploadProgress:
    name: str
    stage: str  # copying | converting | keywords | embedding | the final status
    done: int = 0
    total: int = 0  # chunks; 0 while the number is not known


@dataclass(frozen=True)
class FileOutcome:
    name: str
    result: str  # ready | failed | needs_ocr | duplicate | refused | cancelled | not_added
    message: str = ""
    file: LibraryFile | None = None
    code: str | None = None  # UploadRejectedError.code of a refused file
    warnings: tuple[str, ...] = ()
    seconds: float | None = None  # conversion only
    peak_memory_mb: float | None = None


def project_name(typed: str) -> str:
    name = typed.strip()
    if not name or len(name) > NAME_LIMIT or not name.isprintable():
        raise UploadError(f"a project name needs 1 to {NAME_LIMIT} printable characters")
    return name


def ensure_local(project: UploadProject) -> None:
    """D14: a cloud provider needs a notice and a confirmation, which do not exist before U4. Until then a manifest
    that names one is refused, whatever put it there."""
    used = (project.settings.embedding_provider, project.settings.llm_provider)
    if used != (LOCAL_SETTINGS.embedding_provider, LOCAL_SETTINGS.llm_provider):
        raise ConfigurationError(f"project {project.project_id} names the providers {' and '.join(map(repr, used))}; "
                                 "upload projects are local only for now (embeddinggemma and llamacpp), nothing was sent. Gemini "
                                 "is not available for uploaded files: there is no step yet that asks for your consent, and in "
                                 "a test it still followed instructions hidden in a file. Instead, create a new project, which "
                                 "uses the models on this computer, and add the files there")


def needs_reindex(file: LibraryFile, model_id: str) -> bool:
    """D10: indexed with another embedding model, so its vectors cannot be compared with today's questions."""
    return file.status is FileStatus.READY and file.embedding_model_id != model_id


def searchable_sources(project: UploadProject, model_id: str) -> frozenset[str]:
    return frozenset(file.source_id for file in project.files
                     if file.status is FileStatus.READY and file.enabled and not needs_reindex(file, model_id))


def assign_source_id(sha256: str, files: Iterable[LibraryFile]) -> str:
    """`u-<sha12>`, longer when another file of the project already has that id (D3)."""
    taken = {file.source_id for file in files}
    for digits in range(SOURCE_ID_DIGITS, len(sha256) + 1):
        if (source_id := f"u-{sha256[:digits]}") not in taken:
            return source_id
    raise UploadError("no free id for this file")  # only the same sha256 again, which is a duplicate


class UploadFiles:
    def __init__(
        self,
        library: UploadLibrary,
        validator: UploadValidator,
        converter: UploadConverter,
        chunker: Chunker,
        keywords: KeywordIndex,
        open_store: OpenStore,
        embedder: Embedder,
        *,
        on_progress: Callable[[UploadProgress], None] = lambda progress: None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self._library = library
        self._validator = validator
        self._converter = converter
        self._chunker = chunker
        self._keywords = keywords
        self._open_store = open_store
        self._embedder = embedder
        self._progress = on_progress
        self._cancelled = cancelled

    def recover(self) -> None:
        """Clean up after a crash. Call it on start, with the project lock held."""
        for file in self._library.load().files:
            if file.status in (FileStatus.CONVERTING, FileStatus.INDEXING):
                self._stop(file, FileStatus.QUEUED, "the last job was interrupted; reingest the file to finish it")
        self._library.remove_orphans()

    def add(self, paths: Iterable[Path]) -> list[FileOutcome]:
        """One outcome per path, in order. A bad file never stops the others; a setup problem stops the job."""
        outcomes = []
        for path in map(Path, paths):
            if self._cancelled():
                outcomes.append(FileOutcome(path.name, "not_added", "cancelled before this file was added"))
            else:
                outcomes.append(self._add(path))
        return outcomes

    def reingest(self, source_id: str) -> FileOutcome:
        """Convert and index the library copy again; id, name and enabled state stay (D9)."""
        file = self._file(source_id)
        if not self._library.library_path(file).is_file():
            raise UploadError(f"the app's copy of {file.original_name} is missing; delete the file and add it again")
        file = self._save(replace(file, status=FileStatus.CONVERTING, reason=None))
        self._remove_chunks(file)
        return self._ingest(file)

    def delete(self, source_id: str) -> LibraryFile:
        """Remove the chunks, the converted text, the app's copy and the entry; the user's original is not touched."""
        return self._delete(self._file(source_id))

    def set_enabled(self, source_id: str, enabled: bool) -> LibraryFile:
        return self._save(replace(self._file(source_id), enabled=enabled))

    # --- one file -----------------------------------------------------------------------------------------------

    def _add(self, path: Path) -> FileOutcome:
        try:
            accepted = self._validator.validate(path)
        except UploadRejectedError as error:
            return FileOutcome(path.name, "refused", str(error), code=error.code)
        self._progress(UploadProgress(path.name, "copying"))
        sha256, size = self._library.import_file(path, accepted.extension)
        files = self._library.load().files
        known = next((file for file in files if file.sha256 == sha256), None)
        if known is not None:
            self._library.remove_orphans()  # the copy just made, when the same bytes came with another extension
            message = f"already in the project as {known.original_name}"
            if known.status is not FileStatus.READY:
                message += f", status {known.status.value}; reingest {known.source_id} to try again"
            return FileOutcome(path.name, "duplicate", message, known)
        return self._ingest(self._save(LibraryFile(
            source_id=assign_source_id(sha256, files), sha256=sha256, extension=accepted.extension,
            original_name=path.name, size=size, added_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            status=FileStatus.QUEUED,
        )))

    def _ingest(self, file: LibraryFile) -> FileOutcome:
        name, converted = file.original_name, None
        file = self._save(replace(file, status=FileStatus.CONVERTING, reason=None, chunk_count=0, warnings=()))
        try:
            self._progress(UploadProgress(name, "converting"))
            converted = self._converter.convert(self._library.library_path(file), file.extension, self._cancelled)
            self._library.write_converted(file, converted.text)
            file = replace(file, warnings=converted.warnings)  # saved with the next status
            chunks = self._chunks(file)
            file = self._save(replace(file, status=FileStatus.INDEXING, embedding_model_id=self._embedder.model_id))
            self._index(file, chunks)
        except UploadCancelledError as error:
            return self._outcome(self._stop(file, FileStatus.QUEUED, "cancelled"), converted, str(error), "cancelled")
        except UploadRejectedError as error:
            self._delete(file)
            return FileOutcome(name, "refused", f"{name}: {error}", code=error.code)
        except ConfigurationError:
            self._stop(file, FileStatus.QUEUED, "stopped by a setup problem; reingest the file when it is fixed")
            raise
        except NeedsOcrError as error:
            return self._outcome(self._stop(file, FileStatus.NEEDS_OCR, str(error)), converted)
        except Exception as error:  # whatever a library raises, the file must not stay half indexed
            reason = str(error) if isinstance(error, (ConversionError, EmbeddingError)) else f"{type(error).__name__}: {error}"
            return self._outcome(self._stop(file, FileStatus.FAILED, reason), converted)
        file = self._save(replace(file, status=FileStatus.READY, chunk_count=len(chunks)))
        self._progress(UploadProgress(name, FileStatus.READY.value, len(chunks), len(chunks)))
        return self._outcome(file, converted)

    def _chunks(self, file: LibraryFile) -> list[DocumentChunk]:
        """Chunked from the stored text, read back, so every offset is an offset into the file the user can open. A chunk
        without a heading is cited by its position (ADR-0011 D8); the shared chunker keeps `heading` for the corpora."""
        document = self._converter.to_document(Document(file.source_id, file.original_name),
                                               self._library.read_converted(file))
        chunks = self._chunker.chunk(document)
        if not chunks:
            raise ConversionError("the file has headings only, no text to index")
        return [chunk if chunk.heading_path else replace(chunk, location_type="position") for chunk in chunks]

    def _index(self, file: LibraryFile, chunks: list[DocumentChunk]) -> None:
        name, total = file.original_name, len(chunks)
        for start in range(0, total, KEYWORD_BATCH):
            self._check_cancelled()
            self._keywords.upsert(chunks[start : start + KEYWORD_BATCH])
            self._progress(UploadProgress(name, "keywords", min(start + KEYWORD_BATCH, total), total))
        store = self._open_store(self._embedder.model_id, True)
        for start in range(0, total, EMBED_BATCH):
            self._check_cancelled()
            batch = chunks[start : start + EMBED_BATCH]
            vectors = self._embedder.embed([chunk.embed_text for chunk in batch], EmbeddingTask.DOCUMENT)
            if len(vectors) != len(batch):
                raise EmbeddingError(f"the embedder returned {len(vectors)} vectors for {len(batch)} chunks")
            store.upsert(batch, vectors)
            self._progress(UploadProgress(name, "embedding", start + len(batch), total))

    # --- state --------------------------------------------------------------------------------------------------

    def _file(self, source_id: str) -> LibraryFile:
        for file in self._library.load().files:
            if file.source_id == source_id:
                return file
        raise UploadError(f"there is no file {source_id} in this project")

    def _save(self, file: LibraryFile) -> LibraryFile:
        self._library.save_file(file)
        return file

    def _delete(self, file: LibraryFile) -> LibraryFile:
        file = self._save(replace(file, status=FileStatus.INDEXING, reason="being deleted"))
        self._remove_chunks(file)
        self._library.delete_content(file)
        self._library.remove_file(file.source_id)
        return file

    def _stop(self, file: LibraryFile, status: FileStatus, reason: str) -> LibraryFile:
        """Chunks first, status after: if this fails, the file is still marked as unfinished and `recover` retries."""
        self._remove_chunks(file)
        self._progress(UploadProgress(file.original_name, status.value))
        return self._save(replace(file, status=status, reason=reason, chunk_count=0))

    def _remove_chunks(self, file: LibraryFile) -> None:
        self._keywords.delete_source(file.source_id)
        if file.embedding_model_id is not None:
            store = self._open_store(file.embedding_model_id, False)
            if store is not None:
                store.delete_source(file.source_id)

    def _check_cancelled(self) -> None:
        if self._cancelled():
            raise UploadCancelledError("cancelled")

    def _outcome(self, file: LibraryFile, converted: ConversionResult | None, message: str = "",
                 result: str | None = None) -> FileOutcome:
        total = self._library.load().chunk_count if file.status is FileStatus.READY else 0
        warnings = (f"the project now has {total} chunks; from {CHUNK_WARNING} on, speed and answer quality "
                    "have not been measured",) \
            if total >= CHUNK_WARNING else ()
        return FileOutcome(file.original_name, result or file.status.value, message or file.reason or "", file,
                           warnings=file.warnings + warnings, seconds=converted.seconds if converted else None,
                           peak_memory_mb=converted.peak_memory_mb if converted else None)
