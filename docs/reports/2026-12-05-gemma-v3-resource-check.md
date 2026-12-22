# gemma + `answer_v3`: RAM and speed check (stage 4, dev machine only)

Plan: `docs/plans/gemma-v3-resource-check.md` (pre-registered 2026-12-05, PR #52). The file name keeps the plan's date.
**The runs took place on 2026-12-22.** This report measures only: it changes no default and selects no model.

**Verdict: all three thresholds pass on the dev machine (low-end profile). Stage 4 is still incomplete, because
no real gen-10 / 8 GB machine was run (plan §3 (b): missing).**

## Setup, as the plan fixes it

- Machine: dev machine (i7-12700H, 24 GB), low-end profile `-t 4 -ngl 0`.
- Answer model: `gemma-4-e2b-it-q4_k_m` (`E:/models/llm/gemma-4-e2b-it-q4_k_m/gemma-4-E2B-it-Q4_K_M.gguf`), `answer_v3`.
- Runtime: the pinned `llama-server` (`E:/models/llama.cpp/v1.0.0-cpu/`), `-c 4096 -t 4 -ngl 0 --parallel 1 --jinja
  --seed 42 --cache-ram 0`.
- Embedder: EmbeddingGemma v1 fp32 @768 (`E:/models/embeddinggemma/gemma1`).
- Retrieval: hybrid, arm A (chunker A), `RERANK_PROVIDER=none`, `CHROMA_EF_SEARCH=1000`. Every live collection
  already had `ef_search` = 1000, checked read-only before the run.
- Gate off (`INSUFFICIENT_SCORE_THRESHOLD=-1`).
- Questions: the 20 dev-v3 questions, split by `corpus` (8 corpus1, 12 corpus2), each run against its own corpus.
- Code: commit `4959c4d` (origin/dev), clean tree (`git_dirty: false` in both probe outputs).
- Nothing was downloaded.

Output folder (git-ignored): `data/experiments/memory/2026-12-22-gemma-v3/` in the worktree `sweet-albattani-6cb648`.
It holds `full/<corpus>/` (probe JSON, summary, server log), `speed/` (bench JSON, server log), the split question
files and `run.sh`, the exact command used.

**Unit.** `process_memory.memory_mb` divides by 1024², so every "MB" below is a MiB. Each threshold is checked
against both readings of "GB" (decimal 10⁹ bytes and binary GiB). Here the verdict is the same under both.

## 1. Whole-app memory

`app_memory_probe.py run --scenarios local --questions-count <8|12> --idle-s 300`, one fresh process per corpus.

Before each run there was no leftover `llama-server` process: `run.sh` checks for one and aborts if it finds it.

**Every question reached the LLM.** In both `local.json` files, all turns (8 and 12) have
`model == gemma-4-e2b-it-q4_k_m` and an empty `error`. The server logs show 8 and 12 completed prompt evaluations.
States: corpus1 has 5 answers and 3 insufficient, corpus2 has 9 answers and 3 insufficient. With the gate off, every
"insufficient" was decided by the model.

### Per stage (MiB)

corpus1 (8 questions):

| Stage | App WS | App private | App peak WS | Server WS | Server private | Server peak WS |
|---|---|---|---|---|---|---|
| start | 30 | 20 | 30 | 2,635 | 1,418 | 2,635 |
| imports | 167 | 749 | 167 | 2,635 | 1,418 | 2,635 |
| window | 182 | 754 | 182 | 2,635 | 1,418 | 2,635 |
| first_query | 725 | 1,293 | 987 | 2,735 | 1,436 | 2,735 |
| after_8_queries | 723 | 1,298 | 987 | 2,736 | 1,436 | 2,736 |
| idle (300 s) | 723 | 1,298 | 987 | 2,736 | 1,436 | 2,736 |

corpus2 (12 questions):

| Stage | App WS | App private | App peak WS | Server WS | Server private | Server peak WS |
|---|---|---|---|---|---|---|
| start | 30 | 20 | 30 | 2,635 | 1,418 | 2,635 |
| imports | 167 | 750 | 167 | 2,635 | 1,418 | 2,635 |
| window | 182 | 754 | 182 | 2,635 | 1,418 | 2,635 |
| first_query | 721 | 1,290 | 987 | 2,737 | 1,436 | 2,737 |
| after_12_queries | 727 | 1,296 | 987 | 2,762 | 1,436 | 2,762 |
| idle (300 s) | 727 | 1,296 | 987 | 2,762 | 1,436 | 2,762 |

Peaks over the whole run, from the process counters:

| | corpus1 | corpus2 |
|---|---|---|
| App peak WS | 987 | 987 |
| App peak private | 1,561 | 1,561 |
| Server peak WS | 2,736 | 2,762 |
| Server peak private | 1,436 | 1,436 |
| **Whole app, app peak WS + server peak WS (upper bound)** | **3,723** | **3,749** |

The verdict uses the worse corpus, corpus2. The whole-app figure adds two peaks that may come from different moments,
so it is an upper bound on the simultaneous peak (plan §1).

What the numbers show:
- The server's working set is mostly the memory-mapped model file. It is about 2.6 GB as soon as the model loads,
  and it grows by about 0.1 GB once it answers.
- The app's own peak comes at the first question, when the embedder loads. It stays flat after that, also across
  300 s idle.

Wall time per question in the GUI, which includes retrieval and the full answer: corpus1 median 7.8 s (6.8–15.5),
corpus2 median 11.7 s (7.1–15.5).

## 2. Speed

`llama-server` was started by hand with the fixed runtime on port 8091. Then:

`local_llm_bench.py --server-url http://127.0.0.1:8091 --prompt-tokens 800 2500 --context-file
corpus/sources/23-routing-in-asp-net-core-microsoft-learn.md`

That is corpus-1 source #23, about 45k words, so it is real corpus text and well over 2,500 tokens. The bench ran one
warm-up and 3 measured runs per size, with 200 generated tokens each.

The bench puts a unique nonce at the start of every prompt and sends `cache_prompt: false`. The server reported
exactly 800 and 2,500 processed prompt tokens on every run, so no prefix was reused.

| Prompt tokens | TTFT median | Prompt tok/s | Decode tok/s | TTFT of the 3 runs |
|---|---|---|---|---|
| 800 | 2.28 s | 352 | 14.7 | 2.31 / 2.28 / 2.24 |
| 2,500 | **7.44 s** | 336 | **13.9** | 7.62 / 7.40 / 7.44 |

- In `--server-url` mode the bench records no memory. The hand-started server's peak working set, read before I
  stopped it, was 2,742 MiB, which is consistent with §1.
- I stopped only the server I had started, by its PID.

**TTFT with real prompts (existing runs).** These are the `cf-eval-*-v3-gemma` runs (eval confirmation, PR #51),
recomputed from `records.jsonl` (`time_to_first_token_ms`):

| Run | Records | TTFT median | Max |
|---|---|---|---|
| cf-eval-v1-v3-gemma | 36 | 4,491 ms | 6,775 ms |
| cf-eval-v2-v3-gemma | 58 | 7,165 ms | 10,034 ms |
| cf-eval-v2c1-v3-gemma | 14 | 4,866 ms | 6,140 ms |
| **All** | **108** | **5,768 ms** | 10,034 ms |

This matches the 5,768 ms in the PR #51 report. Those runs used real top-5 prompts and may have reused the shared
system-prompt prefix between requests, so they do not compare directly with the bench's no-reuse figures.

## 3. Thresholds (`local-llm-preregistration.md` §4, A1)

| Metric | Measured (worse case) | Threshold | Result |
|---|---|---|---|
| `llama-server` peak working set | 2,762 MiB = 2.90 GB = 2.70 GiB | ≤ 3.5 GB (3,338 MiB decimal / 3,584 MiB binary) | **pass** |
| Whole app peak WS (upper bound) | 3,749 MiB = 3.93 GB = 3.66 GiB | ≤ 8 GB (7,629 MiB decimal / 8,192 MiB binary) | **pass** |
| TTFT median at 2,500 prompt tokens | 7.44 s | ≤ 15 s | **pass** |

**Dev machine only, stage 4 incomplete.** Plan §3 (b), the run on a real gen-10 / 8 GB machine, is **missing**: no
such machine was available. On a slower CPU the TTFT will be higher, by an amount that was not measured. Making gemma
the local default without (b) would need an amendment that the owner decides on (plan, thresholds section).

## 4. Deviations and notes

- **Run date:** 2026-12-22, not 2026-12-05. The configuration, thresholds and questions are unchanged.
- **Branch:** the work is on `claude/project-thread-uj3lzq`, not `eval/gemma-v3-resource-check`, because this
  session may push only to that branch.
- **Worktree data:** the worktree has no index, so the run pointed at the main checkout's data:
  - `CHROMA_PATH` and `KEYWORD_INDEX_DIR` were set to the main checkout's `data/chroma` and `data/keyword` (corpus-2
    paths get `-corpus2` appended by the config).
  - `CHUNKS_DIR` was the main checkout's `data/processed/chunks` for corpus1.
  - For corpus2 it was `.claude/worktrees/corpus2-index/data/processed/chunks` (→ `chunks-corpus2`, 1,045 arm-A
    chunks, matching the 1,045-vector collection). It is the only copy of the corpus-2 chunk files on this machine.
- **Explicit env:** the embedder settings were set explicitly (`LOCAL_EMBEDDING_VARIANT=fp32`,
  `LOCAL_EMBEDDING_DIM=768`, `LOCAL_EMBEDDING_MODEL_DIR`, `CHROMA_EF_SEARCH=1000`). The probe also loads the main
  checkout's `.env`, but that never overrides variables that are already set.
- **Smoke test:** one smoke run per corpus (1 question, idle 0) checked the wiring before the real runs. Its numbers
  are in `smoke/` and are not used here.
