# answer_v4 against answer_v3 on eval: confirmation run

**Runs:** 2026-12-03, 20:03–22:06 (UTC+7): 18 gate-off runs `cf-eval-{v1,v2,v2c1}-{v3,v4}-<system>`.
**Plan (fixed before the runs):** [`docs/plans/answer-v4-eval-confirmation.md`](../plans/answer-v4-eval-confirmation.md). Its
§5 rule is applied unchanged.
**Status:**
- Gemini and gemma are complete and judged. **The §5 outcome is decided by them.**
- qwen3-1.7b (information only) is now **fully judged**. The judge's daily quota ran out on 2026-12-03, and its judging
  finished on 2026-12-04 after the reset, with the same judge model (§6).
- Judge verdicts are **spot-checked by the owner** (2026-12-05, 337 items). **The §5 outcome is the same with the owner's labels** (§7).

**Changed in this step:** nothing in config, the threshold (0.5417) or the default prompt.

## 1. Outcome (plan §5, judge labels)

**answer_v4 is not proposed. answer_v3 stays the default text-format prompt.**

The condition that failed is **gemma-4-e2b: no harm**. Arm B (answer_v4) against arm A (answer_v3):

| | gate off | at 0.5417 | allowed |
|---|---|---|---|
| lenient accuracy | 79 → **59** (−20) | 63 → **47** (−16) | at most −3 |
| LLM false refusals | 7 → **26** (+19) | 5 → **18** (+13) | at most +3 |
| hallucination | 1 → 0 | 1 → 0 | not higher |

Gemini shows no harm and improves sharply: lenient 75 → 85 and LLM false refusals 16 → 7, gate off. But it shows no
gain in the §5 sense. Its hallucinations are 0 in both arms, and its late sentinels are not measurable (§8 D2). The rule
needs no harm for **both** Gemini and gemma, so it fails on gemma alone. The owner decides what to adopt.

## 2. Method

- **Arms:** A uses `answer_v3` and B uses `answer_v4`, both with the current O1 parser, so only the prompt changes.
- **Code and index:** `eval/answer-v4-confirmation` at `e8d3b79` (`dev`), after the ef_search migration of 2026-12-03:
  `CHROMA_EF_SEARCH=1000`, all 7 collections migrated.
- **Questions:**
  - eval-v1 (36) and eval-v2 (72), tags `eval-freeze-v1` / `eval-freeze-v2.1`: 108 cases, 94 answerable and 14
    unanswerable, per system and arm.
  - eval-v2 mixes corpora (58 corpus-2 and 14 corpus-1 cases), and `run_eval.py` searches one corpus per run. So each
    eval-v2 arm is two runs: `cf-eval-v2-*` (58) and `cf-eval-v2c1-*` (14), as in stage 2. That makes **18 runs
    instead of 12**, with the same 648 answers (deviation D1). Tables marked "v2" pool both.
- **Retrieval:** EmbeddingGemma fp32 @768, hybrid, chunker A, `RERANK_PROVIDER=none`, top-k 5.
- **Gate:** off (`INSUFFICIENT_SCORE_THRESHOLD=-1`); 0.5417 is simulated on `top1_score`.
- **Systems:**
  - `gemini-3.5-flash-lite`, `gemma-4-e2b-it-q4_k_m` and `qwen3-1.7b-q4_k_m` (the last for information only).
  - Runtime: the stage-2 `llama-server` flags with `--cache-ram 0`, restarted for each arm.
- **Run checks:** every `run.json` has threshold −1.0, the right `prompt_version`, commit `e8d3b79`, `git_dirty = False`
  and one invocation. All cases are ok, and no record has `gate_fired`.
- **Same retrieval:** `llm_run_summary.py --runs B --reference A` exits 0 for all 9 pairs (3 systems × 3 sets).
- **Judge (A5 fallback, whole table):**
  - The primary `gemini-3.8-flash` (`JUDGE_API_KEY`) failed 4 cases in a row with HTTP 503 after retries, then hit a 429. That meets A5's "3 cases in a row" trigger.
  - Every run was therefore judged with **`gemini-3.5-flash-lite`**, `judge_v1`. The 5 partial 3.8-flash lines are
    archived (`judgements.gemini-3.8-flash-partial.jsonl`) and not counted.
  - Each run got three passes: one judge pass and two retry passes.
