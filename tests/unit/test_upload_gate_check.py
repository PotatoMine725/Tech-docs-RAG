"""The gate check runner (docs/plans/upload-gate-check.md), with fakes only: no model, no project, no real question."""
import json

import pytest

from knowledge_assistant.application.generation.answer_question import AnswerQuestion
from knowledge_assistant.application.retrieval.retrieve import RetrievalResult
from knowledge_assistant.core.exceptions import EvaluationError, GenerationError, LLMUnavailableError
from knowledge_assistant.core.models import RetrievedChunk
from scripts.experiments.upload_gate_check import GATE, GATE_OFF, load_questions, output_path, problems, run
from tests.fakes import FakeLLM, make_chunk

QUESTIONS = [{"id": "Q1", "question": "above the gate"}, {"id": "Q2", "question": "below the gate"}]


class Retriever:
    def __init__(self):
        self.scores = {"above the gate": 0.7, "below the gate": 0.3}

    def retrieve(self, question):
        score = self.scores[question]
        return RetrievalResult(chunks=(RetrievedChunk(chunk=make_chunk(text="Evidence."), rank=1, score=score),),
                               latency_ms={}, duplicates_dropped=0, gate_score=score)


class Prompts:
    version, answer_format = "answer_v3", "text"

    def build(self, question, language, retrieved):
        return question


class FailsOnce(FakeLLM):
    def __init__(self, error, *texts):
        super().__init__(*texts)
        self.error = error

    def generate(self, request):
        if self.error:
            error, self.error = self.error, None
            raise error
        return super().generate(request)


def service(llm):
    return AnswerQuestion(Retriever(), llm, Prompts(), {"en": "Not enough.", "vi": "Không đủ."}, GATE)


def test_both_settings_run_once_per_question_and_only_the_gate_differs(tmp_path):
    llm = FakeLLM("Fact [1].")
    asked = service(llm)
    records = run(asked, QUESTIONS, tmp_path / "out.json")
    assert [(r["setting"], r["id"], r["insufficient_reason"]) for r in records] == [
        ("off", "Q1", None), ("off", "Q2", None), ("0.5417", "Q1", None), ("0.5417", "Q2", "retrieval_gate")]
    assert [r.prompt for r in llm.requests] == ["above the gate", "below the gate", "above the gate"]
    assert asked.threshold == GATE  # the opened service is left as it was
    assert problems(records, QUESTIONS) == []
    first = records[0]
    assert first["retry_count"] == 0 and first["raw_reply"] == "Fact [1]." and first["cited"][0]["document"] == "Document 01"
    assert first["retrieved"][0]["text"] == "Evidence." and first["gate_score"] == 0.7
    assert json.loads((tmp_path / "out.json").read_text(encoding="utf-8")) == records


def test_a_second_start_asks_nothing_that_already_has_a_result(tmp_path):
    run(service(FakeLLM("Fact [1].")), QUESTIONS, tmp_path / "out.json")
    again = FakeLLM("Better answer [1].")
    records = run(service(again), QUESTIONS, tmp_path / "out.json")
    assert again.requests == [] and records[0]["answer"] == "Fact [1]."


def test_a_technical_failure_is_kept_and_only_that_question_is_repeated(tmp_path):
    out = tmp_path / "out.json"
    records = run(service(FailsOnce(LLMUnavailableError("server down"), "Fact [1].")), QUESTIONS, out)
    assert len(problems(records, QUESTIONS)) == 1 and "no result" in problems(records, QUESTIONS)[0]
    llm = FakeLLM("Fact [1].")
    records = run(service(llm), QUESTIONS, out)
    assert [r.prompt for r in llm.requests] == ["above the gate"] and problems(records, QUESTIONS) == []
    assert [r["technical_failure"] for r in records if r["technical_failure"]] == ["LLMUnavailableError: server down"]


def test_an_unusable_reply_is_a_result_and_is_not_repeated(tmp_path):
    out = tmp_path / "out.json"
    records = run(service(FailsOnce(GenerationError("broken", raw_text="half a rep"), "Fact [1].")), QUESTIONS, out)
    first = records[0]
    assert first["unusable_reply"] == "GenerationError: broken" and first["technical_failure"] is None
    assert first["raw_reply"] == "half a rep" and first["gate_score"] == 0.7
    assert first["retrieved"][0]["text"] == "Evidence." and first["insufficient_reason"] is None
    assert problems(records, QUESTIONS) == []  # a valid run; the reply is reported as its own category
    llm = FakeLLM("Fact [1].")
    run(service(llm), QUESTIONS, out)
    assert llm.requests == []


@pytest.mark.parametrize("change, message", [
    (lambda r: r[0].update(gate_score=0.71), "Q1: gate score"),
    (lambda r: r[0].update(retrieved=[]), "Q1: retrieved"),
    (lambda r: r[1].update(insufficient_reason="retrieval_gate"), "Q2 off: gate"),
    (lambda r: r[3].update(insufficient_reason=None), "Q2 0.5417: gate"),
])
def test_a_run_that_breaks_the_fixed_conditions_is_invalid(tmp_path, change, message):
    records = run(service(FakeLLM("Fact [1].")), QUESTIONS, tmp_path / "out.json")
    change(records)
    assert any(p.startswith(message) for p in problems(records, QUESTIONS))


def test_questions_must_be_the_confirmed_file(tmp_path):
    file = tmp_path / "q.json"
    file.write_text(json.dumps(QUESTIONS), encoding="utf-8")
    with pytest.raises(EvaluationError, match="confirmed"):
        load_questions(file, "0" * 64)


def test_output_inside_the_repository_is_refused(tmp_path):
    from scripts.experiments.upload_gate_check import PROJECT_ROOT
    with pytest.raises(EvaluationError, match="outside"):
        output_path(PROJECT_ROOT / "data" / "x.json")
    assert output_path(tmp_path / "x.json") == (tmp_path / "x.json").resolve()


def test_the_gate_off_value_never_refuses():
    assert GATE_OFF < -1.0
