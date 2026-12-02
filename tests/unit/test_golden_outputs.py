"""Memory Phase 0: `scripts/benchmark/golden_outputs.py` comparison logic. Offline, made-up vectors and ids."""
import json
import struct

from scripts.benchmark import golden_outputs as golden


def f32(x: float) -> float:
    """The double a float32 model output becomes after `.tolist()`."""
    return struct.unpack("<f", struct.pack("<f", x))[0]


def test_identical_vectors_are_bitwise_equal_and_pass_at_zero_tolerance():
    base = {"q1": [f32(0.1), f32(-0.2)], "q2": [f32(0.3), f32(0.4)]}
    result = golden.compare_vectors(base, json.loads(json.dumps(base)), tol=0.0)
    assert result == {"n": 2, "bitwise_equal": 2, "max_abs_diff": 0.0, "problems": [], "passed": True}


def test_a_tiny_difference_fails_bitwise_but_passes_a_stated_tolerance():
    base = {"q1": [0.5, 0.25]}
    new = {"q1": [0.5, 0.25 + 1e-9]}
    strict = golden.compare_vectors(base, new, tol=0.0)
    loose = golden.compare_vectors(base, new, tol=1e-6)
    assert strict["bitwise_equal"] == 0 and not strict["passed"]
    assert loose["bitwise_equal"] == 0 and loose["passed"]
    assert 0 < loose["max_abs_diff"] < 1e-8


def test_a_missing_key_or_a_length_change_is_a_problem_not_a_crash():
    base = {"q1": [0.1, 0.2], "q2": [0.3]}
    new = {"q1": [0.1]}
    result = golden.compare_vectors(base, new, tol=1.0)
    assert not result["passed"]
    assert any("q2" in p for p in result["problems"])
    assert any("q1" in p and "length" in p for p in result["problems"])


def test_rank_lists_must_match_exactly_and_differing_questions_are_named():
    base = {"q1": {"chunk_ids": ["a", "b"], "scores": [0.9, 0.8]}, "q2": {"chunk_ids": ["c"], "scores": [0.7]}}
    new = {"q1": {"chunk_ids": ["b", "a"], "scores": [0.9, 0.8]}, "q2": {"chunk_ids": ["c"], "scores": [0.7]}}
    result = golden.compare_rankings(base, new, tol=0.0)
    assert not result["passed"]
    assert result["identical_order"] == 1
    assert result["problems"] == ["q1: chunk order differs"]


def test_rank_scores_are_compared_with_the_tolerance():
    base = {"q1": {"chunk_ids": ["a"], "scores": [0.9], "gate_score": 0.9}}
    new = {"q1": {"chunk_ids": ["a"], "scores": [0.9 + 1e-9], "gate_score": 0.9}}
    assert not golden.compare_rankings(base, new, tol=0.0)["passed"]
    assert golden.compare_rankings(base, new, tol=1e-6)["passed"]


def test_compare_fails_when_a_recorded_section_is_missing_from_the_new_run():
    base = {"meta": {}, "query_embeddings": {"q1": [0.1]}, "rerank_scores": None}
    new = {"meta": {}, "rerank_scores": None}
    report = golden.compare(base, new, tol=0.0)
    assert not report["passed"]
    assert report["sections"]["query_embeddings"]["problems"] == ["section missing from the new run"]


def test_a_section_skipped_in_the_baseline_is_reported_skipped_and_does_not_fail():
    base = {"meta": {}, "query_embeddings": {"q1": [0.1]}, "rerank_scores": None}
    new = {"meta": {}, "query_embeddings": {"q1": [0.1]}, "rerank_scores": None}
    report = golden.compare(base, new, tol=0.0)
    assert report["passed"]
    assert report["sections"]["rerank_scores"] == {"skipped": True, "passed": True}


def test_compare_covers_retrieval_per_arm():
    ranks = {"q1": {"chunk_ids": ["a"], "scores": [0.5], "gate_score": 0.5}}
    base = {"meta": {}, "retrieval": {"A": ranks, "B": ranks}}
    new = {"meta": {}, "retrieval": {"A": ranks, "B": {"q1": {"chunk_ids": ["z"], "scores": [0.5], "gate_score": 0.5}}}}
    report = golden.compare(base, new, tol=0.0)
    assert report["sections"]["retrieval/A"]["passed"]
    assert not report["sections"]["retrieval/B"]["passed"]
    assert not report["passed"]


def test_json_round_trip_keeps_float32_values_exact(tmp_path):
    data = {"meta": {}, "query_embeddings": {"q1": [f32(0.1234567), f32(-1e-7)]}}
    path = tmp_path / "golden.json"
    golden.write_json(path, data)
    assert golden.read_json(path) == data


def test_retrieval_can_be_advisory_because_chroma_hnsw_is_not_deterministic_across_processes():
    ranks = {"q1": {"chunk_ids": ["a"], "scores": [0.5], "gate_score": 0.5}}
    other = {"q1": {"chunk_ids": ["z"], "scores": [0.5], "gate_score": 0.5}}
    base = {"meta": {}, "query_embeddings": {"q1": [0.1]}, "retrieval": {"A": ranks}}
    new = {"meta": {}, "query_embeddings": {"q1": [0.1]}, "retrieval": {"A": other}}
    report = golden.compare(base, new, tol=0.0, retrieval_advisory=True)
    assert report["passed"]
    assert report["sections"]["retrieval/A"]["advisory"] is True
    assert report["sections"]["retrieval/A"]["problems"] == ["q1: chunk order differs"]
    assert "advisory" in golden.format_report(report)


def test_pinned_rerank_candidates_are_read_from_an_earlier_recording(tmp_path):
    path = tmp_path / "base.json"
    golden.write_json(path, {"rerank_scores": {"q1": {"chunk_ids": ["c2", "c1"], "scores": [0.1, 0.2]}}})
    assert golden.pinned_candidates(path) == {"q1": ["c2", "c1"]}

