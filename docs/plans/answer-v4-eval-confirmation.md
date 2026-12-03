# `answer_v4` against `answer_v3` on eval: pre-registered confirmation run

Status: **PROPOSED, fixed before any run** (2026-12-03). The owner chose this step on 2026-12-03 ("Merge #48, rồi migrate
#47", then the eval confirmation run). Nothing below has been run, and no number in this file is a result. Anything
changed after the runs is an amendment and is reported as post-hoc.

Inputs:
- `docs/reports/2026-11-28-answer-v4-dev.md`: `answer_v4` passed the dev rule.
- `docs/reports/2026-12-03-answer-v5-dev.md`: `answer_v5` did not replace v4.
- `docs/reports/2026-12-02-chroma-retrieval-reproducibility.md`: ef_search is pinned at 1000 (PR #47, migrated 2026-12-03).

## 1. Why

`answer_v4` was written against dev failures, so its dev gain is optimistic (dev plan §4). This run checks it once on
held-out eval data before `answer_v4` becomes the default text-format prompt. It does not select a local model (that is
the stage-2 rule, `local-llm-preregistration.md` §5, and is not reopened here), and it does not change the threshold.

## 2. Arms

Both arms are run fresh after the ef_search migration. Earlier stage-2 eval runs used ef_search 100, the gate on and
the old parser, so they are not comparable and are not reused.

- **A (baseline):** `answer_v3` with the current O1 parser.
- **B (candidate):** `answer_v4` with the O1 parser.

The parser is the same in both arms, so only the prompt changes.

## 3. Fixed conditions

- **Questions:** eval-v1 + eval-v2, 108 cases (94 answerable, 14 unanswerable), tags `eval-freeze-v1` / `eval-freeze-v2.1`.
  No question, ground truth or detector change. The known ground-truth fixes apply to dev only.
- **Retrieval:** EmbeddingGemma v1 fp32 @768, hybrid, chunker A, `RERANK_PROVIDER=none`, top-k 5,
  `CHROMA_EF_SEARCH=1000`. Same for both arms. `llm_run_summary.py --runs B --reference A` must exit 0 (same chunk ids
  and order) for every pair, or the comparison stops.
- **Gate off in the runs:** `INSUFFICIENT_SCORE_THRESHOLD=-1`. The current gate (0.5417) is applied afterwards by
  simulation on `top1_score`, as in `gate-calibration-v3.md`.
- **Systems:**
  - Included: `gemini-3.5-flash-lite` (default), `gemma-4-e2b-it-q4_k_m` (best local) and `qwen3-1.7b-q4_k_m`
    (information only).
  - Left out: `qwen3.5-2b-instruct-q4_k_m`, because the LLM refused 16 of 23 answerable dev cases under v4. The owner can add it back before the runs.
  - Runtime: the stage-2 `llama-server` flags with `--cache-ram 0`.
- **Run ids:** `cf-eval-{v1,v2}-{v3,v4}-<system>`. 12 runs, 648 answers in total.
- **Judge:**
  - `gemini-3.8-flash` on `JUDGE_API_KEY`, with the A5 fallback to `gemini-3.5-flash-lite` per table. One judge covers every run of the table, and the report names it.
  - `judge_v1`, with the label table unchanged.
  - Judge errors are retried twice. Any left over count as failures and are listed.
  - Quota: about 650 judge calls, so spread them over days if needed.
- **Commit:** only corpus-1 runs (eval-v1) are committed. Corpus-2 runs and spot-check sheets stay local (ADR-0008).

## 4. Metrics (per system and arm; gate off, and at 0.5417 by simulation)

The answerable metrics are over 94 cases:
- correct, partial and incorrect;
- LLM false refusal;
- lenient and strict accuracy.

The unanswerable metrics are over 14 cases: correct refusal and hallucination.

Also reported:
- late sentinels in the raw reply;
- refusals in words without the sentinel;
- missing-marker rate;
- `lang_match` and its mismatched cases;
- TTFT median.

Each metric is reported overall and per eval set (v1 EN corpus, v2 multi-domain corpus).

## 5. Decision rule (fixed)

Per system, B against A:

- **No harm** requires all three:
  - hallucination is not higher;
  - lenient accuracy is at most 3 cases lower (3.2 pp of 94);
  - LLM false refusals are at most 3 cases higher;
  - each condition holds both gate off and at 0.5417.
- **Gain:** fewer hallucinations, or fewer late sentinels plus wordy refusals, with no harm.

`answer_v4` is **proposed** as the default text-format prompt only if Gemini and gemma both show no harm and at least
one of them shows a gain. Otherwise `answer_v3` stays, and the report says which condition failed.

The owner decides whether to adopt it. No config default changes in this step.

The stage-2 thresholds (`local-llm-preregistration.md` §4) are reported per local model for information only.

## 6. Spot-check

The owner grades blind, in the same format as `gc3`–`gc5` (`**Owner grade:**` lines). The sample is:
- every unanswerable verdict that is not a bare refusal;
- every answerable case whose label differs between A and B;
- 10% of the remaining answerable verdicts, chosen at random with seed 42.

The rule in §5 is applied with judge labels and again with owner labels. Until the owner has graded, the tables are
marked "not yet spot-checked".
