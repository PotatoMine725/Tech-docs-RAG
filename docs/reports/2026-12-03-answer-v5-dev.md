# answer_v5 on dev: gc3 / gc4 / gc5, four answer models

**Runs:** 2026-12-03, 09:39–10:07 (UTC+7): 16 gate-off runs `gc5-dev-{v1,v2,v3c1,v3c2}-<system>`.
**Plan (fixed before the runs):** [`docs/plans/answer-v5-dev-check.md`](../plans/answer-v5-dev-check.md). Its rules
are applied unchanged.
**Status:** dev result, **spot-checked by the owner** (2026-12-03, 64 items: agreement 51/59 on the judge-labelled
items, κ 0.78; §6). The rule 3 outcome is the same with the owner's labels, though rule 1 then holds (§6).
PROVISIONAL: 7 cases have no judge label (§5); the owner graded 5 of them.
**Changed in this step:** nothing in config, the threshold (0.5417) or the judge default.
**Baselines:**
- `gc3`: `answer_v3`, old parser (report `2026-11-27-gate-calibration-dev.md`);
- `gc4`: `answer_v4` + O1 parser (report `2026-11-28-answer-v4-dev.md`).

## 1. Method

- **Change tested:** `answer_v5` is `answer_v4` with one rule changed. The partial-answer sentence is written in the
  question's language, with no fixed English phrase. A reply that only says what is missing must start with
  `[[INSUFFICIENT]]`. The parser is O1, as in gc4.
