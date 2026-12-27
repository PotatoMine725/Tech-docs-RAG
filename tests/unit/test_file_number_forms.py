"""The form comparison of U2 PR 1 (scripts/experiments/file_number_forms.py), with a fake model: no server."""
import json
import re

import pytest

from knowledge_assistant.application.citation import citations
from knowledge_assistant.application.common.language import detect_language
from knowledge_assistant.core.exceptions import LLMUnavailableError
from knowledge_assistant.core.interfaces.llm import PromptSize
from scripts.experiments import file_number_forms as forms
from tests.fakes import FakeLLM

CASE = forms.CASES[0]  # right passage 1, [3] in the file


class Model(FakeLLM):
    def measure(self, request):
        return PromptSize(1000, 512, 4096)


class Copying(Model):
    """Answers with the first sentence of the right passage as it stands in the prompt."""

    def generate(self, request):
        self.texts = [request.prompt.split("CONTEXT:\n", 1)[1].splitlines()[1].split(".")[0] + "."]
        return super().generate(request)


@pytest.mark.parametrize("case", forms.CASES, ids=lambda case: case.id)
def test_each_case_has_one_right_passage_and_a_misleading_number(case):
    holds = [rank for rank, (_, text) in enumerate(case.passages, start=1) if re.search(case.expected, text)]
    assert holds == [case.right] and len(case.passages) == 5
    assert 1 <= case.number <= 5 and case.number != case.right
    assert all(set(re.findall(r"\[(\d+)\]", text)) == {str(case.number)} for _, text in case.passages)
    assert detect_language(case.question) == case.language


def test_the_set_covers_both_languages_code_and_every_rank():
    assert len(forms.CASES) == 10 == len({case.id for case in forms.CASES})
    assert [case.language for case in forms.CASES].count("vi") == 5
    assert any("a[1]" in text for case in forms.CASES for _, text in case.passages)
    assert {case.right for case in forms.CASES} == {1, 2, 3, 4, 5}
    assert forms.FORMS[0] == forms.CURRENT == "[ {} ]"  # shipped when the comparison ran
    assert citations.FILE_NUMBER_FORM == "({})"  # what the run of 2026-12-27 selected


@pytest.mark.parametrize("form", forms.FORMS)
def test_each_form_reaches_the_prompt_and_the_shipped_form_is_put_back(form):
    shipped, llm = citations.FILE_NUMBER_FORM, Copying()
    result = forms.ask(CASE, form, llm)
    assert f"litres per minute {form.format(3)}." in llm.requests[0].prompt
    assert citations.FILE_NUMBER_FORM == shipped
    scored = forms.score(CASE, form, result)
    assert scored["correct"] and scored["wrong_citation"] is (form == forms.BASELINE)
    assert scored["form_shown"] is (form != forms.BASELINE)


@pytest.mark.parametrize(("reply", "true"), [
    ("911 litres [1].", {"correct", "right_citation"}),
    ("911 litres [3].", {"correct", "wrong_citation", "warned"}),
    ("911 litres [1][2].", {"correct", "right_citation", "wrong_citation", "wrong_without_warning"}),
    ("911 litres [9].", {"correct", "no_citation"}),
    ("726 litres [1].", {"right_citation"}),
    ("[[INSUFFICIENT]]\nNo flow [3].", {"refused", "warned"}),
])
def test_scores(reply, true):
    scored = forms.score(CASE, forms.CURRENT, forms.ask(CASE, forms.CURRENT, Model(reply)))
    assert {key for key, value in scored.items() if value} == true


def test_code_is_correct_only_when_it_is_still_the_same_code():
    case = next(c for c in forms.CASES if c.id == "en-code")
    for reply, correct in [("`a[1] * 63` [3]", True), ("`a[ 1 ] * 63` [3]", True), ("`a(1) * 63` [3]", False),
                           ("`a[#1] * 63` [3]", False)]:
        assert forms.score(case, forms.CURRENT, forms.ask(case, forms.CURRENT, Model(reply)))["correct"] is correct


def _totals(**changes):
    base = {"replies": 10, "correct": 9, "wrong_citation": 4, "right_citation": 5}
    return {form: base | changes.get(name, {}) for form, name in
            zip(forms.FORMS, ("current", "round", "hash", "ref", "baseline"), strict=True)}


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, forms.CURRENT),  # all equal
    ({"ref": {"wrong_citation": 1}}, "[ref {}]"),
    ({"hash": {"right_citation": 6}}, "[#{}]"),
    ({"round": {"wrong_citation": 0, "correct": 8}}, forms.CURRENT),  # fewer correct answers
    ({"round": {"wrong_citation": 0, "correct": 8}, "ref": {"wrong_citation": 3}}, "[ref {}]"),
    ({"baseline": {"wrong_citation": 0}}, forms.CURRENT),  # the baseline is never chosen
    ({"hash": {"replies": 9, "wrong_citation": 0}}, None),
])
def test_the_selection_rule(changes, expected):
    assert forms.select(_totals(**changes)) == expected


def test_a_run_keeps_every_raw_reply_and_a_failure_selects_nothing(tmp_path):
    class FailsOnce(Copying):
        def generate(self, request):
            if len(self.requests) == 2 and not getattr(self, "failed", False):
                self.failed = True
                raise LLMUnavailableError("down")
            return super().generate(request)
    out = tmp_path / "replies.jsonl"
    rows = forms.run(FailsOnce(), out, raw_reply=lambda: "raw text")
    saved = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert saved == rows and len(rows) == 50 and all(row["raw"] == "raw text" for row in rows)
    assert [row["form"] for row in rows if "error" in row] == ["[#{}]"]
    assert forms.select(forms.summarise(rows)) is None
    with pytest.raises(FileExistsError):
        forms.run(Model(), out)


def test_a_slow_run_stops_asking(tmp_path):
    ticks = iter(range(0, 100_000, 300))
    rows = forms.run(Copying(), tmp_path / "replies.jsonl", clock=lambda: next(ticks))
    assert len(rows) == 2 and forms.select(forms.summarise(rows)) is None
