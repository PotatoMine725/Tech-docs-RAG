"""U2 PR 1: the prompt is counted and kept inside the context, cut answers are marked, and brackets in file text cannot
become citations. Offline doubles only."""
import re
from dataclasses import replace
from pathlib import Path

import pytest

from knowledge_assistant.application.citation.citations import cites_no_source
from knowledge_assistant.application.generation.answer_question import AnswerQuestion, load_messages
from knowledge_assistant.application.generation.prompt_builder import PromptBuilder
from knowledge_assistant.application.retrieval.retrieve import Retriever
from knowledge_assistant.core.exceptions import ConfigurationError, LLMUnavailableError, PromptTooLongError
from knowledge_assistant.core.interfaces.llm import PromptSize
from tests.fakes import FakeEmbedder, FakeLLM, InMemoryVectorStore, make_chunk

ROOT = Path(__file__).resolve().parents[3]
PROMPTS = ROOT / "config" / "prompts"
MESSAGES = load_messages(ROOT / "config" / "messages.json")
CONTEXT, RESERVE = 1000, 100


class Meter:
    """Counts 100 tokens for the rules plus 200 for each passage body it finds in the prompt."""

    def __init__(self, per_passage=200, error=None):
        self.per_passage, self.error, self.prompts = per_passage, error, []

    def measure(self, request):
        if self.error:
            raise self.error
        self.prompts.append(request.prompt)
        passages = len(re.findall(r"Passage body \d", request.prompt))
        return PromptSize(100 + self.per_passage * passages, RESERVE, CONTEXT)


class CutLLM(FakeLLM):
    def generate(self, request):
        return replace(super().generate(request), cut=True)


class CopyingLLM(FakeLLM):
    """Answers with the first body line of passage 1 exactly as it stands in the prompt, brackets included."""

    def generate(self, request):
        context = request.prompt.split("CONTEXT:\n", 1)[1]
        self.texts = [context.splitlines()[1]]
        return super().generate(request)


def _service(llm, meter=None, chunks=None, threshold=0.5, neutralise=False):
    chunks = chunks or [make_chunk(f"{i:02d}", i, f"Passage body {i}.", ("Doc", f"Part {i}")) for i in range(1, 6)]
    store = InMemoryVectorStore({c.chunk_id: 0.8 - n / 100 for n, c in enumerate(chunks)})
    store.upsert(chunks, [[1.0, 0.0]] * len(chunks))
    prompts = PromptBuilder.from_dir(PROMPTS, "answer_v3", neutralise_markers=neutralise)
    return AnswerQuestion(Retriever(FakeEmbedder(), store, top_k=5), llm, prompts, MESSAGES, threshold,
                          prompt_meter=meter)


# --- budget ----------------------------------------------------------------------------------------------------------


def test_under_budget_sends_every_passage():
    llm, meter = FakeLLM("Fact [4]."), Meter(per_passage=100)
    result = _service(llm, meter).ask("Q?")
    assert len(result.retrieved) == 5 and result.dropped_passages == ()
    assert meter.prompts == [llm.requests[0].prompt]  # what was counted is what was sent


def test_a_prompt_that_fills_the_context_exactly_is_sent_whole():
    result = _service(FakeLLM("Fact [1]."), Meter(per_passage=160)).ask("Q?")  # 100 + 5 * 160 + 100 = 1000
    assert result.dropped_passages == ()


@pytest.mark.parametrize(("per_passage", "kept"), [(161, 4), (300, 2), (800, 1)])
def test_over_budget_drops_whole_passages_from_the_lowest_rank_and_counts_again(per_passage, kept):
    llm, meter = FakeLLM("Fact [1]."), Meter(per_passage)
    result = _service(llm, meter).ask("Q?")
    assert [h.rank for h in result.retrieved] == list(range(1, kept + 1))
    assert [h.rank for h in result.dropped_passages] == list(range(kept + 1, 6))
    assert len(meter.prompts) == 5 - kept + 1 and meter.prompts[-1] == llm.requests[0].prompt
    assert f"Passage body {kept}." in llm.requests[0].prompt and f"Passage body {kept + 1}." not in llm.requests[0].prompt
    assert len(llm.requests) == 1


def test_a_marker_to_a_dropped_passage_is_no_citation():
    result = _service(FakeLLM("Fact [2]. Other [3]."), Meter(300)).ask("Q?")
    assert [c.marker for c in result.citations] == [2] and result.citations[0].source_id == "02"
    assert result.dropped_markers == (3,)


def test_a_first_passage_that_does_not_fit_is_a_clear_error_and_nothing_is_sent():
    llm = FakeLLM("never")
    with pytest.raises(PromptTooLongError, match=r"901 tokens.*1,000") as caught:
        _service(llm, Meter(801)).ask("Q?")
    assert isinstance(caught.value, ConfigurationError) and llm.requests == []


