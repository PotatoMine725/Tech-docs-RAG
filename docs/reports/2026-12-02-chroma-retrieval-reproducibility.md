# Chroma dense retrieval is not reproducible across processes (2026-12-02)

Status: **finding measured; owner decision (a) implemented** (`CHROMA_EF_SEARCH=1000`, ADR-0005 amendment 3;
see "Implementation and verification").
Found during memory Phase 0 (`docs/reports/2026-12-02-memory-phase0-baseline.md`).

## Finding

The same query vectors sent to the corpus-1 collections from different processes returned different top-15
lists. Each arm has one collection, cosine, with Chroma 1.5.9 defaults (`ef_search=100`, `max_neighbors=16`,
`ef_construction=100`); the collections hold 733 and 859 chunks.

- **Two `golden_outputs.py` recordings of unchanged code:** 3 of 40 retrieval lists differed. A third recording
  differed on a different question.
- **Against an exact brute-force cosine search over the stored vectors:**
  - one run got the **dense top-1 wrong** for B/Q3-DEV-012 (0.2485 against the true 0.3081);
  - another missed the true rank-2 chunk of A/Q3-DEV-019.

**Why it matters:**
- The OD-9 gate reads the dense top-1, so a question can be refused in one run and answered in the next.
- Evaluation runs of the same code are not exactly reproducible.
- This predates the memory work.

## Owner decision (2026-12-02)

**Option (a): raise Chroma's `ef_search`.** The alternatives were (b) exact flat search and (c) accepting the
variation.

## Sweep: which `ef_search`

Method (`scripts/benchmark/chroma_ef_sweep.py`):
- Each setting ran on its own **copy** of `data/chroma`; the live index was not touched.
- 5 fresh processes per setting.
- The 20 dev-v3 query vectors from `golden-baseline-run1.json`.
- Top-15 per query (the dense fetch depth: `top_k` 5 + `overfetch` 10), compared with exact search.

A question counts only when **every one of the 5 runs** matched. EmbeddingGemma arms shown, n = 20 each.

| `ef_search` | arm A: top-1 exact | arm A: top-15 exact | arm B: top-1 exact | arm B: top-15 exact |
|---|---|---|---|---|
| 100 (current) | 19 | 13 | 20 | 11 |
| 200 | 20 | 17 | 20 | 17 |
| **500** | **20** | **19\*** | **20** | **20** |
| 1000 | 20 | 19\* | 20 | 20 |

\* **The one remaining case is a tie, not a miss.** In A/Q3-DEV-017, chunks `17:header-1600:0112` and
`…0122` have identical text and identical vectors (doc 17's repeated sections) and tie at rank 15; the
order of a tie is arbitrary. Retrieval's passage dedup collapses such pairs. The only visible effect would be
which of two identical chunk ids is cited, when the tie falls exactly at the fetch cut-off.

Other observations:
- **The two older Gemini-model collections in the same copy** were probed with the same vectors (an exactness test
  only; the meaning doesn't matter for it). At 500 and 1000: top-1 20/20 for both, top-15 20/20 and 19/20. Whether that one case is also a tie was not
  checked.
- **`num_threads=1`** (single-threaded index build) changed nothing at any `ef_search`. So the cross-process
  variation is not explained by threaded insertion. The root cause is not established; the fix doesn't depend
  on it.
- **Latency is unchanged:**
  - median query 2.1–2.5 ms at both 100 and 500 (both arms, 100 queries each, two alternating rounds,
    dev machine);
  - memory isn't affected (`ef_search` only sizes the per-query candidate list).

## Corpus 2 sweep

Same method, on a copy of `data/chroma-corpus2`, with the same 20 query vectors (an exactness test). Corpus 2's
EmbeddingGemma collections hold 1,045 (header) and 840 (fixed) chunks.

| `ef_search` | header: top-1 / top-15 exact | fixed: top-1 / top-15 exact |
|---|---|---|
| 100 | 20 / 19 | 20 / 19 |
| 500 | 20 / 20 | 20 / 20 |
| 1000 | 20 / 20 | 20 / 20 |
| 2000 | 20 / 20 | 20 / 20 |

The pattern is **consistent with** a cause, though the cause is not proven:
- At 100, the 1,045-chunk collection gave the **same** list in all 5 runs, one of them wrong.
- The 840-chunk one **varied between runs**, as the corpus-1 collections did.
- 1,045 is above Chroma's `sync_threshold` of 1000.

This fits "the HNSW graph is persisted only above the sync threshold and rebuilt in every process below it".
`ef_search` ≥ 500 removes both the misses and the variation either way.

## Recommendation for the implementation

- Pin `ef_search` in configuration, not code (`CHROMA_EF_SEARCH`, default **1000**). It is above the largest
  corpus-1 collection (859), so the search is effectively exhaustive at no measured cost. 500 is already exact
  on this set; 1000 leaves room for growth.
- `ChromaVectorStore` sets it when it creates a collection, and checks it on open like the other metadata.
  Existing collections are updated once by an explicit step (`collection.modify`), never silently on open.
- **Re-run the sweep for corpus 2 before relying on it there.** Its collection sizes weren't checked here.
- This changes retrieval output on purpose (it fixes it), so retrieval and evaluation numbers from before and
  after are not directly comparable. Re-record the golden outputs afterwards; the retrieval section should
  then compare cleanly without `--retrieval-advisory`.

Sweep outputs: `data/experiments/memory/20261202-phase0/ef-sweep/` (git-ignored).

## Implementation and verification (2026-12-02, PR `fix/chroma-ef-search`)

**What changed:**
- `CHROMA_EF_SEARCH` (default 1000) in `config.py`.
- `ChromaVectorStore` creates collections with that value and refuses to open one with another value.
- `scripts/ingestion/set_ef_search.py` updates existing collections once.

Verified on a **copy** of the corpus-1 `data/chroma`; the live index was not touched:

| Check | Result |
|---|---|
| Open before the update | refused with `VectorStoreError` naming `set_ef_search.py` |
| `set_ef_search.py --dry-run` | listed 4 collections, 100 → 1000, changed nothing |
| Real run, then a second run | 4 changed, then 0 |
| `golden_outputs.py`, 3 separate processes, **strict compare** (no `--retrieval-advisory`) | embeddings 70/70 bit-identical, retrieval **20/20 identical on both arms**, run 1 vs 2 and run 1 vs 3 |
| B/Q3-DEV-012 dense top-1 | 0.3081 (exact). At 100 it was 0.2485 in one run and 0.3081 in another. |
| Gate decisions on dev-v3 (threshold 0.5417), before vs after | none changed (the affected questions are below the threshold either way) |
| Lists that changed against the `ef_search=100` baseline run 1 | A: Q3-DEV-011, Q3-DEV-019; B: Q3-DEV-012 |

**For the owner:** the live `data/chroma` and `data/chroma-corpus2` still search with 100. After merging, run
`scripts/ingestion/set_ef_search.py` and `scripts/ingestion/set_ef_search.py --corpus corpus2` once each, when
no evaluation is running against them. Until then the app refuses to open the old collections.
