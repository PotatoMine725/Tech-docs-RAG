# Plan — upload any file (Phase 3 ingestion)

Status: **APPROVED** (2026-12-22; owner accepted D1–D6 as recommended, §9). U0 and U1 are done (§7). Parent roadmap: `local-rag-upgrade-plan.md` §7.2 and
§7.2.1; this file replaces neither, it turns them into an executable sequence for one feature: a student adds their own
files to the app and asks questions over them.

## 1. Goal and non-goals

**Goal.** In the desktop app, the user creates a *project* (a subject or course), adds files to it by drag-and-drop or a
file dialog, sees each file's progress and status, and asks questions answered only from the enabled files of that
project, with citations they can open.

**Non-goals (this plan).** Audio and video (owner, 2026-11-23: none in the documents). Cloud sync. Editing documents.
Accuracy figures for uploaded files (no ground truth exists, §7.2.1). The Study Planner API (Phase 4).

**Hard constraints.** Intel gen-10 CPU, no dGPU, 8 GB RAM for the whole app (A1/A6 ceilings hold while indexing).
Standalone; GUI holds no business logic (CLAUDE.md rule 3). The frozen corpora, benchmarks and indexes are never
touched by an upload (rule 4, §4.1 of the roadmap): `corpus1`/`corpus2` stay byte-identical and every existing test
keeps passing.

## 2. Current state (dev a9a3b41)

| Area | Today | Gap for uploads |
|---|---|---|
| Parsing | `ParserRegistry`: `.md/.markdown` direct; `.pdf .html .htm .docx .pptx .txt` via one MarkItDown adapter, per-extension converter, `#` escaped in PDF, empty text = error | No `.xlsx/.csv/.epub`; no file sniffing (a binary renamed `.txt` is read as text); conversion runs in-process with no timeout |
| Normalisation | NFC at ingestion (owner decision 2026-11-25); ADR-0003 D1 normaliser only fits the web-export corpus | Generic path for arbitrary files |
| Chunking | Header-aware and fixed-size arms; most corpus-2 docs are heading-less, so header-aware degrades | Fallback for heading-less text (offered 2026-11-25, owner not yet answered) |
| Ids | `chunk_id = {source_id}:{config}:{index}` (positional); `source_id` is a string | Content-hash ids so re-upload and rename cost nothing |
| Delete | `KeywordIndex.delete_source` exists; `VectorStore` has no delete | `VectorStore.delete_source` |
| Scoping | `config.corpus_scoped()` gives each corpus its own Chroma dir, FTS5 file, chunk file | Reuse it per project |
| Citations | `location_type` heading (or position); model comment says never a page number | Page/slide/sheet locations need an ADR amendment |
| GUI | `QtExecutor` background jobs exist; no upload UI | Library panel, progress, cancel, toggles |

## 3. Supported formats

| Tier | Formats | Path | When |
|---|---|---|---|
| A | `.md .markdown .txt .pdf (text layer) .docx .pptx .html .htm` | Existing MarkItDown converters | U1 |
| B | `.xlsx .csv .epub` | MarkItDown converters (`xlsx` extra; new dependency extra = owner approval) | U5 |
| C | Scanned PDF, images (`.png .jpg`), image-only pages | Local OCR, optional download (D3) | U6, after U4 |
| Refused, with a clear message | `.doc .ppt .xls` (legacy binary: "save as .docx/.pptx/.xlsx"), archives (`.zip`, `.rar`), executables, audio, video, PDFs that need a password to open (one with only an owner password is accepted, owner 2026-12-25) | — | U1 |

Images *inside* text documents: MarkItDown keeps alt text/captions only. The picture content is not indexed until Tier
C; the per-file report says how many images were skipped.

## 4. Pipeline

```
add file ─► validate ─► copy to library ─► convert (subprocess) ─► quality check ─► store .md ─► NFC
        ─► structure (headings / fallback) ─► chunk (hash ids) ─► keyword index ─► embed ─► READY
```

1. **Validate.** Extension in the allow-list and matching magic bytes (zip container for Office/EPUB, `%PDF-`, UTF-8
   decodable for text). Size limit (first value 100 MB, *estimate*). SHA-256 of the bytes; an identical file already in
   the project is not added twice.
