from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from knowledge_assistant.core.models import Document, ParsedDocument


@dataclass(frozen=True)
class ConversionResult:
    text: str  # final text: LF, NFC, no BOM; store it and chunk it unchanged
    seconds: float
    peak_memory_mb: float | None = None  # of the conversion process; None = not measured on this system


class UploadConverter(Protocol):
    """Uploaded file -> Markdown text (ADR-0011 D5)."""

    def convert(self, path: Path, extension: str, cancelled: Callable[[], bool]) -> ConversionResult:
        """Raises `NeedsOcrError` (a PDF without text), `ConversionError` (any other failure) or
        `UploadCancelledError` soon after `cancelled()` turns true."""
        ...

    def to_document(self, document: Document, text: str) -> ParsedDocument:
        """The stored text as a chunkable document: same text, sections computed."""
        ...