def test_a_failed_count_is_an_error_and_nothing_is_sent():
    llm = FakeLLM("never")
    with pytest.raises(LLMUnavailableError):
        _service(llm, Meter(error=LLMUnavailableError("down"))).ask("Q?")
    assert llm.requests == []


def test_a_gate_refusal_counts_nothing():
    meter = Meter()
    result = _service(FakeLLM("never"), meter, threshold=0.99).ask("Q?")
    assert result.insufficient_reason == "retrieval_gate" and meter.prompts == []


def test_dropped_passages_are_reported_on_a_model_refusal_too():
    result = _service(FakeLLM("[[INSUFFICIENT]]\nNo date."), Meter(300)).ask("Q?")
    assert result.insufficient and [h.rank for h in result.dropped_passages] == [3, 4, 5]


def test_without_a_meter_nothing_changes():
    result = _service(FakeLLM("Fact [1].")).ask("Q?")
    assert len(result.retrieved) == 5 and result.dropped_passages == () and "count_tokens" not in result.latency_ms


# --- cut answers -----------------------------------------------------------------------------------------------------


def test_a_cut_answer_is_marked_and_stays_an_answer():
    result = _service(CutLLM("The first half [1]. The second")).ask("Q?")
    assert result.answer_cut and not result.insufficient and result.answer == "The first half [1]. The second"
    assert not _service(FakeLLM("Whole [1].")).ask("Q?").answer_cut


# --- a real [n] in file text (gate-check A2, cause 1) -----------------------------------------------------------------


def _bracketed(text="The limit is 40 units [3].", name="Notes [2].pdf", heading=("Part [4]",)):
    first = make_chunk("01", 1, text, heading, document_name=name)
    return [first, *(make_chunk(f"{i:02d}", i, f"Passage body {i}.", ("Doc",)) for i in range(2, 6))]


def test_copied_file_text_cites_the_wrong_passage_without_the_switch():
    """The bug, and the corpora's unchanged behaviour: [3] comes from the file, not from passage 3."""
    result = _service(CopyingLLM(), chunks=_bracketed()).ask("Q?")
    assert [c.marker for c in result.citations] == [3]


def test_copied_file_text_is_never_a_citation_with_the_switch():
    llm = CopyingLLM()
    result = _service(llm, chunks=_bracketed(), neutralise=True).ask("Q?")
    assert result.answer == "The limit is 40 units (3)."
    assert result.citations == () and result.dropped_markers == () and cites_no_source(result)
    assert "[1] Notes (2).pdf — Part (4)\n" in llm.requests[0].prompt  # only the app's own number is a marker


def test_code_in_the_file_reaches_the_model_unchanged_and_the_rest_is_rewritten():
    llm = FakeLLM("Fact [1].")
    text = "See [3] and `a[1]`.\n\n```python\nreturn a[2] * 63\n```\n\nEnd [4]."
    _service(llm, chunks=_bracketed(text), neutralise=True).ask("Q?")
    assert ("[1] Notes (2).pdf — Part (4)\nSee (3) and `a[1]`.\n\n```python\nreturn a[2] * 63\n```\n\nEnd (4)."
            in llm.requests[0].prompt)


def test_code_copied_without_backticks_with_a_number_in_range_is_kept_and_gets_the_warning():
    chunks = _bracketed("```\nreturn a[2] * 63\n```", "code.md", ("Part",))
    result = _service(FakeLLM("It returns a[2] * 63 [1]."), chunks=chunks, neutralise=True).ask("Q?")
    assert result.answer == "It returns a[2] * 63 [1]."
    assert [c.marker for c in result.citations] == [2, 1] and result.uncertain_markers == (2,)


CODE = _bracketed("```\nreturn a[7] * 63\nrow = data[9]\n```", "code.md", ("Part",))


@pytest.mark.parametrize("reply, shown, dropped, cited", [
    ("It returns a[7] * 63 [1].", "It returns a[7] * 63 [1].", (), [1]),
    ("It returns `a[7] * 63` [1].", "It returns `a[7] * 63` [1].", (), [1]),
    ("It returns a[7][1].", "It returns a[7][1].", (), [1]),
    ("It returns a[7] [1]. More [7].", "It returns a[7] [1]. More.", (7,), [1]),  # each place is judged on its own
    ("It returns b[7] [1].", "It returns b [1].", (7,), [1]),  # not in the passage
    ("It returns a[9] [1].", "It returns a [1].", (9,), [1]),  # the passage has data[9], another name
    ("It returns a [7] [1].", "It returns a [1].", (7,), [1]),  # not attached to the word
    ("It returns A[7] [1].", "It returns A [1].", (7,), [1]),  # not the same characters
])
def test_an_index_out_of_range_is_kept_only_when_the_same_code_stands_in_a_passage(reply, shown, dropped, cited):
    result = _service(FakeLLM(reply), chunks=CODE, neutralise=True).ask("Q?")
    assert (result.answer, result.dropped_markers, [c.marker for c in result.citations]) == (shown, dropped, cited)


