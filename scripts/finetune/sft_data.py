"""Fine-tuning data for the local answer model (docs/plans/finetune-gemma-colab-pilot.md): offline, never used by the app.

Standard library only: `build_notebook.py` copies this file unchanged into the Colab notebook, where the app package is
not installed. `render_prompt` must give the same text as the app's `build_prompt`; tests/unit/test_finetune_sft_data.py
checks it.

How one sample is made:
1. `split_article` cuts an article into passages the size of the app's chunks.
2. The teacher model sees only the 1-2 "gold" passages and writes a question, its answer points and a full answer.
3. `answer_problems` drops answers that break the answer_v3 rules (markers, language, length, invented numbers).
4. `answerable_sample` hides the gold passages among distractors and renumbers the markers. `insufficient_sample` leaves
   them out, so the right reply is the `[[INSUFFICIENT]]` refusal.

Leakage check against the frozen questions and corpus 1 (run it on the repo before any training that will be evaluated):

    python scripts/finetune/sft_data.py check-leakage train.jsonl
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

SENTINEL = "[[INSUFFICIENT]]"
LANGUAGE_NAMES = {"en": "English", "vi": "Vietnamese"}
TOP_K = 5  # passages per prompt, as in the app
MIN_PASSAGE_CHARS, MAX_PASSAGE_CHARS = 300, 1600  # the app's chunker A limit is 1600
MAX_ANSWER_WORDS = 200  # answer_v3 rule 6
OVERLAP_WORDS = 10  # a shared run of this many words counts as leakage

_FORMAT_LINE = re.compile(r"\A<!--.*?-->[ \t]*\r?\n")
_PLACEHOLDER = re.compile(r"\{(answer_language|passages|question)\}")
_MARKER = re.compile(r"\[(\d+)\]")
_SENTENCE_END = re.compile(r"[.!?]+(?:[ \t]*\[\d+\])*(?=\s|$)|\n+")
_WORD = re.compile(r"\w+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_VI_LETTER = re.compile("[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", re.IGNORECASE)
_MENTIONS_CONTEXT = re.compile(
    r"\b(passages?|the (?:text|context|article|excerpt)|đoạn văn|đoạn trích|văn bản trên|ngữ cảnh|bài viết)\b",
    re.IGNORECASE)
_SKIPPED_SECTIONS = {
    "see also", "references", "external links", "further reading", "notes", "bibliography", "sources", "gallery",
    "xem thêm", "tham khảo", "liên kết ngoài", "chú thích", "ghi chú", "đọc thêm", "nguồn", "thư mục", "hình ảnh",
}


@dataclass(frozen=True)
class Passage:
    document_name: str
    heading: str  # heading path, already joined with " > "
    body: str


# --- the app's prompt ---------------------------------------------------------------------------------------------

def render_passages(passages: list[Passage]) -> str:
    return "\n\n".join(f"[{n}] {p.document_name} — {p.heading}\n{p.body.strip()}" for n, p in enumerate(passages, 1))


def render_prompt(template: str, question: str, language: str, passages: list[Passage]) -> str:
    values = {"answer_language": LANGUAGE_NAMES[language], "passages": render_passages(passages), "question": question}
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], _FORMAT_LINE.sub("", template, count=1))


# --- articles -> passages -----------------------------------------------------------------------------------------

def split_article(title: str, text: str) -> list[Passage]:
    """Passages of MIN..MAX_PASSAGE_CHARS, never across sections. A short line without end punctuation is a heading."""
    sections: list[tuple[str, list[str]]] = [(title, [])]
    for line in unicodedata.normalize("NFC", text).splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) <= 60 and line[-1] not in ".!?:;,…\"')" and not line[0].islower():
            sections.append((f"{title} > {line}", []))
        else:
            sections[-1][1].append(line)
    passages = []
    for heading, paragraphs in sections:
        if heading.rsplit(" > ", 1)[-1].lower() in _SKIPPED_SECTIONS:
            continue
        body = ""
        for paragraph in [*paragraphs, None]:
            if paragraph is not None and len(body) + len(paragraph) + 2 <= MAX_PASSAGE_CHARS:
                body = f"{body}\n\n{paragraph}" if body else paragraph
                continue
            if MIN_PASSAGE_CHARS <= len(body) <= MAX_PASSAGE_CHARS:
                passages.append(Passage(title, heading, body))
            body = paragraph or ""
    return passages


# --- teacher ------------------------------------------------------------------------------------------------------

def teacher_prompt(golds: list[Passage], question_language: str) -> str:
    language = LANGUAGE_NAMES[question_language]
    return f"""You write training data for a study assistant that answers only from given passages.

PASSAGES:
{render_passages(golds)}

