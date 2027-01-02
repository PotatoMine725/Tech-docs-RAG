"""Composition root: wires the layers for scripts (ask, smoke checks) and, later, the GUI and the eval runner.

The one module besides the scripts that names both application and infrastructure classes. Everything here is
plumbing: settings in, a ready `AnswerQuestion` out; no business rule lives here.

The corpora take their providers from the environment. An upload project (ADR-0011 D14) passes the providers of its
manifest to the same factories; the environment is not changed and not asked.
"""
import contextlib
import ipaddress
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from knowledge_assistant.application.generation.answer_question import AnswerQuestion, load_messages
from knowledge_assistant.application.generation.prompt_builder import PromptBuilder
from knowledge_assistant.application.ingestion.build_chunks import load_chunks
from knowledge_assistant.application.ingestion.index_corpus import chunker_config_of
from knowledge_assistant.application.ingestion.upload import (
    LOCAL_SETTINGS,
    UploadFiles,
    UploadProgress,
    ensure_local,
    project_name,
    searchable_sources,
)
from knowledge_assistant.application.retrieval.retrieve import Retriever
from knowledge_assistant.config import (
    GATE_THRESHOLDS,
    PROJECT_ROOT,
    AnswerSettings,
    ProjectPaths,
    get_active_embedding_model_id,
    get_answer_settings,
    get_chroma_path,
    get_chunks_dir,
    get_embedding_provider,
    get_embedding_settings,
    get_keyword_index_dir,
    get_llamacpp_settings,
    get_llm_provider,
    get_local_embedding_settings,
    get_project_paths,
    get_rerank_provider,
    get_rerank_settings,
    get_retrieval_settings,
    new_project_id,
)
from knowledge_assistant.core.exceptions import ConfigurationError, KeywordIndexError, UploadError, VectorStoreError
from knowledge_assistant.core.interfaces.embedding import Embedder
from knowledge_assistant.core.interfaces.keyword_index import KeywordIndex
from knowledge_assistant.core.interfaces.llm import LLM
from knowledge_assistant.core.interfaces.reranker import Reranker
from knowledge_assistant.core.interfaces.vector_store import VectorStore
from knowledge_assistant.infrastructure.chunking.factory import load_arm
from knowledge_assistant.infrastructure.embeddings.embeddinggemma_embedder import EmbeddingGemmaEmbedder
from knowledge_assistant.infrastructure.embeddings.gemini_embedder import GeminiEmbedder
from knowledge_assistant.infrastructure.keyword_index.fts5_index import Fts5KeywordIndex
from knowledge_assistant.infrastructure.llm.gemini import GeminiLLM
from knowledge_assistant.infrastructure.llm.llamacpp import LlamaCppLLM
from knowledge_assistant.infrastructure.llm.llamacpp.llamacpp_llm import direct_transport
from knowledge_assistant.infrastructure.parsing.child_converter import ChildProcessConverter
from knowledge_assistant.infrastructure.parsing.upload_validator import FileUploadValidator
from knowledge_assistant.infrastructure.persistence.embedding_cache import CachingEmbedder, PlannedEmbedder
from knowledge_assistant.infrastructure.persistence.project_lock import project_lock
from knowledge_assistant.infrastructure.persistence.upload_library import JsonUploadLibrary
from knowledge_assistant.infrastructure.rerank.noop_reranker import NoOpReranker
from knowledge_assistant.infrastructure.rerank.onnx_cross_encoder import OnnxCrossEncoderReranker
from knowledge_assistant.infrastructure.vector_store.chromadb.chroma_store import ChromaVectorStore

ARMS = ("A", "B")


def create_embedder(max_attempts: int | None = None, provider: str | None = None) -> PlannedEmbedder:
    """The embedding provider `provider`, or the configured one (EMBEDDING_PROVIDER), without the cache. Building it is cheap: the local
    model loads on its first `embed`. `max_attempts` only applies to Gemini (the local model never retries)."""
    if (provider or get_embedding_provider()) == "embeddinggemma":
        return EmbeddingGemmaEmbedder(get_local_embedding_settings())
    settings = get_embedding_settings()
    if max_attempts is not None:
        settings = replace(settings, max_attempts=max_attempts)
    return GeminiEmbedder(settings)


def embedding_cache_path(provider: str | None = None) -> Path:
    """One SQLite cache for every provider: its keys include the model id, so vectors never mix."""
    if (provider or get_embedding_provider()) == "embeddinggemma":
        return get_local_embedding_settings().cache_path
    return get_embedding_settings().cache_path


def open_embedder(max_attempts: int | None = None, inner: PlannedEmbedder | None = None) -> CachingEmbedder:
    """The query embedder: the configured provider behind the on-disk cache (a cached text costs nothing). Use it in
    a `with`. Pass `inner` to reuse one provider instance (the local model then loads once per process).

    `max_attempts` overrides the Gemini retry count, e.g. 1 for a live check that must not loop on a 429.
    """
    return CachingEmbedder(inner or create_embedder(max_attempts), embedding_cache_path())


