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


def picture_deck() -> bytes:
    """One slide with a title, a picture and a 2 x 2 table."""
    import struct
    import zlib

    from pptx import Presentation
    from pptx.util import Inches

    def part(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
           + part(b"IDAT", zlib.compress(b"\0\x80")) + part(b"IEND", b""))
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Retry limits"
    slide.shapes.add_picture(io.BytesIO(png), Inches(1), Inches(2))
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(4), Inches(1)).table
    for i, text in enumerate(("Service", "Attempts", "Mail", "five")):
        table.cell(i // 2, i % 2).text = text
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def repack(package: bytes, change) -> bytes:
    """The package with `change(name, data) -> (name, data)` applied to every part."""
    with zipfile.ZipFile(io.BytesIO(package)) as source:
        return zip_of(dict(change(name, source.read(name)) for name in source.namelist()))


def renamed_main_part(package: bytes, name: str) -> bytes:
    """`word/document.xml` -> `word/document2.xml` (as some Microsoft 365 exports do), with every reference to it."""
    new = name + "2"
    return repack(package, lambda part, data: (part.replace(f"/{name}.xml", f"/{new}.xml"),
                                               data.replace(f"/{name}.xml".encode(), f"/{new}.xml".encode())))


def main_part_target(package: bytes, target: str, mode: str = "") -> bytes:
    """The package with another target for its main part in `_rels/.rels`."""
    def change(part, data):
        if part == "_rels/.rels":
            data = data.replace(b'Target="word/document.xml"', f'Target="{target}"{mode}'.encode())
        return part, data
    return repack(package, change)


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