- **Pre-check:** `pytest` passed 1128, 1 skipped, 1 deselected.

## 3. Results, all 108 cases (judge labels)

Answerable n = 94, unanswerable n = 14. "FR gate" counts answerable cases the simulated gate refuses before the LLM.

### Gate off

| system | arm | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient | strict |
|---|---|---|---|---|---|---|---|---|---|---|
| gemini | v3 | 69 | 6 | 2 | 1 | 16 | 14 | 0/14 | 75/94 | 69/94 |
| gemini | v4 | 79 | 6 | 0 | 2 | 7 | 14 | 0/14 | **85/94** | 79/94 |
| gemma-4-e2b | v3 | 59 | 20 | 5 | 3 | 7 | 13 | 1/14 | 79/94 | 59/94 |
| gemma-4-e2b | v4 | 43 | 16 | 6 | 3 | **26** | 14 | 0/14 | **59/94** | 43/94 |
| qwen3-1.7b | v3 | 52 | 21 | 16 | 2 | 3 | 5 | 9/14 | 73/94 | 52/94 |
| qwen3-1.7b | v4 | 41 | 21 | 16 | 1 | 15 | 10 | 4/14 | 62/94 | 41/94 |

### At the current gate 0.5417 (simulated; FR gate = 21 answerable for every system and arm)

| system | arm | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient | strict |
|---|---|---|---|---|---|---|---|---|---|---|
| gemini | v3 | 52 | 6 | 2 | 1 | 12 | 14 | 0/14 | 58/94 | 52/94 |
| gemini | v4 | 60 | 6 | 0 | 2 | 5 | 14 | 0/14 | 66/94 | 60/94 |
| gemma-4-e2b | v3 | 46 | 17 | 2 | 3 | 5 | 13 | 1/14 | 63/94 | 46/94 |
| gemma-4-e2b | v4 | 33 | 14 | 5 | 3 | 18 | 14 | 0/14 | 47/94 | 33/94 |
| qwen3-1.7b | v3 | 41 | 15 | 13 | 2 | 2 | 12 | 2/14 | 56/94 | 41/94 |
| qwen3-1.7b | v4 | 34 | 16 | 12 | 1 | 10 | 13 | 1/14 | 50/94 | 34/94 |

### Per eval set, gate off (lenient / LLM FR / hallucination)

| system | arm | v1 (32 ans / 4 unans) | v2 (62 ans / 10 unans) |
|---|---|---|---|
| gemini | v3 | 23 / 8 / 0 | 52 / 8 / 0 |
| gemini | v4 | 28 / 4 / 0 | 57 / 3 / 0 |
| gemma-4-e2b | v3 | 23 / 6 / 1 | 56 / 1 / 0 |
| gemma-4-e2b | v4 | 17 / 11 / 0 | 42 / 15 / 0 |
| qwen3-1.7b | v3 | 23 / 2 / 2 | 50 / 1 / 7 |
| qwen3-1.7b | v4 | 17 / 7 / 1 | 45 / 8 / 3 |

gemma's harm shows in both sets, most of all in v2 (LLM false refusals 1 → 15).

### Other metrics, all sets

| system | arm | late sentinels (raw) | refusal in words (no sentinel, no marker) | missing marker | lang_match | TTFT median ms |
|---|---|---|---|---|---|---|
| gemini | v3 | n/a (D2) | 0 | 1.3% | 100.0% | n/a |
| gemini | v4 | n/a (D2) | 0 | 0.0% | 100.0% | n/a |
| gemma-4-e2b | v3 | 0 | 0 | 1.1% | 100.0% | 5,768 |
| gemma-4-e2b | v4 | 18 | 0 | 1.5% | 100.0% | 6,558 |
| qwen3-1.7b | v3 | 7 | 1 | 6.9% | 96.3% (4) | 10,662 |
| qwen3-1.7b | v4 | 4 | 37 | 41.1% | 88.9% (12) | 11,112 |

"Refusal in words" counts answers recorded as an answer, with no sentinel and no citation marker, whose text says the
documents lack the information. This is the automatic count; on dev these were triaged by hand.

