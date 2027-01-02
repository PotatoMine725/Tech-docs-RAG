"""scripts/ingestion/upload.py: commands, exit codes, --json, cancel, privacy notices. Real library, indexes and
conversion process; only the embedding model and the llama.cpp network call are doubled."""
import contextlib
import io
import json
import threading

import pytest

from knowledge_assistant import composition
from knowledge_assistant.application.generation.answer_check import AnswerCheck
from knowledge_assistant.config import PROJECT_ROOT
from scripts.ingestion import upload as cli
from tests.fakes import FakeLLM
from tests.unit.test_project_composition import CHAT_URL, COUNT_URLS, LocalModel, _sent, hostile  # noqa: F401  (fixture)
from tests.upload_fixtures import MARKDOWN, TIER_A, pdf, write


@pytest.fixture
def run(hostile, monkeypatch):  # noqa: F811
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)

    def call(*argv, cancel=None, err=None):
        out, err = io.StringIO(), err or io.StringIO()
        code = cli.main([str(a) for a in argv], out=out, err=err, cancel=cancel or threading.Event())
        return code, out.getvalue(), err.getvalue()
    return call


def _json(result):
    return json.loads(result[1])


def _create(run, name="Đồ án"):
    return _json(run("create", name, "--json"))["project"]["id"]


def test_create_and_list_projects(run):
    project = _create(run)
    listed = _json(run("projects", "--json"))["projects"]
    assert [(p["id"], p["name"], p["files"]) for p in listed] == [(project, "Đồ án", 0)]
    assert listed[0]["settings"]["embedding_provider"] == "embeddinggemma"
    code, out, _ = run("projects")
    assert code == 0 and project in out and "Đồ án" in out


def test_every_tier_a_format_is_indexed_through_the_cli(run, tmp_path):
    project = _create(run)
    data = {**TIER_A, "a.markdown": MARKDOWN + "2\n", "a.htm": str(TIER_A["a.html"]).replace("backoff", "backoff 2")}
    code, out, _ = run("add", project, *[write(tmp_path, name, content) for name, content in data.items()], "--json")
    assert code == 0
    assert {f["name"]: f["result"] for f in json.loads(out)["files"]} == {name: "ready" for name in data}
    assert all(f["peak_memory_mb"] > 0 and f["conversion_s"] > 0 for f in json.loads(out)["files"])


def test_a_refused_file_gives_exit_code_1_and_its_reason(run, tmp_path):
    project = _create(run)
    code, out, _ = run("add", project, write(tmp_path, "a.doc", "x"), write(tmp_path, "ok.md", MARKDOWN))
    assert code == 1
    assert "save the file as .docx" in out and "ok.md" in out
    code, out, _ = run("add", project, write(tmp_path, "scan.pdf", pdf()), "--json")
    assert code == 1 and json.loads(out)["files"][0]["result"] == "needs_ocr"


def test_a_project_and_a_file_can_be_named_when_the_name_is_unique(run, tmp_path):
    _create(run)
    run("add", "Đồ án", write(tmp_path, "ok.md", MARKDOWN))
    assert run("disable", "Đồ án", "ok.md")[0] == 0
    assert _json(run("list", "Đồ án", "--json"))["files"][0]["enabled"] is False
    _create(run)
    code, _, err = run("list", "Đồ án")
    assert code == 4 and "more than one project" in err


def test_wildcards_work_without_a_shell_that_expands_them(run, tmp_path):
    project = _create(run)
    write(tmp_path, "one.md", MARKDOWN), write(tmp_path, "two.md", MARKDOWN + "x")
    assert len(_json(run("add", project, tmp_path / "*.md", "--json"))["files"]) == 2


def test_the_trade_off_is_stated_before_the_first_file_only(run, tmp_path):
    project = _create(run)
    _, _, err = run("add", project, write(tmp_path, "a.md", MARKDOWN))
    assert "stay on this computer" in err and "Vietnamese" in err
    _, _, err = run("add", project, write(tmp_path, "b.md", MARKDOWN + "x"))
    assert "stay on this computer" not in err


def test_ask_answers_with_the_uploaded_file_as_source(run, tmp_path, monkeypatch):
    urls = _sent(monkeypatch)
    project = _create(run)
    run("add", project, write(tmp_path, "retry.md", MARKDOWN))
    result = _json(run("ask", project, "How do I retry?", "--json"))
    assert result["citations"][0]["document_name"] == "retry.md"
    assert result["project"] == project and result["prompt_version"] == "answer_v3_data"
    assert result["model_used"] == "local-model" and urls == [*COUNT_URLS, CHAT_URL]
    assert result["dropped_passages"] == [] == result["retrieved_not_cited"]
    assert result["answer_cut"] is False is result["no_source_cited"]
    code, out, _ = run("ask", project, "How do I retry?")
    assert code == 0 and "[1] retry.md" in out and "WARNING" not in out


@pytest.fixture
def two_files(run, tmp_path):
    project = _create(run)
    run("add", project, write(tmp_path, "one.md", MARKDOWN), write(tmp_path, "two.md", MARKDOWN + "\nMore backoff.\n"))
    return project


