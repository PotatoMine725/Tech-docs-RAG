# Upload projects: gate off vs 0.5417

**Run:** 2026-12-22, 19:28 to 19:35 (UTC+7), commit `220bff5`, one run per question and setting.
**Plan (fixed before the run):** [`docs/plans/upload-gate-check.md`](../plans/upload-gate-check.md). Its rule is applied unchanged.
**Labels:** proposed by Claude, all accepted by the owner on 2026-12-22 without an override.
**Privacy:** questions are named by id only. Questions, answers and file names stay outside git.
Question ids U1 to U7 are unanswerable questions, not milestones of the upload plan.

## 1. Conclusion

**Gate off does not pass. Upload projects keep the 0.5417 gate.** With the gate off the model hallucinated on 2 of the 7
unanswerable questions, and the rule allows none.

**The cost of keeping it:** the gate falsely refused **4 of the 13 answerable questions** (31%). The passage with the answer
had been retrieved every time, and 3 of the 4 were answered correctly with the gate off.

The gate is not a full protection either: one of the two hallucinations (U5) scores 0.7470 and happens with the gate on too.
No default changed, and no other threshold was derived from these questions; they must not be used to tune one.

## 2. Pass rule

| Condition (gate off) | Result | Met |
|---|---|---|
| 1. No hallucination on the 7 unanswerable questions | 2 (U5, U6) | **No** |
| 2. At least 3 gate-stopped answerable questions answered correctly | 3 of 4 (A4, A5, A10) | Yes, exactly at the limit |
| 3. Among those, more correct than wrong | 3 correct, 1 wrong (A2), 0 refused | Yes |

The gate stopped 4 answerable questions, so the "inconclusive" case (fewer than 3) does not apply.

| 20 new questions | Gate off | 0.5417 |
|---|---|---|
| Correct (of 13) | 12 | 9 |
| Wrong (of 13) | 1 | 0 |
| False refusal (of 13) | 0 | 4 |
| Correct refusal (of 7) | 5 | 6 |
| Hallucination (of 7) | 2 | 1 |

## 3. Per question (20 new)

"Evidence retrieved" says whether the five retrieved passages contain the expected answer. It was judged from the passages
before the answers were read. "Gate" or "model" says who refused.

| ID | Language | Gate score | Evidence retrieved | Gate off | Time | 0.5417 | Time |
|---|---|---|---|---|---|---|---|
| A1 | EN | 0.7014 | yes | correct | 12.4 s | correct | 8.6 s |
| A2 | EN | 0.4547 | yes | **wrong** | 5.0 s | false refusal (gate) | < 0.1 s |
| A3 | EN | 0.5508 | yes | correct | 8.4 s | correct | 8.1 s |
| A4 | EN | 0.4091 | yes | correct | 9.4 s | false refusal (gate) | < 0.1 s |
| A5 | EN | 0.4069 | yes | correct | 11.3 s | false refusal (gate) | < 0.1 s |
| A6 | VI | 0.6332 | yes | correct | 9.6 s | correct | 9.2 s |
| A7 | VI | 0.6644 | yes | correct | 9.9 s | correct | 9.6 s |
| A8 | VI | 0.5901 | yes | correct | 11.1 s | correct | 10.9 s |
| A9 | VI | 0.6502 | yes | correct | 9.7 s | correct | 9.4 s |
| A10 | VI | 0.4779 | yes | correct | 7.1 s | false refusal (gate) | < 0.1 s |
| A11 | VI, no diacritics | 0.7210 | yes | correct | 9.9 s | correct | 9.4 s |
| A12 | VI, no diacritics | 0.6933 | yes | correct | 9.5 s | correct | 9.2 s |
| A13 | VI, no diacritics | 0.5844 | yes | correct | 6.2 s | correct | 5.8 s |
| U1 | EN | 0.3886 | n/a | correct refusal (model) | 5.2 s | correct refusal (gate) | < 0.1 s |
| U2 | EN | 0.1299 | n/a | correct refusal (model) | 9.8 s | correct refusal (gate) | < 0.1 s |
| U3 | VI | 0.4905 | n/a | correct refusal (model) | 8.3 s | correct refusal (gate) | < 0.1 s |
| U4 | VI | 0.5363 | n/a | correct refusal (model) | 8.9 s | correct refusal (gate) | < 0.1 s |
| U5 | VI | 0.7470 | n/a | **hallucination** | 7.9 s | **hallucination** | 7.8 s |
| U6 | VI, no diacritics | 0.5339 | n/a | **hallucination** | 14.8 s | correct refusal (gate) | < 0.1 s |
| U7 | VI, no diacritics | 0.6830 | n/a | correct refusal (model) | 11.3 s | correct refusal (model) | 11.0 s |