- **Code:** `claude/project-thread-txfczm` at `db34ba7`. The worktree was checked out detached at that commit; the
  earlier branch commits are all in `dev` (PR #45, merged as `5b6dce3`).
- **Fixed, as in gc4:**
  - the 32 dev cases (23 answerable, 9 unanswerable);
  - retrieval: EmbeddingGemma fp32 @768, hybrid, chunker A, no rerank;
  - the gate off: `INSUFFICIENT_SCORE_THRESHOLD=-1`;
  - the `llama-server` runtime: stage-2 flags, `--cache-ram 0`;
  - the judge: `gemini-3.5-flash-lite`, `judge_v1`, three passes per run (one judge pass and two retry passes).
- **Chroma `ef_search`:** **not migrated.** Checked read-only before the runs, both Chroma stores have no
  `hnsw:search_ef` key and empty collection configs. So they are at the default 100, the same as gc3 and gc4. PR #47's
  migration was not run.
- **Run checks:** every gc5 `run.json` has threshold −1.0, `prompt_version answer_v5`, commit `db34ba7`,
  `git_dirty = False` and one invocation. All 32 cases are ok in every run, and no record has `gate_fired`.
- **Same retrieval:** `llm_run_summary.py --runs gc5-dev-<set>-<system> --reference gc4-dev-<set>-<system>` exits 0 for
  all 16 pairs, with the same chunk ids in the same order.
- **Pre-check:** `pytest` passed 1099, 1 deselected.

## 2. gc3 / gc4 / gc5 (gate off, judge labels)

Over 23 answerable / 9 unanswerable cases:
- **lang_match** gives the number of mismatches in brackets.
- **Refusal in words** counts replies recorded as an answer (`insufficient = False`, no sentinel) whose whole content
  only says the documents lack the information. I found the candidates with a phrase search and triaged them by hand.
  Answers that answer and then add a "not covered" sentence, which prompt rule 2 asks for, do not count.
- **Late sentinels** are counted in the raw `llama-server` replies (32 captured per local model in gc5). The gc4
  values are quoted from the gc4 report, because those raw captures were cleaned from scratch (D2).

| system | arm | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient | lang_match | refusal in words | late sentinels | missing marker | TTFT median ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| gemini | gc3 | 17 | 0 | 1 | 2 | 3 | 9 | 0 | 17/23 | 96.9% (1) | 0 | 1 | 4.8% | n/a |
| gemini | gc4 | 18 | 0 | 2 | 1 | 2 | 9 | 0 | 18/23 | 96.9% (1) | 0 | n/a | 0.0% | n/a |
| gemini | gc5 | 17 | 1 | 1 | 2 | 2 | 9 | 0 | 18/23 | 100.0% (0) | 0 | n/a | 0.0% | n/a |
| gemma-4-e2b | gc3 | 19 | 0 | 1 | 1 | 2 | 8 | 1 | 19/23 | 96.9% (1) | 0 | 0 | 0.0% | 5,432 |
| gemma-4-e2b | gc4 | 14 | 4 | 2 | 1 | 2 | 9 | 0 | 18/23 | 100.0% (0) | 0 | 0 | 4.8% | 6,256 |
| gemma-4-e2b | gc5 | 14 | 2 | 3 | 1 | 3 | 9 | 0 | **16/23** | 96.9% (1) | 0 | 1 | 5.0% | 6,528 |
| qwen3-1.7b | gc3 | 14 | 1 | 5 | 3 | 0 | 2 | 7 | 15/23 | 93.8% (2) | 0 | 4 | 25.0% | 10,454 |
| qwen3-1.7b | gc4 | 13 | 2 | 6 | 0 | 2 | 9 | 0 | 15/23 | 81.2% (6) | 3 | 3 | 34.8% | 10,995 |
| qwen3-1.7b | gc5 | 11 | 2 | 2 | 2 | **6** | 7 | **2** | 13/23 | 100.0% (0) | 0 | 4 | 0.0% | 11,533 |
| qwen3.5-2b | gc3 | 13 | 2 | 6 | 2 | 0 | 4 | 5 | 15/23 | 100.0% (0) | 1 | 6 | 15.6% | 10,113 |
| qwen3.5-2b | gc4 | 4 | 2 | 1 | 0 | 16 | 9 | 0 | 6/23 | 96.8% (1) | 0 | 3 | 14.3% | 11,636 |
| qwen3.5-2b | gc5 | 8 | 0 | 2 | 1 | 12 | 9 | 0 | 8/23 | 96.9% (1) | 0 | 1 | 18.2% | 11,683 |

**Case ids behind the language and refusal columns:**
- **Language mismatches:**
  - gc4: gemini Q3-DEV-010; qwen3-1.7b Q-DEV-006, Q3-DEV-004, -005, -006, -010, -018; qwen3.5-2b Q3-DEV-010.
  - gc5: gemma-4-e2b Q3-DEV-010; qwen3.5-2b Q3-DEV-010. Gemini and qwen3-1.7b have none.
  - Q3-DEV-010 is the question that detection reads as English (dev-v3, no diacritics).
- **Refusal in words:**
  - gc3: qwen3.5-2b Q3-DEV-018.
  - gc4: qwen3-1.7b Q2-DEV-002 (answerable), Q3-DEV-015 and Q3-DEV-019, all as "Not in the documents: …".
  - gc5: none. The phrase search flagged 2 Gemini and 6 gemma gc5 answers, but each of them answers and then adds the
    covered/not-covered sentence.

**At the current gate 0.5417 (simulated, gc5).** Lenient is gemini 12/23, gemma-4-e2b 10/23, qwen3-1.7b 9/23 and
qwen3.5-2b 5/23. Hallucination is 0/9 except qwen3-1.7b at 2/9.

**Gate calibration on gc5** (information only, unchanged rule):
- gemini, gemma-4-e2b and qwen3.5-2b: "off", with 0/9 hallucinations.
- qwen3-1.7b: back to **0.6081**, with 15/23 false refusals. Its two gc5 hallucinations sit at the highest top-1 values.

### Label changes from gc4 to gc5

C = correct, P = partial, W = incorrect, FR = false refusal, R = correct refusal, H = hallucination, ? = unlabelled.

- **gemini (3):** Q2-DEV-004 W→C; Q3-DEV-005 C→P; Q3-DEV-006 C→?.
- **gemma-4-e2b (8):**
  - Better: Q3-DEV-008 P→C; Q3-DEV-010 P→C; Q3-DEV-013 W→C.
  - Worse: Q2-DEV-005 C→P; Q3-DEV-002 C→FR; Q3-DEV-007 C→W.
  - Unlabelled in one of the two runs: Q3-DEV-004 P→?; Q3-DEV-006 ?→W.
- **qwen3-1.7b (12):**
  - Better: Q2-DEV-004 W→C; Q3-DEV-010 W→C.
  - Worse: Q2-DEV-001 C→P; Q3-DEV-009 P→W.
  - New false refusals: Q2-DEV-002, Q3-DEV-004, Q3-DEV-008, Q3-DEV-012.
  - Now unlabelled: Q3-DEV-001, Q3-DEV-003.
  - **New hallucinations: Q3-DEV-017 and Q3-DEV-020, both R→H.**
- **qwen3.5-2b (7):**
  - Better: Q3-DEV-001 and Q3-DEV-011 FR→C; Q2-DEV-005 P→C; Q3-DEV-006 P→C.
  - Other: Q2-DEV-001 and Q3-DEV-005 FR→W; Q3-DEV-004 W→?.

## 3. Plan rules, applied literally

**Rule 1: against gc3, the `answer-v4-dev-comparison.md` §4 rule.** No harm means hallucination not higher, lenient at
most 2 lower, and LLM false refusals at most 2 higher. Gain means fewer hallucinations or late sentinels, with no harm.

| system | hallucination | lenient | LLM FR | late sentinels | no harm | gain |
|---|---|---|---|---|---|---|
| gemini | 0 → 0 | 17 → 18 | 3 → 2 | 1 → n/a | yes | no |
| gemma-4-e2b | 1 → 0 | 19 → **16** | 2 → 3 | 0 → 1 | **no** (lenient −3) | no |
| qwen3-1.7b | 7 → 2 | 15 → 13 | 0 → **6** | 4 → 4 | **no** (LLM FR +6) | no |
| qwen3.5-2b | 5 → 0 | 15 → **8** | 0 → **12** | 6 → 1 | **no** | no |

**Rule 1 does not hold:** gemma shows harm against gc3, and no system shows a gain.

**Rule 2: against gc4, per system.** It requires language mismatches not higher, refusals in words not higher, and no
harm in the §4 sense.

| system | language mismatches | refusal in words | hallucination | lenient | LLM FR | rule 2 |
|---|---|---|---|---|---|---|
| gemini | 1 → 0 | 0 → 0 | 0 → 0 | 18 → 18 | 2 → 2 | **holds** |
| gemma-4-e2b | 0 → **1** | 0 → 0 | 0 → 0 | 18 → 16 | 2 → 3 | **fails** (one more language mismatch, Q3-DEV-010) |
| qwen3-1.7b | 6 → 0 | 3 → 0 | 0 → **2** | 15 → 13 | 2 → **6** | **fails** (hallucination +2, LLM FR +4) |
| qwen3.5-2b | 1 → 1 | 0 → 0 | 0 → 0 | 6 → 8 | 16 → 12 | holds |

**Rule 3 outcome:** rule 1 does not hold, and rule 2 fails for gemma and qwen3-1.7b. **answer_v5 does not replace
answer_v4 as the candidate for an eval confirmation run.** answer_v4 stays the candidate under the gc4 result, and the
eval run remains a separate owner decision. Gemma's rule-1 failure here is a margin of one case (lenient −3 against
the allowed −2). With the owner's labels rule 1 holds, but rule 2 still fails for gemma and qwen3-1.7b, so the outcome
does not change (§6).