## 4. What the change does (analysis, not part of the rule)

- **gemma-4-e2b over-refuses under answer_v4 on eval,** as qwen3.5-2b did on dev.
  - 19 more answerable cases are refused by the LLM.
  - 18 of its raw replies hold a late sentinel, which O1 turns into a refusal; there were 0 under v3.
  - Its one v3 hallucination (Q-EVAL-033) becomes a correct refusal.
  - The decide-first step seems to make it doubt passages it used correctly under v3. Of its 48 label changes, 19 are
    correct or partial answers that become false refusals.
- **Gemini gains from the same prompt.**
  - 9 fewer LLM false refusals, and lenient +10.
  - Eight of its 20 label changes are false refusal → correct.
  - So the prompt is not uniformly harmful: it shifts each model's refusal boundary in a different direction.
- **On dev, answer_v4 had looked neutral for gemma** (lenient 19 → 18, gc4). On held-out eval it is clearly harmful
  for gemma. That is the optimism the plan anticipated (§1).
- **qwen3-1.7b (information only) moves the same way as on dev.**
  - Fewer hallucinations: 9 → 4 of 14 gate off, 2 → 1 at 0.5417.
  - But more refusals of answerable cases: LLM false refusals 3 → 15, and lenient 73 → 62.
  - Under the §5 definitions it would show harm (lenient −11, LLM false refusals +12).
  - Under v4 it writes refusals in words without the sentinel (37 automatic candidates). Its `lang_match` falls to
    88.9%, and its missing-marker rate rises to 41.1%.

## 5. Stage-2 thresholds, information only (`local-llm-preregistration.md` §4; gate off; RAM not measured here)

| model | arm | lenient vs Gemini same arm (≥ −10 pp) | strict (≥ −15 pp) | hallucination ≤ 1/14 | LLM FR ≤ 10% | missing marker ≤ 10% | lang ≥ 95% | TTFT ≤ 15 s |
|---|---|---|---|---|---|---|---|---|
| gemma-4-e2b | v3 | 79 vs 75: +4.3 pp ✓ | 59 vs 69: −10.6 pp ✓ | 1 ✓ | 7/94 = 7.4% ✓ | 1.1% ✓ | 100% ✓ | 5.8 s ✓ |
| gemma-4-e2b | v4 | 59 vs 85: −27.7 pp ✗ | 43 vs 79: −38.3 pp ✗ | 0 ✓ | 26/94 = 27.7% ✗ | 1.5% ✓ | 100% ✓ | 6.6 s ✓ |
| qwen3-1.7b | v3 | 73 vs 75: −2.1 pp ✓ | 52 vs 69: −18.1 pp ✗ | 9 ✗ | 3/94 = 3.2% ✓ | 6.9% ✓ | 96.3% ✓ | 10.7 s ✓ |
| qwen3-1.7b | v4 | 62 vs 85: −24.5 pp ✗ | 41 vs 79: −40.4 pp ✗ | 4 ✗ | 15/94 = 16.0% ✗ | 41.1% ✗ | 88.9% ✗ | 11.1 s ✓ |

This does not reopen the stage-2 selection. It is reported because the plan asks for it.

## 6. Judge status and errors

- **Gemini and gemma (12 runs):** fully judged with flash-lite, three passes. Judge errors left, counted as failures:
  - gemini v3: Q2-EVAL-063;
  - gemini v4: Q2-EVAL-061, Q2-EVAL-066;
  - gemma v3: Q-EVAL-026, Q2-EVAL-064, Q2-EVAL-065;
  - gemma v4: Q2-EVAL-048, Q2-EVAL-059, Q2-EVAL-066.

  None of them changes the §5 outcome: gemma's lenient gap (−20) and LLM false-refusal gap (+19) are far beyond
  these 3 + 3 cases.
- **qwen3-1.7b (6 runs): complete.**
  - On 2026-12-03, `cf-eval-v1-v3-qwen3-1.7b` was judged on its first pass. The other five runs got 0–1 verdicts
    before `gemini-3.5-flash-lite` returned the daily quota 429 (`GenerateRequestsPerDayPerProjectPerModel-FreeTier`) at
    about 22:13.
  - Under A5 and the plan, a daily 429 is not a fallback trigger. Judging was paused (owner, 2026-12-04 06:26) and
    resumed on the owner's word on 2026-12-04, 17:51–18:31, with the same judge model.
  - Each run then got three passes; `cf-eval-v1-v3-qwen3-1.7b` got four in total.
  - Judge errors left: v3 Q-EVAL-025 and Q2-EVAL-061; v4 Q2-EVAL-049.

