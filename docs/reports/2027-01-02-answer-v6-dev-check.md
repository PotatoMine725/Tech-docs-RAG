# `answer_v6` on dev: result

Plan: `docs/plans/answer-v6-dev-check.md` (fixed before the runs). Run on the owner's machine on 2027-01-02, commit
`d0b3257`. **Outcome: `answer_v6` does not beat `answer_v3`. `answer_v3` stays the default.**

## Result

A = `answer_v3`, B = `answer_v6`; gemma-4-e2b on the CPU; 62 cases per arm, 0 errors, same passages in both arms.

| `dev-v4`, graded blind by the owner | A | B |
|---|---|---|
| Complete answers | 25/30 | 25/30 |
| Required points stated | 84/86 | 83/86 |
| Answers with a false claim | 2 | 2 |
| Complete: several parts / one part / partly missing | 10/12, 12/12, 3/6 | 10/12, 12/12, 3/6 |
| Complete: English / Vietnamese | 14/15, 11/15 | 14/15, 11/15 |

| All 62 dev cases | A | B |
|---|---|---|
| False claims (owner, 35 cases) | 3 | 4 |
| Hallucinations (judge, the other 27 cases) | 1 | 1 |
| False refusals | 3 | 3 |
| Language mismatches / answers without a marker | 1 / 1 | 1 / 1 |
| Median time per question | 11.4 s | 11.6 s (1.02x) |

## Rule

1. At least 5 more `dev-v4` cases complete: **fails**, no case changed either way.
2. No harm: **fails** if the owner's false claims are counted as hallucinations (4 against 5); by the judge's label alone it
   is a tie. The plan did not say which to use. It does not matter here, because rule 1 fails.
3. Time at most 1.5x: holds.

## The five incomplete cases (the same five in both arms)

| Case | Type | What is wrong | All evidence retrieved |
|---|---|---|---|
| Q4-DEV-009 | several parts | One answer missing | no |
| Q4-DEV-012 | several parts | Gives the limit but not the reason | yes |
| Q4-DEV-027 | partly missing | Invents the part the document doesn't cover | yes |
| Q4-DEV-029 | partly missing | Same; B also gets a stated fact wrong | yes, in another document than expected |
| Q4-DEV-030 | partly missing | States both facts and names the missing part, but is marked as a refusal | yes |

Three of the five are about a part that is **not** in the documents, not about a forgotten part.

## Older cases on the owner's sheet

Five older cases had different or missing judge labels. The owner graded four the same in both arms (Q3-DEV-004, 006 and
008 complete, 010 incomplete). Q3-DEV-013 is worse in B: it gives 50% where the document gives 60%.

## What this means for arm C (splitting the question)

The plan's condition for an ADR for arm C is met: B doesn't win, and at least 3 cases with all evidence stay incomplete.
But A is complete on 25 of 30, so C would have to fix all five cases and break none to gain 5. Only two of the five have
several answerable parts, and one of those lacks its evidence. C can therefore hardly pass on this set, and would add
1 to 3 model calls per question. 
**Decision (owner, 2027-01-02):** stop here. Arm C is not built and `answer_v3` stays.

## Limits

- 30 questions, one run per arm, one grader. The eval totals that started this work (24 of 94 incomplete) come from a judge
  on other questions, so the two rates can't be compared.
- "Evidence retrieved" was computed after the run from exact quotes, so it can miss a fact stated elsewhere.
- Text that the parser drops before a late `[[INSUFFICIENT]]` is not stored in the records, so late sentinels couldn't be counted.
