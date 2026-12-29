"""The conversion sanity set of U2 (plan §8), through the real CLI and conversion process: every generated fixture has the
status and warnings written down before the first run, in docs/reports/2026-12-29-upload-quality-checks.md, section 2."""
import json

import pytest

from knowledge_assistant import composition
from knowledge_assistant.application.ingestion.upload import UploadFiles
from knowledge_assistant.infrastructure.parsing import upload_validator
from knowledge_assistant.infrastructure.parsing.child_converter import ChildProcessConverter
from tests.pdf_fixtures import Page, make_pdf
from tests.quality_texts import NORMAL, TCVN3, VNI
from tests.unit.test_project_composition import _sent, hostile  # noqa: F401  (fixture)
from tests.unit.test_upload_cli import _create, _json, run  # noqa: F401  (fixture)
from tests.upload_fixtures import docx, main_part_target, picture_deck, pptx, renamed_main_part, write

TEXT = ("Use exponential backoff between two attempts.", "At most five attempts are made for one message.")
SCAN = Page((), 1.0)


def _lines(text: str) -> tuple[str, ...]:
    words = text.split()
    return tuple(" ".join(words[i : i + 12]) for i in range(0, len(words), 12))


# number in the report -> (file name, content, result, the start of each warning or of the message)
SET = {
    "1_text_pdf": ("a.pdf", make_pdf(TEXT, TEXT), "ready", []),
    "2_one_line_pdf": ("a.pdf", make_pdf(("Use backoff.",)), "ready", []),
    "3_scan": ("a.pdf", make_pdf(SCAN, SCAN, SCAN), "needs_ocr", "the PDF has no text on any of its pages (3)"),
    "4_stamped_scan": ("a.pdf", make_pdf(Page(("Scanned p. 1",), 1.0), Page(("Scanned p. 2",), 1.0)), "needs_ocr",
                       "the PDF has no text on any of its pages (2)"),
    "5_mixed_pdf": ("a.pdf", make_pdf(TEXT, TEXT, SCAN), "ready", ["1 of 3 pages with little or no text (page 3)", "1 image "]),
    "6_logo": ("a.pdf", make_pdf(Page(("Annual report",), 0.1)), "ready", ["1 image "]),
    "7_docx": ("a.docx", docx(), "ready", []),
    "8_docx_without_headings": ("a.docx", docx((None, "Use exponential backoff.")), "ready", []),
    "9_pptx": ("a.pptx", pptx(), "ready", []),
    "10_pptx_picture_table": ("a.pptx", picture_deck(), "ready", ["1 image ", "1 table "]),
    "11_tcvn3_pdf": ("a.pdf", make_pdf(_lines(TCVN3)), "ready", ["the text looks garbled: it seems to use an old "
                                                                 "Vietnamese font (TCVN3)"]),
    "12_vni_pdf": ("a.pdf", make_pdf(_lines(VNI)), "ready", ["the text looks garbled: it seems to use an old "
                                                             "Vietnamese font (VNI)"]),
    "13_lost_characters": ("a.txt", "Use \ufffd\ufffd back\ufffdoff " * 9, "ready", ["the text looks garbled: 27 "]),
    **{f"14_{name}": ("a.txt", text, "ready", []) for name, text in NORMAL.items()},
    "15_binary_txt": ("a.txt", b"MZ\x90\0\3\0", "refused", "a.txt: this is a binary file"),
    "18_password_pdf": ("a.pdf", make_pdf(TEXT, user="secret"), "refused", "a.pdf: the PDF is encrypted or password-"),
    "19_owner_password_pdf": ("a.pdf", make_pdf(TEXT, owner="boss", aes=True), "ready", []),
    "20_text_about_encrypt": ("a.pdf", make_pdf(("The trailer has /Encrypt 12 0 R",)), "ready", []),
    "21_docx_document2": ("a.docx", renamed_main_part(docx(), "document"), "ready", []),
    "21_pptx_renamed": ("a.pptx", renamed_main_part(pptx(), "presentation"), "ready", []),
    "22_main_part_outside": ("a.docx", main_part_target(docx(), "../../document.xml"), "refused",
                             "a.docx: the content is not a valid .docx file"),
}


@pytest.fixture
def project(run):  # noqa: F811
    return _create(run)


def _is_empty(project: str) -> bool:
    library = composition.open_upload_library(project)
    with composition.open_upload_service(library, needs_model=False) as service:
        rows = service._keywords.count()
    return (library.load().files == () and rows == 0
            and not [p for folder in (library.paths.library, library.paths.converted) for p in folder.iterdir()])


@pytest.mark.parametrize("case", SET)
def test_every_fixture_gives_the_result_written_before_the_run(run, project, tmp_path, case):  # noqa: F811
    name, data, result, expected = SET[case]
    code, out, _ = run("add", project, write(tmp_path, name, data), "--json")
    (file,) = json.loads(out)["files"]
    assert file["result"] == result, file
    if result == "ready":
        assert code == 0 and len(file["warnings"]) == len(expected), file["warnings"]
        assert all(w.startswith(e) for w, e in zip(file["warnings"], expected)), file["warnings"]
        assert _json(run("list", project, "--json"))["files"][0]["warnings"] == file["warnings"]
    else:
        assert code == 1 and file["message"].startswith(expected) and file["chunks"] == 0
    assert _is_empty(project) == (result == "refused")


