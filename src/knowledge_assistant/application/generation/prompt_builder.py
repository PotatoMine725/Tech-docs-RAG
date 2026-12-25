"""Answer prompt (OD-10, generation-spec.md). The template is a versioned file (`config/prompts/<version>.md`); the
version string is the file name. Prompts are never inlined in code.

Placeholders are replaced by one regex pass (not `str.format`), so braces in passages or questions are copied unchanged.

Answer format: a template whose first line is `<!-- answer_format: text -->` asks for plain text with `[n]` markers and
the `[[INSUFFICIENT]]` sentinel (answer_v3, plan §6.2); that line is removed before the prompt is built. Without it the
format is `json` (ANSWER_SCHEMA, answer_v2 and earlier).
"""
import re
from pathlib import Path

from knowledge_assistant.application.citation.citations import neutralise_markers as without_markers
from knowledge_assistant.application.common.passage import passage_body
from knowledge_assistant.application.common.language import LANGUAGE_NAMES
from knowledge_assistant.core.models import HEADING_PATH_SEPARATOR, RetrievedChunk

PLACEHOLDERS = ("{answer_language}", "{passages}", "{question}")
ANSWER_FORMATS = ("json", "text")
_FORMAT_LINE = re.compile(r"\A<!--\s*answer_format:\s*(\w+)\s*-->[ \t]*\r?\n")
_PLACEHOLDER = re.compile(r"\{(answer_language|passages|question)\}")

# Gemini JSON mode schema (all keys required).
ANSWER_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "insufficient": {"type": "boolean"},
        "answer": {"type": "string"},
        "cited_passages": {"type": "array", "items": {"type": "integer"}},
        "missing_information": {"type": "string"},
    },
    "required": ["insufficient", "answer", "cited_passages", "missing_information"],
}


def split_format(template: str) -> tuple[str, str]:
    """(answer format, template without the format line)."""
    match = _FORMAT_LINE.match(template)
    if match is None:
        return "json", template
    answer_format = match.group(1).lower()
    if answer_format not in ANSWER_FORMATS:
        raise ValueError(f"unknown answer_format {answer_format!r}; use one of {ANSWER_FORMATS}")
    return answer_format, template[match.end():]


def load_template(prompts_dir: str | Path, version: str) -> str:
    template = (Path(prompts_dir) / f"{version}.md").read_text(encoding="utf-8")
    missing = [p for p in PLACEHOLDERS if p not in template]
    if missing:
        raise ValueError(f"prompt template {version} lacks {missing}")
    return template


def render_passage(number: int, hit: RetrievedChunk, neutralise_markers: bool = False) -> str:
    chunk = hit.chunk
    heading = HEADING_PATH_SEPARATOR.join(chunk.heading_path)
    text = f"{chunk.document_name} — {heading}\n{passage_body(chunk).strip()}"
    return f"[{number}] {without_markers(text) if neutralise_markers else text}"


def render_passages(
    retrieved: tuple[RetrievedChunk, ...] | list[RetrievedChunk], neutralise_markers: bool = False
) -> str:
    """Passages numbered 1..k in the given (rank) order, separated by a blank line."""
    return "\n\n".join(render_passage(number, hit, neutralise_markers) for number, hit in enumerate(retrieved, start=1))


def build_prompt(
    template: str, question: str, language: str, retrieved: tuple[RetrievedChunk, ...], neutralise_markers: bool = False
) -> str:
    """One pass over the template: inserted text is never scanned again, so a "{question}" inside a passage stays."""
    values = {
        "answer_language": LANGUAGE_NAMES[language],
        "passages": render_passages(retrieved, neutralise_markers),
        "question": question,
    }
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], template)


class PromptBuilder:
    """`neutralise_markers`: rewrite `[n]` in file names, headings and passages (upload projects, U2). Off by default:
    the corpora's prompts stay byte-identical."""

    def __init__(self, template: str, version: str, neutralise_markers: bool = False) -> None:
        self.answer_format, self.template = split_format(template)
        self.version = version
        self.neutralise_markers = neutralise_markers

    @classmethod
    def from_dir(cls, prompts_dir: str | Path, version: str, neutralise_markers: bool = False) -> "PromptBuilder":
        return cls(load_template(prompts_dir, version), version, neutralise_markers)

    def build(self, question: str, language: str, retrieved: tuple[RetrievedChunk, ...]) -> str:
        return build_prompt(self.template, question, language, retrieved, self.neutralise_markers)
