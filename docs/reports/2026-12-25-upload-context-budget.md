# Upload projects: context budget and answers without a source (U2, PR 1)

Task: `docs/plans/upload-any-file-plan.md` §7.1, rows "U2" on citation markers and on the context budget.
**State: built, tested offline, and run once against a real `llama-server` on 2026-12-27 (§5).** The token count is exact and the
budget works. **One problem is only partly solved: the live answer at 6,144 cited the wrong passage (§5.2). Such a source now gets a
warning; a better replacement form is not chosen yet (§6).**
No default changed: the context stays 4,096, the answer cap 512, the gate 0.5417.

## 1. The real answer limit

The app allows **512** answer tokens, not 1,024. `LlamaCppLLM.payload` sends `min(1024, LOCAL_LLM_MAX_OUTPUT_TOKENS)`. That
setting defaults to 512 and is not set in the owner's `.env` nor in the Windows user or machine environment (checked
2026-12-25). The gate-check report said 1,024; it now carries a dated correction. The environment of the shell that ran the
gate check was not recorded, so 512 is inferred for that run.

## 2. What was built (upload projects only)

- **Exact count.** Before a question is sent, the app reads the context size from the server (`/props`) and has the server
  count the same chat request (`/v1/chat/completions/input_tokens`). An unreadable reply is an error, never an estimate.
- **Budget.** Prompt + answer reserve must fit the context. If not, whole passages are left out from the lowest rank up, with
  a new count each time. If the best passage alone does not fit, the question fails with a clear error (exit code 4).
- **Nothing silent.** `ask` names the passages left out, in text and in `--json`. An answer stopped at the length limit is
  marked as incomplete. It stays an answer and is not turned into "insufficient".
- **No source cited.** An answer without a valid `[n]` gets a notice, and the passages the model was given are listed as
  "retrieved, not cited".

Corpora and evaluation do not use any of this: both switches are off by default and are set only in the upload section of
`composition.py`.

## 3. Answer lengths and the reserve

Recorded output tokens of `gemma-4-e2b-it-q4_k_m` with `answer_v3`. p95 is the nearest-rank value.

| Source | Replies | Median | p95 | Max |
|---|---|---|---|---|
| `cf-eval-v1-v3-gemma` | 36 | 93 | 252 | 331 |
| `cf-eval-v2-v3-gemma` | 58 | 50.5 | 120 | 151 |
| `cf-eval-v2c1-v3-gemma` | 14 | 49 | 145 | 145 |
| Gate check, gate off | 27 | 33 | 103 | 252 |
| **All** | **135** | **51** | **178** | **331** |

The 14 gate-check replies at 0.5417 are left out: they repeat gate-off replies. Refusals are included. No reply reached 512.

How many of the 135 recorded prompts would lose a passage:

| Reserve | Context 4,096 | Context 6,144 |
|---|---|---|
| 256 | 0 | 0 |
| 384 | 1 | 0 |
| **512** | **1** | **0** |
| 1,024 | 5 | 0 |

**Chosen: 512**, the current cap. It is 1.5 times the longest recorded answer, costs no more passages than 384, and an answer
then always reaches its own limit before the context ends. 256 is below the longest answer. This was the project
assistant's choice as a default that is easy to change, not a decision by the owner. The reserve is the cap that is sent, so it
follows the setting. These counts used the prompts as they were;
the new spaces in §4 add a few tokens where a file contains `[n]`.

## 4. Answers without a valid source (gate check A2): two causes

1. **A real `[n]` in file text.** The model can copy it, and the app then reads it as a citation. With n from 1 to 5 it even
   points to a wrong passage. *Only partly fixed:* in the text sent to the model, `[3]` becomes `[ 3 ]`, in file names,
   headings and passages. This form was chosen because it is not a marker, and code stays valid and readable: `a[ 1 ]` still is
   an index, while `a(1)` would be a call. Code is rewritten too, because the model may copy it without backticks. `[0]` is never
   a marker and stays. Stored text, indexes, offsets and excerpts are not touched. The model can still remove the
   spaces itself, and the live run indicates that it did (§5.2).
2. **A bare number that the model puts in brackets.** This is what happened in A2. The app cannot prevent it and does not guess
   the passage: the out-of-range marker is dropped as before, and the answer now shows the "no source cited" notice.

**Known limit, not fixed, for U2a:** a bare number from 1 to 5 that the model turns into `[n]` looks like a valid citation and can
point to the wrong passage.

## 5. Live run, 2026-12-27

One run, approved by the owner: pinned build `b12359`, `gemma-4-e2b-it-q4_k_m`, CPU only, 4 threads, first `-c 4096`, then
`-c 6144`. **This is the dev machine with a low-end profile, not a real gen-10 / 8 GB machine**, which may be slower. Both servers
have exited.