## 7. Owner spot-check (graded 2026-12-05)

**Sample (plan §6):**
- **Part 1, Gemini and gemma, 213 items:** 56 unanswerable verdicts that are not bare refusals; 134 items for the 67
  answerable cases whose label differs between A and B (both answers); 23 items, a seeded 10% of the rest.
- **Part 2, qwen3-1.7b, 124 items:** 28 unanswerable; 86 items for 43 differing cases; 10 random.
- **Local only:** sheets, keys and reasons stay in `.claude/worktrees/eval-cf/validation/evaluation/cf-spot-check-part{1,2}/`
  (corpus-2 text, ADR-0008).
- **Committed:** the item maps (item, run, case, why sampled, judge label, owner label; no text), as
  `validation/evaluation/cf-spot-labels-part1.json` and `cf-spot-labels-part2.json`.

**How the owner graded.** All 337 grades are filled in and parse. The owner used four labels, each with one fixed
reason:

| owner grade | items | fixed reason (summary) |
|---|---|---|
| correct | 198 | "the answer matches the expected information" |
| correct refusal | 65 | "correct refusal, the documents lack the information" |
| false refusal | 55 | "the documents have the answer, but the reply refuses" |
| wrong | 19 | "the answer does not address what was asked" |

**No item was graded "partial".** So an answer the judge rates partially correct is graded either correct or wrong by
the owner. That is the main source of disagreement below: a difference of scale, not a judge misreading. The reasons
are fixed per label, so they give no item-level explanation.

Mapping, as in gc5:
- "wrong" on an unanswerable case counts as hallucination (it answered instead of refusing);
- 12 items with no judge label (judge errors) were graded by the owner, all "correct". They are used in the owner view
  and excluded from agreement.

**Agreement** over judge-labelled items:

| sheet | subset | n | agree | Cohen's κ |
|---|---|---|---|---|
| part 1 (Gemini, gemma) | unanswerable | 56 | 56 | 1.00 |
| part 1 | answerable | 148 | 109 (73.6%) | 0.54 |
| part 1 | all | 204 | 165 (80.9%) | 0.73 |
| part 2 (qwen3-1.7b) | unanswerable | 28 | 21 | 0.51 |
| part 2 | answerable | 93 | 47 (50.5%) | 0.29 |
| part 2 | all | 121 | 68 (56.2%) | 0.45 |

**The 92 disagreements by type:**

| system | judge → owner | items |
|---|---|---|
| qwen3-1.7b | partial → correct | 26 |
| gemma-4-e2b | partial → correct | 20 |
| qwen3-1.7b | incorrect → correct | 17 |
| gemma-4-e2b | incorrect → correct | 9 |
| gemini | partial → correct | 8 |
| qwen3-1.7b | correct refusal → hallucination | 6 |
| qwen3-1.7b | incorrect → false refusal | 3 |
| gemini | incorrect → correct | 2 |
| qwen3-1.7b | hallucination → correct refusal | 1 |

- **Answerable:** the owner is more lenient. 82 of 85 answerable disagreements move up to correct, and 3 are re-read
  as refusals in words.
- **Unanswerable:** on qwen3-1.7b the owner is stricter. 6 replies the judge accepted as refusals are graded "wrong"
  (answered): Q-EVAL-033 (v4), Q-EVAL-034 (v3 and v4), Q2-EVAL-031, Q2-EVAL-033, Q2-EVAL-070 (v4). One is graded the
  other way: Q2-EVAL-071 (v4). On Gemini and gemma, owner and judge agree on all 56 unanswerable items.

**Results with the owner's labels** (gate off; owner label where reviewed, judge label elsewhere):

