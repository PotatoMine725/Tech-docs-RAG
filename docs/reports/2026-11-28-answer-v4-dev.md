# answer_v4 + O1 parser against answer_v3 on dev (4 answer models)

**Runs:** 2026-11-28, 17:46–18:11 (UTC+7): 16 gate-off runs `gc4-dev-{v1,v2,v3c1,v3c2}-<system>`, compared with the
`gc3` runs of 2026-11-27.
**Plan (fixed before the runs):** [`docs/plans/answer-v4-dev-comparison.md`](../plans/answer-v4-dev-comparison.md).
Its rule is applied unchanged.
**Status:** dev result, **judge verdicts not yet spot-checked** (sheet pending, §6). PROVISIONAL for Gemini and gemma:
one unlabelled case each (§5).
**Changed in this step:** nothing in config, the threshold (0.5417) or the judge default.
**Dev only:** these 32 cases are not an evaluation result. The answer_v4 draft cites some of these failures, so any
gain here is optimistic.

## 1. Method

- **Arms:**
  - `gc3`: `answer_v3` with the old parser. A late sentinel was kept as text.
  - `gc4`: `answer_v4` with the O1 parser (ADR-0010 D3 amendment 2026-11-28). `[[INSUFFICIENT]]` anywhere, in any letter case, makes the answer a refusal, and the text before it is dropped. Code at `99a95a3`.
- **Two changes at once:** both the prompt and the parser changed. The parser's own effect on `answer_v3` is the
  simulation in the gc3 report §8.5, which predicted 4 fewer Qwen hallucinations and 2 more false refusals.
- **Fixed, as in gc3:** the 32 dev cases (23 answerable, 9 unanswerable), retrieval (EmbeddingGemma fp32 @768,
  hybrid, chunker A, no rerank), gate off (`INSUFFICIENT_SCORE_THRESHOLD=-1`), and the `llama-server` runtime (stage-2 `llm2r` flags,
  `--cache-ram 0`).
- **Run checks:** every gc4 `run.json` has threshold −1.0, `prompt_version answer_v4`, commit `99a95a3` with
  `git_dirty = False` and one invocation. All 32 cases are ok in every run, and no record has `gate_fired`.
- **Same retrieval:** `llm_run_summary.py --runs gc4-dev-<set>-<system> --reference gc3-dev-<set>-<system>` exits 0
  for all 16 pairs, with `same_retrieval` "yes" in every row.
- **Judge:** `gemini-3.5-flash-lite`, the same judge as every gc3 verdict, with `judge_v1`. Each run had three passes
  (one judge pass and two retry passes).
- **Pre-checks:** `pytest` (incl. presentation tests) passed 1097, 1 deselected. GitNexus impact of the changed symbol
  `parse_answer_text` is **LOW**: 1 direct caller, `AnswerQuestion.ask`, plus `dev_check.py cmd_answer` at depth 2.
  `detect_changes` could not cover the branch diff, because GitNexus indexes the main checkout (on `dev`), not this
  worktree.

## 2. Comparison (plan §3)

Over 23 answerable / 9 unanswerable cases, with judge labels in both arms:
- **Late sentinels** count replies where the sentinel is not at the start of line 1. For gc3 they come from the
  recorded answer text; for gc4 from the raw `llama-server` replies (32 of 32 captured per local model).
- **Missing marker** is the share of answered cases with no valid citation. `lang_match` and TTFT are from
  `llm_run_summary.py`, pooled.

### Gate off (the recorded runs)

| system | arm | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient | late sentinels | missing marker | lang_match | TTFT median ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gemini | gc3 | 17 | 0 | 1 | 2 | 3 | 9 | 0 | 17/23 | 1 | 4.8% | 96.9% | n/a |
| gemini | gc4 | 18 | 0 | 2 | 1 | 2 | 9 | 0 | 18/23 | n/a (D1) | 0.0% | 96.9% | n/a |
| gemma-4-e2b | gc3 | 19 | 0 | 1 | 1 | 2 | 8 | 1 | 19/23 | 0 | 0.0% | 96.9% | 5,432 |
| gemma-4-e2b | gc4 | 14 | 4 | 2 | 1 | 2 | 9 | 0 | 18/23 | 0 | 4.8% | 100.0% | 6,256 |
| qwen3-1.7b | gc3 | 14 | 1 | 5 | 3 | 0 | 2 | 7 | 15/23 | 4 | 25.0% | 93.8% | 10,454 |
| qwen3-1.7b | gc4 | 13 | 2 | 6 | 0 | 2 | 9 | 0 | 15/23 | 3 | 34.8% | 81.2% | 10,995 |
| qwen3.5-2b | gc3 | 13 | 2 | 6 | 2 | 0 | 4 | 5 | 15/23 | 6 | 15.6% | 100.0% | 10,113 |
| qwen3.5-2b | gc4 | 4 | 2 | 1 | 0 | **16** | 9 | 0 | **6/23** | 3 | 14.3% | 96.8% | 11,636 |