### 5.1 One question with long passages

The file was generated for this check: eight sections ("Pump test 1" to "Pump test 8"), each with a literal `[3]` after its fact.

| | `-c 4096` | `-c 6144` |
|---|---|---|
| Counts, one per try | 6,134 → 4,959 → 3,786 → 2,612 | 6,134 → 4,959 |
| `prompt_tokens` reported with the answer | 2,612 (equal) | 4,959 (equal) |
| Passages sent / left out | 2 / 3 | 4 / 1 |
| Answer cut | no | no |
| Time spent counting | 0.4 s | 0.2 s |
| Total time for the answer | 9.6 s | 17.4 s |
| Fact in the answer | right (905 litres) | right (905 litres) |
| Source in the answer | **none** | **`[3]`, the wrong passage** |

### 5.2 Open problem: `[ 3 ]` does not stop the model

The right section, "Pump test 5", was passage 1. Passage 3 was "Pump test 2", so the `[3]` at 6,144 shows the user a wrong source,
with no notice.

Likely cause: the model copied `905 litres [ 3 ]` from the file and removed the spaces. At 4,096 only two passages were sent, so a
`[3]` would be out of range and dropped. That fits the missing source there: both replies are 20 tokens long, although the text
shown at 4,096 has no marker. The raw replies were not saved, so this is an inference. With one question, how often it happens is
unknown.

**Built after this run (offline):** when a cited number also stands as `[n]` in the stored text, a heading or the file name of a
passage that was sent, `ask` warns that this source may be wrong, and `--json` marks the citation as `uncertain`. The citation is
kept and no other passage is guessed. Upload projects only. In the live run above, the `[3]` would have been marked.

How often it would show: on the recorded answers of the three `cf-eval` runs in §3, 3 of 87 answers with a source would have had
the warning. In 7 of the 87, a passage held a `[1]` to `[5]`. A file with numbered references in brackets, such as a scientific
paper, can trigger it much more often, also when the source is right; that has not been measured.

### 5.3 RAM and waiting time

Median of three runs per prompt size, 200 answer tokens each. Limits: 3.5 GB and 15 s to the first token.

| | `-c 4096` | `-c 6144` | Limit |
|---|---|---|---|
| Peak server RAM (working set) | 2,754 MiB (2.89 GB) | 2,766 MiB (2.90 GB) | 3.5 GB: both pass |
| First token, 2,500-token prompt | 7.1 s | 7.3 s | 15 s: pass |
| First token, 3,600-token prompt | 10.5 s | 10.9 s | 15 s: pass |
| First token, 5,400-token prompt | does not fit | **17.1 s** | 15 s: **over** |

The RAM figure is the server alone, without the app and the embedding model.

**Recommendation: stay at 4,096 for now.** RAM is not the obstacle. At 6,144 more passages fit, but prompts above roughly 4,800
tokens (interpolated) pass the 15 s limit even on this machine. At 4,096 only 1 of the 135 recorded prompts loses a passage (§3).
Files with long passages lose more, as §5.1 shows. **The owner decides**; no default was changed.

## 6. Comparing replacement forms (rule written before any run; not run yet)

Script: `scripts/experiments/file_number_forms.py` (needs the owner's approval to run). Context 4,096, the same low-end server
flags as in §5, 10 generated questions (5 English, 5 Vietnamese; one code passage with `a[1]`), five short passages each, one
reply per question and form: 50 answers. The number in the file is from 1 to 5 and never the rank of the right passage. Every
raw reply is saved. Estimated time: about 5 minutes; no new question starts after 14 minutes.

Forms: `[ 3 ]` (current), `(3)`, `[#3]`, `[ref 3]`, and no replacement as the baseline, which cannot be chosen.

**Selection rule:**

1. Fewest replies with a wrong source.
2. If equal: most replies with the right source.
3. A form with fewer correct answers than the current form is out. For the code question, only the unchanged expression is
   correct (`a[1]` or `a[ 1 ]`; not `a(1)` or `a[#1]`).
4. If still equal, the current form stays when it is among the best; otherwise the first in the order above.
5. If any reply is missing, nothing is chosen.

This is a small generated set, so the result is only indicative. The script also counts, without using them in the rule: wrong
sources without a warning, answers without a source, refusals, and replies that show the replaced form to the user.

## 7. Tests

Full suite with the warning and the comparison script, 2026-12-27, run in three parts: **1,410 passed, 1 skipped** (a non-Windows
fallback), 0 failed; 1 Gemini test is deselected by default. The tests of the pinned corpora are among those that passed.