def test_only_passages_that_were_sent_count():
    class OnlyTwoFit(Meter):
        def measure(self, request):
            return PromptSize(CONTEXT if "Other text." in request.prompt else 1, RESERVE, CONTEXT)
    chunks = [*_bracketed("Plain.", "a.md", ("Part",))[:4], make_chunk("99", 9, "Other text. a[7]", ("Last",))]
    result = _service(FakeLLM("It returns a[7] [1]."), OnlyTwoFit(), chunks=chunks, neutralise=True).ask("Q?")
    assert result.answer == "It returns a [1]." and len(result.dropped_passages) == 1


def test_a_kept_index_is_not_a_citation():
    result = _service(FakeLLM("The function returns a[7] * 63 for each row."), chunks=CODE, neutralise=True).ask("Q?")
    assert result.answer == "The function returns a[7] * 63 for each row."
    assert cites_no_source(result) and result.uncited_sentences == 1


def test_the_corpora_still_drop_every_number_out_of_range():
    result = _service(FakeLLM("It returns a[7] * 63 [1]."), chunks=CODE).ask("Q?")
    assert result.answer == "It returns a * 63 [1]." and result.dropped_markers == (7,)


def test_stored_text_and_excerpts_stay_exact():
    result = _service(FakeLLM("Forty [1]."), chunks=_bracketed(), neutralise=True).ask("Q?")
    assert result.citations[0].excerpt == "The limit is 40 units [3]."
    assert result.citations[0].document_name == "Notes [2].pdf" and result.citations[0].location == "Part [4]"
    assert result.retrieved[0].chunk.display_text == "The limit is 40 units [3]."


# --- no valid marker (gate-check A2, cause 2) --------------------------------------------------------------------------


def test_a_bare_number_in_brackets_gives_an_answer_without_a_source():
    result = _service(FakeLLM("The limit is 40 units [17].")).ask("Q?")
    assert result.answer == "The limit is 40 units." and result.dropped_markers == (17,)
    assert cites_no_source(result) and len(result.retrieved) == 5


def test_refusals_and_cited_answers_are_not_answers_without_a_source():
    assert not cites_no_source(_service(FakeLLM("Fact [1].")).ask("Q?"))
    assert not cites_no_source(_service(FakeLLM("[[INSUFFICIENT]]")).ask("Q?"))


# --- a cited number that also stands as [n] in the file text -----------------------------------------------------------


@pytest.mark.parametrize("place", [
    {"text": "The limit is 40 units [3].", "name": "Notes.pdf", "heading": ("Part",)},
    {"text": "The limit is 40 units.", "name": "Notes [3].pdf", "heading": ("Part",)},
    {"text": "The limit is 40 units.", "name": "Notes.pdf", "heading": ("Doc", "Part [3]")},
    {"text": "Use `a[3]`.", "name": "Notes.pdf", "heading": ("Part",)},  # code: the model may copy it without backticks
])
def test_a_cited_number_that_stands_in_the_file_is_uncertain_and_the_citation_stays(place):
    result = _service(FakeLLM("Forty [3]. Other [2]."), chunks=_bracketed(**place), neutralise=True).ask("Q?")
    assert result.uncertain_markers == (3,)
    assert [c.marker for c in result.citations] == [3, 2] and result.citations[0].source_id == "03"
    assert result.answer == "Forty [3]. Other [2]."


def test_a_bracketed_number_in_any_sent_passage_counts():
    chunks = [*_bracketed("No number.", "Notes.pdf", ("Part",))[:4], make_chunk("05", 5, "Passage body 5 [1].", ("Doc",))]
    assert _service(FakeLLM("Fact [1]."), chunks=chunks, neutralise=True).ask("Q?").uncertain_markers == (1,)
    left_out = _service(FakeLLM("Fact [1]."), Meter(300), chunks=chunks, neutralise=True).ask("Q?")
    assert left_out.dropped_passages and left_out.uncertain_markers == ()  # the model never saw passage 5


def test_other_numbers_are_not_uncertain():
    chunks = _bracketed("Bare 3, (3), [0], [3, 4] and [ 3 ].", "Notes 3.pdf", ("Part 3",))
    assert _service(FakeLLM("Fact [3]."), chunks=chunks, neutralise=True).ask("Q?").uncertain_markers == ()


def test_the_corpora_never_get_uncertain_markers():
    assert _service(FakeLLM("Forty [3]."), chunks=_bracketed()).ask("Q?").uncertain_markers == ()
