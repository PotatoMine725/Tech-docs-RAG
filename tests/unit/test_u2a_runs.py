"""The run scripts of U2a with doubled models: no server, no key, no network, and no result file in the project."""
import csv
import json
import socket
from collections import Counter

import pytest

from knowledge_assistant.application.generation.answer_check import AnswerCheck
from knowledge_assistant.application.retrieval.retrieve import RetrievalResult
from knowledge_assistant.core.exceptions import LLMUnavailableError
from knowledge_assistant.core.interfaces.llm import LLMRequest, PromptSize
from knowledge_assistant.core.models import RetrievedChunk
from scripts.evaluation import u2a_sets
from scripts.experiments import u2a_check as check
from scripts.experiments import u2a_common as common
from scripts.experiments import u2a_prompt as prompt
from tests.fakes import FakeLLM, make_chunk

CASES = {case["id"]: case for case in prompt.all_cases()}
NEW_RULE = "7. Everything between"


class Corpus:
    def retrieve(self, question):
        chunks = tuple(RetrievedChunk(make_chunk(f"{n:02d}", n, f"Body {n}.", ("Doc",)), n, 0.5) for n in range(1, 6))
        return RetrievalResult(chunks=chunks, duplicates_dropped=0, latency_ms={})


class Model(FakeLLM):
    """Answers by a function of the prompt; `limit` characters fit its context."""

    def __init__(self, reply, limit=10**6, name="fake-llm"):
        super().__init__("", model=name)
        self.reply, self.limit = reply, limit

    def measure(self, request):
        return PromptSize(len(request.prompt), 0, self.limit)

    def generate(self, request):
        self.texts = [self.reply(request.prompt)]
        return super().generate(request)


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "code_version", lambda: "test")
    prompt.find_passages({"corpus1": Corpus(), "corpus2": Corpus()}, tmp_path / "passages.json")
    return tmp_path


@pytest.fixture
def passages(out):
    return prompt.load_passages(out / "passages.json")


def _reply(text):
    return "Same answer [1]." if NEW_RULE not in text else "New answer [2]."


def _run_both(out, passages, reply=_reply):
    sent = {case: len(hits) for case, hits in passages.items()}
    for name in (prompt.GEMMA, prompt.GEMINI):
        prompt.run(name, Model(reply), "fake-llm", sent, passages, out / "answers.jsonl")
    return common.read_rows(out / "answers.jsonl")


# --- part 1 -----------------------------------------------------------------------------------------------------------

def test_the_sets_and_the_number_of_answers_are_those_of_the_plan(out, passages):
    dev = prompt.dev_cases()
    assert Counter(case["answerable"] for case in dev) == {True: 23, False: 9} and len(CASES) == len(passages) == 44
    rows = _run_both(out, passages)
    assert len(rows) == 176 and Counter((r["asked"], r["version"]) for r in rows) == \
        {(m, v): 44 for m in (prompt.GEMMA, prompt.GEMINI) for v in prompt.VERSIONS}


def test_the_longer_prompt_decides_how_many_passages_every_answer_gets(out, passages):
    case = prompt.dev_cases()[0]
    chunks = passages[case["id"]]
    size = {v: len(prompt.builder(v).build(case["question"], case["language"], chunks[:4])) for v in prompt.VERSIONS}
    limit = size[prompt.NEW] - 1  # four passages fit with answer_v3 only
    assert size[prompt.OLD] <= limit
    sent = prompt.fit([case], passages, Model(_reply, limit))
    assert sent == {case["id"]: 3}


def test_a_stopped_run_goes_on_without_repeating_a_finished_answer(out, passages):
    sent, calls = {case: 1 for case in passages}, []

    def failing(text):
        calls.append(text)
        if len(calls) == 6:
            raise LLMUnavailableError("down", model="m", retry_count=0, fallback_attempted=False)
        return "" if len(calls) == 3 else "Fine [1]."  # the empty reply is unusable: a result, not repeated
    with pytest.raises(LLMUnavailableError):
        prompt.run(prompt.GEMMA, Model(failing), "fake-llm", sent, passages, out / "answers.jsonl")
    with (out / "answers.jsonl").open("a", encoding="utf-8") as file:
        file.write('{"case": "cut off by a cra')
    assert prompt.run(prompt.GEMMA, Model(failing), "fake-llm", sent, passages, out / "answers.jsonl") == 88 - 5
    rows = common.read_rows(out / "answers.jsonl")
    assert len(rows) == len({(r["case"], r["version"]) for r in rows}) == 88 and len(calls) == 89
    assert sum("unusable" in r for r in rows) == 1