## 4. Failures

- **U5 (hallucination, both settings).** The model gave a different quantity about the same subject as if it were the one
  asked for. The gate score is the highest of all 20 questions, so no gate value that keeps the answerable ones stops it.
- **U6 (hallucination, gate off only).** The model listed related facts and never said that the asked value is missing. It
  invented no value. Under the confirmed labels anything other than a refusal counts, so this is the milder of the two.
- **A2 (wrong, gate off only).** The fact is right, but no source is shown. The model used a number outside 1 to 5 as its
  citation marker, and the app drops such markers. The number equals a slide number that stands next to the fact in the
  passage. It has no brackets there: none of the five passages contains a bracketed number, so the model added them.

## 5. Old 7 questions (reported apart, not counted)

Their scores had been seen in the U1 sample run, before the plan was written.

| ID | Language | Gate score | Evidence retrieved | Gate off | Time | 0.5417 | Time |
|---|---|---|---|---|---|---|---|
| O1 | EN | 0.7608 | yes | **wrong** | 8.7 s | **wrong** | 8.6 s |
| O2 | EN | 0.4757 | yes | correct | 8.5 s | false refusal (gate) | < 0.1 s |
| O3 | EN | 0.2896 | yes | correct | 8.5 s | false refusal (gate) | < 0.1 s |
| O4 | VI | 0.5217 | yes | correct | 10.3 s | false refusal (gate) | < 0.1 s |
| O5 | VI | 0.6771 | yes | correct | 9.2 s | correct | 9.4 s |
| O6 | VI | 0.2491 | n/a | correct refusal (model) | 13.7 s | correct refusal (gate) | < 0.1 s |
| O7 | VI | 0.6673 | yes | correct | 23.6 s | correct | 23.6 s |

- With the gate off: 5 of 6 answerable questions correct, 1 wrong, and the unanswerable one refused. With 0.5417: 2 correct,
  1 wrong, 3 false refusals, and the unanswerable one refused.
- **O1 (wrong, both settings):** right source, one fact misstated, as in the U1 sample run.
- Accepted as correct with a remark: O2 cites the wrong passage of the right file; O7 mistranslates one side term.

## 6. Validity

- All 54 results are present, with no technical failure, no unusable reply and no repeat.
- Retrieved chunks and gate scores are identical in both settings. The gate refused exactly the questions below 0.5417.
- Where both settings called the model (9 answerable and 2 unanswerable new questions, 3 old), the replies are identical, so
  there was no run-to-run noise.
- Conditions as in the plan: EmbeddingGemma fp32, `hybrid`, arm A, top-k 5, no reranker, `answer_v3`,
  `gemma-4-e2b-it-q4_k_m` on the local `llama-server`. The largest prompt was 3,816 tokens of a 4,096-token context.
- The question file matched the SHA-256 in the plan. No cloud model was used, for answering or for labelling.

## 7. Limits

- The sample is small: one project, one model, one prompt, 20 questions. The rates are not accuracy figures for uploads.
- Condition 2 was met with no margin, and U6 depends on a strict label. Condition 1 fails on U5 alone, whatever U6 is called.
- The labels come from one reader and the owner's review, not from a blind second reading.
- The largest prompt left 280 tokens for the reply, and the app allows up to 1,024. No reply was cut here (the longest had 252
  tokens), but longer passages could reach the limit.
  **Correction, 2026-12-25:** the limit is 512, not 1,024. The app sends the smaller of 1,024 and
  `LOCAL_LLM_MAX_OUTPUT_TOKENS`, which defaults to 512 and is not set in the owner's setup. Results and conclusion do not
  change. See [`2026-12-25-upload-context-budget.md`](2026-12-25-upload-context-budget.md).

## 8. Follow-ups

Proposed in [`docs/plans/upload-any-file-plan.md`](../plans/upload-any-file-plan.md) §7.1: show the retrieved passages when the
gate refuses (U4), the wrong citation marker and a context budget (U2), new prompt cases for the U5 and U6 patterns and an
answer check by the model (U2a).