def create_llm(settings: AnswerSettings | None = None, **provider_options) -> LLM:
    """The configured answer LLM (LLM_PROVIDER). `settings` and `provider_options` (throttles, on_provider_error) are
    Gemini's; the local llama.cpp provider reads its own settings (LOCAL_LLM_*, LLAMACPP_URL) and ignores them."""
    if get_llm_provider() == "llamacpp":
        return LlamaCppLLM(get_llamacpp_settings())
    return GeminiLLM(settings, **provider_options)


def active_answer_model(settings: AnswerSettings | None = None) -> str:
    """The id of the model that writes the answers (records, model-purity check)."""
    if get_llm_provider() == "llamacpp":
        return get_llamacpp_settings().model
    return (settings or get_answer_settings()).model


def create_reranker() -> Reranker:
    """The configured reranker (RERANK_PROVIDER, ADR-0009): `none` (default) or the local ONNX cross-encoder. Building
    it is cheap: the model loads on its first `rerank`."""
    if get_rerank_provider() == "cross-encoder":
        return OnnxCrossEncoderReranker(get_rerank_settings())
    return NoOpReranker()


def arm_chunker_config(arm: str) -> str:
    """The chunker config of one arm, read from its chunk file (it keys the vector collection and the keyword index)."""
    chunk_file = get_chunks_dir() / f"arm-{arm.lower()}.jsonl"
    try:
        return chunker_config_of(load_chunks(chunk_file))
    except FileNotFoundError as error:
        raise VectorStoreError(
            f"chunk file {chunk_file.name} not found; run scripts/ingestion/build_chunks.py, then "
            f"scripts/ingestion/build_index.py --arm {arm}"
        ) from error


def open_vector_store(arm: str) -> ChromaVectorStore:
    """The existing collection of one experiment arm; never creates one."""
    config = arm_chunker_config(arm)
    store = ChromaVectorStore(get_chroma_path(), config, get_active_embedding_model_id(), create=False)
    if not store.exists:
        raise VectorStoreError(f"collection {store.name} does not exist; run scripts/ingestion/build_index.py --arm {arm}")
    return store


def open_keyword_index(arm: str) -> Fts5KeywordIndex:
    """The existing keyword index of one experiment arm (ADR-0007); never creates one."""
    index = Fts5KeywordIndex(get_keyword_index_dir(), arm_chunker_config(arm), create=False)
    if not index.exists or index.count() == 0:
        raise KeywordIndexError(f"keyword index {index.path.name} is missing or empty; run "
                                f"scripts/ingestion/build_index.py --arm {arm}")
    return index


def create_retriever(
    arm: str, embedder: Embedder, store: VectorStore | None = None, keyword_index: KeywordIndex | None = None,
    reranker: Reranker | None = None,
) -> Retriever:
    """The retriever of one arm in the configured RETRIEVAL_MODE and RERANK_PROVIDER. Dense mode (the default) never
    opens the keyword index, so a setup without one keeps working. Pass `reranker` to reuse one instance (the model
    then loads once per process)."""
    retrieval = get_retrieval_settings()
    if retrieval.mode != "dense" and keyword_index is None:
        keyword_index = open_keyword_index(arm)
    return Retriever(
        embedder, store or open_vector_store(arm), retrieval.top_k, retrieval.overfetch,
        keyword_index=keyword_index if retrieval.mode != "dense" else None, mode=retrieval.mode, rrf_k=retrieval.rrf_k,
        reranker=reranker or create_reranker(),
        # RERANK_* settings are read only when reranking is on, so `none` never fails on them
        rerank_candidates=get_rerank_settings().candidates if get_rerank_provider() != "none" else 20,
    )


def build_answer_service(
    arm: str,
    llm: LLM,
    embedder: Embedder,
    *,
    store: VectorStore | None = None,
    gate_off: bool = False,
    reranker: Reranker | None = None,
) -> AnswerQuestion:
    """One `AnswerQuestion` for one arm. `gate_off=True` disables the retrieval gate so a low-scoring question still
    reaches the LLM: a diagnostic for checking the LLM's own "insufficient" path, never used for evaluation.
    `reranker`: pass one instance to share it between services (the GUI builds both arms on one reranker, so its model
    loads once); left out, each service builds the configured one."""
    answer = get_answer_settings()
    retrieval = get_retrieval_settings()
    threshold = float("-inf") if gate_off else retrieval.insufficient_score_threshold
    return AnswerQuestion(
        create_retriever(arm, embedder, store, reranker=reranker),
        llm,
        PromptBuilder.from_dir(answer.prompts_dir, answer.prompt_version),
        load_messages(answer.messages_path),
        threshold,
    )


# --- upload projects (ADR-0011) -----------------------------------------------------------------------------------

UPLOAD_ARM = "A"  # header-1600, the only chunker of upload projects


def create_upload_project(name: str) -> JsonUploadLibrary:
    """A new, empty project with the local providers (D14). The typed name goes to the manifest only."""
    return JsonUploadLibrary.create(get_project_paths(new_project_id()), project_name(name), LOCAL_SETTINGS)


