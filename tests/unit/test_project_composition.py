"""ADR-0011 D14: a project runs on the providers in its manifest, whatever the environment says, and never on Gemini."""
import json
from dataclasses import replace

import pytest

from knowledge_assistant import composition
from knowledge_assistant.config import GATE_THRESHOLDS, get_active_embedding_model_id
from knowledge_assistant.core.exceptions import ConfigurationError, LLMUnavailableError, UploadError
from knowledge_assistant.core.interfaces.llm import LLMResponse
from knowledge_assistant.infrastructure.llm.llamacpp import llamacpp_llm
from tests.fakes import FakeEmbedder
from tests.upload_fixtures import MARKDOWN, write


class LocalModel(FakeEmbedder):
    """Stands in for the EmbeddingGemma files: same constructor and file check, deterministic vectors."""

    def __init__(self, settings=None) -> None:
        super().__init__(model_id="local@8")

    def check_files(self) -> None:
        pass

    def vector(self, text, task=None):
        return [1.0] + [0.0] * 7  # every chunk is close to every question: the gate lets the LLM answer


@pytest.fixture
def hostile(monkeypatch, tmp_path):
    """The worst environment for D14: everything set to Gemini, a key present, and any Gemini client is a failure."""
    for name, value in {
        "PROJECTS_DIR": str(tmp_path / "projects"), "EMBEDDING_CACHE_PATH": str(tmp_path / "cache.sqlite"),
        "EMBEDDING_PROVIDER": "gemini", "LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "not-a-real-key",
        "RETRIEVAL_MODE": "dense", "ANSWER_PROMPT_VERSION": "answer_v2", "INSUFFICIENT_SCORE_THRESHOLD": "0.99",
        "RERANK_PROVIDER": "cross-encoder", "LOCAL_LLM_MODEL": "local-model",
        "HTTP_PROXY": "http://proxy.invalid:3128", "http_proxy": "http://proxy.invalid:3128",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("LLAMACPP_URL", "NO_PROXY", "no_proxy", "CORPUS"):
        monkeypatch.delenv(name, raising=False)

    def forbidden(*args, **kwargs):
        raise AssertionError("a Gemini client was created for an upload project")
    import google.genai

    monkeypatch.setattr(google.genai, "Client", forbidden)
    monkeypatch.setattr(composition.GeminiEmbedder, "__init__", forbidden)
    monkeypatch.setattr(composition.GeminiLLM, "__init__", forbidden)
    return tmp_path


COUNT_URLS = ["http://127.0.0.1:8080/props", "http://127.0.0.1:8080/v1/chat/completions/input_tokens"]
CHAT_URL = "http://127.0.0.1:8080/v1/chat/completions"


def _sent(monkeypatch, reply="Use exponential backoff [1].", finish="stop", tokens=lambda prompt: 900, prompts=None):
    """Replaces the network under llama.cpp's transport; returns the list of URLs asked. `tokens` is the fake
    tokenizer, `prompts` collects the prompts of the answer requests."""
    urls = []

    def transport(url, body, timeout_s):
        urls.append(url)
        if url.endswith("/props"):
            data = {"default_generation_settings": {"n_ctx": 4096}}
        elif url.endswith("/input_tokens"):
            data = {"input_tokens": tokens(json.loads(body)["messages"][-1]["content"])}
        else:
            if prompts is not None:
                prompts.append(json.loads(body)["messages"][-1]["content"])
            data = {"choices": [{"message": {"content": reply}, "finish_reason": finish}]}
        return 200, json.dumps(data).encode()
    monkeypatch.setattr(composition, "direct_transport", transport)
    return urls


def _project_with_a_file(tmp_path):
    library = composition.create_upload_project("Đồ án")
    with composition.open_upload_service(library) as service:
        outcome = service.add([write(tmp_path, "retry.md", MARKDOWN)])[0]
    assert outcome.result == "ready", outcome
    return library, outcome.file


def test_add_and_ask_never_create_a_gemini_client(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    urls = _sent(monkeypatch)
    library, file = _project_with_a_file(hostile)
    with composition.open_project_answer_service(library) as service:
        result = service.ask("How do I retry?")
    assert result.answer == "Use exponential backoff [1]." and result.citations[0].source_id == file.source_id
    assert result.citations[0].document_name == "retry.md"
    assert urls == [*COUNT_URLS, CHAT_URL]


def test_projects_count_the_prompt_and_neutralise_file_text_and_the_corpora_do_neither(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    prompts = []
    _sent(monkeypatch, prompts=prompts)
    library = composition.create_upload_project("p")
    with composition.open_upload_service(library) as service:
        service.add([write(hostile, "a.md", MARKDOWN + "\nSee note [7].\n")])
    with composition.open_project_answer_service(library) as service:
        service.ask("How do I retry?")
    assert "note (7)" in prompts[0] and "[7]" not in prompts[0]
    monkeypatch.setattr(composition, "create_retriever", lambda *args, **kwargs: None)
    corpus = composition.build_answer_service("A", object(), object())
    assert corpus._meter is None and corpus._prompts.neutralise_markers is False


def test_the_guard_of_the_test_above_works(hostile):
    with pytest.raises(AssertionError, match="Gemini client"):
        composition.create_llm()
    with pytest.raises(AssertionError, match="Gemini client"):
        composition.create_embedder()


def test_mode_prompt_gate_and_reranker_come_from_the_project_not_the_environment(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    _sent(monkeypatch)
    library, _ = _project_with_a_file(hostile)
    with composition.open_project_answer_service(library) as service:
        assert service.threshold == GATE_THRESHOLDS["embeddinggemma"] == 0.5417
        assert service._retriever.mode == "hybrid" and service._retriever._reranker is None
        assert service.ask("How do I retry?").prompt_version == "answer_v3_data"
        assert service.answer_check is None  # owner, 2027-01-02: off until it raises fewer false alarms


def test_a_project_made_before_the_data_prompt_gets_it_without_a_reingest(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    prompts = []
    _sent(monkeypatch, prompts=prompts)
    library, file = _project_with_a_file(hostile)
    manifest = library.paths.manifest
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('"answer_v3_data"', '"answer_v3"'), encoding="utf-8")
    old = manifest.read_bytes()
    assert b'"answer_v3"' in old
    with composition.open_project_answer_service(composition.open_upload_library(library.paths.project_id)) as service:
        result = service.ask("How do I retry?")
    assert result.prompt_version == "answer_v3_data" and result.citations[0].source_id == file.source_id
    assert "=== BEGIN FILE TEXT ===" in prompts[0]
    assert manifest.read_bytes() == old  # asking writes nothing


def test_the_manifest_records_what_the_project_runs_on(hostile):
    library = composition.create_upload_project("p")
    settings = json.loads(library.paths.manifest.read_text(encoding="utf-8"))["settings"]
    assert settings == {"embedding_provider": "embeddinggemma", "llm_provider": "llamacpp",
                        "chunker_config": "header-1600", "retrieval_mode": "hybrid", "prompt_version": "answer_v3_data"}


@pytest.mark.parametrize("field", ["embedding_provider", "llm_provider"])
def test_a_manifest_that_names_gemini_is_refused_for_every_use(hostile, field):
    library = composition.create_upload_project("p")
    data = json.loads(library.paths.manifest.read_text(encoding="utf-8"))
    data["settings"][field] = "gemini"
    library.paths.manifest.write_text(json.dumps(data), encoding="utf-8")
    for opener in (composition.open_upload_service, composition.open_project_answer_service):
        with pytest.raises(ConfigurationError, match="local only"):
            with opener(library):
                pass


def test_a_missing_local_embedder_names_the_setting_and_stores_nothing(hostile, monkeypatch, tmp_path):
    library = composition.create_upload_project("p")
    monkeypatch.delenv("LOCAL_EMBEDDING_MODEL_DIR", raising=False)
    for folder in (None, tmp_path / "nowhere"):
        if folder:
            monkeypatch.setenv("LOCAL_EMBEDDING_MODEL_DIR", str(folder))
        with pytest.raises(ConfigurationError, match="LOCAL_EMBEDDING_MODEL_DIR"):
            with composition.open_upload_service(library):
                pass
    assert library.load().files == () and list(library.paths.library.iterdir()) == []


def test_deleting_works_without_the_model(hostile, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
        library, file = _project_with_a_file(hostile)
    with composition.open_upload_service(library, needs_model=False) as service:
        service.delete(file.source_id)
    assert library.load().files == ()


def test_a_missing_llm_setting_or_server_is_an_error_never_a_fallback(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    library, _ = _project_with_a_file(hostile)
    monkeypatch.setenv("LLAMACPP_URL", "http://127.0.0.1:9")  # nothing listens there
    with composition.open_project_answer_service(library) as service:
        with pytest.raises(LLMUnavailableError, match="LLAMACPP_URL"):
            service.ask("How do I retry?")
    monkeypatch.delenv("LOCAL_LLM_MODEL")
    with pytest.raises(ConfigurationError, match="LOCAL_LLM_MODEL"):
        with composition.open_project_answer_service(library):
            pass


@pytest.mark.parametrize("url", ["http://192.168.1.5:8080", "https://llm.example.com", "http://127.0.0.1.example.com"])
def test_an_llm_server_on_another_machine_is_refused(hostile, monkeypatch, url):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    library, _ = _project_with_a_file(hostile)
    monkeypatch.setenv("LLAMACPP_URL", url)
    with pytest.raises(ConfigurationError, match="LLAMACPP_URL"):
        with composition.open_project_answer_service(library):
            pass


def test_the_direct_transport_ignores_a_configured_proxy(hostile):
    """The question and the passages must not travel through HTTP_PROXY to reach this machine's own server."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))  # unread data would reset the connection
            self._reply(b"direct")

        def do_GET(self):
            self._reply(b"direct GET")

        def _reply(self, body):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=lambda: [server.handle_request() for _ in range(2)], daemon=True).start()
    try:
        assert llamacpp_llm.direct_transport(f"http://127.0.0.1:{server.server_port}/x", b"{}", 5) == (200, b"direct")
        assert llamacpp_llm.direct_transport(f"http://127.0.0.1:{server.server_port}/x", None, 5) == (200, b"direct GET")
    finally:
        server.server_close()


def test_asking_an_empty_project_says_so(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    library = composition.create_upload_project("p")
    with pytest.raises(UploadError, match="no file.*search"):
        with composition.open_project_answer_service(library):
            pass


def test_a_file_indexed_with_another_model_is_not_searched(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    library, file = _project_with_a_file(hostile)
    library.save_file(replace(file, embedding_model_id="old@8"))
    with pytest.raises(UploadError, match="re-index"):
        with composition.open_project_answer_service(library):
            pass


def test_the_environment_defaults_of_the_corpora_do_not_change(hostile):
    composition.create_upload_project("p")
    assert get_active_embedding_model_id().startswith("gemini-embedding-001")


def test_a_second_writer_is_refused_and_a_reader_is_not(hostile, monkeypatch):
    monkeypatch.setattr(composition, "EmbeddingGemmaEmbedder", LocalModel)
    _sent(monkeypatch)
    library, _ = _project_with_a_file(hostile)
    with composition.open_upload_service(library):
        with pytest.raises(UploadError, match="another"):
            with composition.open_upload_service(library):
                pass
        with composition.open_project_answer_service(library) as service:
            assert not service.ask("How do I retry?").insufficient
