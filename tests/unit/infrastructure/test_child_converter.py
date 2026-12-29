"""ADR-0011 D5: conversion in a separate, capped, killable process. These tests start real processes."""
import ctypes
import os
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from knowledge_assistant.core.exceptions import ConversionError, NeedsOcrError, UploadCancelledError, UploadRejectedError
from knowledge_assistant.core.models import Document
from knowledge_assistant.infrastructure.chunking.factory import load_arm
from knowledge_assistant.infrastructure.parsing.child_converter import ChildProcessConverter
from tests.pdf_fixtures import make_pdf
from tests.upload_fixtures import TIER_A, docx, pdf, pptx, renamed_main_part, write, zip_of

ROOT = Path(__file__).resolve().parents[3]
windows_only = pytest.mark.skipif(os.name != "nt", reason="the Job Object cap is Windows only")


def never() -> bool:
    return False


def double(**options) -> ChildProcessConverter:
    return ChildProcessConverter(child_module="tests.conversion_child_double", extra_path=(ROOT,), **options)


def _alive(pid: int) -> bool:
    if os.name != "nt":
        return Path(f"/proc/{pid}").exists()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    kernel32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259  # STILL_ACTIVE


def _wait_for(condition, seconds: float = 15.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


# --- the text -------------------------------------------------------------------------------------------------------

def test_every_tier_a_format_converts(tmp_path):
    for name, data in TIER_A.items():
        path = write(tmp_path, name, data)
        result = ChildProcessConverter().convert(path, path.suffix, never)
        assert "exponential backoff" in result.text, name
        assert result.seconds > 0


def test_text_is_utf8_nfc_lf_without_bom_and_offsets_match(tmp_path):
    nfd = unicodedata.normalize("NFD", "# Chính sách thử lại\r\n\r\nDùng thời gian chờ tăng dần.\r\n")
    path = write(tmp_path, "a.md", b"\xef\xbb\xbf" + nfd.encode("utf-8"))
    converter = ChildProcessConverter()
    text = converter.convert(path, ".md", never).text
    assert text == "# Chính sách thử lại\n\nDùng thời gian chờ tăng dần.\n"
    assert unicodedata.is_normalized("NFC", text)
    document = converter.to_document(Document("u-0123456789ab", "a.md"), text)
    chunks = load_arm(ROOT / "config" / "chunking.json", "A").chunk(document)
    assert [c.heading_path for c in chunks] == [("Chính sách thử lại",)]
    assert all(c.display_text == text[c.char_start:c.char_end] for c in chunks)


@pytest.mark.parametrize("name", ["a.txt", "a.html"])
def test_short_vietnamese_text_is_read_as_utf8_never_guessed(tmp_path, name):
    path = write(tmp_path, name, "Đăng ký khai sinh trong 60 ngày")
    assert ChildProcessConverter().convert(path, path.suffix, never).text == "Đăng ký khai sinh trong 60 ngày\n"


def test_hash_lines_are_escaped_for_pdf_only(tmp_path):
    line = "# number"
    assert ChildProcessConverter().convert(write(tmp_path, "a.pdf", pdf(line)), ".pdf", never).text.startswith("\\# num")
    assert ChildProcessConverter().convert(write(tmp_path, "a.txt", line), ".txt", never).text == "# number\n"


def test_an_uploaded_markdown_page_keeps_its_wrapper(tmp_path):
    """Uploads never go through the corpus normalizer, which would drop these lines (ADR-0003 D1)."""
    page = "# Wrapper\n\nSource: https://example.invalid/x\n\n---\n\n# Page\n\nBody.\n"
    assert ChildProcessConverter().convert(write(tmp_path, "a.md", page), ".md", never).text == page


def test_a_pdf_without_text_needs_ocr_and_other_formats_fail(tmp_path):
    with pytest.raises(NeedsOcrError):
        ChildProcessConverter().convert(write(tmp_path, "scan.pdf", pdf()), ".pdf", never)
    for name, data in {"a.docx": docx((None, "")), "a.md": " \n\n", "a.html": "<html></html>"}.items():
        path = write(tmp_path, name, data)
        with pytest.raises(ConversionError, match="no text") as caught:
            ChildProcessConverter().convert(path, path.suffix, never)
        assert not isinstance(caught.value, NeedsOcrError)


def test_a_damaged_file_is_a_conversion_error(tmp_path):
    with pytest.raises(ConversionError):
        ChildProcessConverter().convert(write(tmp_path, "a.pdf", b"%PDF-1.4\ngarbage"), ".pdf", never)


@pytest.mark.parametrize("aes", [False, True], ids=["rc4", "aes128"])
def test_only_a_pdf_that_needs_a_password_to_open_is_refused(tmp_path, aes):
    opened = ChildProcessConverter().convert(write(tmp_path, "o.pdf", make_pdf(("Use backoff.",), owner="boss", aes=aes)),
                                             ".pdf", never)
    assert "Use backoff." in opened.text and opened.warnings == ()
    with pytest.raises(UploadRejectedError) as caught:
        ChildProcessConverter().convert(write(tmp_path, "u.pdf", make_pdf(("x",), user="secret", aes=aes)), ".pdf", never)
    assert caught.value.code == "encrypted" and "encrypted or password-protected" in str(caught.value)


def test_a_pdf_about_encryption_is_not_encrypted(tmp_path):
    text = ChildProcessConverter().convert(write(tmp_path, "a.pdf", pdf("/Encrypt 12 0 R")), ".pdf", never).text
    assert "/Encrypt 12 0 R" in text


def test_a_damaged_protection_entry_is_a_conversion_error_not_a_password(tmp_path):
    broken = pdf("x").replace(b"/Root 1 0 R", b"/Root 1 0 R /Encrypt 9 0 R")
    with pytest.raises(ConversionError):
        ChildProcessConverter().convert(write(tmp_path, "a.pdf", broken), ".pdf", never)


def test_an_office_file_with_a_renamed_main_part_converts(tmp_path):
    for name, data in {"a.docx": renamed_main_part(docx(), "document"),
                       "a.pptx": renamed_main_part(pptx(), "presentation")}.items():
        path = write(tmp_path, name, data)
        assert "exponential backoff" in ChildProcessConverter().convert(path, path.suffix, never).text


# --- the process ----------------------------------------------------------------------------------------------------

def test_the_child_loads_no_database_gui_provider_or_embedder(tmp_path):
    path = write(tmp_path, "a.docx", docx())
    code = ("import sys; from knowledge_assistant.infrastructure.parsing.conversion_child import convert_file; "
            f"convert_file({str(path)!r}, '.docx'); import knowledge_assistant; print(knowledge_assistant.__file__); "
            "print(' '.join(sys.modules)); import gc, magika; "
            "print(sum(isinstance(o, magika.Magika) for o in gc.get_objects()))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env={**os.environ, "PYTHONPATH": str(ROOT / "src")}).stdout
    origin, modules, magika_models = out.splitlines()
    assert magika_models == "0"  # markitdown imports the magika library; its model must stay unloaded
    assert Path(origin).is_relative_to(ROOT)
    loaded = set(modules.split())
    assert "markitdown" in loaded
    assert not loaded & {"chromadb", "PySide6", "google.genai"}
    assert not [m for m in loaded if m.startswith(("knowledge_assistant.infrastructure.embeddings",
                                                   "knowledge_assistant.infrastructure.llm"))]


def test_the_child_runs_this_checkout_and_gets_no_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("JUDGE_API_KEY", "not-a-real-key")
    names = double().convert(write(tmp_path, "a.txt", "environment"), ".txt", never).text.split()
    assert "PYTHONPATH" in names
    assert not [name for name in names if name.endswith("API_KEY")]
    modules = double().convert(write(tmp_path, "b.txt", "modules"), ".txt", never).text.split()
    assert "chromadb" not in modules and "PySide6" not in modules


def test_output_printed_by_a_library_does_not_damage_the_result(tmp_path):
    assert double().convert(write(tmp_path, "a.txt", "print"), ".txt", never).text == "clean text\n"


def test_a_crashed_child_is_reported(tmp_path):
    with pytest.raises(ConversionError, match="stopped unexpectedly"):
        double().convert(write(tmp_path, "a.txt", "crash"), ".txt", never)


def test_a_timeout_kills_the_interpreter_itself(tmp_path):
    path = write(tmp_path, "a.txt", "hang")
    with pytest.raises(ConversionError, match="longer than 3 s"):
        double(timeout_s=3).convert(path, ".txt", never)
    pid = int(Path(f"{path}.pid").read_text())
    assert _wait_for(lambda: not _alive(pid), 5)


def test_a_cancel_kills_the_interpreter_itself(tmp_path):
    path, cancel = write(tmp_path, "a.txt", "hang"), threading.Event()
    pid_file = Path(f"{path}.pid")
    threading.Thread(target=lambda: (_wait_for(lambda: pid_file.exists() and pid_file.read_text()), cancel.set())).start()
    start = time.monotonic()
    with pytest.raises(UploadCancelledError):
        double().convert(path, ".txt", cancel.is_set)
    assert time.monotonic() - start < 20
    assert _wait_for(lambda: not _alive(int(pid_file.read_text())), 5)


@windows_only
def test_the_memory_cap_stops_a_real_over_allocation(tmp_path):
    small = double(memory_mb=300).convert(write(tmp_path, "a.txt", "allocate 100"), ".txt", never)
    assert small.text == str(100 * 1024 * 1024)
    assert 100 < small.peak_memory_mb < 300
    with pytest.raises(ConversionError, match="more than 300 MB"):
        double(memory_mb=300).convert(write(tmp_path, "b.txt", "allocate 400"), ".txt", never)


@windows_only
def test_the_memory_cap_stops_a_real_document(tmp_path):
    """The real converter on an Office file that is small on disk and huge in memory."""
    import io
    import zipfile

    body = b"<w:p><w:r><w:t>aaaaaaaaaaaaaaaa</w:t></w:r></w:p>" * 1_000_000
    with zipfile.ZipFile(io.BytesIO(docx())) as package:
        files = {name: package.read(name) for name in package.namelist()}
    files["word/document.xml"] = files["word/document.xml"].replace(b"<w:body>", b"<w:body>" + body)
    path = write(tmp_path, "bomb.docx", zip_of(files))
    assert path.stat().st_size < 1_000_000
    with pytest.raises(ConversionError, match="300 MB"):
        ChildProcessConverter(memory_mb=300).convert(path, ".docx", never)


@windows_only
def test_the_child_dies_with_a_killed_parent(tmp_path):
    path = write(tmp_path, "a.txt", "hang")
    code = ("from pathlib import Path; from knowledge_assistant.infrastructure.parsing.child_converter import "
            "ChildProcessConverter as C; "
            f"C(child_module='tests.conversion_child_double', extra_path=(Path({str(ROOT)!r}),))"
            f".convert(Path({str(path)!r}), '.txt', lambda: False)")
    parent = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", code],
                              env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                                   "__PYVENV_LAUNCHER__": sys.executable})
    pid_file = Path(f"{path}.pid")
    try:
        assert _wait_for(lambda: pid_file.exists() and pid_file.read_text())
    finally:
        parent.kill()
        parent.wait()
    assert _wait_for(lambda: not _alive(int(pid_file.read_text())), 5)