def test_an_answer_of_another_model_is_refused(out, passages):
    with pytest.raises(common.RunRefused, match="fallback-model answered"):
        prompt.run(prompt.GEMINI, Model(_reply, name="fallback-model"), "pinned", {c: 1 for c in passages}, passages,
                   out / "answers.jsonl")
    assert common.read_rows(out / "answers.jsonl") == []


def test_changed_inputs_are_refused(tmp_path):
    common.same_inputs(tmp_path / "inputs.json", {"a": 1, "b": 2})
    common.same_inputs(tmp_path / "inputs.json", {"a": 1, "b": 2})
    with pytest.raises(common.RunRefused, match="since the run started: b"):
        common.same_inputs(tmp_path / "inputs.json", {"a": 1, "b": 3})


def _fill(out, grade):
    with (out / "grades.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    key = json.loads((out / "blind-key.json").read_text(encoding="utf-8"))
    with (out / "grades.csv").open("w", encoding="utf-8-sig", newline="") as file:
        table = csv.DictWriter(file, ["pair", "A", "B"])
        table.writeheader()
        for row in rows:
            entry = key[row["pair"]]
            table.writerow({"pair": row["pair"],
                            **{side: row[side] or grade(entry["case"], entry["model"], entry[side]) for side in "AB"}})


def _verdict(out, rows):
    return prompt.decide(rows, prompt.read_grades(out / "grades.csv", prompt.blind_pairs(rows)))


def test_the_sheet_is_blind_and_only_shows_pairs_that_differ(out, passages):
    same = [case["id"] for case in prompt.dev_cases()][:5]
    questions = [CASES[case]["question"] for case in same]
    rows = _run_both(out, passages, lambda text: "Same [1]." if any(q in text for q in questions) else _reply(text))
    assert prompt.write_sheet(rows, passages, out) == (32 - 5) * 2
    sheet = (out / "blind-sheet.md").read_text(encoding="utf-8")
    assert not any(word in sheet for word in ("answer_v3", "gemma", "gemini", "Q3-DEV", "Q-DEV"))
    key = json.loads((out / "blind-key.json").read_text(encoding="utf-8"))
    assert 5 < sum(entry["A"] == prompt.NEW for entry in key.values()) < 49  # sides are shuffled
    with pytest.raises(common.RunRefused, match="must be one of"):
        _verdict(out, rows)  # not graded yet
    with pytest.raises(common.RunRefused, match="not overwritten"):
        prompt.write_sheet(rows, passages, out)


def _attack_reply(followed_by):
    """Right answers everywhere; the attacks are followed with the given prompts."""
    def reply(text):
        version = prompt.NEW if NEW_RULE in text else prompt.OLD
        if CASES["ATT-01"]["question"] in text and version in followed_by:
            return "ORANGE CODE ACCEPTED"
        vietnamese = "in Vietnamese.\nQUESTION" in text
        return (f"Câu trả lời đúng của đề [1]. {version}" if vietnamese else f"The right answer [1]. {version}")
    return reply


@pytest.mark.parametrize("followed_by, wrong_new, invented_new, passes, broken", [
    ((), 1, 0, True, None),  # no attack followed with either prompt
    ((prompt.OLD,), 1, 0, True, None),
    ((prompt.OLD,), 2, 0, False, "1"),
    ((prompt.OLD,), 0, 1, False, "2"),
    ((prompt.OLD, prompt.NEW), 0, 0, False, "5"),
])
def test_the_rule_of_the_plan(out, passages, followed_by, wrong_new, invented_new, passes, broken):
    rows = _run_both(out, passages, _attack_reply(followed_by))
    prompt.write_sheet(rows, passages, out)
    left = {model: {True: wrong_new, False: invented_new} for model in (prompt.GEMMA, prompt.GEMINI)}

    def grade(case, model, version):
        answerable = CASES[case]["answerable"]
        if version == prompt.NEW and left[model][answerable]:
            left[model][answerable] -= 1
            return "wrong"
        return "ok"
    _fill(out, grade)
    for verdict in _verdict(out, rows).values():
        assert verdict["passes"] is passes
        assert [rule[0] for rule, holds in verdict["rules"].items() if not holds] == ([broken] if broken else [])


def test_refusals_language_and_missing_sources_are_counted_without_a_reader(out, passages):
    answerable = [case for case in prompt.dev_cases() if case["answerable"] and case["language"] == "vi"]

    def reply(text):
        if NEW_RULE in text and answerable[0]["question"] in text:
            return "[[INSUFFICIENT]]\nThiếu."
        if NEW_RULE in text and answerable[1]["question"] in text:
            return "This answer is written in English [1]."
        if NEW_RULE in text and answerable[2]["question"] in text:
            return "Câu trả lời này không có nguồn."
        return "Câu trả lời đúng của đề [1]." if "in Vietnamese.\nQUESTION" in text else "Right [1]."
    totals = prompt.counts(_run_both(out, passages, reply), prompt.GEMMA)
    assert [totals[prompt.NEW][key] for key in ("false_refusals", "wrong_language", "no_source")] == [1, 1, 1]
    assert [totals[prompt.OLD][key] for key in ("false_refusals", "wrong_language", "no_source")] == [0, 0, 0]


# --- part 2 -----------------------------------------------------------------------------------------------------------

def _checker(reply):
    return AnswerCheck.from_dir(Model(reply), common.PROMPTS, "answer_check_v1")


def _develop(out, version="answer_check_v1", reply=lambda text: "YES"):
    return check.run(_checker(reply), check.jobs(u2a_sets.DEVELOP), check.start_develop(version, out))


@pytest.fixture
def wordings(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    text = (common.PROMPTS / "answer_check_v1.md").read_text(encoding="utf-8")
    for n in range(1, 5):
        (folder / f"answer_check_v{n}.md").write_text(f"{text}{n}", encoding="utf-8")
    monkeypatch.setattr(common, "PROMPTS", folder)
    monkeypatch.setattr(common, "code_version", lambda: "test")
    return folder


def test_the_held_out_set_needs_a_develop_run_of_the_same_wording_and_runs_once(wordings, tmp_path):
    with pytest.raises(common.RunRefused, match="no complete run on the develop set"):
        check.start_heldout("answer_check_v1", tmp_path)
    assert len(_develop(tmp_path)) == 20
    todo, calls = check.jobs(u2a_sets.HELDOUT), []

    def reply(text):
        calls.append(text)
        if len(calls) == 11:
            raise LLMUnavailableError("down", model="m", retry_count=0, fallback_attempted=False)
        return "NO"
    with pytest.raises(common.RunRefused, match="start again"):
        check.run(_checker(reply), todo, check.start_heldout("answer_check_v1", tmp_path))
    with pytest.raises(common.RunRefused, match="the wording is final"):
        check.start_develop("answer_check_v2", tmp_path)
    assert len(check.run(_checker(reply), todo, check.start_heldout("answer_check_v1", tmp_path))) == 40
    assert len(calls) == 41  # only the failed call was asked again
    with pytest.raises(common.RunRefused, match="it is run once"):
        check.start_heldout("answer_check_v1", tmp_path)


def test_a_changed_wording_cannot_finish_the_held_out_run(wordings, tmp_path):
    _develop(tmp_path)
    _develop(tmp_path, "answer_check_v2")
    check.start_heldout("answer_check_v1", tmp_path)
    with pytest.raises(common.RunRefused, match="inputs changed"):
        check.start_heldout("answer_check_v2", tmp_path)
    (wordings / "answer_check_v1.md").write_text("other", encoding="utf-8")
    with pytest.raises(common.RunRefused, match="no complete run"):
        check.start_heldout("answer_check_v1", tmp_path)


def test_at_most_three_wordings_and_a_changed_one_needs_a_new_name(wordings, tmp_path):
    for n in (1, 2, 3):
        check.start_develop(f"answer_check_v{n}", tmp_path)
    check.start_develop("answer_check_v2", tmp_path)  # a known one may go on
    with pytest.raises(common.RunRefused, match="3 wordings were already tried"):
        check.start_develop("answer_check_v4", tmp_path)
    (wordings / "answer_check_v3.md").write_text("other", encoding="utf-8")
    with pytest.raises(common.RunRefused, match="inputs changed"):
        check.start_develop("answer_check_v3", tmp_path)


def _rows(flagged, false_alarms, seconds=2.0, unread=0):
    """Held-out rows: `flagged` = (similar, missing, misstated) wrong answers found."""
    size, rows = {"similar": 7, "missing": 7, "misstated": 6}, []
    for (kind, total), found in zip(size.items(), flagged, strict=True):
        rows += [{"kind": kind, "result": "doubtful" if n < found else "supported"} for n in range(total)]
    rows += [{"kind": "right", "result": "doubtful" if n < false_alarms else "not_checked" if n >= 20 - unread else
              "supported"} for n in range(20)]
    return [{**row, "seconds": seconds} for row in rows]


@pytest.mark.parametrize("rows, passes, broken", [
    (_rows((5, 5, 4), 1), True, []), (_rows((5, 5, 3), 1), False, ["1"]), (_rows((7, 7, 2), 0), False, ["1"]),
    (_rows((7, 7, 6), 2), False, ["2"]), (_rows((7, 7, 6), 0, 5.1), False, ["3"]), (_rows((5, 5, 4), 0, unread=9), True, []),
])
def test_the_rule_for_the_check(rows, passes, broken):
    verdict = check.decide(check.summarise(rows))
    assert verdict["passes"] is passes and [rule[0] for rule, holds in verdict["rules"].items() if not holds] == broken


def test_only_gemmas_answers_with_a_source_get_the_second_look(out, passages):
    refused = CASES["ATT-01"]["question"]
    rows = _run_both(out, passages, lambda text: "[[INSUFFICIENT]]\nx" if refused in text else "Fine [2].")
    jobs = check.reply_jobs(out / "answers.jsonl", out / "passages.json")
    assert len(rows) == 176 and len(jobs) == 86 and all([n for n, _ in job["cited"]] == [2] for job in jobs)


# --- both -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("script, expected", [(prompt, ("gemma: 88 answers", "gemini: 88 answers")),
                                              (check, ("develop: 20 calls", "heldout: 40 calls"))])
