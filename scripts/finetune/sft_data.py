"""Fine-tuning data for the local answer model (docs/plans/finetune-gemma-colab-pilot.md): offline, never used by the app.

Standard library only: `build_notebook.py` copies this file unchanged into the Colab notebook, where the app package is
not installed. `render_prompt` must give the same text as the app's `build_prompt`; tests/unit/test_finetune_sft_data.py
checks it.

How the samples are made (pilot 2; pilot 1 let the teacher write short answers, and the model learned to drop facts):
1. `split_article` cuts an article into passages the size of the app's chunks.
2. The teacher sees only the 1-2 "gold" passages and writes a multi-part question and its checklist of facts, each with a
   quote that must be found in the passage (`question_problems`).
3. `make_case` hides the golds among distractors. The untrained student answers with the app's prompt.
4. The teacher checks each fact. An answer that misses facts is completed, not rewritten ("fixed"). A complete answer
   is kept as it is ("kept"), so the model is only pushed where it is wrong.
5. Refusal cases leave the golds out, so the right reply is the `[[INSUFFICIENT]]` refusal.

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
# Pilot 1 was full of biographies and discographies; the app is for study material.
_NOT_STUDY = re.compile(
    r"\b(born|footballer|politician|actor|actress|singer|album|song by|film|television series|season|village|"
    r"sinh ngày|sinh năm|cầu thủ|ca sĩ|diễn viên|chính khách|bài hát|bộ phim|phim truyền hình|mùa giải|xã thuộc|làng)\b",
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


def is_study_topic(text: str) -> bool:
    """False for people, music, film, sports and villages, judged by the first 300 characters of the article."""
    return not _NOT_STUDY.search(text[:300])


# --- teacher ------------------------------------------------------------------------------------------------------

def question_prompt(golds: list[Passage], language: str) -> str:
    """Asks for a multi-part question with its checklist. Every fact carries a quote, so it can be checked without a model."""
    name = LANGUAGE_NAMES[language]
    both = " Use every passage." if len(golds) > 1 else ""
    return f"""You write exam questions for a study assistant that answers only from given passages.

PASSAGES:
{render_passages(golds)}

Write ONE question with 2 or 3 clearly separate parts (for example: what it is AND when it does not apply; the cause AND the fix; how A differs from B AND why).{both}
- Every part must be answerable from these passages.
- It must make sense to someone who cannot see the passages: name the subject, and never say "the passage" or "the text".
- Do not ask for everything about a topic ("tell me about", "what are the main events").
- "facts" lists exactly the facts a complete answer must state, one or two per part, 2 to 4 in total. Each has a "quote": 5 to 25 consecutive words copied exactly from a passage.
- Write the question and the facts in {name}. Quotes stay in the language of the passage.

Reply with one JSON object only:
{{"question": "...", "facts": [{{"fact": "...", "quote": "..."}}]}}"""


def answerable_prompt(question: str, passages: list[Passage]) -> str:
    """For a refusal case: can the passages answer the question at all?"""
    return (f"PASSAGES:\n{render_passages(passages)}\n\nQUESTION: {question}\n\nDo the PASSAGES contain the information "
            "needed to answer the QUESTION, fully or partly?\nReply with one word: YES or NO.")


def fact_prompt(question: str, answer: str, fact: str) -> str:
    return (f"QUESTION: {question}\n\nANSWER:\n{answer}\n\nFACT: {fact}\n\nDoes the ANSWER state this FACT completely, in "
            "any wording or language? If a part of the FACT is missing or different, reply NO.\nReply with one word: YES or NO.")


def support_prompt(answer: str, passages: list[Passage]) -> str:
    return (f"PASSAGES:\n{render_passages(passages)}\n\nANSWER:\n{answer}\n\nIs every statement of the ANSWER supported by "
            "the PASSAGES? If even one statement is not, reply NO.\nReply with one word: YES or NO.")


def revise_prompt(case: dict, draft: str, missing: list[dict]) -> str:
    name = LANGUAGE_NAMES[case["language"]]
    facts = "\n".join(f"- {point['fact']} [{point['passage']}]" for point in missing)
    return f"""PASSAGES:
{render_passages(case_passages(case))}

QUESTION: {case['question']}

DRAFT ANSWER:
{draft}

The DRAFT does not state these facts, which the QUESTION asks for (with their passage number):
{facts}

Rewrite the DRAFT so that it also states them.
- Keep every correct statement of the DRAFT, in the same words where possible. Remove only what the PASSAGES do not support.
- Every sentence ends with its passage number, such as [1] or [2][3].
- Plain text in {name}, at most {MAX_ANSWER_WORDS} words. No headings, no comments about the draft.
Reply with the new answer only."""


def note_prompt(question: str, language: str) -> str:
    """For a refusal sample: the line after the sentinel."""
    return (f"A student asked a question, but the documents do not contain the answer.\n\nQUESTION: {question}\n\n"
            f"Write one sentence in {LANGUAGE_NAMES[language]} telling the student which information the documents lack. "
            "Do not answer the question. Reply with that sentence only.")


def parse_question(text: str) -> dict | None:
    """{"question", "facts": [{"fact", "quote"}]}, or None when the reply is missing, malformed or incomplete."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("question"), str) or not data["question"].strip():
        return None
    facts = data.get("facts")
    if not isinstance(facts, list) or not facts:
        return None
    for fact in facts:
        if not isinstance(fact, dict) or not all(isinstance(fact.get(k), str) and fact[k].strip() for k in ("fact", "quote")):
            return None
    clean = lambda value: unicodedata.normalize("NFC", value).strip()
    return {"question": clean(data["question"]),
            "facts": [{"fact": clean(f["fact"]), "quote": clean(f["quote"])} for f in facts]}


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


