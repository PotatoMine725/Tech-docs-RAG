# Upload projects: context budget and answers without a source (U2, PR 1)

Task: `docs/plans/upload-any-file-plan.md` §7.1, rows "U2" on citation markers and on the context budget.
**State: built and tested offline with a fake server. Everything that needs a running `llama-server` is still open (§5).**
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

**Proposal: 512**, the current cap. It is 1.5 times the longest recorded answer, costs no more passages than 384, and an answer
then always reaches its own limit before the context ends. 256 is below the longest answer. **The owner decides.** Until then the
reserve is simply the cap that is sent, so it is 512 today and follows the setting. These counts used the prompts as they were;
the new spaces in §4 add a few tokens where a file contains `[n]`.

## 4. Answers without a valid source (gate check A2): two causes

1. **A real `[n]` in file text.** The model can copy it, and the app then reads it as a citation. With n from 1 to 5 it even
   points to a wrong passage. *Fixed for the direct copy:* in the text sent to the model, `[3]` becomes `[ 3 ]`, in file names,
   headings and passages. This form was chosen because it is not a marker, and code stays valid and readable: `a[ 1 ]` still is
   an index, while `a(1)` would be a call. Code is rewritten too, because the model may copy it without backticks. `[0]` is never
   a marker and stays. Stored text, indexes, offsets and excerpts are not touched. The model could still remove the spaces
   itself.
2. **A bare number that the model puts in brackets.** This is what happened in A2. The app cannot prevent it and does not guess
   the passage: the out-of-range marker is dropped as before, and the answer now shows the "no source cited" notice.

**Known limit, not fixed, for U2a:** a bare number from 1 to 5 that the model turns into `[n]` looks like a valid citation and can
point to the wrong passage.

## 5. Open: needs a running `llama-server` (owner's approval)

- That the pinned build (`b12359`) answers the count request as expected. Its binary contains the route and the reply name
  `response.input_tokens`; no request has been made. The live check is that the count equals the `prompt_tokens` of the
  answer.
- Peak server RAM and time to first token at `-c 4096` and `-c 6144`.
- One live question with long passages.

## 6. Tests

Full suite, 2026-12-25, run in three parts: **1,368 passed, 1 skipped** (a non-Windows fallback), 0 failed; 1 Gemini test is
deselected by default. The tests of the pinned corpora are among those that passed.
