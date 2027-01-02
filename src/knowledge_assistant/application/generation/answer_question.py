"""Ask a question → grounded answer with citations, or an explicit "insufficient information" (RAG-002).

Two insufficient layers (OD-9, retrieval-spec.md):
  (a) retrieval gate: gate score (dense top-1, ADR-0007 D6) < threshold → the LLM is not called,
      `insufficient_reason="retrieval_gate"`;
  (b) LLM layer: the model answers `"insufficient": true` (JSON format) or writes `[[INSUFFICIENT]]` anywhere
      (text format, answer_v3/v4; ADR-0010 D3 amendment O1) → `insufficient_reason="llm"`.
An insufficient answer shows the localized message, keeps `missing_information`, and may keep related citations
(owner decision D2, 2026-09-24). Unusable LLM output raises GenerationError, and a provider failure raises an LLMError
(quota | unavailable | other, RAG-003); neither is ever turned into "insufficient".

With a `prompt_meter` (upload projects, U2) the prompt is counted before it is sent, and whole passages are left out
from the lowest rank up until prompt + answer reserve fit the context. `retrieved` is then what was sent.

`answer_check` (upload projects, U2a; None = off, the default everywhere) is only carried here: the caller runs it on the
result, so an answer can be shown before its check has finished.
"""
import json
import re
import time
from collections.abc import Callable
from pathlib import Path

from knowledge_assistant.application.citation.citations import (
    count_uncited_sentences,
    extract_markers,
    resolve_citations,
    uncertain_markers,
)
from knowledge_assistant.application.common.language import detect_language
from knowledge_assistant.application.generation.answer_check import AnswerCheck
from knowledge_assistant.application.generation.prompt_builder import ANSWER_SCHEMA, PromptBuilder
from knowledge_assistant.application.retrieval.retrieve import Retriever
from knowledge_assistant.core.exceptions import GenerationError, PromptTooLongError
from knowledge_assistant.core.interfaces.llm import LLM, LLMRequest, PromptMeter
from knowledge_assistant.core.models import AnswerResult, RetrievedChunk

RETRIEVAL_GATE = "retrieval_gate"
LLM_LAYER = "llm"


def load_messages(path: str | Path) -> dict[str, str]:
    """{language: insufficient-information message} from `config/messages.json`."""
    messages = json.loads(Path(path).read_text(encoding="utf-8"))["insufficient"]
    for language in ("en", "vi"):
        if not messages.get(language):
            raise ValueError(f"messages file lacks the '{language}' insufficient message")
    return messages


