"""Runs each conversion in its own process with a timeout, a memory cap and cancel (ADR-0011 D5).

The real interpreter is started, not the `.venv` launcher: the launcher starts a second process, and a cap or a kill on
the first would miss it. The child gets this package's own folder on its path (an editable install may point at another
checkout) and no API keys.
"""
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from knowledge_assistant.core.exceptions import (
    ConversionError,
    NeedsOcrError,
    UploadCancelledError,
    UploadRejectedError,
)
from knowledge_assistant.core.interfaces.upload_converter import ConversionResult
from knowledge_assistant.core.models import Document, ParsedDocument, SectionSpan
from knowledge_assistant.infrastructure.parsing.child_limits import MB, ChildLimits
from knowledge_assistant.infrastructure.parsing.markdown_normalizer import section_spans

TIMEOUT_S = 120.0  # ADR-0011 D5, provisional
MEMORY_MB = 1024  # provisional, see docs/architecture/ingestion-architecture.md
CHILD_MODULE = "knowledge_assistant.infrastructure.parsing.conversion_child"
_SRC = Path(__file__).resolve().parents[3]
_POLL_S = 0.1
_COMMENT = re.compile(r"<!--.*?-->", re.S)


class ChildProcessConverter:
    def __init__(self, timeout_s: float = TIMEOUT_S, memory_mb: int = MEMORY_MB, *,
                 child_module: str = CHILD_MODULE, extra_path: tuple[Path, ...] = ()) -> None:
        self.timeout_s = timeout_s
        self.memory_mb = memory_mb
        self._module = child_module
        self._path = os.pathsep.join(str(path) for path in (_SRC, *extra_path))

    def convert(self, path: Path, extension: str, cancelled: Callable[[], bool]) -> ConversionResult:
        start = time.monotonic()
        memory_bytes = self.memory_mb * MB
        process = subprocess.Popen(
            [_interpreter(), "-m", self._module, str(path), extension, str(memory_bytes)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=_SRC, env=self._environment(),
            # own console: Ctrl+C in the terminal reaches the parent only, which then cancels in order
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), start_new_session=os.name != "nt",
        )
        limits = None
        try:
            limits = ChildLimits(process, memory_bytes)
            output = self._wait(process, cancelled, start)
            seconds, peak = time.monotonic() - start, limits.peak_memory_mb()
        finally:
            if limits is not None:
                limits.kill()
                limits.close()
            else:
                process.kill()  # the cap could not be set up: the child is still waiting for "go"
            process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
        result = self._result(output, extension)
        return ConversionResult(result["text"], seconds, peak, tuple(result["warnings"]))

    def _wait(self, process: subprocess.Popen, cancelled: Callable[[], bool], start: float) -> bytes:
        first = b"go\n"
        while True:
            if cancelled():
                raise UploadCancelledError("the conversion was cancelled")
            if time.monotonic() - start > self.timeout_s:
                raise ConversionError(f"the conversion took longer than {self.timeout_s:g} s and was stopped")
            try:
                return process.communicate(first, timeout=_POLL_S)[0]
            except subprocess.TimeoutExpired:
                first = None  # sent once; communicate() keeps the output it has read so far

    def _result(self, output: bytes, extension: str) -> dict:
        try:
            result = json.loads(output)
        except ValueError:
            raise ConversionError("the conversion process stopped unexpectedly (a damaged file, or it needed more than "
                                  f"{self.memory_mb} MB of memory)") from None
        error = result.get("error")
        if error is None:
            return result
        if error == "refused":
            raise UploadRejectedError(result["code"], result["reason"])
        if error == "no_text":
            if extension == ".pdf":
                pages = f" on any of its pages ({result['pages']})" if result.get("pages") else ""
                raise NeedsOcrError(f"the PDF has no text{pages}: a scan? It needs OCR, which is not available yet")
            raise ConversionError("no text found in the file")
        if error == "memory":
            raise ConversionError(f"the conversion needed more than {self.memory_mb} MB of memory and was stopped")
        if error == "no_cap":
            raise ConversionError("the memory cap of the conversion process is not active; nothing was converted")
        raise ConversionError(f"the file could not be converted ({result['reason']})")

    def to_document(self, document: Document, text: str) -> ParsedDocument:
        return ParsedDocument(document=document, text=text, document_name=document.name,
                              sections=_with_lead_text(text, section_spans(text)))

    def _environment(self) -> dict[str, str]:
        environment = {name: value for name, value in os.environ.items() if not name.upper().endswith("API_KEY")}
        environment.update(PYTHONPATH=self._path, PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1")
        if os.name == "nt":
            environment["__PYVENV_LAUNCHER__"] = sys.executable  # how the base interpreter finds this venv's packages
        return environment


def _with_lead_text(text: str, sections: tuple[SectionSpan, ...]) -> tuple[SectionSpan, ...]:
    """Uploads only: the text before the first heading becomes a section without a heading. The shared chunker starts at the
    first section, so that text would not be searchable. Level 0 keeps it apart from every heading section. Comments alone
    are not text: MarkItDown starts every slide deck with `<!-- Slide number: 1 -->`."""
    if not sections or not _COMMENT.sub("", text[: sections[0].char_start]).strip():
        return sections
    return (SectionSpan((), 0, 1, 1, 0, sections[0].char_start), *sections)


def _interpreter() -> str:
    return getattr(sys, "_base_executable", None) or sys.executable if os.name == "nt" else sys.executable