def test_ask_says_which_passages_did_not_fit(run, two_files, monkeypatch):
    prompts = []
    _sent(monkeypatch, tokens=lambda prompt: 3000 + 1000 * prompt.count("\n[2] "), prompts=prompts)
    result = _json(run("ask", two_files, "How do I retry?", "--json"))
    dropped = result["dropped_passages"]
    assert dropped and [d["rank"] for d in dropped] == list(range(2, 2 + len(dropped)))
    assert dropped[0]["document_name"] in ("one.md", "two.md") and dropped[0]["chunk_id"]
    assert "\n[2] " not in prompts[0]
    code, out, _ = run("ask", two_files, "How do I retry?")
    assert code == 0 and f"WARNING: {len(dropped)} of {len(dropped) + 1} passages" in out
    assert f"rank 2: {dropped[0]['document_name']}" in out


def test_ask_marks_a_cut_answer(run, two_files, monkeypatch):
    _sent(monkeypatch, reply="Use exponential [1]", finish="length")
    result = _json(run("ask", two_files, "How do I retry?", "--json"))
    assert result["answer_cut"] is True and result["insufficient"] is False
    code, out, _ = run("ask", two_files, "How do I retry?")
    assert code == 0 and "WARNING: the answer is incomplete" in out
    assert out.index("WARNING: the answer is incomplete") < out.index("Citations:")


def test_ask_lists_the_passages_of_an_answer_without_a_source_as_retrieved_not_cited(run, two_files, monkeypatch):
    _sent(monkeypatch, reply="Use exponential backoff [17].")
    result = _json(run("ask", two_files, "How do I retry?", "--json"))
    assert result["no_source_cited"] is True and result["citations"] == [] and result["dropped_markers"] == [17]
    listed = result["retrieved_not_cited"]
    assert [p["rank"] for p in listed] == list(range(1, len(listed) + 1)) and listed[0]["excerpt"]
    code, out, _ = run("ask", two_files, "How do I retry?")
    assert code == 0 and "WARNING: no source cited" in out and "retrieved, not cited" in out
    assert f"rank 1: {listed[0]['document_name']}" in out and "Citations:" not in out


def test_a_passage_that_cannot_fit_is_a_setup_error(run, two_files, monkeypatch):
    urls = _sent(monkeypatch, tokens=lambda prompt: 4000)
    code, _, err = run("ask", two_files, "How do I retry?")
    assert code == 4 and "ERROR (setup)" in err and "4,096" in err and CHAT_URL not in urls


def test_a_gate_refusal_says_the_gate_is_not_calibrated(run, tmp_path, monkeypatch):
    urls = _sent(monkeypatch)
    project = _create(run)
    run("add", project, write(tmp_path, "retry.md", MARKDOWN))
    monkeypatch.setitem(composition.GATE_THRESHOLDS, "embeddinggemma", 1.1)
    code, out, _ = run("ask", project, "How do I retry?")
    assert code == 0 and "not calibrated for uploaded files" in out and urls == []
    assert "not calibrated" in _json(run("ask", project, "How do I retry?", "--json"))["note"]


def test_a_disabled_or_deleted_file_is_not_searched(run, tmp_path, monkeypatch):
    _sent(monkeypatch)
    project = _create(run)
    original = write(tmp_path, "retry.md", MARKDOWN)
    file_id = _json(run("add", project, original, "--json"))["files"][0]["id"]
    run("disable", project, file_id)
    assert run("ask", project, "retry?")[0] == 4
    run("enable", project, file_id)
    assert run("ask", project, "retry?")[0] == 0
    assert run("reingest", project, file_id)[0] == 0
    assert run("delete", project, file_id)[0] == 0
    assert _json(run("list", project, "--json"))["files"] == []
    assert original.read_text(encoding="utf-8") == MARKDOWN


def test_cancel_gives_130_and_leaves_the_file_queued(run, tmp_path):
    project, cancel = _create(run), threading.Event()
    files = [write(tmp_path, f"{i}.md", MARKDOWN + str(i)) for i in range(2)]

    class CancelAtFirstConversion(io.StringIO):
        def write(self, text):
            if "converting" in text:
                cancel.set()
            return super().write(text)
    code, out, _ = run("add", project, *files, "--json", cancel=cancel, err=CancelAtFirstConversion())
    assert code == 130
    assert [f["result"] for f in json.loads(out)["files"]] == ["cancelled", "not_added"]
    assert [f["status"] for f in _json(run("list", project, "--json"))["files"]] == ["queued"]


@pytest.mark.parametrize("provider", ['"llamacpp"', '"embeddinggemma"'])
@pytest.mark.parametrize("command", [["list"], ["add", "x.md"], ["ask", "q"], *(
    [name, "u-000000000000"] for name in ("delete", "enable", "disable"))])
