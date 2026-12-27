"""dev-v4: offline checks of the v4 builder, validator rules and review sheet, plus the committed files' consistency.

Corpus-2 converted text is git-ignored (ADR-0008), so quotes and absence terms are checked on real data by
scripts/evaluation/validate_questions_v4.py, not here.
"""
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    path = ROOT / "scripts" / "evaluation" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = _load("build_questions_v4")
validator = _load("validate_questions_v4")
sheet = _load("build_review_sheet_v4")

MISSING = {"topic": "Octal | literals", "zero_hit_terms": ["octal"], "closest_corpus_text": "hex and binary only"}


def _draft(**changes):
    draft = {
        "id": "Q4-DEV-001", "review_status": "draft", "split": "dev", "question_type": "one_part",
        "category": "B_en_on_en", "corpus": "corpus2", "language": "en", "question": "What does the cache do?",
        "answerable": True, "expected_answer": "It stores and clears.",
        "answer_points": [{"id": "P1", "text": "Stores.", "required": True}, {"id": "P2", "text": "Clears.", "required": True}],
        "expected_sources": [{"source_id": "C2-01", "heading_path": "Cache", "slot": "S1"}],
        "evidence": [{"source_id": "C2-01", "heading_path": "Cache", "supports": ["P1", "P2"], "quote": "stores and clears"}],
        "must_not_claim": ["It never clears."], "cognitive_level": "recall", "difficulty": "easy",
    }
    draft.update(changes)
    return draft


def _build(*drafts):
    return builder.build(list(drafts), {"C2-01": 2000})


def test_builder_links_the_missing_part_to_its_proof():
    records, proofs = _build(_draft(), _draft(id="Q4-DEV-002", question_type="partly_missing", missing_part=MISSING))
    assert records[0]["blueprint_id"] == "BP4-DEV-001" and records[0]["missing_part"] is None
    assert records[1]["answerable"] and records[1]["missing_part"]["absence_proof"] == "ABS4-001"
    assert proofs[0]["question"] == "Q4-DEV-002"
    assert [validator.schema_errors(r) for r in records] == [[], []]


@pytest.mark.parametrize("changes, message", [
    ({"id": "Q3-DEV-001"}, "ID does not match"),
    ({"question_type": "partly_missing"}, "missing_part must be set"),
    ({"missing_part": MISSING}, "missing_part must be set"),
    ({"answer_points": [{"id": "P1", "text": "Stores.", "required": True}]}, "1 required points"),
    ({"question_type": "other"}, "question_type"),
])
def test_schema_rejects(changes, message):
    [case], _ = _build(_draft(**changes))
    assert any(message in e for e in validator.schema_errors(case))


def test_a_term_found_in_the_corpus_breaks_the_absence_proof():
    records, proofs = _build(_draft(question_type="partly_missing", missing_part=MISSING))
    by_id = {p["id"]: p for p in proofs}
    assert validator.missing_part_errors(records, by_id, {"#04": ("hex", "hex")}) == []
    assert any("found in" in e for e in validator.missing_part_errors(records, by_id, {"#04": ("octal", "octal")}))


def test_a_section_is_expected_only_once():
    records, _ = _build(_draft(), _draft(id="Q4-DEV-002"))
    assert validator.section_errors(records[:1], []) == []
    assert validator.section_errors(records, [])
    assert validator.section_errors(records[:1], records[1:])


def test_review_table_keeps_the_owner_cell_and_escapes_pipes():
    records, proofs = _build(_draft(question_type="partly_missing", missing_part=MISSING))
    table = sheet.table(records, {p["id"]: p for p in proofs}, {"Q4-DEV-001": "change: a \\| b"})
    assert "Octal \\| literals" in table and "Must say it is not in the documents" in table
    assert sheet.previous_decisions(table) == {"Q4-DEV-001": "change: a \\| b"}


def test_review_table_shows_code_spans_literally():
    records, proofs = _build(_draft(question="Is `a < b` the same as a <T>?"))
    assert "Is `a < b` the same as a &lt;T>?" in sheet.table(records, {}, {})


def test_committed_questions_match_the_drafts_and_the_plan():
    chars = {d["id"]: d.get("chars") for d in json.loads(builder.v2.C2_MANIFEST.read_text(encoding="utf-8"))["documents"]}
    records, proofs = builder.build(builder.v3.load_drafts(builder.DRAFTS), chars)
    assert [json.loads(line) for line in builder.OUTPUT.read_text(encoding="utf-8").splitlines()] == records
    assert yaml.safe_load(builder.EVIDENCE_MAP.read_text(encoding="utf-8"))["absence_proofs"] == proofs
    assert validator.composition_errors(records) == []
    assert [e for r in records for e in validator.schema_errors(r) + validator.v1._ground_truth_errors(r)] == []
