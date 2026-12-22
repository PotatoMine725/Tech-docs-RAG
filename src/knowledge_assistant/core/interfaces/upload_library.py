from pathlib import Path
from typing import Protocol

from knowledge_assistant.core.models.upload import LibraryFile, UploadProject


class UploadLibrary(Protocol):
    """One project's manifest and its own copies of the user's files (ADR-0011 D2). Manifest writes are atomic."""

    def load(self) -> UploadProject: ...

    def save_file(self, file: LibraryFile) -> None:
        """Insert or replace one manifest entry by `source_id`."""
        ...

    def remove_file(self, source_id: str) -> None: ...

    def import_file(self, path: Path, extension: str) -> tuple[str, int]:
        """Copy a file into the library; returns (sha256, size) of the copy. The original is only read."""
        ...

    def library_path(self, file: LibraryFile) -> Path: ...

    def write_converted(self, file: LibraryFile, text: str) -> None: ...

    def read_converted(self, file: LibraryFile) -> str:
        """Exactly the stored text: this is what gets chunked, so offsets index it."""
        ...

    def delete_content(self, file: LibraryFile) -> None:
        """Remove the converted text, then the library copy. Missing files are fine."""
        ...

    def remove_orphans(self) -> None:
        """Remove files a crash left behind that no manifest entry owns."""
        ...
