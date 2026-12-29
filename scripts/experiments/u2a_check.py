"""U2a part 2: does the answer check find wrong answers? (docs/plans/upload-u2a-safe-answers.md section 3). Needs the owner's yes.

    python scripts/experiments/u2a_check.py --dry-run                     starts nothing; prints what would run
    python scripts/experiments/u2a_check.py develop answer_check_v1       20 calls; at most 3 wordings, all kept
    python scripts/experiments/u2a_check.py heldout answer_check_v1       40 calls, once, with the final wording
    python scripts/experiments/u2a_check.py replies answer_check_v1       the check on gemma's own answers of part 1; no rule

The answers are written in advance, so only the check itself is measured. `heldout` writes heldout.json before its first call.
After that only the same wording and set may finish a run that was stopped; a finished run is never repeated. The prompt cache
of the server is off, because in the app the check follows an answer with another prompt.

A failed call stops the run and is asked again at the next start. A reply that is not YES or NO is a result: "not checked",
which counts as not flagged. Files are git-ignored, in data/experiments/memory/u2a-check.
"""
import argparse
import hashlib
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)]

from knowledge_assistant.application.citation.citations import extract_markers  # noqa: E402
from knowledge_assistant.application.generation.answer_check import DOUBTFUL, NOT_CHECKED, AnswerCheck  # noqa: E402
from scripts.evaluation import u2a_sets  # noqa: E402
from scripts.experiments import u2a_common as common  # noqa: E402
from scripts.experiments import u2a_prompt  # noqa: E402

OUT = common.RESULTS / "u2a-check"
MAX_WORDINGS = 3
MIN_FLAGGED, MIN_PER_KIND, MAX_FALSE_ALARMS, MAX_MEDIAN_S = 14, 3, 1, 5.0  # plan section 3, fixed before the run


def jobs(path: Path) -> list[dict]:
    """One check per prepared answer: only the passages it cites, with the numbers it uses."""
    data = u2a_sets.load(path)
    documents = {d["name"]: u2a_sets.passages(d) for d in data["documents"]}
    return [{"id": item["id"], "kind": item["kind"], "question": item["question"], "answer": item["answer"],
             "cited": [(n, documents[item["document"]][n - 1]) for n in sorted(extract_markers(item["answer"]))]}
            for item in data["items"]]


def reply_jobs(answers: Path, passages_file: Path) -> list[dict]:
    """gemma's answers of part 1 that the app would check: not refused, with a valid source."""
    if not answers.exists():
        raise common.RunRefused("part 1 has no answers yet")
    passages = u2a_prompt.load_passages(passages_file)
    questions = {case["id"]: case["question"] for case in u2a_prompt.all_cases()}
    return [{"id": f"{r['case']} {r['version']}", "kind": "reply", "question": questions[r["case"]], "answer": r["answer"],
             "cited": [(n, passages[r["case"]][n - 1]) for n in sorted(r["cited"])]}
            for r in common.read_rows(answers) if r["asked"] == u2a_prompt.GEMMA and "unusable" not in r and r["cited"]
            and not r["refused"]]


def run(check: AnswerCheck, todo: list[dict], out: Path, raw_reply=lambda: None) -> list[dict]:
    rows = common.read_rows(out)
    done, commit = {row["id"] for row in rows}, common.code_version()
    for job in todo:
        if job["id"] in done:
            continue
        verdict = check.judge(job["question"], job["answer"], job["cited"])
        if verdict.error:
            raise common.RunRefused(f"{job['id']}: {verdict.error}\nstopped; start again with the same command")
        row = {"id": job["id"], "kind": job["kind"], "result": verdict.result, "reply": verdict.reply,
               "seconds": round(verdict.latency_ms / 1000, 3), "commit": commit,
               "server_reply": raw_reply()}
        common.add_row(out, row)
        rows.append(row)
        print(f"{len(rows):>2}/{len(todo)} {row['id']:<8} {row['kind']:<10} {row['result']:<12} {row['seconds']} s", flush=True)
    return rows


def summarise(rows: list[dict]) -> dict:
    flagged = Counter(row["kind"] for row in rows if row["result"] == DOUBTFUL)
    wrong = {kind: flagged[kind] for kind in u2a_sets.KINDS if kind != "right"}
    median = statistics.median(row["seconds"] for row in rows)
    return {"checked": len(rows), "wrong_answers_flagged": sum(wrong.values()), "flagged_by_kind": wrong,
            "right_answers_flagged": flagged["right"], "not_checked": sum(row["result"] == NOT_CHECKED for row in rows),
            "median_seconds": round(median, 2)}


