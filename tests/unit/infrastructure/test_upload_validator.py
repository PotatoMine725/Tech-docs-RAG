"""ADR-0011 D4: an upload needs an allowed extension AND matching content; every refusal says why."""
import pytest

from knowledge_assistant.core.exceptions import UploadRejectedError
from knowledge_assistant.infrastructure.parsing import upload_validator
from knowledge_assistant.infrastructure.parsing.registry import default_registry
from knowledge_assistant.infrastructure.parsing.upload_validator import ALLOWED_EXTENSIONS, FileUploadValidator
from tests.upload_fixtures import OLE_HEADER, TIER_A, docx, encrypted_pdf, pdf, pptx, write, zip_of


def _reject(tmp_path, name, data) -> UploadRejectedError:
    with pytest.raises(UploadRejectedError) as caught:
        FileUploadValidator().validate(write(tmp_path, name, data))
    return caught.value


@pytest.mark.parametrize("name", TIER_A)
def test_every_tier_a_format_is_accepted(tmp_path, name):
    path = write(tmp_path, name, TIER_A[name])
    accepted = FileUploadValidator().validate(path)
    assert (accepted.extension, accepted.size) == (path.suffix, path.stat().st_size)


def test_tier_a_is_exactly_what_the_parsers_can_read():
    assert {f".{name.split('.')[1]}" for name in TIER_A} == set(ALLOWED_EXTENSIONS)
    assert all(default_registry().get(extension) for extension in ALLOWED_EXTENSIONS)


def test_the_extension_is_case_insensitive_and_returned_in_lower_case(tmp_path):
    assert FileUploadValidator().validate(write(tmp_path, "A.PDF", pdf("x"))).extension == ".pdf"


def test_a_utf8_bom_is_allowed(tmp_path):
    assert FileUploadValidator().validate(write(tmp_path, "a.txt", b"\xef\xbb\xbfxin ch\xc3\xa0o")).extension == ".txt"


REFUSED = {
    "legacy_word": ("a.doc", OLE_HEADER, "legacy_office", ".docx"),
    "legacy_powerpoint": ("a.ppt", OLE_HEADER, "legacy_office", ".pptx"),
    "legacy_excel": ("a.xls", OLE_HEADER, "legacy_office", ".xlsx"),
    "zip": ("a.zip", zip_of({"a.txt": b"x"}), "archive", "archive"),
    "rar": ("a.rar", b"Rar!", "archive", "archive"),
    "executable": ("a.exe", b"MZ", "unsupported", ".exe"),
    "later_tier": ("a.xlsx", zip_of({"xl/workbook.xml": b"x"}), "unsupported", ".xlsx"),
    "image": ("a.png", b"\x89PNG", "unsupported", ".png"),
    "no_extension": ("README", b"text", "unsupported", "extension"),
    "empty": ("a.md", b"", "empty", "empty"),
    "binary_as_txt": ("a.txt", b"MZ\x90\x00\x03\x00\x00\x00", "content_mismatch", "binary"),
    "pdf_as_txt": ("a.txt", pdf("x"), "content_mismatch", "PDF"),
    "windows_1258_text": ("a.txt", "Tiếng".encode("cp1258", "replace") + b"\xe3", "not_utf8", "save the file as UTF-8"),
    "utf16_text": ("a.txt", "xin chào".encode("utf-16"), "not_utf8", "save the file as UTF-8"),
    "late_bad_byte": ("a.md", b"a" * 3_000_000 + b"\xff", "not_utf8", "save the file as UTF-8"),
    "html_not_utf8": ("a.html", b"<p>\xe9</p>", "not_utf8", "save the file as UTF-8"),
    "text_as_pdf": ("a.pdf", b"just text", "content_mismatch", "PDF"),
    "text_as_docx": ("a.docx", b"just text", "content_mismatch", ".docx"),
    "zip_as_docx": ("a.docx", zip_of({"a.txt": b"x"}), "content_mismatch", ".docx"),
    "pptx_as_docx": ("a.docx", pptx(), "content_mismatch", ".docx"),
    "docx_as_pptx": ("a.pptx", docx(), "content_mismatch", ".pptx"),
    "password_docx": ("a.docx", OLE_HEADER + b"\0" * 600, "encrypted", "password"),
    "encrypted_pdf": ("a.pdf", encrypted_pdf(), "encrypted", "password"),
    "damaged_docx": ("a.docx", docx()[:300], "content_mismatch", ".docx"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_refusals_have_their_own_code_and_a_clear_message(tmp_path, case):
    name, data, code, words = REFUSED[case]
    error = _reject(tmp_path, name, data)
    assert error.code == code
    assert words in str(error)


def test_the_word_encrypt_in_a_pdf_text_is_not_encryption(tmp_path):
    path = write(tmp_path, "a.pdf", pdf("The /Encrypt key"))
    assert FileUploadValidator().validate(path).extension == ".pdf"


def test_files_over_the_size_limit_are_refused(tmp_path, monkeypatch):
    assert upload_validator.MAX_FILE_BYTES == 100 * 1024 * 1024
    monkeypatch.setattr(upload_validator, "MAX_FILE_BYTES", 10)
    assert FileUploadValidator().validate(write(tmp_path, "a.txt", "a" * 10)).size == 10
    assert _reject(tmp_path, "b.txt", "a" * 11).code == "too_large"


def test_an_office_file_that_unpacks_to_too_much_is_refused(tmp_path, monkeypatch):
    bomb = zip_of({"word/document.xml": b"x", "word/media/a.bin": b"\0" * 5_000_000})
    assert len(bomb) < 50_000
    monkeypatch.setattr(upload_validator, "MAX_UNCOMPRESSED_BYTES", 4_000_000)
    assert _reject(tmp_path, "a.docx", bomb).code == "too_large_unpacked"


def test_a_missing_file_and_a_folder_are_refused(tmp_path):
    for path, code in ((tmp_path / "none.md", "not_found"), (tmp_path, "not_a_file")):
        with pytest.raises(UploadRejectedError) as caught:
            FileUploadValidator().validate(path)
        assert caught.value.code == code


def test_validation_never_changes_the_file(tmp_path):
    path = write(tmp_path, "a.docx", docx())
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    FileUploadValidator().validate(path)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
