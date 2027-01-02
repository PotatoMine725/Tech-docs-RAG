"""Upload projects (ADR-0011 D1-D3, D14): what a project's manifest records."""
from dataclasses import dataclass
from enum import Enum


class FileStatus(str, Enum):
    QUEUED = "queued"  # also after a cancel or a crash (provisional, ADR-0011 open item for U4)
    CONVERTING = "converting"
    INDEXING = "indexing"
    READY = "ready"  # the commit point: both indexes hold every chunk
    FAILED = "failed"
    NEEDS_OCR = "needs_ocr"


@dataclass(frozen=True)
class ProjectSettings:
    """Fixed when the project is created and read from its manifest, never from the environment (D14).
    The exception is `prompt_version`: `config.UPLOAD_PROMPT_VERSION` applies to every project, whatever its manifest says."""

    embedding_provider: str
    llm_provider: str
    chunker_config: str
    retrieval_mode: str
    prompt_version: str


@dataclass(frozen=True)
class LibraryFile:
    source_id: str  # u-<first 12 hex characters of sha256, more on a collision>; assigned once
    sha256: str
    extension: str
    original_name: str  # shown to the user and in citations; never a path
    size: int
    added_at: str  # UTC, ISO 8601
    status: FileStatus
    enabled: bool = True
    embedding_model_id: str | None = None  # model of the vectors in the index; None = none written yet
    reason: str | None = None  # why the file is not ready
    chunk_count: int = 0
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class UploadProject:
    project_id: str
    name: str
    created_at: str
    settings: ProjectSettings
    files: tuple[LibraryFile, ...] = ()  # in the order they were added

    @property
    def chunk_count(self) -> int:
        return sum(file.chunk_count for file in self.files if file.status is FileStatus.READY)
