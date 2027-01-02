# `answer_v6` on dev: pre-registered check (arms A and B)

Status: **fixed before any `answer_v6` run** (2027-01-02). It fills in step 3 of
`docs/plans/complete-answers-without-training.md`, which the owner approved on 2026-12-27. Later changes are amendments,
reported as post-hoc. **Done 2027-01-02:** `answer_v6` does not win, see
`docs/reports/2027-01-02-answer-v6-dev-check.md`.

## Change

`answer_v6` = `answer_v3` plus one rule: work out silently everything the question asks for, include every answer the
passages state, check once for a missed one, and don't print the list. The length rule keeps its 200 words but says that
brevity must not drop a fact. Nothing else changes. It was written without any model answer to a `dev-v4` question.

## Runs

- **Arms:** A = `answer_v3`, B = `answer_v6`, set per run with `ANSWER_PROMPT_VERSION` and recorded in `run.json`
  (`run_eval.py --arm` is the chunking arm and stays `A`). Both are run now on the same commit; older runs are not reused, because the
  index search depth and the app code have changed since.
- **Model and runtime:** `gemma-4-e2b-it-q4_k_m`; `llama-server -c 4096 -t 4 -ngl 0 --parallel 1 --jinja --seed 42 --cache-ram 0`.
- **Retrieval:** EmbeddingGemma fp32 @768, hybrid, chunker A, no reranker, gate off (`INSUFFICIENT_SCORE_THRESHOLD=-1`).
- **Questions:** `dev-v4` (30, tag `dev-freeze-v4`) and the 32 older dev cases (`dev-v1`, `dev-v2`, `dev-v3`).
- **Run ids:** `ca-dev-{v1,v2,v3c1,v3c2,v4c1,v4c2}-{a,b}`, A then B for each set. `llm_run_summary.py --reference` must show
  the same retrieval in both arms.

## Grading

- **`dev-v4`, owner, blind:** for each answer, which required points it states, whether it says the missing part is not in
  the documents (025-030), and whether it states something false or not in the passages. The sheet mixes both arms and hides
  which is which; identical answers are shown once.
- **Complete** = every required point stated and, for 025-030, the missing part named as missing. A refusal is not complete.
- **The 32 older cases:** judge `gemini-3.5-flash-lite` for both arms, as in `gc3`-`gc5`. Every case whose label differs
  between the arms is added to the owner's sheet, and the owner's label wins.

## Rule (from the approved plan)

B beats A if all of these hold:
1. On `dev-v4`, at least 5 more cases become complete than become incomplete.
2. On all 62 dev cases: hallucinations not higher, false refusals at most 1 higher, language mismatches and answers without a
   marker not higher.
3. Median time per question (`total`, LLM-called cases) at most 1.5 times arm A's.

Also reported, not decisive: points stated per arm, results per question type, and how many incomplete cases had all
evidence in the passages.

**What follows**
- B wins: propose a separate, pre-registered eval run. The default stays `answer_v3` until the owner decides.
- B does not win, or at least 3 `dev-v4` cases with all evidence retrieved stay incomplete in B: write the ADR for arm C
  (splitting the question).
- Arm A complete on 26 or more of the 30: a gain of 5 is impossible, so the set cannot show one. Report that and stop.
