"""Expand the dev-v4 drafts into dev-v4.jsonl with the v1 record schema. Offline; v1-v3 files are not touched.

Input:  data/evaluation/questions/drafts-v4/*.yaml (hand-written, compact schema of drafts-v3 plus the two fields below).
Output: data/evaluation/questions/dev-v4.jsonl and evidence-map-v4.yaml (absence proofs ABS4-NNN).
Reuses build_questions_v2.expand and build_questions_v3.load_drafts (unchanged). v4 differences: blueprint_id BP4-*;
`question_type` (several_parts / one_part / partly_missing); `missing_part` for partly_missing questions: they are
answerable, but one part of the question is not in the documents, and its absence proof is linked from the record.
Run: .venv/Scripts/python.exe scripts/evaluation/build_questions_v4.py
"""
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_questions_v3 as v3  # noqa: E402  (v3 builder, reused read-only)

v2 = v3.v2
QUESTIONS = v2.QUESTIONS
DRAFTS = QUESTIONS / "drafts-v4"
OUTPUT = QUESTIONS / "dev-v4.jsonl"
EVIDENCE_MAP = QUESTIONS / "evidence-map-v4.yaml"


def expand(draft: dict, chars: dict, proof_id: str | None) -> dict:
    record = v2.expand(draft, chars, {})
    record["blueprint_id"] = draft["id"].replace("Q4-", "BP4-")
    record["status"] = v3.STATUS[draft.get("review_status") or "draft"]
    record["question_language"] = draft.get("question_language", draft["language"])
    record["question_type"] = draft["question_type"]
    missing = draft.get("missing_part")
    record["missing_part"] = {"topic": missing["topic"], "absence_proof": proof_id} if missing else None
    return record


def build(drafts: list[dict], chars: dict) -> tuple[list[dict], list[dict]]:
    """(records, absence proofs of the missing parts) for the drafts, in ID order."""
    records, proofs = [], []
    for draft in drafts:
        proof_id = None
        if draft.get("missing_part"):
            proof_id = f"ABS4-{len(proofs) + 1:03d}"
            proofs.append({"id": proof_id, "question": draft["id"], **draft["missing_part"]})
        records.append(expand(draft, chars, proof_id))
    return records, proofs


def main() -> int:
    chars = {d["id"]: d.get("chars") for d in json.loads(v2.C2_MANIFEST.read_text(encoding="utf-8"))["documents"]}
    drafts = v3.load_drafts(DRAFTS)
    if any(d["split"] != "dev" or not d["answerable"] for d in drafts):
        raise SystemExit("dev-v4 drafts must all be split: dev and answerable: true")
    records, proofs = build(drafts, chars)
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    print(f"{OUTPUT.name}: {len(records)} questions, {len(proofs)} with a part that is not in the documents")
    header = ("# dev-v4 absence proofs: why one part of each partly_missing question is not answered by the corpus.\n"
              "# Scope and method: as in evidence-map-v3.yaml (24 + 24 accepted documents, case-insensitive, with and\n"
              "# without diacritics); validate_questions_v4.py re-runs every zero_hit_terms search.\n")
    with EVIDENCE_MAP.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(header + yaml.safe_dump({"version": 4, "absence_proofs": proofs}, allow_unicode=True,
                                             sort_keys=False, width=120))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
