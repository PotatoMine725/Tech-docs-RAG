"""Entry point of the conversion child process (ADR-0011 D5). Started only by `child_converter.py`:

    python -m knowledge_assistant.infrastructure.parsing.conversion_child <file> <extension> <memory cap in bytes>

It waits for one line on stdin (the parent sends it once the memory cap is in place), checks the cap, converts, runs
the quality checks and writes one JSON object to the original stdout. Everything libraries print goes to stderr instead. Parsers are imported
after the check. Nothing here may import ChromaDB, PySide6, a provider or a model.
"""
import json
import os
import re
import sys
from collections.abc import Callable

from knowledge_assistant.infrastructure.parsing.child_limits import apply_in_child

_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")  # NUL and lone surrogates (broken PDF fonts) cannot be stored as UTF-8


def convert_file(path: str, extension: str) -> str:
    """The final text of one upload: LF, no BOM, NFC; `#` lines are escaped for PDF only (by the MarkItDown adapter).
    Markdown is read as it is and never goes through the corpus normalizer, which accepts web-export pages only."""
    from knowledge_assistant.core.exceptions import NoTextExtractedError
    from knowledge_assistant.core.models import Document
    from knowledge_assistant.infrastructure.parsing.markdown_parser import MarkdownParser
    from knowledge_assistant.infrastructure.parsing.markitdown_parser import MarkItDownParser
    from knowledge_assistant.infrastructure.parsing.nfc_normalizer import to_nfc

    parser = MarkdownParser() if extension in (".md", ".markdown") else MarkItDownParser(text_charset="utf-8")
    text = parser.parse(Document("upload", "upload", path)).text
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise NoTextExtractedError("no text extracted")
    return to_nfc(_UNSTORABLE.sub("\ufffd", text))


def _out_of_memory(error: BaseException | None) -> bool:
    while error is not None:
        if isinstance(error, MemoryError):
            return True
        error = error.__cause__ or error.__context__
    return False


def _reason(error: BaseException) -> str:
    """The innermost cause: the adapter's own message repeats the internal file name, which means nothing to a user."""
    while error.__cause__ is not None:
        error = error.__cause__
    return f"{type(error).__name__}: {error}"[:500]


def _run(convert: Callable[[str, str], str], arguments: list[str]) -> dict:
    from knowledge_assistant.core.exceptions import NoTextExtractedError, UploadRejectedError
    from knowledge_assistant.infrastructure.parsing.quality_checks import convert_with_checks

    path, extension, memory_bytes = arguments
    if not apply_in_child(int(memory_bytes)):
        return {"error": "no_cap"}
    try:
        text, warnings = convert_with_checks(convert, path, extension, _out_of_memory)
        return {"text": text, "warnings": warnings}
    except UploadRejectedError as error:
        return {"error": "refused", "code": error.code, "reason": str(error)}
    except NoTextExtractedError as error:  # from the page check: the number of pages; from the converter: a message
        pages = error.args[0] if error.args else None
        return {"error": "no_text", "pages": pages if isinstance(pages, int) else None}
    except Exception as error:
        return {"error": "memory"} if _out_of_memory(error) else {"error": "failed", "reason": _reason(error)}


def main(arguments: list[str] | None = None, convert: Callable[[str, str], str] = convert_file) -> int:
    result_channel = os.dup(1)
    os.dup2(2, 1)
    if sys.stdin.readline().strip() != "go":  # the parent died or gave up before the cap was in place
        return 1
    result = _run(convert, sys.argv[1:] if arguments is None else arguments)
    with os.fdopen(result_channel, "wb") as channel:
        channel.write(json.dumps(result).encode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