Write ONE question a student could ask, answerable from these passages alone, and its complete answer.
- The question needs 2 to 4 separate facts (for example: what and why, a list, a comparison, a cause and its effect){", using every passage" if len(golds) > 1 else ""}. It must make sense to someone who cannot see the passages: name the subject, and never say "the passage" or "the text".
- The answer states EVERY fact the question asks for and nothing else, uses only the passages, and is at most 120 words of plain text.
- Every sentence of the answer ends with the number of its passage, like this: "Water boils at a lower temperature at altitude [1]."
- Write question, points and answer in {language}, whatever the language of the passages.

Reply with one JSON object only:
{{"question": "...", "points": ["fact 1", "fact 2"], "answer": "..."}}"""


def note_prompt(question: str, language: str) -> str:
    """For a refusal sample: the line after the sentinel. A separate call, because the teacher left a "missing" field in
    its JSON empty (first T4 run, 2026-12-25: 1218 of about 1230 replies)."""
    return (f"A student asked a question, but the documents do not contain the answer.\n\nQUESTION: {question}\n\n"
            f"Write one sentence in {LANGUAGE_NAMES[language]} telling the student which information the documents lack. "
            "Do not answer the question. Reply with that sentence only.")


def verifier_prompt(question: str, passages: list[Passage], answer: str | None) -> str:
    """With an answer: is it fully supported and complete? Without: can the passages answer the question at all?"""
    if answer is None:
        task = "Do the PASSAGES contain the information needed to answer the QUESTION, fully or partly?"
    else:
        task = (f"ANSWER:\n{answer}\n\nIs every statement of the ANSWER supported by the passage it cites, AND does the "
                "ANSWER cover everything the QUESTION asks for?")
    return f"PASSAGES:\n{render_passages(passages)}\n\nQUESTION: {question}\n\n{task}\nReply with one word: YES or NO."


def parse_teacher(text: str) -> dict | None:
    """The teacher's JSON object, or None when it is missing, malformed or incomplete."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("points"), list):
        return None
    for key in ("question", "answer"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            return None
        data[key] = unicodedata.normalize("NFC", data[key]).strip()
    return data


def parse_verdict(text: str) -> bool | None:
    match = re.search(r"\b(YES|NO)\b", text.upper())
    return None if match is None else match.group(1) == "YES"


# --- deterministic checks -----------------------------------------------------------------------------------------

def language_of(text: str) -> str | None:
    """"vi" / "en" by the share of words with a Vietnamese letter; None when unclear (names and terms may mix)."""
    words = _WORD.findall(unicodedata.normalize("NFC", text))
    if not words:
        return None
    share = sum(1 for word in words if _VI_LETTER.search(word)) / len(words)
    return "vi" if share >= 0.3 else "en" if share <= 0.15 else None


def uncited_sentences(answer: str) -> int:
    """Sentences of 5+ words without a marker: the rule of the app's `count_uncited_sentences`, minus code handling."""
    sentences, start = [], 0
    for match in _SENTENCE_END.finditer(answer):
        sentences.append(answer[start:match.end()])
        start = match.end()
    sentences.append(answer[start:])
    return sum(1 for s in sentences if not _MARKER.search(s) and len(_WORD.findall(s)) >= 5)


def _numbers(text: str) -> set[str]:
    return {re.sub(r"[.,]", "", n) for n in _NUMBER.findall(_MARKER.sub(" ", text))}


def answer_problems(data: dict, golds: list[Passage], question_language: str) -> list[str]:
    """Why a teacher reply must be dropped; empty when it can be used."""
    question, answer = data["question"], data["answer"]
    markers = {int(n) for n in _MARKER.findall(answer)}
    problems = []
    if not 2 <= len(data["points"]) <= 5:
        problems.append("points")
    if any(language_of(data[key]) != question_language for key in ("question", "answer")):
        problems.append("language")
    if _MENTIONS_CONTEXT.search(question):
        problems.append("question_mentions_context")
    if SENTINEL in answer:
        problems.append("sentinel")
    if markers != set(range(1, len(golds) + 1)):
        problems.append("markers")
    if uncited_sentences(answer):
        problems.append("uncited_sentence")
    if len(answer.split()) > MAX_ANSWER_WORDS:
        problems.append("too_long")
    if _numbers(answer) - _numbers(render_passages(golds)):
        problems.append("number_not_in_passages")
    return problems


def note_ok(note: str, language: str) -> bool:
    """One short line in the right language, without markers or the sentinel."""
    return (0 < len(note.split()) <= 60 and "\n" not in note and SENTINEL not in note and not _MARKER.search(note)
            and language_of(note) == language)


# --- samples ------------------------------------------------------------------------------------------------------

def _sample(kind: str, template: str, data: dict, language: str, passages: list[Passage], completion: str) -> dict:
    return {
        "kind": kind, "language": language, "document": passages[0].document_name if passages else "",
        "question": data["question"], "n_passages": len(passages),
        "prompt": render_prompt(template, data["question"], language, passages), "completion": completion,
    }


def answerable_sample(template: str, data: dict, language: str, golds: list[Passage], distractors: list[Passage],
                      rng: random.Random) -> dict:
    """The golds at random ranks among the distractors, with the answer's markers renumbered to those ranks."""
    passages = [*golds, *distractors[:TOP_K - len(golds)]]
    order = list(range(len(passages)))
    rng.shuffle(order)
    rank = {original + 1: position + 1 for position, original in enumerate(order)}
    completion = _MARKER.sub(lambda m: f"[{rank[int(m.group(1))]}]", data["answer"])
    sample = _sample("answerable", template, data, language, [passages[i] for i in order], completion)
    return {**sample, "document": golds[0].document_name}


def insufficient_sample(template: str, data: dict, note: str, language: str, distractors: list[Passage],
                        document: str) -> dict:
    completion = f"{SENTINEL}\n{note}"
    sample = _sample("insufficient", template, data, language, distractors[:TOP_K], completion)
    return {**sample, "document": document}


def split_by_document(samples: list[dict], val_share: float, seed: int) -> tuple[list[dict], list[dict]]:
    """(train, validation) with no document in both."""
    documents = sorted({s["document"] for s in samples})
    random.Random(seed).shuffle(documents)
    held_out = set(documents[:max(1, round(len(documents) * val_share))])
    return [s for s in samples if s["document"] not in held_out], [s for s in samples if s["document"] in held_out]


def format_metrics(samples: list[dict], replies: list[str]) -> dict:
    """Automatic format checks of replies to `samples`. They say nothing about whether an answer is correct."""
    answerable = [(s, r) for s, r in zip(samples, replies, strict=True) if s["kind"] == "answerable"]
    unanswerable = [(s, r) for s, r in zip(samples, replies, strict=True) if s["kind"] == "insufficient"]
    answered = [(s, r) for s, r in answerable if SENTINEL not in r]
    return {
        "answerable": len(answerable),
        "false_refusals": len(answerable) - len(answered),
        "answers_without_valid_marker": sum(
            1 for s, r in answered if not any(1 <= int(n) <= s["n_passages"] for n in _MARKER.findall(r))),
        "answers_with_uncited_sentence": sum(1 for _, r in answered if uncited_sentences(r)),
        "insufficient": len(unanswerable),
        "refused_on_first_line": sum(1 for _, r in unanswerable if r.strip().startswith(SENTINEL)),
        "answered_instead_of_refusing": sum(1 for _, r in unanswerable if SENTINEL not in r),
        "wrong_language": sum(1 for s, r in zip(samples, replies, strict=True)
                              if language_of(r.replace(SENTINEL, "")) not in (s["language"], None)),
    }


# --- leakage ------------------------------------------------------------------------------------------------------

def word_runs(text: str, size: int = OVERLAP_WORDS) -> set[tuple[str, ...]]:
    words = [w.lower() for w in _WORD.findall(unicodedata.normalize("NFC", text))]
    return {tuple(words[i:i + size]) for i in range(len(words) - size + 1)}


def leaking_samples(samples: list[dict], references: dict[str, str], template: str) -> list[tuple[int, str]]:
    """(sample index, reference name) for every sample that shares a word run with a reference text. Runs of the
    prompt template itself do not count."""
    ignored = word_runs(template)
    runs = {name: word_runs(text) - ignored for name, text in references.items()}
    found = []
    for index, sample in enumerate(samples):
        own = word_runs(sample["prompt"]) | word_runs(sample["completion"])
        found.extend((index, name) for name, reference in runs.items() if own & reference)
    return found


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check-leakage", help="exit 1 if a sample overlaps the frozen questions or a corpus")
    check.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[2]
    references = {}
    for path in sorted((root / "data" / "evaluation" / "questions").glob("*.jsonl")):
        for case in _read_jsonl(path):
            references[f"{path.name}:{case['id']}"] = f"{case['question']}\n{case.get('expected_answer') or ''}"
    # corpus2/converted/ exists only on the owner's machine (git-ignored, ADR-0008)
    for folder in ("corpus/sources", "corpus2/converted"):
        for path in sorted((root / folder).rglob("*.md")):
            references[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    if not (root / "corpus2" / "converted").is_dir():
        print("NOTE: corpus2/converted/ is not here, so corpus 2 text was NOT checked.")
    template = (root / "config" / "prompts" / "answer_v3.md").read_text(encoding="utf-8")
    samples = [sample for path in args.files for sample in _read_jsonl(path)]
    found = leaking_samples(samples, references, template)
    for index, name in found:
        print(f"LEAK sample {index} ({samples[index]['document']}): {name}")
    print(f"{len(samples)} samples, {len(references)} references, {len({i for i, _ in found})} leaking samples")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
