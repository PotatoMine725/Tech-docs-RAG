"""Answer check for upload projects (U2a part 2, ADR-0011 D12): one short model call after an answer that asks whether the
cited passages state exactly what was asked and what the answer claims. Off by default; nothing switches it on yet.

It only adds a verdict: an answer is never changed, hidden or turned into a refusal. Refusals and answers without a valid
source are not checked (None). A failed call, a cut reply or anything but YES or NO is `not_checked`, never a pass.
The wording is a versioned file, `config/prompts/<version>.md`.
"""
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from knowledge_assistant.application.generation.prompt_builder import defuse_marker_lines, marks_passages, render_passage
from knowledge_assistant.core.exceptions import GenerationError, LLMError
from knowledge_assistant.core.interfaces.llm import LLM, LLMRequest
from knowledge_assistant.core.models import AnswerResult, RetrievedChunk

SUPPORTED = "supported"  # the model said YES
DOUBTFUL = "doubtful"  # NO: shown with a warning
NOT_CHECKED = "not_checked"
MAX_OUTPUT_TOKENS = 16  # one word; a longer reply is unreadable anyway

_PLACEHOLDER = re.compile(r"\{(passages|question|answer)\}")
_ONE_WORD = re.compile(r"[\s*_\"'`]*(YES|NO)[\s*_\"'`.!]*", re.IGNORECASE)


@dataclass(frozen=True)
class AnswerVerdict:
    result: str  # SUPPORTED | DOUBTFUL | NOT_CHECKED
    reply: str | None  # the model's text; None when the call failed
    error: str | None
    latency_ms: float


def load_check_template(prompts_dir: str | Path, version: str) -> str:
    template = (Path(prompts_dir) / f"{version}.md").read_text(encoding="utf-8")
    if sorted(_PLACEHOLDER.findall(template)) != ["answer", "passages", "question"] or not marks_passages(template):
        raise ValueError(f"check template {version} needs {{passages}} between the marker lines, {{question}} and {{answer}}")
    return template


def parse_verdict(reply: str) -> str:
    word = _ONE_WORD.fullmatch(reply or "")
    return NOT_CHECKED if word is None else SUPPORTED if word.group(1).upper() == "YES" else DOUBTFUL


class AnswerCheck:
    def __init__(self, llm: LLM, template: str, version: str, clock: Callable[[], float] = time.perf_counter) -> None:
        self._llm, self._template, self.version, self._clock = llm, template, version, clock

    @classmethod
    def from_dir(cls, llm: LLM, prompts_dir: str | Path, version: str) -> "AnswerCheck":
        return cls(llm, load_check_template(prompts_dir, version), version)

    def prompt(self, question: str, answer: str, cited: list[tuple[int, RetrievedChunk]]) -> str:
        """`cited`: (number, passage) pairs. The numbers are those in the answer, so its markers keep their meaning."""
        values = {
            "passages": "\n\n".join(render_passage(number, hit, neutralise_markers=True, as_data=True)
                                    for number, hit in cited),
            "question": question,
            "answer": defuse_marker_lines(answer),
        }
        return _PLACEHOLDER.sub(lambda match: values[match.group(1)], self._template)

    def check(self, result: AnswerResult) -> AnswerVerdict | None:
        """The verdict on one answer; None when there is nothing to check."""
        if result.insufficient or not result.citations:
            return None
        return self.judge(result.question, result.answer,
                          [(n, result.retrieved[n - 1]) for n in sorted(c.marker for c in result.citations)])

    def judge(self, question: str, answer: str, cited: list[tuple[int, RetrievedChunk]]) -> AnswerVerdict:
        start = self._clock()
        try:
            response = self._llm.generate(LLMRequest(self.prompt(question, answer, cited), max_output_tokens=MAX_OUTPUT_TOKENS))
        except (LLMError, GenerationError) as error:
            return AnswerVerdict(NOT_CHECKED, None, f"{type(error).__name__}: {error}", (self._clock() - start) * 1000.0)
        verdict = NOT_CHECKED if response.cut else parse_verdict(response.text)
        return AnswerVerdict(verdict, response.text, None, (self._clock() - start) * 1000.0)