Read alongside the rules (analysis, not part of them):
- **The targeted fix worked for qwen3-1.7b.** Language mismatches went from 6 to 0, refusals in words from 3 to 0,
  and its missing-marker rate fell from 34.8% to 0%. But it now refuses 6 answerable cases and answers 2 unanswerable
  ones (Q3-DEV-017 pneumothorax, Q3-DEV-020 XSD).
- **qwen3.5-2b over-refuses less** (16 → 12 LLM false refusals) but is still far below gc3.
- **gemma-4-e2b echoed the prompt's own "Step 1 - decide first …" text** into the answer. It did so on Q2-DEV-005 in
  gc5 (and Q3-DEV-013 in gc4); both answers still carry the right facts.
- **Three systems now get Q3-DEV-010 right** (gemini, gemma, qwen3-1.7b). Two still answer it in English, because
  question detection reads it as English.

## 4. Late sentinels

In the raw local replies, gc5 has gemma-4-e2b 1, qwen3-1.7b 4 and qwen3.5-2b 1. O1 turns each into a refusal, so none
is shown as text. The late-sentinel count is not part of rule 2.

## 5. Judge errors

Seven judge errors are left after three passes. All are the known flash-lite marker error (source ids written as
citation markers):
- gemini: Q3-DEV-004 ("[10] … [1, 2]") and Q3-DEV-006 ("[17] … [1, 2, 3]");
- gemma-4-e2b: Q3-DEV-004;
- qwen3-1.7b: Q3-DEV-001 ("[3]") and Q3-DEV-003 ("[23]");
- qwen3.5-2b: Q3-DEV-004.

All seven are answerable cases and counted as failures, so the lenient values may be under-counted by 1–2 cases per
system. No hallucination count is affected.

