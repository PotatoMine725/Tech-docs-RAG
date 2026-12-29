"""ADR-0011 D6: warnings about the converted text. They never change it, and normal text gives none."""
import pytest

from knowledge_assistant.core.exceptions import UploadRejectedError
from knowledge_assistant.infrastructure.parsing import conversion_child, quality_checks
from knowledge_assistant.infrastructure.parsing.quality_checks import PdfPages, inspect_pdf, text_warnings
from tests.pdf_fixtures import Page, make_pdf
from tests.quality_texts import NORMAL, TCVN3, VIETNAMESE, VNI, to_tcvn3, to_vni
from tests.upload_fixtures import write

LINES = ("Use exponential backoff between two attempts.", "At most five attempts are made for one message.")


def _pages(tmp_path, *pages, **options) -> PdfPages:
    return inspect_pdf(str(write(tmp_path, "a.pdf", make_pdf(*pages, **options))))


def test_the_old_font_fixtures_are_the_known_encodings():
    assert to_tcvn3("không được của người Việt là") == "kh«ng ®­îc cña ng­êi ViÖt lµ"
    assert to_vni("không được của người Việt là") == "khoâng ñöôïc cuûa ngöôøi Vieät laø"


@pytest.mark.parametrize("name", NORMAL)
def test_normal_text_has_no_warning(name):
    assert text_warnings(NORMAL[name], ".txt") == []


@pytest.mark.parametrize("text, font", [(TCVN3, "TCVN3"), (VNI, "VNI")])
def test_old_vietnamese_fonts_are_named(text, font):
    (warning,) = text_warnings(text, ".pdf")
    assert "garbled" in warning and font in warning


def test_a_page_of_garbled_text_in_a_long_normal_file_is_below_the_limit():
    assert text_warnings(VIETNAMESE * 60 + TCVN3, ".txt") == []


@pytest.mark.parametrize("bad", ["\ufffd", "(cid:71)", "\ue012"])
def test_unreadable_characters_are_garbled_text(bad):
    (warning,) = text_warnings("Use backoff " + f"{bad} " * 40, ".pdf")
    assert "garbled" in warning and "40" in warning


def test_a_few_unreadable_characters_and_symbol_bullets_are_not():
    assert text_warnings("\ufffd " * 4 + "x", ".txt") == []
    assert text_warnings("\ue0b7 A list item with some words\n" * 50, ".pdf") == []


def test_code_is_not_judged():
    assert text_warnings(f"Text.\n\n```\n{TCVN3}\n```\n\nMore `{chr(0xFFFD) * 50}` text.\n", ".md") == []


def test_images_and_tables_are_counted_in_the_markdown():
    text = "![a](data:image/png;base64,AAAA)\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n```\n| --- |\n| 1 |\n![x](y)\n```\n\n| Header only |\n| --- |\n"
    assert [w.split(" ", 2)[:2] for w in text_warnings(text, ".docx")] == [["1", "image"], ["1", "table"]]
    assert [w.split(" ", 2)[:2] for w in text_warnings(text, ".md")] == [["1", "image"]]  # not converted: tables stay
    assert text_warnings(text, ".txt") == []
    assert text_warnings(text, ".pdf")[0].startswith("about 1 table ")


def test_pages_without_text(tmp_path):
    assert _pages(tmp_path, LINES, ("Short.",)) == PdfPages(2, (), 0)
    assert _pages(tmp_path, LINES, Page((), 1.0), Page(("CamScanner",), 1.0)) == PdfPages(3, (2, 3), 2)
    assert _pages(tmp_path, LINES, ()) == PdfPages(2, (), 0, blank=1)  # nothing is lost on a blank page
    assert not _pages(tmp_path, LINES, ()).nothing_to_read and _pages(tmp_path, Page((), 1.0), ()).nothing_to_read
    assert _pages(tmp_path, Page(("Logo page",), 0.1), Page(LINES, 1.0)) == PdfPages(2, (), 2)


def test_the_pages_warning_names_the_pages():
    (warning,) = text_warnings("text", ".pdf", PdfPages(30, tuple(range(2, 15)), 0))
    assert warning.startswith("13 of 30 pages") and "2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 3 more" in warning


def test_a_password_is_told_apart_from_other_problems(tmp_path):
    with pytest.raises(UploadRejectedError):
        _pages(tmp_path, LINES, user="secret")
    assert _pages(tmp_path, LINES, owner="boss") == PdfPages(1, (), 0)


def _run(path, convert=conversion_child.convert_file):
    return conversion_child._run(convert, [str(path), path.suffix, "0"])


@pytest.fixture
def no_cap(monkeypatch):
    monkeypatch.setattr(conversion_child, "apply_in_child", lambda memory: True)


def test_a_failed_page_check_is_a_warning_and_the_file_still_converts(tmp_path, no_cap, monkeypatch):
    path = write(tmp_path, "a.pdf", make_pdf(LINES))

    def broken(path):
        raise ValueError("odd page")
    monkeypatch.setattr(quality_checks, "_read_pages", broken)
    result = _run(path)
    assert "exponential backoff" in result["text"] and "could not be checked" in result["warnings"][0]


def test_running_out_of_memory_in_the_page_check_is_not_hidden(tmp_path, no_cap, monkeypatch):
    def huge(path):
        raise MemoryError
    monkeypatch.setattr(quality_checks, "_read_pages", huge)
    assert _run(write(tmp_path, "a.pdf", make_pdf(LINES))) == {"error": "memory"}


def test_a_scan_is_not_converted_at_all(tmp_path, no_cap):
    def convert(path, extension):
        raise AssertionError("converted")
    assert _run(write(tmp_path, "a.pdf", make_pdf(Page((), 1.0), Page(("p. 2",), 1.0))), convert) == {
        "error": "no_text", "pages": 2}
