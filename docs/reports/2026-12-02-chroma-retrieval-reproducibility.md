# Chroma dense retrieval is not reproducible across processes (2026-12-02)

Status: **finding measured; owner decision (a) recorded; code change not made yet.**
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

## Recommendation for the implementation (next PR, not this one)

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