def open_upload_library(project_id: str) -> JsonUploadLibrary:
    library = JsonUploadLibrary(get_project_paths(project_id))
    library.load()  # a missing or damaged project fails here, not later
    return library


@contextlib.contextmanager
def _project_embedder(library: JsonUploadLibrary, needs_model: bool = True) -> Iterator[CachingEmbedder]:
    project = library.load()
    ensure_local(project)
    provider = project.settings.embedding_provider
    inner = create_embedder(provider=provider)
    if needs_model:
        inner.check_files()
    with CachingEmbedder(inner, embedding_cache_path(provider)) as embedder:
        yield embedder


def _project_store(paths: ProjectPaths, chunker_config: str, model_id: str, create: bool) -> ChromaVectorStore | None:
    """The project's collection for one embedding model; None when it does not exist and `create` is false."""
    if not create and not paths.chroma.is_dir():
        return None
    store = ChromaVectorStore(paths.chroma, chunker_config, model_id, create=create)
    return store if store.exists else None


@contextlib.contextmanager
def open_upload_service(
    library: JsonUploadLibrary,
    *,
    needs_model: bool = True,
    on_progress: Callable[[UploadProgress], None] = lambda progress: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Iterator[UploadFiles]:
    """The use case that changes a project's files, with the project locked and a crashed job cleaned up first.
    `needs_model=False` is for changes that embed nothing (delete, enable, disable)."""
    config = library.load().settings.chunker_config
    chunker = load_arm(PROJECT_ROOT / "config" / "chunking.json", UPLOAD_ARM)
    if chunker.config.chunker_config != config:
        raise ConfigurationError(f"the project was built with the chunker {config}, the app now uses "
                                 f"{chunker.config.chunker_config}; create a new project")
    with _project_embedder(library, needs_model) as embedder, project_lock(library.paths.lock):
        keywords = Fts5KeywordIndex(library.paths.keyword, config)
        try:
            service = UploadFiles(
                library, FileUploadValidator(), ChildProcessConverter(), chunker, keywords,
                lambda model_id, create: _project_store(library.paths, config, model_id, create), embedder,
                on_progress=on_progress, cancelled=cancelled,
            )
            service.recover()
            yield service
        finally:
            keywords.close()


def _project_llm(provider: str) -> LlamaCppLLM:
    """The project's answer model. Only a server on this machine, reached without a proxy: anything else would send the
    question and the passages off the device (D14). `ensure_local` has already refused every other provider."""
    if provider != "llamacpp":
        raise ConfigurationError(f"{provider!r} is not a local answer model")
    settings = get_llamacpp_settings()
    host = urlsplit(settings.base_url).hostname or ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if not local:
        raise ConfigurationError(f"LLAMACPP_URL={settings.base_url} is not on this machine; upload projects are local "
                                 "only, use http://127.0.0.1:<port>")
    return LlamaCppLLM(settings, transport=direct_transport)


@contextlib.contextmanager
def open_project_answer_service(library: JsonUploadLibrary) -> Iterator[AnswerQuestion]:
    """`AnswerQuestion` over the ready, enabled files of one project. Mode and gate come from the project and
    the prompt from `UPLOAD_PROMPT_VERSION`, not from the environment. The gate value was tuned on corpus 1 and is not
    calibrated for uploads."""
    with _project_embedder(library) as embedder:
        project = library.load()
        settings = project.settings
        sources = searchable_sources(project, embedder.model_id)
        if not sources:
            raise UploadError("the project has no file to search: every file is missing, disabled, not ready, or needs a "
                              "re-index (reingest) because the embedding model changed")
        llm = _project_llm(settings.llm_provider)
        store = _project_store(library.paths, settings.chunker_config, embedder.model_id, create=False)
        if store is None:
            raise VectorStoreError("the project's vector index is missing; reingest its files")
        keywords = Fts5KeywordIndex(library.paths.keyword, settings.chunker_config, create=False)
        try:
            retrieval, answer = get_retrieval_settings(), get_answer_settings()
            yield AnswerQuestion(
                Retriever(embedder, store, retrieval.top_k, retrieval.overfetch, keyword_index=keywords,
                          mode=settings.retrieval_mode, rrf_k=retrieval.rrf_k, source_ids=sources),
                llm,
                PromptBuilder.from_dir(answer.prompts_dir, settings.prompt_version, neutralise_markers=True),
                load_messages(answer.messages_path),
                GATE_THRESHOLDS[settings.embedding_provider],
                prompt_meter=llm,
            )
        finally:
            keywords.close()


def project_embedding_model_id(library: JsonUploadLibrary) -> str | None:
    """The model id today's questions would be embedded with; None while LOCAL_EMBEDDING_MODEL_DIR is not set (the id
    depends on that folder, so no file can be called outdated without it)."""
    project = library.load()
    ensure_local(project)
    if get_local_embedding_settings().model_dir is None:
        return None
    return create_embedder(provider=project.settings.embedding_provider).model_id
