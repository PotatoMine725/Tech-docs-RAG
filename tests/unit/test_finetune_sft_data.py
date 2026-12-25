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


FACTS = [{"fact": "It formed in 1911 after a landslide.", "quote": "formed in 1911 after a landslide"},
         {"fact": "It is 505 metres deep.", "quote": "is 505 metres deep"}]
ANSWER = "The lake formed in 1911 after a landslide [1]. It is 505 metres deep [2]."


def _question(**changes) -> dict:
    return {"question": "How did the lake form and how deep is it?", "facts": FACTS, **changes}


def _case(kind="answerable", seed=0, **changes) -> dict:
    return data.make_case(7, _question(**changes), "en", "en", GOLDS, OTHERS, kind, random.Random(seed))


def _unshuffled() -> dict:
    return {**_case(), "passages": [vars(p) for p in [*GOLDS, *OTHERS[:3]]]}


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


@pytest.mark.parametrize(("text", "ok"), [
    ("Photosynthesis is a process used by plants.", True), ("Hai đường thẳng song song không cắt nhau.", True),
    ("John Doe (born 1970) is a footballer.", False), ("Nguyễn Văn A (sinh ngày 1 tháng 1) là ca sĩ.", False),
])
def test_study_topics(text, ok):
    assert data.is_study_topic(text) is ok


def test_good_question_passes():
    assert data.parse_question("```json\n" + json.dumps(_question()) + "\n```") == _question()
    assert data.question_problems(_question(), GOLDS, "en") == []


@pytest.mark.parametrize(("changes", "problem"), [
    ({"facts": FACTS[:1]}, "facts"),
    ({"facts": [FACTS[0], FACTS[0]]}, "passage_not_used"),
    ({"facts": [FACTS[0], {**FACTS[1], "quote": "is 999 metres deep"}]}, "quote_not_in_passages"),
    ({"question": "Hồ hình thành như thế nào và sâu bao nhiêu mét?"}, "language"),
    ({"question": "What does the passage say about the lake?"}, "question_mentions_context"),
])
def test_bad_question_is_dropped(changes, problem):
    assert problem in data.question_problems(_question(**changes), GOLDS, "en")


@pytest.mark.parametrize(("answer", "problem"), [
    ("The lake formed after a landslide.", "markers"),
    ("The lake formed after a landslide [6].", "markers"),
    ("The lake formed in 1911 after a landslide. It is 505 metres deep [1][2].", "uncited_sentence"),
    ("The lake formed in 1912 after a landslide [1].", "number_not_in_passages"),
    ("[[INSUFFICIENT]] The lake is 505 metres deep [1][2].", "sentinel"),
    ("The lake is deep [2]. " * 41, "too_long"),
])
def test_bad_answer_is_no_target(answer, problem):
    assert problem in data.answer_problems(answer, _unshuffled())


def test_a_revision_may_not_drop_text():
    assert data.revision_problems(ANSWER, "The lake formed in 1911 after a landslide [1].", _unshuffled()) == []
    assert data.revision_problems(ANSWER, ANSWER * 2, _unshuffled()) == ["shorter_than_draft"]


def test_revise_prompt_names_the_missing_fact_and_its_passage():
    case = _case()
    prompt = data.revise_prompt(case, "Draft text.", case["points"][1:])
    assert f"- It is 505 metres deep. [{case['points'][1]['passage']}]" in prompt
    assert "- It formed in 1911" not in prompt


@pytest.mark.parametrize(("note", "ok"), [
    (NOTE, True), ("", False), ("Two\nlines here.", False), ("Not in the documents [1].", False),
    ("Tài liệu không nói hồ sâu bao nhiêu.", False),
])
def test_refusal_note(note, ok):
    assert data.note_ok(note, "en") is ok


@pytest.mark.parametrize("text", [
    "no json", "{broken", '{"question": "q"}', '{"question": 1, "facts": []}', '{"question": "q", "facts": [{"fact": "f"}]}'])
def test_unusable_teacher_text(text):
    assert data.parse_question(text) is None


@pytest.mark.parametrize(("text", "verdict"), [("YES", True), ("**No**.", False), ("maybe", None)])
def test_verdict(text, verdict):
    assert data.parse_verdict(text) is verdict


@pytest.mark.parametrize("seed", range(5))
def test_points_follow_the_shuffled_passages(seed):
    case = _case(seed=seed)
    prompt = data.case_prompt(TEMPLATE, case)
    first, second = (point["passage"] for point in case["points"])
    assert f"[{first}] Lake — Lake > Origin\n" in prompt
    assert f"[{second}] Lake — Lake > Depth\n" in prompt
    assert case["n_passages"] == data.TOP_K
    assert json.loads(json.dumps(case)) == case  # stored on Drive between the stages


def test_refusal_sample_is_a_refusal_for_the_app_and_hides_the_golds():
    sample = data.make_sample(TEMPLATE, _case("insufficient"), f"{data.SENTINEL}\n{NOTE}", "refusal")
    assert "landslide" not in sample["prompt"]
    assert parse_answer_text(sample["completion"]) == {
        "insufficient": True, "answer": "", "cited_passages": [], "missing_information": NOTE}


def test_coverage_counts_facts_and_cases():
    cases = [{**_case(), "id": 1}, {**_case(), "id": 2}, {**_case("insufficient"), "id": 3}]
    before, after = {1: [True, False], 2: [True, True]}, {1: [True, True], 2: [False, True]}
    assert data.coverage(cases, before, after) == {
        "cases": 2, "facts": 4, "facts_before": 3, "facts_after": 3, "cases_better": 1, "cases_worse": 1}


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
    clean = data.make_sample(TEMPLATE, _case(), ANSWER, "kept")
    leaked = data.make_sample(TEMPLATE, _case(question="one two three four five six seven eight nine ten?"), ANSWER, "kept")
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