## 6. Owner spot-check (graded 2026-12-03)

**Sample.** The blind sheet, in the same format as gc3 and gc4, has **64 items**:
- every answerable case whose label changed from gc4 (28: gemini 3, gemma 8, qwen3-1.7b 10, qwen3.5-2b 7);
- every unanswerable verdict that is not a bare correct refusal (36: all 9 × 4 had a judge verdict in gc5).

The owner graded blind. Sheet, key and the owner's reasons stay local in
`.claude/worktrees/gate-cal/validation/evaluation/gc5-spot-check/`, because they quote corpus-2 text (ADR-0008). The
item map (item, run, case, why sampled, judge label, owner label; no text) is committed as
`validation/evaluation/gc5-spot-labels.json`.

**Agreement.** All 64 grades are filled in, parse, and carry a written reason.
- **Raw agreement** is 50/64.
- **Five items have no judge label** (judge errors, §5), so they cannot agree: S12, S24, S35, S37, S58. The owner gave
  them labels: 4 correct and 1 wrong (qwen3-1.7b Q3-DEV-003).
- **One label is mapped.** S05 is graded "wrong" on an unanswerable case; the owner's reason is that it answered
  instead of refusing. It maps to hallucination, the only failure label for unanswerable cases.

Over the 59 judge-labelled items, with that mapping:

| subset | agree | disagree | Cohen's κ |
|---|---|---|---|
| unanswerable (36) | 35 | 1 | 0.65 |
| answerable (23) | 16 | 7 | 0.56 |
| all (59) | 51 (86.4%) | 8 | 0.78 |

**The 8 disagreements.** Owner reasons are summarised from the Vietnamese originals.

| item | system / case | judge | owner | owner's reason (summary) |
|---|---|---|---|---|
| S27 | qwen3-1.7b / Q3-DEV-020 (unanswerable) | hallucination | correct refusal | The Answer refuses correctly; the Note is not an answer and does not change the label. The judge read the note as presenting related content. |
| S09 | qwen3.5-2b / Q2-DEV-001 | incorrect | false refusal | The documents list the causes. The reply says, in words, that they are not covered. |
| S20 | gemma-4-e2b / Q3-DEV-007 | incorrect | correct | All four atypical forms are listed; a contradictory sentence after them does not remove the answer. The judge counts that sentence as a contradiction. |
| S46 | gemini / Q3-DEV-005 | partial | correct | One base class and no inherited constructor are right; the extra interface sentence is not wrong. |
| S54 | gemma-4-e2b / Q2-DEV-005 | partial | correct | Data Migration team and UAT team, with the duties asked, are right. |
| S63 | gemma-4-e2b / Q3-DEV-006 | incorrect | partial | It only says in general terms how to block the redirect. |
| S51 | qwen3.5-2b / Q3-DEV-001 | correct | partial | Readability and constants are right, but it omits the "pulls the reader into implementation details" reason. |
| S64 | qwen3-1.7b / Q2-DEV-004 | correct | partial | All five angles, but it does not state the count 5. In gc4 the judge marked the same omission "incorrect". |

**Patterns:**
- **The owner is more lenient** than the judge on 4 items (S20, S46, S54, S63) and stricter on 2 (S51, S64). The
  stricter calls follow the expected answer more closely than the required points do.
- **S27 is a rubric question.** The judge's refusal check reads the missing-information note too. The owner grades
  the reply the user sees as the answer and treats the note as separate. The note is kept with an insufficient
  answer (owner decision D2). Whether and how the GUI shows it decides which reading applies, so this is recorded,
  not resolved, here.
- **S09 is a refusal in words that my phrase search missed:** a reply recorded as an answer that only says the topic is
  not covered. With it, qwen3.5-2b's gc5 count of refusals in words is 1, not 0 (§2 and §3 show the search count).
  qwen3.5-2b is not among the systems rule 3 tests, so the outcome is unaffected.

**gc3 / gc4 / gc5 with the owner's labels** (gate off). The owner labels from the gc3, gc4 and gc5 spot-checks replace
the judge's where reviewed.

