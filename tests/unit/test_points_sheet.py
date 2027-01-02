"""Blind point grading: the sheet hides the arm, and the score follows the pre-registered definition of complete."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("points_sheet_under_test", ROOT / "scripts" / "evaluation" / "points_sheet.py")
sheet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sheet)


def _record(case, answer, *, refused=False, answerable=True, prompt="answer_v3"):
    points = [{"id": "P1", "text": "one", "required": True}, {"id": "P2", "text": "two", "required": True},
              {"id": "P3", "text": "extra", "required": False}] if answerable else []
    return {"case_id": case, "question": f"Question {case}?", "expected_answer": "one two", "answerable": answerable,
            "answer_points": points, "answer": answer, "insufficient": refused, "missing_information": None,
            "retrieved": [{"chunk_id": "c1", "source_id": "03", "heading_path": "H", "display_text": "text"}],
            "prompt_version": prompt}


def _items(a, b, topics=None, only=None):
    return sheet.build_items([({r["case_id"]: r for r in a}, {r["case_id"]: r for r in b})], topics or {}, 1, only)


def _grade(key, arm_grades):
    """Grades by case and arm, put into the sheet's random order."""
    return {i: [arm_grades[e["case"]][arms[0]] for arms in e["arms"]] for i, e in key.items()}


def test_the_page_does_not_name_the_arm_or_the_case():
    items, key = _items([_record("Q4-DEV-001", "A </script> text")], [_record("Q4-DEV-001", "B", prompt="answer_v6")])
    page = sheet.render(items, "x")
    assert "answer_v" not in page and "Q4-DEV-001?" in page  # only the question text itself
    assert set(items[0]) == {"id", "question", "expected", "answerable", "points", "missing", "passages", "answers"}
    assert all(set(a) == {"text", "refused"} for a in items[0]["answers"])
    assert page.count("</script>") == 2
    assert [p["id"] for p in items[0]["points"]] == ["P1", "P2"]


def test_identical_answers_are_graded_once_and_count_for_both_arms():
    items, key = _items([_record("C1", "same")], [_record("C1", "same")])
    assert len(items[0]["answers"]) == 1 and key["S01"]["arms"] == [["a", "b"]]
    result = sheet.score(key, {"S01": [{"P1": True, "P2": True, "false_claim": False}]})
    assert result["totals"]["a"] == result["totals"]["b"] and result["totals"]["a"]["complete"] == 1


def test_complete_needs_every_point_and_the_missing_part_named():
    _, key = _items([_record("C1", "a1"), _record("C2", "a2")], [_record("C1", "b1"), _record("C2", "b2")], {"C2": "topic"})
    yes = {"P1": True, "P2": True, "false_claim": False}
    grades = {"C1": {"a": {**yes, "P2": False}, "b": yes},
              "C2": {"a": {**yes, "missing_named": True}, "b": {**yes, "missing_named": False, "false_claim": True}}}
    result = sheet.score(key, _grade(key, grades))
    assert result["better"] == ["C1"] and result["worse"] == ["C2"] and result["incomplete_in_b"] == ["C2"]
    assert result["totals"]["a"]["points"] == 3 and result["totals"]["b"]["false_claim"] == 1


def test_refusals_are_never_complete_and_only_false_on_answerable_cases():
    a = [_record("C1", "no", refused=True), _record("C2", "no", refused=True, answerable=False)]
    b = [_record("C1", "yes"), _record("C2", "made up", answerable=False)]
    _, key = _items(a, b)
    yes = {"P1": True, "P2": True, "false_claim": False}
    grades = {"C1": {"a": yes, "b": yes}, "C2": {"a": {"false_claim": False}, "b": {"false_claim": True}}}
    totals = sheet.score(key, _grade(key, grades))["totals"]
    assert totals["a"]["false_refusal"] == 1 and totals["a"]["complete"] == 0
    assert totals["b"] == {"cases": 1, "complete": 1, "points": 2, "required": 2, "false_claim": 1, "false_refusal": 0}


def test_an_unfinished_sheet_and_unequal_runs_are_refused():
    _, key = _items([_record("C1", "a1")], [_record("C1", "b1")])
    with pytest.raises(SystemExit, match="not finished"):
        sheet.score(key, {"S01": [{"P1": True}]})
    with pytest.raises(SystemExit, match="different cases"):
        _items([_record("C1", "a1")], [_record("C2", "b1")])


def test_make_writes_a_sheet_once(tmp_path, monkeypatch, capsys):
    for run, text in (("ra", "one"), ("rb", "two")):
        (tmp_path / run).mkdir()
        record = {**_record("C1", text), "arm": "A", "mode": "full", "status": "ok"}
        (tmp_path / run / "records.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    original = sheet.load_records
    monkeypatch.setattr(sheet, "load_records", lambda run: original(run, tmp_path))
    args = ["make", "--pairs", "ra:rb", "--out", str(tmp_path / "out")]
    assert sheet.main(args) == 0 and "1 questions, 2 answers" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="already holds"):
        sheet.main(args)
