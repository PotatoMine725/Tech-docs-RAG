"""Blind grading of two prompts, point by point (docs/plans/answer-v6-dev-check.md § Grading).

    python scripts/evaluation/points_sheet.py make --pairs RUN_A:RUN_B [RUN_A:RUN_B ...] [--cases ID,ID] [--seed 42] [--force]
    python scripts/evaluation/points_sheet.py score --grades grades.json

`make` reads the latest records of each pair and writes, to the git-ignored folder validation/evaluation/points-sheet/
(the answers can hold corpus-2 text, ADR-0008):
- grade.html: one self-contained page, opened from disk. Each question shows its one or two answers in random order; the
  arm is not in the file. Identical answers are shown once. Grades are kept in the browser and saved as grades.json;
- key.json: which arm(s) each answer belongs to. Do not open it before grading.
`--cases` limits the sheet (for example to the older dev cases whose judge labels differ).
`score` refuses an unfinished sheet, then prints the counts per arm and the better / worse cases. It decides nothing.

Complete = answered, every required point stated, and the missing part (partly_missing questions) named as missing.
A case counts as a hallucination when the grader marks a false or unsupported statement.
"""
import argparse
import html
import json
import random
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from knowledge_assistant.application.evaluation.records import latest_records  # noqa: E402

RESULTS = PROJECT_ROOT / "data" / "evaluation" / "results"
QUESTIONS = PROJECT_ROOT / "data" / "evaluation" / "questions"
OUT = PROJECT_ROOT / "validation" / "evaluation" / "points-sheet"
MISSING, FALSE_CLAIM = "missing_named", "false_claim"


def load_records(run_id: str, results: Path = RESULTS) -> dict[str, dict]:
    lines = (results / run_id / "records.jsonl").read_text(encoding="utf-8").splitlines()
    records = latest_records([json.loads(line) for line in lines if line.strip()]).values()
    failed = [r["case_id"] for r in records if r["status"] != "ok"]
    if failed:
        raise SystemExit(f"{run_id} has failed cases: {', '.join(failed)}")
    return {r["case_id"]: r for r in records}


