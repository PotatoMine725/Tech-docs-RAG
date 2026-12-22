"""Small generated files for the upload tests (ADR-0011). No corpus text; nothing binary in the repo."""
import io
import zipfile
from pathlib import Path

from tests.unit.infrastructure.test_markitdown_parser import _docx, _pdf

OLE_HEADER = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MARKDOWN = "# Retry policy\n\nUse exponential backoff.\n\n## Limits\n\nAt most five attempts.\n"
HTML = ("<html><head><title>Retry guide</title></head><body><h1>Retry policy</h1><p>Use exponential backoff.</p>"
        "</body></html>")


def pdf(*lines: str) -> bytes:
    return _pdf(list(lines))


def encrypted_pdf() -> bytes:
    return pdf("Secret").replace(b"/Root 1 0 R", b"/Root 1 0 R /Encrypt 9 0 R")


def docx(*paragraphs) -> bytes:
    return _docx(paragraphs or (("Heading1", "Retry policy"), (None, "Use exponential backoff.")))


def pptx(title: str = "Retry policy", body: str = "Use exponential backoff.") -> bytes:
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text, slide.placeholders[1].text = title, body
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def zip_of(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in files.items():
            package.writestr(name, data)
    return buffer.getvalue()


def write(folder: Path, name: str, data: bytes | str) -> Path:
    path = folder / name
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


TIER_A = {
    "a.md": MARKDOWN, "a.markdown": MARKDOWN, "a.txt": "Ghi chú: dùng exponential backoff.\n", "a.html": HTML,
    "a.htm": HTML, "a.pdf": pdf("Use exponential backoff."), "a.docx": docx(), "a.pptx": pptx(),
}
