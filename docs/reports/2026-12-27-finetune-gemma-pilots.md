# Fine-tuning pilots for gemma-4-e2b: result

Date: 2026-12-27. Plan: `docs/plans/finetune-gemma-colab-pilot.md`. **Neither adapter is adopted. The app keeps the
unmodified model.** All data is from Wikipedia; no evaluation question or corpus text was used.

## Pilot 1 (2026-12-25, Colab T4)

132 samples, answers written by the teacher (`gemma-4-E4B-it`). On 11 answerable validation cases, answers shrank from 176
to 83 words on average and at least 7 lost facts that the untrained model had stated (read by Claude, not blind).

## Pilot 2 (2026-12-26/27, Kaggle, one T4)

The untrained model answered 260 questions first; the teacher graded each fact and completed incomplete answers.
Training set: 34 completed answers, 34 kept answers, 11 refusals (72 used for training, 7 to watch the loss), 18 steps.
Validation: 44 answerable and 8 refusal cases from other articles.

| Validation, teacher as grader | before | after |
|---|---|---|
| facts stated (of 122) | 97 | 93 |
| cases better / worse | | 3 / 4 |
| false refusals (of 44) | 0 | **3** |
| answered where a refusal is right (of 8) | 4 | 2 |
| answers with an unsupported statement | 3 | 2 |
| answers with an uncited sentence | 7 | 5 |
| average words | 122 | 115 |

Pass conditions: **Q1 (more facts) and Q3 (refusals) failed**; Q2 and Q4 passed. Export was therefore not run.

## What the replies show

Read by Claude, not blind, without the source passages:

1. **No effect on completeness.** Without the 3 false refusals, the count is 93 facts before and 93 after (of 115), and
   the average length is unchanged (120 words). 11 of 52 replies are word for word the same.
2. **The model learned to refuse more.** In all 3 false refusals, the untrained model had given a cited answer, and the
   trained one says that the information is missing. The 4 lost facts come from two of these cases.
3. **The grader is too weak.** 16 answered cases still count as incomplete after training. In at least 6 of them the
   "missing" fact is stated, or the question did not ask for it. One case went from 0 to 1 fact although the answer has the
   same content. Some checklists are bad too (one lists questions instead of facts).

Point 3 also affects the training data: the same grader decided which answers were "incomplete". Part of the 34 completed
answers therefore corrected something that was not wrong. This is a likely cause of point 1, together with the small
number of samples; the pilot cannot separate the two.

## Limits

One training run and one seed. The grader's errors also apply to the "before" column, so 97/122 is not a measured
completeness of the base model.

## Recommendation

Stop fine-tuning with this teacher. More data of the same kind would repeat its grading errors. A new attempt needs a
clearly better local grader, checked against human labels before any training.
**Decision (owner, 2026-12-27):** stop, and try a way without training (`docs/plans/complete-answers-without-training.md`).