| system | arm | correct | partial | incorrect | unlabelled | FR LLM | correct refusal | hallucination | lenient |
|---|---|---|---|---|---|---|---|---|---|
| gemini | v3 | 76 | 2 | 0 | 0 | 16 | 14 | 0/14 | 78/94 |
| gemini | v4 | 85 | 2 | 0 | 0 | 7 | 14 | 0/14 | 87/94 |
| gemma-4-e2b | v3 | 77 | 9 | 1 | 0 | 7 | 13 | 1/14 | 86/94 |
| gemma-4-e2b | v4 | 60 | 7 | 1 | 0 | **26** | 14 | 0/14 | **67/94** |
| qwen3-1.7b | v3 | 76 | 8 | 7 | 0 | 3 | 4 | 10/14 | 84/94 |
| qwen3-1.7b | v4 | 63 | 8 | 5 | 0 | 18 | 6 | 8/14 | 71/94 |

At 0.5417 (owner view), lenient goes gemini 61 → 68, gemma-4-e2b 68 → 55 and qwen3-1.7b 66 → 55. LLM false
refusals go gemini 12 → 5, gemma-4-e2b 5 → 18 and qwen3-1.7b 2 → 13.

**Plan §5 with the owner's labels:**
- **gemini:** no harm (gate off and at 0.5417); no gain (hallucination 0 → 0).
- **gemma-4-e2b: harm.** Lenient 86 → 67 gate off and 68 → 55 at 0.5417. LLM false refusals 7 → 26 and 5 → 18.
- **qwen3-1.7b (information only): harm.** Lenient 84 → 71, LLM false refusals 3 → 18.
- **Outcome, owner view: the same as the judge view.** answer_v4 is not proposed, and answer_v3 stays. The condition
  that fails is gemma-4-e2b "no harm". The owner's more lenient grading raises every system's level by a few cases
  but leaves the A-to-B gaps nearly unchanged: gemma lenient −20 (judge) and −19 (owner).

## 8. Deviations

| # | Deviation | Effect |
|---|---|---|
| D1 | **18 runs instead of 12.** eval-v2 needs one run per corpus (58 corpus-2 + 14 corpus-1 cases). The extra `cf-eval-v2c1-*` runs hold the same cases the plan's `cf-eval-v2-*` would. | None on the case set or the answers (108 per system and arm). |
| D2 | **Gemini raw replies are not captured,** so its late sentinels are n/a. | Gemini's "gain" can only come from hallucination (0 → 0), so Gemini shows no gain. The outcome does not depend on it, because gemma fails "no harm". |
| D3 | **Judge fallback A5 for the whole table** (3.8-flash: 503 × 4, then 429). | One judge (`gemini-3.5-flash-lite`) in every table. |
| D4 | **qwen3-1.7b judged a day later.** The flash-lite daily quota ran out on 2026-12-03; judging resumed after the reset on 2026-12-04, with the same model. `cf-eval-v1-v3-qwen3-1.7b` got four passes instead of three. | One judge model across the table. qwen3-1.7b is information only, so the §5 outcome is unaffected. |

Gemini answer requests: 216 (108 × 2). Judge requests: flash-lite over two days (2026-12-03 and 2026-12-04), plus 15 calls to 3.8-flash.

## 9. Provenance

| Item | Value |
|---|---|
| Code | `eval/answer-v4-confirmation` at `e8d3b79` (`dev` after PR #50), `git_dirty = False` for all 18 runs |
| Index | ef_search 1000 (migrated 2026-12-03; dry-run shows 0 collections to change) |
| Run windows (UTC+7) | gemini v3 20:03–20:12, v4 20:12–20:20; gemma v3 20:20–20:40, v4 20:40–21:01; qwen3-1.7b v3 21:01–21:35, v4 21:35–22:06 |
| Committed | eval-v1 runs only: `cf-eval-v1-*` (6 folders). `cf-eval-v2-*` and `cf-eval-v2c1-*` stay local, as plan §3 commits only eval-v1. |
| Scratch | `run_cf.sh`, `run_all_cf.sh`, `judge_cf.sh`, `judge_chain_fl.sh`, `cf_compare.py`, `cf_spot.py`; raw local replies `out/<system>-<arm>/capture.jsonl`, under `C:\Users\Wotbl\AppData\Local\Temp\claude\d03bb731c08d1fba\55624b58-5871-4f48-b996-c11f81ce03eb\scratchpad\cf\` |
