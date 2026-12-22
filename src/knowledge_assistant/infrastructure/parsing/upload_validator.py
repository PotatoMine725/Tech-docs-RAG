"""What may enter an upload project (ADR-0011 D4, Tier A): an allowed extension AND content that matches it.

Only signatures, the zip directory and the text encoding are checked here; nothing is parsed or unpacked. Parsing the
untrusted content happens in the conversion child process.
"""
import codecs
import re
import zipfile
from pathlib import Path

from knowledge_assistant.core.exceptions import UploadRejectedError
from knowledge_assistant.core.interfaces.upload_validator import ValidatedUpload

MAX_FILE_BYTES = 100 * 1024 * 1024  # ADR-0011 D4 (owner decision, provisional)
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024  # total of an Office package; provisional, not measured
TEXT_EXTENSIONS = (".md", ".markdown", ".txt", ".html", ".htm")
OFFICE_PARTS = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml"}
ALLOWED_EXTENSIONS = (*TEXT_EXTENSIONS, ".pdf", *OFFICE_PARTS)

_LEGACY_OFFICE = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx"}
_ARCHIVES = (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz")
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy Office, and the wrapper of a password-protected .docx/.pptx
_PDF = b"%PDF-"
_PDF_HEADER_WINDOW = 1024  # PDF readers accept a few bytes before the header
_PDF_ENCRYPTED = re.compile(rb"/Encrypt\s*(?:\d+\s+\d+\s+R|<<)")  # the trailer entry; it is never compressed
_UTF16 = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
_BLOCK = 1024 * 1024


class FileUploadValidator:
    def validate(self, path: Path) -> ValidatedUpload:
        path = Path(path)
        if not path.exists():
            raise UploadRejectedError("not_found", f"{path.name}: file not found")
        if not path.is_file():
            raise UploadRejectedError("not_a_file", f"{path.name}: this is a folder, not a file")
        extension = path.suffix.lower()
        _check_extension(path.name, extension)
        try:
            size = path.stat().st_size
            if size == 0:
                raise UploadRejectedError("empty", f"{path.name}: the file is empty")
            if size > MAX_FILE_BYTES:
                raise UploadRejectedError("too_large", f"{path.name}: the file is {size / 1024 / 1024:.1f} MB; the limit "
                                                       f"is {MAX_FILE_BYTES // 1024 // 1024} MB")
            if extension in OFFICE_PARTS:
                _check_office(path, extension)
            elif extension == ".pdf":
                _check_pdf(path)
            else:
                _check_text(path)
        except OSError as error:
            raise UploadRejectedError("unreadable", f"{path.name}: the file cannot be read ({error.strerror})") from error
        return ValidatedUpload(extension, size)


def _check_extension(name: str, extension: str) -> None:
    if extension in ALLOWED_EXTENSIONS:
        return
    if extension in _LEGACY_OFFICE:
        raise UploadRejectedError("legacy_office", f"{name}: the old Office format {extension} is not supported; save the "
                                                   f"file as {_LEGACY_OFFICE[extension]}")
    if extension in _ARCHIVES:
        raise UploadRejectedError("archive", f"{name}: archives are not accepted; unpack it and add the files inside")
    kind = f"{extension} files are" if extension else "a file without an extension is"
    raise UploadRejectedError("unsupported", f"{name}: {kind} not supported; accepted: {' '.join(ALLOWED_EXTENSIONS)}")


def _check_office(path: Path, extension: str) -> None:
    mismatch = UploadRejectedError("content_mismatch", f"{path.name}: the content is not a valid {extension} file")
    with path.open("rb") as handle:
        if handle.read(len(_OLE)) == _OLE:
            raise UploadRejectedError("encrypted", f"{path.name}: the file is password-protected, or an old Office file "
                                                   f"with a new extension; remove the password or save it as {extension}")
    try:
        with zipfile.ZipFile(path) as package:
            entries = package.infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError) as error:
        raise mismatch from error
    if OFFICE_PARTS[extension] not in {entry.filename for entry in entries}:
        raise mismatch
    if any(entry.flag_bits & 0x1 for entry in entries):
        raise UploadRejectedError("encrypted", f"{path.name}: the file is password-protected; remove the password")
    # zipfile never reads more of an entry than the size declared here, so a false declaration does not get around it
    if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
        raise UploadRejectedError("too_large_unpacked", f"{path.name}: the file unpacks to more than "
                                                        f"{MAX_UNCOMPRESSED_BYTES // 1024 // 1024} MB")


def _check_pdf(path: Path) -> None:
    data = path.read_bytes()
    if _PDF not in data[:_PDF_HEADER_WINDOW]:
        raise UploadRejectedError("content_mismatch", f"{path.name}: the content is not a PDF")
    if _PDF_ENCRYPTED.search(data):
        raise UploadRejectedError("encrypted", f"{path.name}: the PDF is encrypted or password-protected; save a copy "
                                               "without protection")


def _check_text(path: Path) -> None:
    decoder = codecs.getincrementaldecoder("utf-8")()
    not_utf8 = UploadRejectedError("not_utf8", f"{path.name}: the text is not UTF-8; save the file as UTF-8")
    with path.open("rb") as handle:
        block = handle.read(_BLOCK)
        if block.startswith(_UTF16):
            raise not_utf8
        if block.startswith(_PDF):
            raise UploadRejectedError("content_mismatch", f"{path.name}: this is a PDF with a text extension")
        while block:
            if b"\0" in block:
                raise UploadRejectedError("content_mismatch", f"{path.name}: this is a binary file, not text")
            following = handle.read(_BLOCK)
            try:
                decoder.decode(block, final=not following)
            except UnicodeDecodeError as error:
                raise not_utf8 from error
            block = following