### At the current gate 0.5417 (simulated on the recorded dense top-1)

The gate refuses 8 answerable cases for every system in both arms ("FR gate", not shown). It also refuses 6
unanswerable cases, which count as correct refusals.

| system | arm | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient |
|---|---|---|---|---|---|---|---|---|---|
| gemini | gc3 | 11 | 0 | 1 | 2 | 1 | 9 | 0 | 11/23 |
| gemini | gc4 | 12 | 0 | 2 | 1 | 0 | 9 | 0 | 12/23 |
| gemma-4-e2b | gc3 | 14 | 0 | 0 | 1 | 0 | 8 | 1 | 14/23 |
| gemma-4-e2b | gc4 | 10 | 2 | 2 | 1 | 0 | 9 | 0 | 12/23 |
| qwen3-1.7b | gc3 | 10 | 0 | 2 | 3 | 0 | 7 | 2 | 10/23 |
| qwen3-1.7b | gc4 | 9 | 1 | 3 | 0 | 2 | 9 | 0 | 10/23 |
| qwen3.5-2b | gc3 | 9 | 1 | 3 | 2 | 0 | 7 | 2 | 10/23 |
| qwen3.5-2b | gc4 | 3 | 1 | 1 | 0 | 10 | 9 | 0 | 4/23 |

### Label changes from gc3 to gc4

C = correct, P = partial, W = incorrect, FR = false refusal, R = correct refusal, H = hallucination, ? = unlabelled.

- **gemini (3):** Q-DEV-004 FR→C; Q2-DEV-004 C→W; Q3-DEV-005 ?→C.
- **gemma-4-e2b (7):**
  - Better: Q3-DEV-017 H→R; Q3-DEV-010 W→P.
  - Worse: Q2-DEV-001, Q3-DEV-004, Q3-DEV-008 C→P; Q3-DEV-005, Q3-DEV-013 C→W.
- **qwen3-1.7b (12):**
  - Unanswerable: 7 H→R (Q-DEV-006, Q2-DEV-006, Q3-DEV-015, -016, -017, -018, -020).
  - Answerable: Q2-DEV-004 C→W; Q3-DEV-009 W→P.
  - Labelled for the first time: Q3-DEV-004 ?→W; Q3-DEV-005 and Q3-DEV-006 ?→FR.
- **qwen3.5-2b (23):**
  - Unanswerable: 5 H→R (Q-DEV-005, -006, Q3-DEV-015, -016, -017).
  - Answerable: **15 cases become false refusals**: Q-DEV-001 to -004, Q2-DEV-001, Q2-DEV-002, and Q3-DEV-001,
    -002, -003, -005, -008, -010, -011, -012, -013, -014. Of these, 8 were correct in gc3.
  - Labelled for the first time: Q3-DEV-004 ?→W; Q3-DEV-006 ?→P.

### Gate calibration on gc4 (information only, rule of `gate-calibration-v3.md`)

| system | chosen t | hallucination | false refusal | lenient | at 0.5417: halluc / FR / lenient |
|---|---|---|---|---|---|
| gemini | off | 0/9 | 2/23 | 18/23 | 0/9 / 8/23 / 12/23 |
| gemma-4-e2b | off | 0/9 | 2/23 | 18/23 | 0/9 / 8/23 / 12/23 |
| qwen3-1.7b | off | 0/9 | 2/23 | 15/23 | 0/9 / 10/23 / 10/23 |
| qwen3.5-2b | off | 0/9 | 16/23 | 6/23 | 0/9 / 18/23 / 4/23 |

With answer_v4 + O1, every system reaches zero hallucinations on the 9 unanswerable cases with the gate off. In gc3,
the three local models needed t = 0.6081. No threshold is changed.

## 3. Decision rule (plan §4), applied literally

The rule compares gc4 with gc3 per system, at gate off:
- **no harm:** hallucination not higher, lenient at most 2 lower, and LLM false refusals at most 2 higher;
- **gain:** fewer hallucinations or fewer late sentinels, with no harm.

| system | hallucination | lenient | LLM false refusal | late sentinels | no harm | gain |
|---|---|---|---|---|---|---|
| gemini | 0 → 0 | 17 → 18 | 3 → 2 | 1 → n/a | **yes** | no (nothing to reduce; late sentinels not measurable, D1) |
| gemma-4-e2b | 1 → 0 | 19 → 18 | 2 → 2 | 0 → 0 | **yes** | **yes** |
| qwen3-1.7b | 7 → 0 | 15 → 15 | 0 → 2 | 4 → 3 | **yes** | **yes** |
| qwen3.5-2b | 5 → 0 | 15 → **6** | 0 → **16** | 6 → 3 | **no** (lenient −9, LLM false refusals +16) | no |