def parse_answer_json(text: str) -> dict:
    """The LLM's JSON answer, type-checked against ANSWER_SCHEMA. Raises GenerationError with the raw text."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as error:
        raise GenerationError(f"LLM output is not valid JSON: {error}", raw_text=text) from error
    if not isinstance(data, dict):
        raise GenerationError("LLM output is not a JSON object", raw_text=text)
    checks = {
        "insufficient": lambda v: isinstance(v, bool),
        "answer": lambda v: isinstance(v, str),
        "cited_passages": lambda v: isinstance(v, list)
        and all(isinstance(n, int) and not isinstance(n, bool) for n in v),
        "missing_information": lambda v: isinstance(v, str),
    }
    wrong = [key for key, check in checks.items() if key not in data or not check(data[key])]
    if wrong:
        raise GenerationError(f"LLM JSON has missing or mistyped keys: {wrong}", raw_text=text)
    if not data["insufficient"] and not data["answer"].strip():
        raise GenerationError("LLM answered insufficient=false with an empty answer", raw_text=text)
    return data


INSUFFICIENT_SENTINEL = "[[INSUFFICIENT]]"
_SENTINEL = re.compile(re.escape(INSUFFICIENT_SENTINEL), re.IGNORECASE)


def parse_answer_text(text: str) -> dict:
    """A plain-text answer (answer_v3/v4, plan §6.2) in the same shape as `parse_answer_json`.

    - `[[INSUFFICIENT]]` anywhere in the reply, in any letter case (ADR-0010 D3 amendment O1, 2026-11-28): insufficient.
      The text after the first sentinel is the missing-information note; `[n]` markers in it are kept as related
      citations (D2). Text before a late sentinel is dropped and never shown: the model said it lacks the
      information, so what it wrote first is not a grounded answer (the raw reply stays in the run record).
    - Otherwise the whole text is the answer; its markers are read by `resolve_citations` (an out-of-range or
      non-numeric marker is dropped there, never an error).
    - An empty reply raises GenerationError.
    """
    stripped = (text or "").lstrip("\ufeff").strip()
    if not stripped:
        raise GenerationError("LLM returned an empty answer", raw_text=text)
    found = _SENTINEL.search(stripped)
    if found:
        note = stripped[found.end():].strip()
        return {"insufficient": True, "answer": "", "cited_passages": extract_markers(note),
                "missing_information": note}
    return {"insufficient": False, "answer": stripped, "cited_passages": [], "missing_information": ""}


class AnswerQuestion:
    def __init__(
        self,
        retriever: Retriever,
        llm: LLM,
        prompt_builder: PromptBuilder,
        messages: dict[str, str],
        threshold: float,
        clock: Callable[[], float] = time.perf_counter,
        prompt_meter: PromptMeter | None = None,
        answer_check: AnswerCheck | None = None,
    ) -> None:
        self._retriever = retriever
        self._llm = llm
        self._prompts = prompt_builder
        self._messages = messages
        self.threshold = threshold
        self._clock = clock
        self._meter = prompt_meter
        self.answer_check = answer_check
        self._file_numbers = getattr(prompt_builder, "neutralise_markers", False)  # upload projects only

    def _fitting_request(
        self, question: str, language: str, retrieved: tuple[RetrievedChunk, ...], schema: dict | None
    ) -> tuple[LLMRequest, tuple[RetrievedChunk, ...]]:
        """The request to send and the passages in it."""
        while True:
            request = LLMRequest(prompt=self._prompts.build(question, language, retrieved), response_schema=schema)
            size = self._meter.measure(request) if self._meter else None
            if size is None or size.fits:
                return request, retrieved
            if len(retrieved) == 1:
                raise PromptTooLongError(
                    f"the question with only the best passage takes {size.prompt_tokens:,} tokens, and with "
                    f"{size.answer_reserve:,} kept for the answer that is more than the model's context of "
                    f"{size.context_tokens:,}; ask a shorter question, or start llama-server with a larger context (-c)")
            retrieved = retrieved[:-1]

    def ask(self, question: str) -> AnswerResult:
        start = self._clock()
        language = detect_language(question)
        retrieval = self._retriever.retrieve(question)
        retrieved = retrieval.chunks
        latency = dict(retrieval.latency_ms)
        common = {
            "question": question,
            "language": language,
            "prompt_version": self._prompts.version,
            "duplicates_dropped": retrieval.duplicates_dropped,
            "gate_score": retrieval.gate_score,
        }

        if retrieval.gate_score < self.threshold:
            latency["total"] = (self._clock() - start) * 1000.0
            return AnswerResult(
                answer=self._messages[language], insufficient=True, insufficient_reason=RETRIEVAL_GATE,
                missing_information=None, citations=(), dropped_markers=(), uncited_sentences=0,
                latency_ms=latency, llm=None, retrieved=retrieved, **common,
            )

        text_format = getattr(self._prompts, "answer_format", "json") == "text"
        count_start = self._clock()
        request, sent = self._fitting_request(question, language, retrieved, None if text_format else ANSWER_SCHEMA)
        generate_start = self._clock()
        if self._meter:
            latency["count_tokens"] = (generate_start - count_start) * 1000.0
        response = self._llm.generate(request)
        latency["generate"] = (self._clock() - generate_start) * 1000.0  # wall time: model + waits + failed attempts
        latency["retry_wait"] = response.retry_wait_ms  # backoff between attempts (RAG-003)
        latency["throttle_wait"] = response.throttle_wait_ms  # client-side per-minute throttle (RAG-003)
        data = parse_answer_text(response.text) if text_format else parse_answer_json(response.text)

        answer, citations, dropped = resolve_citations(data["answer"], data["cited_passages"], sent,
                                                       keep_code_indexes=self._file_numbers)
        missing = data["missing_information"].strip() or None
        insufficient = data["insufficient"]
        latency["total"] = (self._clock() - start) * 1000.0
        return AnswerResult(
            answer=self._messages[language] if insufficient else answer,
            insufficient=insufficient,
            insufficient_reason=LLM_LAYER if insufficient else None,
            missing_information=missing,
            citations=citations,  # when insufficient: related content only (D2)
            dropped_markers=dropped,
            uncited_sentences=0 if insufficient else count_uncited_sentences(answer, len(sent)),
            latency_ms=latency,
            llm=response,
            retrieved=sent,
            dropped_passages=retrieved[len(sent):],
            answer_cut=response.cut,
            uncertain_markers=uncertain_markers(citations, sent) if self._file_numbers else (),
            **common,
        )
