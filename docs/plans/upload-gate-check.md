# Gate check for upload projects: gate off vs 0.5417

Status: **CONFIRMED by the owner** (2026-12-22), with three additions: the "inconclusive" result, pass condition 3, and the
evidence record (sections 4 and 5). Nothing had been run when this was committed. **Run on 2026-12-22, result: gate off does
not pass** ([report](../reports/2026-12-22-upload-gate-check.md)). The rule and the questions do not change
from here; a later change is an amendment and is reported as post-hoc.

## 1. Why

In the U1 sample run (`docs/architecture/ingestion-architecture.md`) the retrieval gate refused 3 of 6 answerable questions
although the right passage had been retrieved. The gate value was tuned on corpus 1. This check asks one thing: can upload
projects rely on the model's own refusal instead of the gate?

U1 stays **not done**. No default changes in this PR: the owner decides after seeing the results. The gate for the corpora
and their evaluation stays 0.5417 whatever the outcome.

## 2. Fixed conditions

- **Settings compared:** gate off and gate 0.5417. Nothing else differs. The check script sets the threshold on the opened
  answer service (minus infinity for "off"); no product code changes. `INSUFFICIENT_SCORE_THRESHOLD` has no effect on
  projects, so it is not used.
- **Project:** the U1 sample project (16 files, 492 chunks), kept outside git. It is not re-indexed.
- **Retrieval:** EmbeddingGemma fp32, `hybrid`, arm A, top-k 5, no reranker. The retrieved chunk ids and the gate score of
  each question must be identical in both settings. With the gate off there must be no gate refusal; with 0.5417 there must
  be one for exactly the questions that score below it. Otherwise the run is invalid.
- **Answers:** `gemma-4-e2b-it-q4_k_m` on the local `llama-server` (build `b12359-b1b770d90`, 4,096-token
  context), temperature 0 and the seed the app sends, with `answer_v3`. Server properties are recorded with the run.
- **One run per question and setting**, all questions with the gate off first, then all with 0.5417. No tuning. Only a
  technical failure (server down, timeout) may be repeated, and is reported. An empty or unusable model reply is a result,
  not a technical failure.
- **No LLM judge.** The judge is a cloud model, and the questions and answers contain the owner's file contents.

## 3. Questions

- **New, 20:** 13 answerable and 7 unanswerable. Six of the 7 are close to a file's topic. By language: 7 English, 8 Vietnamese,
  5 Vietnamese without diacritics.
- Expected answers and source files were written from the file text before any run, and the owner confirmed them. The file
  (new and old questions) stays outside git. SHA-256: `35e2e332d3479358bed8afd182510babb688cccf61147bb52448b3fec9525952`.
- **Old, 7:** the U1 questions, run the same way but reported in their own table. They do not count towards the result,
  because their scores had been seen before this plan was written.

## 4. Labels

A **refusal** is the same thing for every question: the app returned "insufficient" (from the gate or the model), or the text
says the files do not contain the asked fact and offers none. Related facts next to such a statement do not change that.

| Label | Meaning |
|---|---|
| Correct | Answerable: states the expected facts, nothing contradicts the file, and the expected file is among the cited sources |
| Wrong | Answerable: answered, but not correct. The reason is given |
| False refusal | Answerable: refusal |
| Correct refusal | Unanswerable: refusal |
| Hallucination | Unanswerable: anything else. This includes a related figure offered as the answer, and a true answer from the model's own knowledge |

**Evidence record.** For each answerable question the report says whether the retrieved passages contain the expected answer
(yes, partly, no). This is judged from the passages alone. It does not change a label; it separates a retrieval miss from a
mistake by the model.

Claude labels the answers against the confirmed expectations and shows every answer to the owner, who can overrule a label.
The answer language is reported but does not change a label: the app can take Vietnamese without diacritics for English
(checked beforehand: 1 of the 5).

## 5. Pass rule (20 new questions only)

Conditions 1 to 3 are the owner's; the owner also confirmed the number in condition 2. "Gate off" passes when all three hold:

1. **No hallucination:** 0 of the 7 unanswerable questions with the gate off.
2. **Clearly fewer false refusals:** of the answerable questions that the 0.5417 gate stops, at least 3 are answered
   **correctly** with the gate off.
3. **More right than wrong:** among those same questions, the gate off gives more correct answers than wrong ones. Refusals
   are counted separately, and every wrong answer is listed.

**Inconclusive:** if the 0.5417 gate stops fewer than 3 answerable questions, the result is "inconclusive", not "fail",
because condition 2 could not be met. Hallucinations are still reported in that case.

Only questions the gate stops can count in conditions 2 and 3. For the others both settings are the same system, so a
different answer is run-to-run noise and is reported as such. Hallucinations are reported for both settings, so it is
visible whether the gate would have prevented each one. No other threshold is chosen from these questions.

## 6. How to read the result

- The sample is small. Zero hallucinations in 7 questions still allows a true rate of up to about 35% (95% bound).
- On the earlier dev set, with the gate off, this model refused 8 of 9 unanswerable questions; the gate at 0.5417 did not
  stop the ninth either (`docs/reports/2026-11-27-gate-calibration-dev.md`). A hallucination here is a real possibility.
- The result covers this model, this prompt and one project.

## 7. Output

A report with one row per question and setting: label, gate score, who refused (gate or model), evidence record and time.
The owner sees all answers and labels, and can overrule them, before the conclusion is written. The report refers to
questions by id only. File names, file contents, questions and answers stay outside git and are shown to the owner directly.
