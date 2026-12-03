# `answer_v5` on dev: pre-registered check

Status: **fixed before any `answer_v5` run** (2026-12-03; owner chose "merge #45, fix the partial phrase").
Changes after the runs are amendments, reported as post-hoc. Baselines: `gc3` (`answer_v3`) and `gc4` (`answer_v4` +
O1), report `docs/reports/2026-11-28-answer-v4-dev.md` §6.

## Change

`answer_v5` = `answer_v4` with one rule changed: the partial-answer sentence is written in the question's language,
with no fixed English phrase ("Not in the documents:" made qwen3-1.7b switch to English in 6 answers and refuse
without the sentinel twice, Q3-DEV-015 / -019). A reply that only says what is missing must start with
`[[INSUFFICIENT]]`. Nothing else changes (the qwen3.5-2b over-refusal is not addressed here).

## Runs, judge, metrics

Same as `answer-v4-dev-comparison.md` §1-§3: 4 systems, 32 dev cases, gate off, same retrieval (checked with
`llm_run_summary.py --reference gc4-dev-<set>-<system>`), judge `gemini-3.5-flash-lite`, run ids
`gc5-dev-{v1,v2,v3c1,v3c2}-<system>`. The Chroma indexes stay as in `gc3`/`gc4` (`ef_search` as recorded) so the
retrieval is identical; if PR #47's migration has already run, record it and compare retrieval anyway.

## Rule

1. **Against `gc3`:** the `answer-v4-dev-comparison.md` §4 rule, unchanged.
2. **Against `gc4`, per system:** language mismatches (`lang_match` cases) not higher, answers that refuse in words
   without the sentinel not higher, and no harm in the §4 sense (hallucination not higher, lenient at most 2 lower,
   LLM false refusals at most 2 higher).
3. `answer_v5` replaces `answer_v4` as the candidate for an eval confirmation run if (1) holds and (2) holds for
   Gemini, gemma and qwen3-1.7b. The eval run itself is a separate owner decision, pre-registered on its own.

## Spot-check

Owner, blind: every answerable case whose label changed from `gc4`, plus every unanswerable verdict that is not a
bare correct refusal.
