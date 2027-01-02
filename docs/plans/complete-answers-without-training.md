# Complete answers from gemma-4-e2b without training

Status: **CLOSED** (2027-01-02); approved by the owner on 2026-12-27 (design, 30 questions, thresholds), after both fine-tuning pilots failed
(`docs/reports/2026-12-27-finetune-gemma-pilots.md`). The owner approved `dev-v4` on
2027-01-02 (`docs/reviews/evaluation/dev-v4-review.md`). Arms A and B: `docs/plans/answer-v6-dev-check.md`; result: B does not win
(`docs/reports/2027-01-02-answer-v6-dev-check.md`), and the owner stopped the work on 2027-01-02, without arm C. No app code has been changed.

## 1. Problem

On the eval runs of `gemma-4-e2b` + `answer_v3` (judge labels, read only as totals): 23 of the 24 incomplete answers are on
questions with 2 or more required points, and in 18 of the 24 every missing point was in the retrieved passages.

**Two kinds of question must be told apart.** "What is X, and when does it fail?" has two parts and can be split. "Why does
X fail?" can need two points without having two parts; splitting cannot help there. How the 23 divide is not known, and
is not looked up, because the design must not be fitted to evaluation questions.

## 2. Arms

Retrieval, passages, model and settings are the same in all arms.

| Arm | What changes | Extra cost |
|---|---|---|
| A | Nothing: `answer_v3` | none |
| B | New prompt: list what the question asks for, cover each item, then check for a missed one. The list is not printed | none expected |
| C | The app splits the question, answers each part with the same passages, and joins the answers | one short call, then one call per part |

Arm B runs because it is free: if it does as well as C, C is not worth its complexity.

**Arm C in detail**
1. One call returns the question's parts (1 to 3), each understandable on its own. One part, or an unusable reply: arm A's
   path, unchanged.
2. Each part is answered with the same passages. The passages come before the question in the prompt, so `llama-server` can
   reuse the work done on them in the same slot. This has to be measured with `--cache-ram 0`.
3. The parts' answers are joined in order; `[n]` numbers stay valid because the passages are the same. If every part is
   refused, the whole answer is a refusal. If some are, the answer ends with what is missing.

Changes needed for C: a small splitter next to `AnswerQuestion` in `application/generation/`, and `AnswerResult` must hold more
than one LLM response. An ADR comes before the code. Retrieval per part could also help the other 6 incomplete cases, but it
is a second change and is left for later.

## 3. Development questions (needed first)

The 20 answerable dev questions with 2 points show no gap: gemma's judged dev answers were complete. They can show harm, not
a gain. So **30 new dev questions** (`dev-v4`):

- 12 with several parts, 12 with one part but 2–4 required points, 6 where one part is not in the documents;
- half Vietnamese, half English; both corpora; no overlap with eval questions (existing validator);
- Claude drafts them with required points, the owner reviews each one, and they are frozen before any run.

## 4. Runs and rule

Arms A, B and C on `dev-v4`, and on the 32 existing dev cases for harm. The owner grades the required points blind: the pilots
showed that an automatic grader can be wrong exactly on this question. That is up to 90 short answers.

An arm beats A if, on `dev-v4`:
- at least 5 more cases become complete than become incomplete; and
- no harm on all dev cases: hallucinations not higher, false refusals at most 1 higher, language and markers not worse; and
- median time per question at most 1.5 times arm A's, on the owner's machine with `-t 4 -ngl 0`.

C is chosen over B only if it completes at least 3 more cases than B. The winner then needs a separate, pre-registered
eval run and the owner's decision. If no arm wins, `answer_v3` stays and the work stops.

## 5. Steps

1. Owner approves this plan.
2. Draft `dev-v4`; owner reviews; freeze.
3. Write prompt B. Run A and B. This needs no app change.
4. If B leaves a gap: ADR and code for C, then run C.
5. Report and decision.
