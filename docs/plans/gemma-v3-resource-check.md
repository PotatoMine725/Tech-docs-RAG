# gemma + `answer_v3`: RAM and speed check (stage 4): pre-registered

Status: **PROPOSED, fixed before any run** (2026-12-05). The owner chose this step on 2026-12-05 ("Đo RAM/tốc độ gemma +
v3"). Nothing below has been run.

## Why

In the eval confirmation run (`docs/reports/2026-12-03-answer-v4-eval-confirmation.md`), `gemma-4-e2b-it-q4_k_m`
with `answer_v3` met every stage-2 quality threshold. RAM and speed in the target configuration were not measured
there. This step covers stage 4 of `local-llm-preregistration.md` §3.

It measures only. It changes no default, and it selects no model: the owner decides on the numbers.

## Configuration (fixed)

- **Models:** `gemma-4-e2b-it-q4_k_m` with `answer_v3`, O1 parser; EmbeddingGemma v1 fp32 @768.
- **Retrieval:** hybrid, chunker A, `RERANK_PROVIDER=none`, `CHROMA_EF_SEARCH=1000`, corpus 1.
- **Runtime:** `llama-server` pinned build with `-c 4096 -t 4 -ngl 0 --parallel 1 --jinja --seed 42 --cache-ram 0`.
- **Gate off** (`INSUFFICIENT_SCORE_THRESHOLD=-1`), so every question reaches the LLM. The phase-0 probe only reached
  4 of 10.
- **Questions:** the 20 dev-v3 questions. No eval data.

## Measurements

1. **Whole-app memory:** `scripts/benchmark/app_memory_probe.py run --scenarios local`, with gemma passed through
   `--llama-model`, 20 questions and 300 s idle. Report:
   - the app and server working set at every stage;
   - the peak total working set;
   - the private bytes.
2. **Speed:** `scripts/benchmark/local_llm_bench.py` at 800 and 2,500 prompt tokens, low-end profile (`-t 4`). Report:
   - TTFT median;
   - decode tokens/s.
3. **Where:**
   - **(a) Dev machine** (i7-12700H, 24 GB) in the low-end profile. This run happens.
   - **(b) Real gen-10 / 8 GB machine,** only if the owner has one. Same commands; the result is marked as missing
     otherwise.

## Thresholds (unchanged, `local-llm-preregistration.md` §4 and A1)

| Metric | Threshold |
|---|---|
| `llama-server` peak working set | ≤ 3.5 GB |
| Whole app (app + server) peak working set | ≤ 8 GB |
| TTFT median, real passages | ≤ 15 s |

The real passages come from the 20 probe questions, and the TTFT is also taken from the `cf-eval-*-v3-gemma` runs.

A pass on (a) alone is reported as "dev machine only". The owner decides whether that is enough to make gemma the
local default, or whether (b) is required first.

## Report

`docs/reports/2026-12-05-gemma-v3-resource-check.md`, plus the probe output folder. The folder is git-ignored and
its path is recorded in the report.
