"""Chroma ef sweep (memory Phase 0 follow-up): the agreement summary. Offline, made-up ids."""
from scripts.benchmark import chroma_ef_sweep as sweep


def test_agreement_separates_top1_from_the_whole_list():
    assert sweep.agreement(["a", "b"], ["a", "c"]) == {"top1": True, "list": False}
    assert sweep.agreement(["a", "b"], ["a", "b"]) == {"top1": True, "list": True}
    assert sweep.agreement(["a"], []) == {"top1": False, "list": False}


def test_summary_counts_a_question_only_when_every_run_matches():
    exact = {"kb": {"q1": ["a", "b"], "q2": ["c", "d"]}}
    runs = [{"kb": {"q1": ["a", "b"], "q2": ["c", "x"]}}, {"kb": {"q1": ["a", "b"], "q2": ["y", "d"]}}]
    assert sweep.summarize(exact, runs) == {"kb": {"n": 2, "top1_exact_all_runs": 1, "list_exact_all_runs": 1,
                                                   "same_list_all_runs": 1}}