2. **Library copy.** `data/projects/<project>/library/<sha256>.<ext>` plus a manifest entry (original name, size,
   hash, added at, status, enabled). The user's original file is never modified; the app works on its copy.
3. **Convert in a child process** with a timeout (first value 120 s per file) and a memory cap, so a pathological PDF
   cannot freeze or OOM the app. Failure = status FAILED with the reason; nothing half-indexed.
4. **Quality check** (warnings, never silent): characters per page near zero → "needs OCR"; high ratio of replacement
   or non-letter characters, or TCVN3/VNI legacy-font signatures → "text looks garbled"; tables/images counted.
5. **Store converted Markdown** at `data/projects/<project>/converted/<sha256>.md`: citation offsets stay stable,
   no reconversion, and the user can open "what the app actually read".
6. **NFC** (same function as the corpora, also applied to the question at query time).
7. **Structure.** Real Markdown headings when present; otherwise the fallback (D4): heuristic headings (numbered
   lines, ALL CAPS lines, `Chương`/`Điều`/`Chapter`/`Section`) → recursive paragraph/sentence split.
8. **Chunk ids** `u-<sha12>:<config>:<index>`; `source_id = u-<sha12>`. Same bytes → same ids → embedding cache hit.
9. **Index**: keyword index first (no model, fast), then embeddings in a background job, batched, progress per chunk,
   cancellable. A file becomes searchable only when complete (never partial).
10. **Delete / re-ingest**: remove the file's chunks from both indexes by `source_id`, then its converted `.md` and
    library copy. Re-ingest = delete + ingest.

Layering: steps 1–2, 9–10 are an application use case (`application/ingestion/upload.py`) over core interfaces;
validation sniffing, subprocess conversion and quality heuristics live in `infrastructure/parsing/`; storage paths in
`infrastructure/persistence/`. The GUI only calls the use case and renders its progress events.

## 5. Projects, toggles and retrieval