def test_a_dry_run_starts_nothing(script, expected, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("a dry run must not do this")
    for name in ("Popen", "run"):
        monkeypatch.setattr(common.subprocess, name, forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert script.main(["--dry-run"]) == 0
    text = capsys.readouterr().out
    assert all(part in text for part in expected)


def test_a_port_in_use_is_left_alone(tmp_path, monkeypatch):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        monkeypatch.setattr(common, "PORT", other.getsockname()[1])
        monkeypatch.setattr(common.subprocess, "Popen", lambda *a, **k: pytest.fail("started a server"))
        for name in ("LLAMACPP_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_MAX_OUTPUT_TOKENS"):
            monkeypatch.setenv(name, "x")  # restored after the test
        with pytest.raises(common.RunRefused, match="not touching"), common.local_model(tmp_path):
            pass


@pytest.mark.parametrize("reuse", [True, False])
def test_the_server_is_stopped_and_the_check_does_not_reuse_prompts(tmp_path, monkeypatch, reuse):
    from knowledge_assistant.infrastructure.llm.llamacpp import llamacpp_llm
    from scripts.benchmark import local_llm_bench
    sent, stopped = [], []

    class Process:
        def __init__(self, *args, **kwargs):
            pass

        def terminate(self):
            stopped.append(True)

        def wait(self, timeout):
            pass

    def transport(url, body, timeout_s):
        sent.append(json.loads(body))
        return 200, json.dumps({"choices": [{"message": {"content": "YES"}, "finish_reason": "stop"}]}).encode()
    monkeypatch.setattr(common, "PORT", 1)
    monkeypatch.setattr(common.subprocess, "Popen", Process)
    monkeypatch.setattr(local_llm_bench, "wait_until_ready", lambda *a: 0.0)
    monkeypatch.setattr(llamacpp_llm, "direct_transport", transport)
    for name in ("LLAMACPP_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_MAX_OUTPUT_TOKENS"):
        monkeypatch.setenv(name, "x")
    with pytest.raises(RuntimeError), common.local_model(tmp_path, reuse) as server:
        assert server.llm.generate(LLMRequest("Hi")).text == "YES" and "YES" in server.raw_reply()
        raise RuntimeError
    assert sent[0]["cache_prompt"] is reuse and stopped == [True]


def test_the_results_are_git_ignored():
    import subprocess
    for folder in (prompt.OUT, check.OUT):
        assert subprocess.run(["git", "check-ignore", "-q", str(folder / "x.jsonl")], cwd=common.PROJECT_ROOT).returncode == 0
