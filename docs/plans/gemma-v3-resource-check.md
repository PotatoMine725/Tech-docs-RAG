# gemma + `answer_v3`: RAM and speed check (stage 4): pre-registered

Status: **PROPOSED, fixed before any run** (2026-12-05). The owner chose this step on 2026-12-05 ("Đo RAM/tốc độ gemma +
v3"). Nothing below has been run.

## Why

In the eval confirmation run (report `docs/reports/2026-12-03-answer-v4-eval-confirmation.md`, PR #51,
owner spot-checked 2026-12-05), `gemma-4-e2b-it-q4_k_m` with `answer_v3` met every stage-2 quality threshold. RAM and speed in the target configuration were not measured
there. This step covers stage 4 of `local-llm-preregistration.md` §3.

It measures only. It changes no default, and it selects no model: the owner decides on the numbers.

## Configuration (fixed)

- **Models:** `gemma-4-e2b-it-q4_k_m` with `answer_v3`, O1 parser; EmbeddingGemma v1 fp32 @768.
- **Retrieval:** hybrid, chunker A, `RERANK_PROVIDER=none`, `CHROMA_EF_SEARCH=1000`.
- **Runtime:** `llama-server` pinned build with `-c 4096 -t 4 -ngl 0 --parallel 1 --jinja --seed 42 --cache-ram 0`.
- **Gate off,** so every question reaches the LLM. The phase-0 probe only reached 4 of 10.
- **Questions:** the 20 dev-v3 questions, each run against its own corpus. There are 8 corpus-1 and 12 corpus-2 questions. No eval data.

## Measurements

### 1. Whole-app memory

Split dev-v3 by `corpus` into two question files, then run the probe once per corpus, each in a fresh process.

Set this environment for both runs:

```
EMBEDDING_PROVIDER=embeddinggemma  LLM_PROVIDER=llamacpp  RERANK_PROVIDER=none
ANSWER_PROMPT_VERSION=answer_v3  RETRIEVAL_MODE=hybrid  INSUFFICIENT_SCORE_THRESHOLD=-1
```

Add `CORPUS=corpus1` or `CORPUS=corpus2` for the run.

```
python scripts/benchmark/app_memory_probe.py run --scenarios local --out <dir>/<corpus> \
    --questions <dev-v3-<corpus>.jsonl> --questions-count <8|12> --idle-s 300 \
    --llama-exe <pinned llama-server.exe> --llama-model <gemma gguf> --llama-alias gemma-4-e2b-it-q4_k_m
```

Before each run:
- check that no `llama-server` process is left over;
- check in the run output that every question reached the LLM.

Report:
- the app and server working set at every stage, and the private bytes;
- the **whole-app peak, taken as app peak WS + server peak WS.** The two peaks may come from different moments, so
  this is an upper bound on the simultaneous peak. That is the safe side for the 8 GB check.

### 2. Speed

Start `llama-server` by hand with the fixed runtime above, including `--cache-ram 0`. Then run:

```
python scripts/benchmark/local_llm_bench.py --server-url http://127.0.0.1:<port> --prompt-tokens 800 2500 \
    --context-file <corpus text> --label <machine>
```

- The prompt filler is real corpus text. 2,500 tokens is above the size of a top-5 hybrid prompt, so the TTFT is an
  upper bound for real passages.
- Report the TTFT median and decode tokens/s.
- On the dev machine, also quote the TTFT median of the `cf-eval-*-v3-gemma` runs, which used real prompts.

### 3. Where

- **(a) Dev machine** (i7-12700H, 24 GB) in the low-end profile. This run happens.
- **(b) Real gen-10 / 8 GB machine,** only if the owner has one. Same commands; the result is marked as missing
  otherwise.

## Thresholds (unchanged, `local-llm-preregistration.md` §4 and A1)

| Metric | Threshold |
|---|---|
| `llama-server` peak working set | ≤ 3.5 GB |
| Whole app (app + server) peak working set | ≤ 8 GB |
| TTFT median at 2,500 prompt tokens | ≤ 15 s |

Stage 4 of `local-llm-preregistration.md` §3 needs (b). A pass on (a) alone is reported as "dev machine only, stage 4
incomplete". Making gemma the local default without (b) would need an amendment that the owner decides on.

## Report

`docs/reports/2026-12-05-gemma-v3-resource-check.md`, plus the probe output folder. The folder is git-ignored and
its path is recorded in the report.