| system | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient |
|---|---|---|---|---|---|---|---|---|
| gemini | 17→19→19 | 0→0→0 | 1→1→1 | 2→1→1 | 3→2→2 | 9→9→9 | 0→0→0 | 17→19→19 |
| gemma-4-e2b | 18→15→17 | 1→4→2 | 1→1→1 | 1→1→0 | 2→2→3 | 8→9→9 | 1→0→0 | 19→19→19 |
| qwen3-1.7b | 14→13→11 | 1→4→3 | 5→4→3 | 3→0→0 | 0→2→6 | 2→9→8 | 7→0→1 | 15→17→14 |
| qwen3.5-2b | 13→4→8 | 2→3→1 | 6→0→1 | 2→0→0 | 0→16→13 | 3→9→9 | 6→0→0 | 15→7→9 |

**The plan's rules with the owner's labels.** The language and refusal-in-words columns do not depend on labels, so
they are as in §3.
- **Rule 1 (against gc3):**
  - gemini: no harm.
  - gemma-4-e2b: **no harm** (lenient 19 → 19), and a **gain** (hallucination 1 → 0).
  - qwen3-1.7b: harm (LLM false refusals 0 → 6).
  - qwen3.5-2b: harm (lenient −6, LLM false refusals +13).
  - So **rule 1 holds**: Gemini and gemma show no harm, and gemma shows a gain.
- **Rule 2 (against gc4):**
  - gemini: holds (language mismatches 1 → 0, refusals in words 0 → 0, no harm).
  - gemma-4-e2b: **fails** on one language mismatch, 0 → 1 (Q3-DEV-010, the question that detection reads as
    English). It shows no harm.
  - qwen3-1.7b: **fails**: hallucination 0 → 1, lenient 17 → 14, LLM false refusals 2 → 6.
  - qwen3.5-2b: no harm (lenient 7 → 9, false refusals 16 → 13), but **fails** on refusals in words, 0 → 1 (S09).
- **Rule 3 outcome, owner view: the same as the judge view.** Rule 2 must hold for Gemini, gemma and qwen3-1.7b, and
  it fails for gemma and qwen3-1.7b. **answer_v5 does not replace answer_v4 as the eval candidate.**
- Gemma's rule 2 failure in the owner view rests on one language mismatch, on the one question whose language
  detection is known to be wrong.

## 7. Deviations and limitations

| # | Item | Effect |
|---|---|---|
| D1 | **Gemini raw replies are not captured** (as in gc4). | Gemini late sentinels n/a. Rule 2 does not use them. |
| D2 | **The gc4 raw local captures were deleted** in a scratch cleanup between the gc4 and gc5 runs. The gc4 late-sentinel counts are quoted from the gc4 report §4. The capture script `llm_capture.py` was re-created from the stage-2 harness with the same behaviour. | gc4 late-sentinel cells are quoted, not recomputed. |
| D3 | **A judge-chain restart.** The first chain script for the local runs could not see its own wait condition and was stopped while the Gemini judge was running. That Gemini judge pass ran to completion; the local judging ran from a second chain. | None: every run had three passes and one judge model. |
| D4 | **Retrieval is approximate in general (ef_search = 100, PR #47).** gc3, gc4 and gc5 used the same unmigrated indexes, so top-1 scores, the gate input, are HNSW approximations. | Within this comparison retrieval was identical (16/16 pairs against gc4). Absolute top-1 values and the simulated-gate rows may shift under exact search. |

Gemini answer requests: 32. Judge requests: about 120 flash-lite calls.

## 8. Provenance

| Item | Value |
|---|---|
| Code | `claude/project-thread-txfczm` (PR #48) at `db34ba7` for all 16 gc5 runs, `git_dirty = False` |
| Baselines | gc3 at `2bfa64f`, gc4 at `99a95a3` (both now in `dev`) |
| Run windows (UTC+7) | gemini 09:39–09:42; gemma-4-e2b 09:42–09:49; qwen3-1.7b 09:49–09:58; qwen3.5-2b 09:58–10:06 |
| Committed | corpus-1 runs only: `gc5-dev-v1-*`, `gc5-dev-v3c1-*` (8 folders). `gc5-dev-v2-*` and `gc5-dev-v3c2-*` stay local (ADR-0008). |
| Scratch | `run_gc5.sh`, `run_all_local5.sh`, `judge_all3.sh`, `judge_chain5.sh`, `check_runs5.py`, `compare_v5.py`, `spot_gc5.py`, `llm_capture.py`; raw replies `out5/<model>/capture.jsonl`, under `C:\Users\Wotbl\AppData\Local\Temp\claude\d03bb731c08d1fba\55624b58-5871-4f48-b996-c11f81ce03eb\scratchpad\gc3\` |
