"""Validate dev-v4.jsonl (30 dev questions) against corpus 1 and corpus 2, offline.

Reuses the v3 checks (unchanged): accepted sources only, heading paths in the inventory, quotes found in their section,
zero-hit absence terms with and without diacritics, word overlap with older questions. v4 rules:
- IDs Q4-DEV-NNN, all answerable; 12 several_parts, 12 one_part, 6 partly_missing, each half en and half vi;
- several_parts and one_part have 2-4 required points; partly_missing has at least 1 and a proven missing part;
- no case expects a section that an eval case or an earlier dev case expects, or that another dev-v4 case expects;
- at most MAX_PER_DOCUMENT cases per document.
Run: .venv/Scripts/python.exe scripts/evaluation/validate_questions_v4.py [--c2-converted DIR]
     (DIR defaults to corpus2/converted, or env KA_C2_CONVERTED; converted text is git-ignored, ADR-0008)
Exit 1 on any error.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_questions_v3 as v3  # noqa: E402  (v3 validator, reused read-only)

v1, v2 = v3.v1, v3.v2
QUESTIONS = v3.QUESTIONS
DEV_FILE = QUESTIONS / "dev-v4.jsonl"
EVIDENCE_MAP = QUESTIONS / "evidence-map-v4.yaml"
OTHER_FILES = v3.OTHER_FILES + (v3.DEV_FILE,)
ID_PATTERN = re.compile(r"Q4-DEV-\d{3}")
MAX_PER_DOCUMENT = 5  # v3 allowed 2; few corpus-2 sections are still unused by the eval sets
COMPOSITION = Counter({(kind, language): count for kind, count in
                       (("several_parts", 6), ("one_part", 6), ("partly_missing", 3)) for language in ("en", "vi")})
CORPORA = {"corpus1": 20, "corpus2": 10}


def schema_errors(case: dict) -> list[str]:
    cid = case.get("id", "?")
    saved = v2.ID_PATTERN
    v2.ID_PATTERN = {**saved, "dev": ID_PATTERN}  # v2 schema rules with the v4 ID pattern
    try:
        errors = v2._schema_errors(case, "dev")
    finally:
        v2.ID_PATTERN = saved
    if errors:
        return errors
    if not case["blueprint_id"].startswith("BP4-"):
        errors.append(f"{cid}: blueprint_id {case['blueprint_id']!r}")
    if not case["answerable"]:
        errors.append(f"{cid}: dev-v4 cases are answerable")
    if case.get("question_language") != case["language"]:
        errors.append(f"{cid}: question_language differs from language")
    kind = case.get("question_type")
    if kind not in {k for k, _ in COMPOSITION}:
        return errors + [f"{cid}: question_type {kind!r}"]
    partly = kind == "partly_missing"
    if partly != bool(case.get("missing_part")):
        errors.append(f"{cid}: missing_part must be set for partly_missing questions only")
    required = sum(p["required"] for p in case["answer_points"])
    if not (1 if partly else 2) <= required <= 4:
        errors.append(f"{cid}: {required} required points for a {kind} question")
    return errors


def missing_part_errors(cases: list[dict], proofs: dict, corpus: dict) -> list[str]:
    """The v3 absence rules, applied to the missing part of each partly_missing question."""
    as_absent = [{"id": c["id"], "answerable": False, "absence_proof": c["missing_part"]["absence_proof"]}
                 for c in cases if c.get("missing_part")]
    return v3.absence_errors(as_absent, proofs, corpus)


def section_errors(cases: list[dict], older_cases: list[dict]) -> list[str]:
    errors = [e.replace("which an eval case expects", "which an older case expects")
              for e in v3.overlap_errors(cases, older_cases)]
    uses = Counter((s["source_id"], s["heading_path"]) for c in cases for s in c["expected_sources"])
    return errors + [f"section #{doc} {path!r} is expected by {n} dev-v4 cases" for (doc, path), n in uses.items() if n > 1]


def composition_errors(cases: list[dict]) -> list[str]:
    errors = []
    actual = Counter((c["question_type"], c["language"]) for c in cases)
    if actual != COMPOSITION:
        errors.append(f"composition: missing {dict(COMPOSITION - actual)}, extra {dict(actual - COMPOSITION)}")
    corpora = dict(Counter(c["corpus"] for c in cases))
    if corpora != CORPORA:
        errors.append(f"corpora {corpora}, planned {CORPORA}")
    per_doc = Counter(doc for c in cases for doc in {s["source_id"] for s in c["expected_sources"]})
    return errors + [f"document #{d} is expected by {n} cases (at most {MAX_PER_DOCUMENT})"
                     for d, n in sorted(per_doc.items()) if n > MAX_PER_DOCUMENT]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--c2-converted", type=Path,
                        default=Path(os.environ.get("KA_C2_CONVERTED", v3.PROJECT_ROOT / "corpus2" / "converted")))
    args = parser.parse_args(argv)
    cases = v1.read_jsonl(DEV_FILE)
    c1, c2 = v1.load_corpus(), v3.load_corpus2(args.c2_converted)
    proofs = {p["id"]: p for p in yaml.safe_load(EVIDENCE_MAP.read_text(encoding="utf-8"))["absence_proofs"]}
    texts = {**{f"#{k}": t for k, t in v2._corpus1_texts(c1[0]).items()}, **{f"#{k}": t for k, t in c2[2].items()}}
    corpus = {doc: (v3.nfc(text).lower(), v3.fold(text)) for doc, text in texts.items()}
    older = [c for f in OTHER_FILES for c in v1.read_jsonl(f)]

    ids = [c.get("id") for c in cases]
    errors = [f"duplicate ID {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    valid = []
    for case in cases:
        schema = schema_errors(case)
        errors += schema
        if not schema:
            valid.append(case)
            errors += v1._ground_truth_errors(case) + v3.corpus_errors(case, c1, c2)
    errors += missing_part_errors(valid, proofs, corpus) + section_errors(valid, older) + composition_errors(valid)
    errors += v2._conversion_errors(c2[2])
    closest = v3.closest_questions(valid, older)
    errors += [f"{cid}: word overlap {score} with {oid} (limit {v3.PARAPHRASE_LIMIT})"
               for cid, oid, score in closest if score >= v3.PARAPHRASE_LIMIT]

    print(json.dumps({"cases": len(cases), "required_points": sum(p["required"] for c in valid for p in c["answer_points"]),
                      "quotes": sum(len(c["evidence"]) for c in valid), "documents_scanned": len(corpus),
                      "absence_terms": sum(len(p["zero_hit_terms"]) for p in proofs.values())}))
    print("closest older question (Jaccard word overlap), top 5:")
    for cid, oid, score in sorted(closest, key=lambda row: -row[2])[:5]:
        print(f"  {cid} ~ {oid}: {score}")
    for cid, _, _, labelled, detected in v3.language_check(valid):
        if detected != labelled:
            print(f"language check: {cid} labelled={labelled} detected={detected}")
    for error in errors:
        print(f"ERROR {error}")
    print("OK" if not errors else f"{len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