**Outcome:** Gemini and gemma show no harm, and at least one system shows a gain (gemma, qwen3-1.7b). So
**answer_v4 may be proposed as the default text-format prompt.** The plan attaches these limits:
- It is a dev result on cases the draft was written against, so it is optimistic.
- **Before any local-model or default change, the owner decides on a confirmation run on eval.**
- No default is changed here.

Read alongside the rule (analysis, not part of it):
- **gemma-4-e2b's strict accuracy drops 19 → 14.** Four correct answers become partial and two become incorrect. The
  rule looks at lenient accuracy, which drops only 1, so this cost passes it.
- **qwen3.5-2b over-applies the new decide-first step.** It refuses 16 of 23 answerable cases. Only 3 of its 32 raw
  replies had a late sentinel that O1 caught, so at least 13 of the 16 are refusals written on line 1.
- **qwen3-1.7b's `lang_match` falls 93.8% → 81.2%.** The mismatches are Q-DEV-006, Q3-DEV-004, -005, -006, -010 and
  -018. Its missing-marker rate rises 25.0% → 34.8%.
- **TTFT rises 0.5–1.5 s per local model,** consistent with the longer prompt.

## 4. Late sentinels after O1

The raw local replies still hold late sentinels: qwen3-1.7b 3 and qwen3.5-2b 3 (gemma 0), down from 4 and 6 in gc3.
O1 now turns every one of them into a refusal, so none is shown as an answer. Gemini's raw replies are not captured
(D1).

## 5. Judge errors

Two judge errors are left after the judge pass and two retry passes. Both are the known flash-lite marker error
(source ids written as citation markers):
- **gemini on Q3-DEV-004:** "markers [10] are not exactly [1, 2]";
- **gemma-4-e2b on Q3-DEV-006:** "markers [17] are not exactly [1, 2, 3]".

Both cases are answerable and counted as failures, which is why Gemini and gemma are PROVISIONAL. The Qwen runs have
none.

## 6. Spot-check (pending)

The blind sheet, in the same format as gc3, has **68 items**:
- every gc4 unanswerable case (36 = 9 × 4);
- every answerable case whose label changed from gc3 (32: gemini 3, gemma 7, qwen3-1.7b 5, qwen3.5-2b 18);
- a shuffled order, with systems and sets hidden.

It is at `.claude/worktrees/gate-cal/validation/evaluation/gc4-spot-check/blind.md`, with the key in `key.md`. **It is
not committed**, because it quotes corpus-2 passages (ADR-0008). Until it is graded, every table above rests on
unverified judge verdicts.

## 7. Deviations

| # | Deviation | Effect |
|---|---|---|
| D1 | **Late sentinels in Gemini's raw text are not measurable.** `records.jsonl` keeps the parsed answer only; with O1, the text before a sentinel is dropped. Raw replies were captured for the local models (`llm_capture.py`) but not for Gemini. | The Gemini late-sentinel cell is n/a. The §3 gain test for Gemini can only use hallucination. Its outcome does not depend on it, because Gemini needs "no harm" only. |
| D2 | **Two changes in one arm** (prompt and parser). This is planned (§1), not a deviation from the plan, but the table cannot separate the two effects. | The parser-only effect on `answer_v3` is the gc3 §8.5 simulation. |
| D3 | **Each run had three judge passes** (one pass and two retry passes). Gemini gc4 v3c1 got its third pass in a separate invocation, after the gemma batch. | None. The same two errors persisted. |

Gemini answer requests: 32. Judge requests: about 115 flash-lite calls. Bare refusals need no judge call.

## 8. Provenance

| Item | Value |
|---|---|
| Code | `claude/project-thread-txfczm` (PR #45) at `99a95a3` for all 16 gc4 runs, `git_dirty = False` |
| Baseline | the gc3 runs at `2bfa64f` (report `2026-11-27-gate-calibration-dev.md`) |
| Run windows (UTC+7) | gemini 17:46–17:48; gemma-4-e2b 17:48–17:55; qwen3-1.7b 17:55–18:03; qwen3.5-2b 18:03–18:11 |
| Committed | corpus-1 runs only: `gc4-dev-v1-*`, `gc4-dev-v3c1-*` (8 folders). `gc4-dev-v2-*` and `gc4-dev-v3c2-*` stay local (ADR-0008). |
| Scratch | `run_gc4.sh`, `run_all_local4.sh`, `judge_all3.sh`, `check_runs4.py`, `compare_v4.py`, `spot_gc4.py`; raw replies `out4/<model>/capture.jsonl`, under `C:\Users\Wotbl\AppData\Local\Temp\claude\d03bb731c08d1fba\55624b58-5871-4f48-b996-c11f81ce03eb\scratchpad\gc3\` |