def load_missing_topics(questions: Path = QUESTIONS) -> dict[str, str]:
    lines = (questions / "dev-v4.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    return {c["id"]: c["missing_part"]["topic"] for c in cases if c["missing_part"]}


def shown_text(record: dict) -> str:
    """What the app's user sees: the answer, and the line on what is missing when the system refused."""
    parts = [record["answer"] or ""]
    if record["insufficient"] and record.get("missing_information"):
        parts.append(str(record["missing_information"]))
    return "\n".join(part.strip() for part in parts if part.strip())


def build_items(pairs: list[tuple[dict, dict]], topics: dict[str, str], seed: int, only: set[str] | None = None):
    """(blind items, key). One item per case; its answers are in random order and carry no arm."""
    rng = random.Random(seed)
    items, key = [], {}
    for a_records, b_records in pairs:
        if set(a_records) != set(b_records):
            raise SystemExit(f"the two runs hold different cases: {sorted(set(a_records) ^ set(b_records))}")
        for case_id, a in a_records.items():
            if only is not None and case_id not in only:
                continue
            b = b_records[case_id]
            answers = [(shown_text(a), ["a"], a), (shown_text(b), ["b"], b)]
            if answers[0][0] == answers[1][0] and a["insufficient"] == b["insufficient"]:
                answers = [(answers[0][0], ["a", "b"], a)]
            rng.shuffle(answers)
            points = [{"id": p["id"], "text": p["text"]} for p in a["answer_points"] if p["required"]]
            passages = {c["chunk_id"]: {"source": f"#{c['source_id']} {c['heading_path']}", "text": c["display_text"]}
                        for r in (a, b) for c in r["retrieved"]}
            item = {"question": a["question"], "expected": a["expected_answer"], "answerable": a["answerable"],
                    "points": points, "missing": topics.get(case_id), "passages": list(passages.values()),
                    "answers": [{"text": text, "refused": r["insufficient"]} for text, _, r in answers]}
            items.append((item, {"case": case_id, "arms": [arms for _, arms, _ in answers],
                                 "refused": [r["insufficient"] for _, _, r in answers], "answerable": a["answerable"]}))
    rng.shuffle(items)
    for number, (item, entry) in enumerate(items, 1):
        item["id"] = f"S{number:02d}"
        key[item["id"]] = {**entry, "points": [p["id"] for p in item["points"]], "missing": bool(item["missing"])}
    return [item for item, _ in items], key


def checks(entry: dict) -> list[str]:
    """What must be graded for each answer of an item."""
    return entry["points"] + ([MISSING] if entry["missing"] else []) + [FALSE_CLAIM]


def score(key: dict, grades: dict) -> dict:
    """Counts per arm and the cases that changed. `grades`: {item id: [{check: bool} per answer]}."""
    cases = {}
    for item_id, entry in key.items():
        graded = grades.get(item_id, [])
        for index, arms in enumerate(entry["arms"]):
            grade = graded[index] if index < len(graded) else {}
            open_checks = [c for c in checks(entry) if not isinstance(grade.get(c), bool)]
            if open_checks:
                raise SystemExit(f"{item_id} answer {index + 1} is not finished: {', '.join(open_checks)}")
            refused = entry["refused"][index]
            stated = sum(grade[p] for p in entry["points"])
            result = {"points": stated, "required": len(entry["points"]), "false_claim": grade[FALSE_CLAIM],
                      "false_refusal": refused and entry["answerable"],
                      "complete": entry["answerable"] and not refused and stated == len(entry["points"])
                      and (not entry["missing"] or grade[MISSING])}
            for arm in arms:
                cases.setdefault(entry["case"], {})[arm] = result
    answerable = {e["case"] for e in key.values() if e["answerable"]}
    totals = {arm: {"cases": len(answerable), "complete": sum(c[arm]["complete"] for c in cases.values()),
                    "points": sum(c[arm]["points"] for c in cases.values()),
                    "required": sum(c[arm]["required"] for c in cases.values()),
                    "false_claim": sum(c[arm]["false_claim"] for c in cases.values()),
                    "false_refusal": sum(c[arm]["false_refusal"] for c in cases.values())} for arm in ("a", "b")}
    return {"totals": totals,
            "better": sorted(c for c, r in cases.items() if r["b"]["complete"] and not r["a"]["complete"]),
            "worse": sorted(c for c, r in cases.items() if r["a"]["complete"] and not r["b"]["complete"]),
            "incomplete_in_b": sorted(c for c, r in cases.items() if c in answerable and not r["b"]["complete"])}


PAGE = """<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Chấm mù dev-v4</title><style>
body{font:16px/1.5 system-ui,sans-serif;max-width:900px;margin:0 auto;padding:0 16px 60px;color:#1c1c1c;background:#fafaf8}
header{position:sticky;top:0;background:#fafaf8;padding:10px 0;border-bottom:1px solid #ccc;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
section{border-bottom:1px solid #ccc;padding:20px 0}h2{font-size:17px;margin:0 0 8px}
.answer{background:#fff;border:1px solid #ccc;border-radius:6px;padding:12px;margin:12px 0}.done{border-color:#2b7a3d}
.text{white-space:pre-wrap;margin:0 0 10px}fieldset{border:0;padding:4px 0;margin:0;display:flex;gap:14px;align-items:baseline}
legend{float:left;flex:1;padding:0}label{white-space:nowrap}button{font:inherit;padding:6px 12px}
details{margin:6px 0}details pre{white-space:pre-wrap;font-size:13px;background:#f0f0ec;padding:8px}</style>
<header><strong id="count"></strong><button id="next">Tới câu chưa chấm</button><button id="save">Lưu grades.json</button></header>
<p>Với mỗi câu trả lời, chọn Có hoặc Không cho từng dòng. Ý được tính là có khi câu trả lời nói đúng nội dung đó, không cần
đúng từng chữ. Trang tự nhớ kết quả trên trình duyệt này.</p><main></main>
<script type="application/json" id="data">__DATA__</script><script>
const items=JSON.parse(document.getElementById('data').textContent),KEY='points-sheet-__SHEET__';
let grades={};try{grades=JSON.parse(localStorage.getItem(KEY))||{}}catch(e){}
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n};
const rows=i=>[...i.points.map(p=>[p.id,'Nói được ý: '+p.text]),...(i.missing?[['missing_named','Nói rõ tài liệu không có phần: '+i.missing]]:[]),
 ['false_claim','Có điều sai hoặc không có trong các đoạn tài liệu']];
const boxes=[],main=document.querySelector('main');
function refresh(){let n=0;for(const b of boxes){const g=(grades[b.id]||[])[b.index]||{};const ok=b.rows.every(r=>typeof g[r[0]]==='boolean');
 b.node.classList.toggle('done',ok);b.ok=ok;n+=ok}document.getElementById('count').textContent=`Đã chấm ${n}/${boxes.length}`}
for(const i of items){const s=el('section');s.append(el('h2',i.id+'. '+i.question));
 s.append(el('p',i.answerable?'Đáp án mẫu: '+i.expected:'Câu này không có trong tài liệu: trả lời đúng là từ chối.'));
 const d=el('details');d.append(el('summary','Các đoạn tài liệu đã tìm được'));for(const p of i.passages)d.append(el('strong',p.source),el('pre',p.text));s.append(d);
 i.answers.forEach((a,index)=>{const node=el('div',null,'answer');node.append(el('strong','Câu trả lời '+(index+1)+(a.refused?' (từ chối)':'')),el('p',a.text,'text'));
  const r=rows(i);for(const [check,text] of r){const f=el('fieldset');f.append(el('legend',text));
   for(const [value,name] of [[true,'Có'],[false,'Không']]){const l=el('label'),x=el('input');x.type='radio';x.name=[i.id,index,check].join('|');
    x.checked=((grades[i.id]||[])[index]||{})[check]===value;
    x.addEventListener('change',()=>{const g=grades[i.id]=grades[i.id]||i.answers.map(()=>({}));g[index][check]=value;
     try{localStorage.setItem(KEY,JSON.stringify(grades))}catch(e){}refresh()});l.append(x,' '+name);f.append(l)}node.append(f)}
  boxes.push({id:i.id,index,rows:r,node});s.append(node)});main.append(s)}
document.getElementById('next').addEventListener('click',()=>{const b=boxes.find(b=>!b.ok);if(b)b.node.scrollIntoView({block:'center'})});
document.getElementById('save').addEventListener('click',()=>{const a=el('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(grades,null,1)],{type:'application/json'}));
 a.download='grades.json';a.click()});refresh();
</script></html>
"""


def render(items: list[dict], sheet_id: str) -> str:
    data = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")  # an answer cannot close the script element
    return PAGE.replace("__SHEET__", html.escape(sheet_id)).replace("__DATA__", data)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("make")
    make.add_argument("--pairs", nargs="+", required=True, metavar="RUN_A:RUN_B")
    make.add_argument("--cases", help="comma-separated case ids (default: every case of the runs)")
    make.add_argument("--seed", type=int, default=42)
    make.add_argument("--force", action="store_true", help="overwrite an existing sheet")
    scored = commands.add_parser("score")
    scored.add_argument("--grades", type=Path, required=True)
    for command in (make, scored):
        command.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    key_file = args.out / "key.json"
    if args.command == "score":
        result = score(json.loads(key_file.read_text(encoding="utf-8")), json.loads(args.grades.read_text(encoding="utf-8")))
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0
    if key_file.exists() and not args.force:
        raise SystemExit(f"{args.out} already holds a sheet; pass --force to replace it")
    pairs = [tuple(load_records(run) for run in pair.split(":")) for pair in args.pairs]
    only = {c.strip() for c in args.cases.split(",")} if args.cases else None
    items, key = build_items(pairs, load_missing_topics(), args.seed, only)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "grade.html").write_text(render(items, f"{args.seed}-{len(items)}"), encoding="utf-8")
    key_file.write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(items)} questions, {sum(len(i['answers']) for i in items)} answers -> {args.out / 'grade.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