def test_16_and_17_too_large_and_duplicate(run, project, tmp_path, monkeypatch):  # noqa: F811
    first = write(tmp_path, "a.txt", "Use backoff.")
    results = _json(run("add", project, first, write(tmp_path, "b.txt", "Use backoff."), "--json"))["files"]
    assert [f["result"] for f in results] == ["ready", "duplicate"]
    monkeypatch.setattr(upload_validator, "MAX_FILE_BYTES", 5)
    (file,) = _json(run("add", project, write(tmp_path, "c.txt", "Use backoff!"), "--json"))["files"]
    assert (file["result"], file["code"]) == ("refused", "too_large")


def test_warnings_are_printed_by_add_list_and_reingest(run, project, tmp_path):  # noqa: F811
    warning = "WARNING: 1 of 2 pages with little or no text (page 2)"
    path = write(tmp_path, "mixed.pdf", make_pdf(TEXT, SCAN))
    assert warning in run("add", project, path)[1]
    assert warning in run("list", project)[1]
    assert warning in run("reingest", project, "mixed.pdf")[1]


@pytest.mark.parametrize("options, status, reason", [({"timeout_s": 0.0}, "failed", "longer than"),
                                                     ({"memory_mb": 1}, "failed", "")])
def test_a_password_pdf_that_is_stopped_first_has_no_index_rows(run, project, tmp_path, monkeypatch, options,  # noqa: F811
                                                                status, reason):
    path = write(tmp_path, "a.pdf", make_pdf(TEXT, user="secret"))
    with monkeypatch.context() as patch:
        patch.setattr(composition, "ChildProcessConverter", lambda: ChildProcessConverter(**options))
        (file,) = _json(run("add", project, path, "--json"))["files"]
    assert file["status"] == status and reason in file["message"] and file["chunks"] == 0
    (again,) = _json(run("reingest", project, "a.pdf", "--json"))["files"]
    assert again["result"] == "refused" and again["code"] == "encrypted" and _is_empty(project)


def test_a_source_without_a_heading_is_cited_by_its_position(run, project, tmp_path, monkeypatch):  # noqa: F811
    _sent(monkeypatch)
    text = "Use exponential backoff.\n"
    run("add", project, write(tmp_path, "plain.txt", text))
    (cited,) = _json(run("ask", project, "How do I retry?", "--json"))["citations"]
    assert (cited["location_type"], cited["location"]) == ("position", "characters 0-24")
    assert text[0:24] == cited["excerpt"]
    assert "[1] plain.txt — characters 0-24" in run("ask", project, "How do I retry?")[1]
    _sent(monkeypatch, reply="Use exponential backoff.")
    (passage,) = _json(run("ask", project, "How do I retry?", "--json"))["retrieved_not_cited"]
    assert (passage["location_type"], passage["location"]) == ("position", "characters 0-24")


def test_text_before_the_first_heading_is_found_and_cited_by_its_position(run, project, tmp_path, monkeypatch):  # noqa: F811
    _sent(monkeypatch, reply="Restart the pump [1][2].")
    intro = "Restart the pump after an outage."
    text = f"{intro}\n\n# Retry policy\n\nUse exponential backoff.\n"
    run("add", project, write(tmp_path, "notes.md", text))
    cited = {c["location"]: c for c in _json(run("ask", project, "Restart the pump?", "--json"))["citations"]}
    assert set(cited) == {f"characters 0-{len(intro)}", "Retry policy"}
    lead = cited[f"characters 0-{len(intro)}"]
    assert (lead["location_type"], lead["excerpt"]) == ("position", intro)
    assert cited["Retry policy"]["location_type"] == "heading"


U1_FILE_KEYS = {"source_id", "sha256", "extension", "original_name", "size", "added_at", "status", "enabled",
                "embedding_model_id", "reason", "chunk_count", "warnings"}


def test_a_project_made_with_u1_opens_lists_and_answers_without_reingest(run, project, tmp_path, monkeypatch):  # noqa: F811
    _sent(monkeypatch)

    def u1_chunks(self, file):  # as merged in U1: every chunk is `heading`, no quality warnings
        document = self._converter.to_document(composition_document(file), self._library.read_converted(file))
        return self._chunker.chunk(document)

    def composition_document(file):
        from knowledge_assistant.core.models import Document
        return Document(file.source_id, file.original_name)
    with monkeypatch.context() as patch:
        patch.setattr(UploadFiles, "_chunks", u1_chunks)
        run("add", project, write(tmp_path, "old.txt", "Use exponential backoff.\n"))
    manifest = json.loads(composition.open_upload_library(project).paths.manifest.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1 and set(manifest["files"][0]) == U1_FILE_KEYS  # nothing new is required
    (file,) = _json(run("list", project, "--json"))["files"]
    assert (file["status"], file["warnings"]) == ("ready", [])
    (cited,) = _json(run("ask", project, "How do I retry?", "--json"))["citations"]
    assert (cited["location_type"], cited["location"]) == ("heading", "")
    run("reingest", project, "old.txt")
    (cited,) = _json(run("ask", project, "How do I retry?", "--json"))["citations"]
    assert cited["location_type"] == "position"