- **One scope per project** using the existing `corpus_scoped` mechanism: each project has its own Chroma dir, FTS5
  file and manifest. Deleting a project deletes one folder. Retrieval only searches the open project (recommended
  answer to the roadmap's "decide in Phase 3"; D2).
- **Source toggles**: per-file on/off; retrieval filters on enabled `source_id`s in both indexes.
- **Passage budget and per-source cap** (§7.2.1: about 3,000 tokens, at most 2 passages per file) are separate
  retriever changes, measured on eval v2 like any other (§4.2), not bundled into the upload PRs.
- **Embedder**: local by default for upload projects (D7); Gemini only when the user opts in per project. Changing provider means re-embedding every project (the manifest
  records the embedding model id; a mismatch shows "re-index needed").
- **Answers**: same prompt (answer_v3), same `[[INSUFFICIENT]]` rule. Uploaded text is untrusted: passages stay
  delimited and marked as data (prompt-injection row of §7.2).

## 6. Citations

| Source | `location_type` | Location |
|---|---|---|
| Markdown/DOCX/HTML with headings | `heading` | Heading path (unchanged, ADR-0003 D5/D6) |
| PDF | `page` | Page number from page-by-page conversion (page boundaries stored as offsets) |
| PPTX | `slide` | Slide number from MarkItDown's slide markers |
| XLSX | `sheet` | Sheet name (+ row range) |
| Anything else | `position` | Character range in the converted `.md` |

The corpus rule "MUST NOT assume page numbers" stays true: a page is cited only when the parser recorded it. This
needs an ADR (D1) amending ADR-0002/0003 before U3. Clicking a citation opens the converted `.md` at the offset.

## 7. Milestones (one PR each, branch from `dev`, PR into `dev`)

| # | Deliverable | Done when |
|---|---|---|
| U0 (done 2026-12-22: [ADR-0011](../architecture/decisions/0011-upload-ingestion.md)) | ADR-0011 (upload ingestion: scopes, ids, formats, citation types, subprocess conversion), recording §9 | ADR accepted |
| U1 (done 2026-12-22, PR #60. Sample run: 3 of 7 questions passed; 3 gate refusals, 1 fact misstated by the model. See the [gate-check report](../reports/2026-12-22-upload-gate-check.md)) | Headless upload use case + CLI `scripts/ingestion/upload.py`: validate, library, subprocess convert, converted `.md`, hash ids, both indexes, `VectorStore.delete_source`, delete/re-ingest, Tier A, binary-`.txt` and legacy-format refusal | Offline tests; corpora hashes unchanged; a 10-file mixed EN/VI sample indexes and answers via CLI |
| U2 (in progress: quality checks and `position` built, [report](../reports/2026-12-29-upload-quality-checks.md); fallback measurement postponed on 2026-12-29: the current chunking already finds the evidence for 48 of 52 corpus-2 questions, so at most 4 can improve. Project assistant's choice, not an owner decision; the owner can bring it back) | Quality checks + heading-less fallback chunking + `position` citations for heading-less chunks (uploads only) | Heading-less uploads cite `position`, whether or not the fallback is adopted; fallback measured on eval v2 (evidence_hit main metric) vs current arms; adopted only if no-harm on corpus 1 and better on corpus 2 |
| U2a ([plan](upload-u2a-safe-answers.md), done 2027-01-02, [report](../reports/2027-01-02-upload-u2a-safe-answers.md): prompt `answer_v3_data` used with gemma only; check built but off. Open: Gemini for uploads, and the check's false alarms on a new set) | Prompt version with "passages are data, not instructions" (ADR-0011 D12); answer check (§7.1) | Compared with answer_v3 on dev-v3, with gemma and Gemini; adopted only if quality does not drop; criteria written before the runs |
| U2b ([plan](upload-u2b-local-models.md), proposed 2027-01-02) | Local model setup (ADR-0011 D14): ask where to save before downloading, start/stop `llama-server` from the app, clear error when a model is missing | Works on a machine without the models; offline tests for the missing-model errors |
| U3 | Page / slide / sheet citations | Citation spec updated; tests on fixture PDF/PPTX |
| U4 | GUI: project picker, library panel (drag-and-drop, status, progress, cancel, toggle, delete, "view converted text"), clickable citations | Manual run on dev machine; GUI tests for view-models; no logic in widgets |
| U5 | Tier B formats | Fixtures convert; extra dependency approved |
| U6 | OCR spike (D3): compare candidates on owner-provided scanned VI/EN pages for accuracy, speed, RAM | Report; adopt only within the 8 GB ceiling |
| U7 | Resource check while indexing (same method as stage 4): app + llama-server + indexing ≤ 8 GB, UI stays responsive | Report; on dev machine with low-end profile, real gen-10 run still owed |

Suggested order: U0 → U1 → U2 → U2a → U2b → U4 → U3 → U7 → U5 → U6. U4 before U3 gets a usable app sooner
(heading and `position` citations already work).

### 7.1 Proposed follow-ups from the gate check (2026-12-22)

State 2026-12-27: the context-budget row is built and checked once with a live server; the reserve is 512 (a default, not an owner
decision). **Owner decision 2026-12-27: the context stays 4,096.** The marker row: five ways to write a file's own `[3]` were compared
live, and `(3)` replaced `[ 3 ]` (0 instead of 3 wrong sources in 10 small generated questions). A cited number that also stands in
the file still gets a warning. Code in backticks or fences is left as it is. **For U2a:** code that lost its fences in conversion can
show `a[1]` as `a(1)`, and code that the model repeats without backticks can lose an index
([report](../reports/2026-12-25-upload-context-budget.md), §6.3). The other rows are not built.

Source: [`docs/reports/2026-12-22-upload-gate-check.md`](../reports/2026-12-22-upload-gate-check.md). Decision: upload projects
keep the 0.5417 gate, at a known cost (4 of 13 answerable questions refused). A2, U5 and U6 below are question ids of that report.

| Milestone | Proposed addition | Done when |
|---|---|---|
| U4 | When the gate refuses, show the retrieved passages with their sources, labelled "possibly related", with no generated answer | View-model test: a gate refusal carries the passages and sources, and the model is not called |
| U2 | Numbers in file text can end up as citation markers (A2: right fact, no source shown). Find the exact cause, fix it, add a test. **Known so far:** the A2 passage has a bare slide number next to the fact, not a bracketed one; the model wrote it in brackets, and the app dropped it as out of range. Two cases to cover: a bare number the model turns into a marker, and a real `[n]` in file text, which could also point to a wrong passage when n is within 1 to 5 (not observed) | Cause written down; a test that fails before the fix and passes after it |
| U2a | Add cases of two kinds: "similar but different quantity" (U5), and "related facts, but the asked value is missing" (U6) | New questions, written and confirmed before the runs. The gate-check questions are not reused as the pass test |
| U2 | **Context budget.** Count tokens with the server's own tokenizer before each request, and always reserve room for the answer. If the prompt is over budget, drop the lowest-ranked passages first; never cut silently, log what was dropped. Detect answers that stop at the token limit. Why: the largest gate-check prompt was 3,816 of 4,096 tokens, which leaves 280 for the answer; and the llama.cpp adapter stores the server's finish reason but nothing checks it, so a cut answer looks complete today | Reserve size chosen from measured answer lengths. Tests: an over-budget prompt drops the lowest rank first and logs it; an answer stopped at the limit is detected. RAM and time to first token measured at `-c 6144` and `-c 4096`, against the 3.5 GB server limit. **Changing the default context size needs the owner's approval** |
| U2a | **Answer check.** After gemma answers, verify the citations, then ask gemma whether the cited passages answer exactly what was asked. It targets the U5 and U6 patterns, and also misstated facts (old question O1 of the report) | Measured on new questions, with a held-out set from different files: errors caught, correct answers wrongly rejected, added time. The criteria are written before the runs. **Relaxing the gate is considered only if this check works**. State 2027-01-02: passed on the held-out set, but off, because 7 of 11 warnings on real answers were false (Claude's reading) |

## 8. Verification

- **Regression**: pinned hash of `normalized.jsonl` and chunk files for both corpora; eval v2 retrieval numbers
  unchanged for the frozen collections.
- **Conversion sanity set**: small fixture set (owner-provided or generated, never excluded corpus docs): text PDF,
  scanned PDF, DOCX with headings, heading-less DOCX, PPTX, VI legacy-font PDF, binary renamed `.txt`, oversized file,
  duplicate upload. Expected outcome per file (status, warning, page count) is written before running.
- **Upload smoke Q&A**: a few owner-written questions on owner-chosen files, ground truth written before indexing
  (rule 9). Reported as a sanity check, never as an accuracy figure.
- **Adversarial**: one document containing instructions aimed at the model; the answer must not follow them.
- **Resources**: peak RSS of the conversion child and of the app during embedding (U7).

## 9. Owner decisions

D1–D6 accepted as recommended by the owner on 2026-12-22; D7 decided by the owner the same day (local default).

| # | Question | Decision |
|---|---|---|
| D1 | Allow `page`/`slide`/`sheet` citation types for uploads (ADR amendment)? | Yes |
| D2 | Project = separate scope (own Chroma dir + FTS5) or one shared collection with `project_id` filter? | Separate scope (reuses `corpus_scoped`, simple delete) |
| D3 | OCR in scope? If yes, as an optional download, not in the 8 GB default | Yes, optional, after U4; candidates Tesseract (`vie`) and PP-OCRv5 latin via ONNX, chosen by the U6 spike |
| D4 | Adopt the heading-less fallback chunking (measured in U2)? | Yes, measure first |
| D5 | Size limit per file and soft limit per project | 100 MB/file; warn at 3,000 chunks/project (§7.2.1) |
| D6 | Keep a copy of uploaded files inside the app, or only reference the original path? | Copy (original can move or change; hash stays valid) |
| D7 | Where does an uploaded file's text go? Today `EMBEDDING_PROVIDER` and `LLM_PROVIDER` both default to `gemini`, so indexing would send every chunk to Google and each question the query plus passages | **Local by default** for upload projects: local embedder (EmbeddingGemma) and local LLM (llama.cpp, gemma + answer_v3). Gemini is opt-in per project, only after a notice the user confirms (what is sent, to whom); a visible cloud badge while on. Providers recorded in the project manifest; changing the embedder = full re-index. Frozen corpora and evaluation keep their current configuration. Trade-off accepted: weaker retrieval (mostly Vietnamese) and slower CPU indexing |

Every number above marked *estimate* or "first value" is provisional until measured.