def decide(summary: dict) -> dict:
    """The rule of the plan, for the held-out set."""
    rules = {"1_flags_14_of_20_wrong_and_3_of_each_kind": summary["wrong_answers_flagged"] >= MIN_FLAGGED
             and min(summary["flagged_by_kind"].values()) >= MIN_PER_KIND,
             "2_flags_at_most_1_right_answer": summary["right_answers_flagged"] <= MAX_FALSE_ALARMS,
             "3_median_at_most_5_s": summary["median_seconds"] <= MAX_MEDIAN_S}
    return {"passes": all(rules.values()), "rules": rules}


def _wording(version: str) -> str:
    return u2a_sets.sha256(common.PROMPTS / f"{version}.md")


def start_develop(version: str, out: Path) -> Path:
    """The result file of this wording; refuses a fourth wording and a wording that changed under the same name."""
    others = {path.stem for path in out.glob("develop-*.inputs.json")} - {f"develop-{version}.inputs"}
    if len(others) >= MAX_WORDINGS:
        raise common.RunRefused(f"{MAX_WORDINGS} wordings were already tried")
    if (out / "heldout.json").exists():
        raise common.RunRefused("the held-out set was already started; the wording is final")
    common.same_inputs(out / f"develop-{version}.inputs.json",
                       {"wording": _wording(version), "set": u2a_sets.sha256(u2a_sets.DEVELOP)})
    return out / f"develop-{version}.jsonl"


def start_heldout(version: str, out: Path) -> Path:
    """The result file of the only held-out run. Writes the lock, so this counts as started before the first call."""
    tried = out / f"develop-{version}.inputs.json"
    if not tried.exists() or json.loads(tried.read_text(encoding="utf-8"))["wording"] != _wording(version) \
            or len(common.read_rows(out / f"develop-{version}.jsonl")) != len(jobs(u2a_sets.DEVELOP)):
        raise common.RunRefused(f"{version} has no complete run on the develop set with this wording")
    rows = out / "heldout.jsonl"
    if len(common.read_rows(rows)) == len(jobs(u2a_sets.HELDOUT)):
        raise common.RunRefused("the held-out set was already run; it is run once")
    common.same_inputs(out / "heldout.json", {"version": version, "wording": _wording(version),
                                              "set": u2a_sets.sha256(u2a_sets.HELDOUT)})
    return rows


def dry_run() -> None:
    from subprocess import list2cmdline
    print(f"server for every step:\n  {list2cmdline(common.SERVER)}")
    for name, path in (("develop", u2a_sets.DEVELOP), ("heldout", u2a_sets.HELDOUT)):
        found = jobs(path)
        print(f"{name}: {len(found)} calls {dict(Counter(job['kind'] for job in found))}")
    print("replies: at most 88 calls, one for each answer of gemma in part 1 that has a source")
    job, check = jobs(u2a_sets.DEVELOP)[2], AnswerCheck.from_dir(None, common.PROMPTS, "answer_check_v1")
    print(f"\nPrompt for {job['id']}:\n\n{check.prompt(job['question'], job['answer'], job['cited'])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", nargs="?", choices=("develop", "heldout", "replies"))
    parser.add_argument("version", nargs="?", help="the wording: a file name in config/prompts without .md")
    parser.add_argument("--dry-run", action="store_true", help="start nothing; print what would run")
    args = parser.parse_args(argv)
    if args.dry_run or args.step is None:
        dry_run()
        return 0
    if not args.version:
        parser.error("name the wording, for example answer_check_v1")
    AnswerCheck.from_dir(None, common.PROMPTS, args.version)  # an unknown or broken wording fails before anything starts
    if args.step == "develop":
        todo, rows_file = jobs(u2a_sets.DEVELOP), start_develop(args.version, OUT)
    elif args.step == "heldout":
        todo, rows_file = jobs(u2a_sets.HELDOUT), start_heldout(args.version, OUT)
    else:
        todo = reply_jobs(u2a_prompt.OUT / "answers.jsonl", u2a_prompt.OUT / "passages.json")
        rows_file = OUT / f"replies-{args.version}.jsonl"
        answers = json.dumps([[job["id"], job["answer"]] for job in todo], ensure_ascii=False)
        common.same_inputs(OUT / f"replies-{args.version}.inputs.json",
                           {"wording": _wording(args.version), "answers": hashlib.sha256(answers.encode("utf-8")).hexdigest()})
    with common.local_model(OUT, reuse_prompts=False) as server:
        rows = run(AnswerCheck.from_dir(server.llm, common.PROMPTS, args.version), todo, rows_file, server.raw_reply)
        summary = summarise(rows) | {"server_peak_mib": server.peak_mib()}
    if args.step == "heldout":
        summary |= decide(summary)
    common.write_json(rows_file.with_suffix(".summary.json"), summary)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(common.finish(main))
