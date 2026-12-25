"""Fine-tuning data (docs/plans/finetune-gemma-colab-pilot.md): same prompt as the app, only valid samples kept."""
import ast
import json
import random

import pytest

from knowledge_assistant.application.generation.answer_question import parse_answer_text
from knowledge_assistant.application.generation.prompt_builder import PromptBuilder
from knowledge_assistant.core.models import DocumentChunk, RetrievedChunk
from scripts.finetune import build_notebook
from scripts.finetune import sft_data as data

TEMPLATE = (build_notebook.ROOT / "config" / "prompts" / "answer_v3.md").read_text(encoding="utf-8")
NOTE = "The documents do not say how the lake formed or how deep it is."
GOLDS = [data.Passage("Lake", "Lake > Origin", "The lake formed in 1911 after a landslide."),
         data.Passage("Lake", "Lake > Depth", "It is 505 metres deep.")]
OTHERS = [data.Passage("Lake", f"Lake > Other {n}", f"Unrelated fact {n}.") for n in range(5)]


def _reply(**changes) -> dict:
    return {"question": "How did the lake form and how deep is it?", "points": ["landslide", "505 m"],
            "answer": "The lake formed in 1911 after a landslide [1]. It is 505 metres deep [2].", **changes}


def _hit(passage: data.Passage, rank: int) -> RetrievedChunk:
    fields = {"chunk_id": f"c{rank}", "source_id": "01", "document_name": passage.document_name,
              "heading_path": tuple(passage.heading.split(" > ")), "display_text": passage.body,
              "embed_text": f"{passage.heading}\n\n{passage.body}"}
    return _build(RetrievedChunk, chunk=_build(DocumentChunk, **fields), score=1.0, rank=rank)


def _build(model, **fields):
    """An instance with the given fields; the prompt reads no other field, so they stay unset."""
    instance = object.__new__(model)
    for name, value in fields.items():
        object.__setattr__(instance, name, value)
    return instance


@pytest.mark.parametrize("language", ["en", "vi"])
def test_prompt_is_the_apps_prompt(language):
    question = "Why {passages}?"  # inserted text is never scanned again
    expected = PromptBuilder(TEMPLATE, "answer_v3").build(
        question, language, tuple(_hit(p, n) for n, p in enumerate(GOLDS, 1)))
    assert data.render_prompt(TEMPLATE, question, language, GOLDS) == expected


def test_split_article_keeps_sections_and_size_limits():
    text = "\n".join(["Intro sentence. " * 30, "History", "Old times. " * 100, "New times. " * 100,
                      "See also", "Link text. " * 50])
    passages = data.split_article("Lake", text)
    assert [p.heading for p in passages] == ["Lake", "Lake > History", "Lake > History"]
    assert all(data.MIN_PASSAGE_CHARS <= len(p.body) <= data.MAX_PASSAGE_CHARS for p in passages)


def test_good_teacher_reply_passes():
    assert data.parse_teacher("```json\n" + json.dumps(_reply()) + "\n```") == _reply()
    assert data.answer_problems(_reply(), GOLDS, "en") == []


@pytest.mark.parametrize(("changes", "problem"), [
    ({"points": ["one"]}, "points"),
    ({"question": "Hồ hình thành như thế nào và sâu bao nhiêu mét?"}, "language"),
    ({"question": "What does the passage say about the lake?"}, "question_mentions_context"),
    ({"answer": "The lake formed after a landslide [1]."}, "markers"),
    ({"answer": "The lake formed in 1911 after a landslide. It is 505 metres deep [1][2]."}, "uncited_sentence"),
    ({"answer": "The lake formed in 1912 after a landslide [1]. It is 505 metres deep [2]."}, "number_not_in_passages"),
    ({"answer": "[[INSUFFICIENT]] The lake is 505 metres deep [1][2]."}, "sentinel"),
])
def test_bad_teacher_reply_is_dropped(changes, problem):
    assert problem in data.answer_problems(_reply(**changes), GOLDS, "en")