def test_a_project_that_names_gemini_is_refused_by_every_command(run, monkeypatch, command, provider):
    urls = _sent(monkeypatch)
    project = _create(run)
    manifest = composition.open_upload_library(project).paths.manifest
    manifest.write_text(manifest.read_text(encoding="utf-8").replace(provider, '"gemini"'), encoding="utf-8")
    code, _, err = run(command[0], project, *command[1:])
    assert code == 4 and "local only" in err and urls == []
    assert "instructions hidden in a file" in err and "nothing was sent" in err and "create a new project" in err


def test_there_is_no_gemini_option(capsys):
    with pytest.raises(SystemExit):
        cli.main(["create", "--help"])
    assert "gemini" not in capsys.readouterr().out.lower().replace("no gemini option", "")


def test_a_server_that_is_down_is_exit_code_2_and_names_the_setting(run, tmp_path, monkeypatch):
    project = _create(run)
    run("add", project, write(tmp_path, "a.md", MARKDOWN))
    monkeypatch.setenv("LLAMACPP_URL", "http://127.0.0.1:9")
    code, _, err = run("ask", project, "retry?")
    assert code == 2 and "LLAMACPP_URL" in err
    error = _json(run("ask", project, "retry?", "--json"))["error"]
    assert error["kind"] == "unavailable"


def test_unknown_projects_files_and_names_are_clear_errors(run):
    project = _create(run)
    assert run("list", "../../chroma")[0] == 4
    assert "no project" in run("list", "p-000000000000")[2]
    assert "no file" in run("delete", project, "nothing.pdf")[2]
    assert run("create", " ")[0] == 4


def test_a_damaged_project_does_not_hide_the_others(run):
    good, bad = _create(run, "good"), _create(run, "bad")
    composition.open_upload_library(bad).paths.manifest.write_text("{", encoding="utf-8")
    listed = {p["id"]: p for p in _json(run("projects", "--json"))["projects"]}
    assert listed[good]["name"] == "good" and "manifest" in listed[bad]["error"]


def test_reingest_cancelled_between_files_reports_the_rest_as_not_done(run, tmp_path):
    project, cancel = _create(run), threading.Event()
    ids = [f["id"] for f in _json(run("add", project, write(tmp_path, "a.md", MARKDOWN), "--json"))["files"]]
    cancel.set()
    code, out, _ = run("reingest", project, *ids, "--json", cancel=cancel)
    assert code == 130 and json.loads(out)["files"][0]["result"] == "not_added"
    assert _json(run("list", project, "--json"))["files"][0]["status"] == "ready"  # not reached: unchanged


def test_ask_marks_a_source_number_that_also_stands_in_the_file(run, tmp_path, monkeypatch):
    _sent(monkeypatch, reply="Use exponential backoff [1].")
    project = _create(run)
    run("add", project, write(tmp_path, "retry.md", MARKDOWN.replace("backoff.", "backoff [1].")))
    result = _json(run("ask", project, "How do I retry?", "--json"))
    assert [(c["marker"], c["uncertain"]) for c in result["citations"]] == [(1, True)]
    assert result["answer"] == "Use exponential backoff [1]." and result["no_source_cited"] is False
    code, out, _ = run("ask", project, "How do I retry?")
    assert code == 0 and "WARNING: source [1] may be wrong" in out
    assert out.index("may be wrong") < out.index("Citations:") and "[1] retry.md" in out


def test_an_ordinary_source_is_not_uncertain(run, two_files, monkeypatch):
    _sent(monkeypatch, reply="Use exponential backoff [1].")
    assert [c["uncertain"] for c in _json(run("ask", two_files, "How do I retry?", "--json"))["citations"]] == [False]
    assert "may be wrong" not in run("ask", two_files, "How do I retry?")[1]


@pytest.mark.parametrize("reply, value, text", [
    (None, None, None), ("YES", "supported", None), ("NO", "doubtful", "WARNING: this may not be exactly what you asked"),
    ("Maybe", "not_checked", "Note: the answer could not be checked"),
])
def test_ask_shows_the_answer_check_which_is_off_by_default(run, tmp_path, monkeypatch, reply, value, text):
    project = _create(run)
    run("add", project, write(tmp_path, "notes.md", "# Retry\n\nUse exponential backoff.\n"))
    urls = _sent(monkeypatch)
    if reply is not None:
        opened = cli.open_project_answer_service

        @contextlib.contextmanager
        def with_check(library):
            with opened(library) as service:
                service.answer_check = AnswerCheck.from_dir(FakeLLM(reply), PROJECT_ROOT / "config/prompts", "answer_check_v1")
                yield service
        monkeypatch.setattr(cli, "open_project_answer_service", with_check)
    result = _json(run("ask", project, "What should be used?", "--json"))
    assert result["answer_check"] == value and result["answer"] == "Use exponential backoff [1]."  # never changed
    assert sum(url.endswith("/chat/completions") for url in urls) == 1
    out = run("ask", project, "What should be used?")[1]
    assert "Use exponential backoff [1]." in out
    assert text in out if text else "exactly what you asked" not in out and "could not be checked" not in out
