"""Refresh the case table of the dev-v4 owner review sheet from dev-v4.jsonl.

Rewrites only the text between the `<!-- CASES START -->` and `<!-- CASES END -->` markers of
docs/reviews/evaluation/dev-v4-review.md and keeps the owner's "owner: ok / change" cell of each row (by question ID).
Run: .venv/Scripts/python.exe scripts/evaluation/build_review_sheet_v4.py
"""
import json
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_review_sheet_v3 as v3  # noqa: E402  (v3 helpers, reused read-only)

SHEET = v3.v1.PROJECT_ROOT / "docs" / "reviews" / "evaluation" / "dev-v4-review.md"
ROW_ID = re.compile(r"^\| (Q4-DEV-\d{3}) \|")
KINDS = {"several_parts": "several parts", "one_part": "one part", "partly_missing": "partly missing"}
HEAD = ("| ID | Type · lang · difficulty | Question | Required points | Source · heading path | Evidence quote(s) "
        "| owner: ok / change |\n|---|---|---|---|---|---|---|\n")


def previous_decisions(text: str) -> dict:
    decisions = {}
    for line in text.splitlines():
        match = ROW_ID.match(line)
        if match:
            decisions[match.group(1)] = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]][-1]
    return decisions


def _unescape_code(row: str) -> str:
    """Code spans show `<` literally, so the escape that v3._one_line adds must not stay inside them."""
    return re.sub(r"`[^`]*`", lambda span: span.group().replace("&lt;", "<"), row)


def _points(case: dict, proofs: dict) -> str:
    cells = [v3._one_line(f"{p['id']}. {p['text']}") for p in case["answer_points"] if p["required"]]
    if case["missing_part"]:
        proof = proofs[case["missing_part"]["absence_proof"]]
        terms = ", ".join(f"`{t}`" for t in proof["zero_hit_terms"])
        cells.append(f"**Must say it is not in the documents:** {v3._one_line(proof['topic'])} (zero hits: {terms})")
    return "<br>".join(cells)


def table(cases: list[dict], proofs: dict, decisions: dict) -> str:
    rows = [f"| {c['id']} | {KINDS[c['question_type']]} · {c['language']} · {c['difficulty']} | {v3._one_line(c['question'])} | "
            f"{_points(c, proofs)} | {v3._source(c)} | {v3._evidence(c, proofs)} | {decisions.get(c['id']) or v3.EMPTY} |"
            for c in cases]
    return HEAD + "\n".join(map(_unescape_code, rows)) + "\n"


def main() -> int:
    lines = (v3.QUESTIONS / "dev-v4.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    evidence_map = yaml.safe_load((v3.QUESTIONS / "evidence-map-v4.yaml").read_text(encoding="utf-8"))
    proofs = {p["id"]: p for p in evidence_map["absence_proofs"]}
    text = SHEET.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(v3.START) + ".*?" + re.escape(v3.END), re.DOTALL)
    if not pattern.search(text):
        raise SystemExit(f"markers not found in {SHEET}")
    new = pattern.sub(lambda _: f"{v3.START}\n{table(cases, proofs, previous_decisions(text))}{v3.END}", text)
    with SHEET.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(new)
    print(f"refreshed {SHEET.name}: {len(cases)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