@pytest.mark.parametrize(("note", "ok"), [
    (NOTE, True), ("", False), ("Two\nlines here.", False), ("Not in the documents [1].", False),
    ("Tài liệu không nói hồ sâu bao nhiêu.", False),
])
def test_refusal_note(note, ok):
    assert data.note_ok(note, "en") is ok


def test_teacher_json_without_a_missing_field_is_usable():
    """The real E4B reply shape of the first T4 run: fenced JSON with an empty "missing"."""
    reply = data.parse_teacher("```json\n" + json.dumps({**_reply(), "missing": ""}) + "\n```")
    assert data.answer_problems(reply, GOLDS, "en") == []


@pytest.mark.parametrize("text", ["no json", "{broken", '{"question": "q"}', '{"points": [], "question": 1}'])
def test_unusable_teacher_text(text):
    assert data.parse_teacher(text) is None


@pytest.mark.parametrize("seed", range(5))
def test_answerable_markers_follow_the_shuffled_passages(seed):
    sample = data.answerable_sample(TEMPLATE, _reply(), "en", GOLDS, OTHERS, random.Random(seed))
    first, second = data._MARKER.findall(sample["completion"])
    assert f"[{first}] Lake — Lake > Origin\n" in sample["prompt"]
    assert f"[{second}] Lake — Lake > Depth\n" in sample["prompt"]
    assert sample["n_passages"] == data.TOP_K


def test_insufficient_sample_is_a_refusal_for_the_app_and_hides_the_golds():
    sample = data.insufficient_sample(TEMPLATE, _reply(), NOTE, "en", OTHERS, "Lake")
    assert "landslide" not in sample["prompt"]
    assert parse_answer_text(sample["completion"]) == {
        "insufficient": True, "answer": "", "cited_passages": [], "missing_information": NOTE}


def test_split_by_document_shares_no_document():
    samples = [{"document": f"d{n % 10}"} for n in range(40)]
    train, val = data.split_by_document(samples, 0.1, 42)
    assert len(train) + len(val) == 40 and val
    assert not {s["document"] for s in train} & {s["document"] for s in val}


def test_format_metrics():
    answerable = {"kind": "answerable", "language": "en", "n_passages": 5}
    refusal = {**answerable, "kind": "insufficient"}
    metrics = data.format_metrics(
        [answerable, answerable, refusal, refusal],
        ["The lake is 505 metres deep [2].", "[[INSUFFICIENT]]\nNo depth.", "[[INSUFFICIENT]]\nNo depth.", "It is deep [9]."])
    assert metrics == {"answerable": 2, "false_refusals": 1, "answers_without_valid_marker": 0,
                       "answers_with_uncited_sentence": 0, "insufficient": 2, "refused_on_first_line": 1,
                       "answered_instead_of_refusing": 1, "wrong_language": 0}


def test_leakage_ignores_the_prompt_template():
    clean = data.answerable_sample(TEMPLATE, _reply(), "en", GOLDS, OTHERS, random.Random(0))
    leaked = data.answerable_sample(TEMPLATE, _reply(question="one two three four five six seven eight nine ten?"),
                                    "en", GOLDS, OTHERS, random.Random(0))
    references = {"q": "Zero one two three four five six seven eight nine ten.", "template copy": TEMPLATE}
    assert data.leaking_samples([clean, leaked], references, TEMPLATE) == [(1, "q")]


def test_notebook_is_in_sync_and_its_cells_parse():
    text = build_notebook.NOTEBOOK.read_text(encoding="utf-8")
    assert text == build_notebook.build(), "run scripts/finetune/build_notebook.py"
    for cell in json.loads(text)["cells"]:
        source = "".join(cell["source"])
        if cell["cell_type"] == "code" and not source.startswith("%%writefile"):
            ast.parse("\n".join(line for line in source.splitlines() if not line.startswith("%")))
        assert not cell.get("outputs")