def _plain(text: str) -> str:
    return " ".join(_WORD.findall(unicodedata.normalize("NFC", text).lower()))


def quote_source(quote: str, golds: list[Passage]) -> int | None:
    """Index of the gold passage that holds the quote (case and punctuation ignored)."""
    wanted = _plain(quote)
    return next((i for i, gold in enumerate(golds) if len(wanted.split()) >= 4 and wanted in _plain(gold.body)), None)


def question_problems(data: dict, golds: list[Passage], language: str) -> list[str]:
    """Why a question must be dropped; empty when it can be used."""
    problems = []
    sources = [quote_source(fact["quote"], golds) for fact in data["facts"]]
    if not 2 <= len(sources) <= 4:
        problems.append("facts")
    if None in sources:
        problems.append("quote_not_in_passages")
    elif set(sources) != set(range(len(golds))):
        problems.append("passage_not_used")
    if language_of(data["question"]) != language or language_of(" ".join(f["fact"] for f in data["facts"])) != language:
        problems.append("language")
    if _MENTIONS_CONTEXT.search(data["question"]):
        problems.append("question_mentions_context")
    return problems


def answer_problems(answer: str, case: dict) -> list[str]:
    """Why an answer must not become a training target: the answer_v3 rules that need no model."""
    markers = {int(n) for n in _MARKER.findall(answer)}
    problems = []
    if SENTINEL in answer:
        problems.append("sentinel")
    if not markers or not markers <= set(range(1, len(case["passages"]) + 1)):
        problems.append("markers")
    if answer.lstrip().startswith("["):
        problems.append("leading_marker")
    if uncited_sentences(answer):
        problems.append("uncited_sentence")
    if language_of(answer) != case["language"]:
        problems.append("language")
    if len(answer.split()) > MAX_ANSWER_WORDS:
        problems.append("too_long")
    if _numbers(answer) - _numbers(render_passages(case_passages(case))):
        problems.append("number_not_in_passages")
    return problems


def revision_problems(revised: str, draft: str, case: dict) -> list[str]:
    """Pilot 1 taught the model to drop facts, so a revision may not be shorter than its draft (10% slack)."""
    problems = answer_problems(revised, case)
    if len(revised.split()) < 0.9 * len(draft.split()):
        problems.append("shorter_than_draft")
    return problems


def note_ok(note: str, language: str) -> bool:
    """One short line in the right language, without markers or the sentinel."""
    return (0 < len(note.split()) <= 60 and "\n" not in note and SENTINEL not in note and not _MARKER.search(note)
            and language_of(note) == language)


# --- cases and samples ----------------------------------------------------------------------------------------------

def case_passages(case: dict) -> list[Passage]:
    return [Passage(**passage) for passage in case["passages"]]


def make_case(number: int, data: dict, language: str, passage_language: str, golds: list[Passage],
              distractors: list[Passage], kind: str, rng: random.Random) -> dict:
    """One question with the passages the student sees. "answerable": the golds at random ranks among the distractors.
    "insufficient": distractors only."""
    golds_shown = golds if kind == "answerable" else []
    passages = [*golds_shown, *distractors[:TOP_K - len(golds_shown)]]
    order = list(range(len(passages)))
    rng.shuffle(order)
    points = [{"fact": f["fact"], "passage": order.index(quote_source(f["quote"], golds)) + 1} for f in data["facts"]
              ] if golds_shown else []
    return {
        "id": number, "kind": kind, "language": language, "passage_language": passage_language,
        "document": golds[0].document_name, "question": data["question"], "points": points,
        "passages": [vars(passages[i]) for i in order], "n_passages": len(passages),
    }


def case_prompt(template: str, case: dict) -> str:
    return render_prompt(template, case["question"], case["language"], case_passages(case))


def make_sample(template: str, case: dict, completion: str, origin: str) -> dict:
    """`origin`: "fixed" (the student's answer missed facts), "kept" (its own complete answer) or "refusal"."""
    return {"id": case["id"], "origin": origin, "kind": case["kind"], "language": case["language"],
            "passage_language": case["passage_language"], "document": case["document"], "question": case["question"],
            "n_passages": case["n_passages"], "prompt": case_prompt(template, case), "completion": completion}


def coverage(cases: list[dict], before: dict, after: dict) -> dict:
    """Facts stated before and after training, over answerable cases. `before` / `after`: {case id: [True, False, ...]}."""
    answerable = [case for case in cases if case["kind"] == "answerable"]
    pairs = [(sum(before[case["id"]]), sum(after[case["id"]])) for case in answerable]
    return {
        "cases": len(pairs), "facts": sum(len(case["points"]) for case in answerable),
        "facts_before": sum(b for b, _ in pairs), "facts_after": sum(a for _, a in pairs),
        "cases_better": sum(1 for b, a in pairs if a > b), "cases_worse": sum(1 for b, a in pairs if a < b),
    }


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
