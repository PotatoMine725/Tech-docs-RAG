# Ingestion architecture

Format-independent. Parsers live in `infrastructure/parsing` (base, markdown_parser, markitdown_parser, registry) and produce a `ParsedDocument` whose text is Markdown.

## Accepted design (ADR-0002; MarkItDown adapter implemented in INGEST-003)
- A MarkItDown adapter converts PDF/HTML/DOCX/txt to Markdown; the registry picks the parser by file type.
- **OD-6 resolved (INGEST-003, 2026-09-25, AI decision while the owner was away; see the INGEST-003 report; **accepted by the owner 2026-09-25**, OWNER-001, together with skipping the D1 normalizer for converted files, per-format converters and the `markitdown[pdf,docx]` dependency):** one shared adapter, `markitdown_parser.py`, registered for every MarkItDown extension. The `pdf_parser.py` / `html_parser.py` stubs were deleted (empty skeletons, no importers). Reason: MarkItDown already dispatches by format, so per-format wrappers would be empty pass-throughs.
- Chunkers in `infrastructure/chunking/`: header-aware (baseline) and fixed-size (experiment), both implementing `core.interfaces.chunker` (implemented in INGEST-002, see below).
- `markitdown` is imported only by `infrastructure/parsing/markitdown_parser.py` (structure test).

```
Markdown (corpus):  file -> ParserRegistry -> MarkdownParser -> ParsedDocument (raw) -> MarkdownNormalizer (D1) -> ParsedDocument (normalized) -> Chunker -> DocumentChunk[]
PDF/HTML/DOCX/txt: file -> ParserRegistry -> MarkItDownParser -> ParsedDocument (raw, LF, sections) ----------------------------------------> Chunker -> DocumentChunk[]
```

Current corpus is Markdown, so MarkItDown is needed only once other formats are added.

## Implemented (INGEST-003)
- `infrastructure/parsing/markitdown_parser.py` (`MarkItDownParser`, `MARKITDOWN_EXTENSIONS` = `.pdf .html .htm .docx .txt`): `markitdown` is imported lazily on the first `parse`, so `default_registry()` does not load it for the Markdown corpus. Each extension goes to its own converter class (`PdfConverter`, `HtmlConverter`, `DocxConverter`, `PlainTextConverter`), not the `MarkItDown` front end.
- Output: raw `ParsedDocument` (`normalized=False`) with LF line endings, `document_name` = the converter's title (HTML `<title>`) or `Document.name`, and `sections` from `section_spans` (the same H1–H3 spans the normalizer computes). The ADR-0003 D1 `MarkdownNormalizer` is **not** applied: it requires the web-export page frame (wrapper H1 + page H1) and raises on anything else. So for converted files the flow is `file -> ParserRegistry -> MarkItDownParser -> ParsedDocument -> Chunker`.
- Why direct converters: the `MarkItDown` front end guesses the converter from the content and returned a damaged `.docx`, a zip renamed `.docx` and a header-only `.pdf` as plain text. The format's own converter raises instead.
- `DocumentParseError` (with `#<source_id>`) for: unknown extension, missing file ("file not found"), directory ("not a file"), any converter error (also a missing `markitdown` install), and a conversion with no text ("no text extracted", e.g. a scanned PDF) so no document silently yields 0 chunks. A leading BOM is dropped; the title's whitespace is collapsed.
- Known limits: plain PDF text has no Markdown headings, so it has no sections and chunks get an empty heading path (`location_type` stays `heading` for the corpora; uploads get `position`, see below). Conversion quality of real PDFs/tables is unchecked (no such inputs in the corpus).

## Implemented (INGEST-001)
- `infrastructure/parsing/markdown_parser.py` reads the file unchanged (line endings kept); `registry.default_registry()` maps `.md`/`.markdown` to it.
- `infrastructure/parsing/markdown_normalizer.py` implements `core.interfaces.normalizer.DocumentNormalizer`: CRLF → LF first; everything before the page H1 goes to metadata or is dropped (unknown preamble lines raise `DocumentParseError`); `BOILERPLATE_LINES` removed outside code fences; blank-line runs collapsed; `SectionSpan`s computed with `markdown_structure.split_sections`.
- `application/ingestion/normalize_corpus.py` (`NormalizeCorpus`, depends on core interfaces only) + `scripts/ingestion/normalize_corpus.py` → `data/processed/documents/normalized.jsonl` (one line per doc: `id`, `metadata` incl. section spans, `text`, `sha256`). The script exits 1 if any section-inventory heading path has no span.

## Implemented (INGEST-002)
- `infrastructure/chunking/header_aware.py` (Arm A) and `fixed_size.py` (Arm B) only decide spans (char range + heading path). `chunk_builder.py` turns spans into `DocumentChunk`s for both arms (D5 embed text, D6 ID, per-document duplicate drop), so both arms emit identical fields.
- `infrastructure/chunking/factory.py` builds an arm from `config/chunking.json`; `stats.py` computes the D8 descriptive stats.
- `application/ingestion/build_chunks.py` (core only): `normalized.jsonl` → `ParsedDocument`s (`from_record`), chunk → D6 record.
- `scripts/ingestion/build_chunks.py --arm A|B` → `data/processed/chunks/arm-{a,b}.jsonl` + `stats-arm-{a,b}.json`; `scripts/ingestion/check_g2.py` → `validation/ingestion/g2-check.md`.

```
normalized.jsonl -> from_record -> ParsedDocument -> HeaderAwareChunker | FixedSizeChunker -> Span[] -> build_chunks -> DocumentChunk[] -> arm-*.jsonl
```

## Uploaded files (U1, ADR-0011)

```
user file -> FileUploadValidator -> library/<sha256>.<ext> -> conversion child -> converted/<sha256>.md
          -> read back -> chunker arm A -> FTS5 index -> embeddings in batches of 16 -> Chroma -> manifest: ready
```

| Part | Module |
|---|---|
| Use case: add, delete, re-ingest, enable, cancel, crash recovery | `application/ingestion/upload.py` |
| Contracts | `core/interfaces/upload_{validator,library,converter}.py`, `core/models/upload.py` |
| Validation (extension + content) | `infrastructure/parsing/upload_validator.py` |
| Quality checks and warnings (U2) | `infrastructure/parsing/quality_checks.py`, run in the conversion child |
| Conversion process and its limits | `infrastructure/parsing/{child_converter,conversion_child,child_limits}.py` |
| Library, manifest, project lock | `infrastructure/persistence/{upload_library,project_lock}.py` |
| Paths | `config.get_project_paths` |
| Wiring from the manifest's providers | the upload section of `composition.py` |
| CLI | `scripts/ingestion/upload.py` |

- **Commit point.** `ready` is written last and taken away first (before a delete or a re-ingest removes any chunk). A
  crash leaves `converting` or `indexing`; the next command that changes the project removes the partial chunks and sets
  `queued`. Reading commands (`list`, `ask`) never clean up, because they do not hold the lock.
- **Project lock.** An operating-system lock on `.lock`, released when its process ends. Without it a second command
  would take a running job for a crashed one and delete its chunks.
- **Conversion child.** The parent starts the interpreter itself (not the `.venv` launcher, which would start a second
  process), puts it into a Windows Job Object, and only then sends `go`. The child asks the kernel for its own cap and
  refuses to convert without one. Closing the job ends the child, also when the parent is killed. It gets no API keys.
- **Memory cap: 1,024 MB of committed memory, provisional.** The largest peak on 16 sample files (2026-12-22, the dev
  machine) was 122 MB, for a 161-page, 19.5 MB PDF that took 24.9 s; the other files took 0.3 to 7.7 s. On systems other
  than Windows the cap is `RLIMIT_AS`, which has **not** been verified.
- **Retrieval gate: 0.5417, not calibrated for uploads.** In the owner's sample check (2026-12-22, 16 files, 7 questions,
  one run) it refused 3 of the 6 answerable questions (scores 0.29, 0.48, 0.52), although the passage with the answer was
  among the five retrieved each time. The one question with no answer in the files scored 0.25. Seven questions are too
  few to choose another value. A check with 20 new questions kept the gate: without it the model hallucinated on 2 of 7
  unanswerable questions, with it 4 of 13 answerable ones are refused (`docs/reports/2026-12-22-upload-gate-check.md`).
- **Text encoding.** Uploaded `.txt` and `.html` are decoded as UTF-8, which validation has checked. Without this,
  MarkItDown guesses the encoding of `.txt` files. The option is off for the corpora, so their text does not change.
- **Privacy (D14).** Providers and retrieval mode come from the manifest. The prompt is `config.UPLOAD_PROMPT_VERSION`
  for every project, whatever its manifest says. A manifest that names Gemini, for answers or embeddings, is refused.
  `LLAMACPP_URL` must be on this machine, and the request ignores a configured HTTP proxy.
- **Quality checks (U2).** For a PDF the child first reads every page with pdfminer.six, the engine MarkItDown uses: it
  refuses a file that needs a password, stops at a scan (`needs_ocr`) before converting it, and counts pages and images. Then
  it converts and checks the text. The page check took 4.6 of 11.5 s for the longest
  corpus-2 PDF (233 pages). If the page check
  itself fails, the file is still converted, with a warning that says so.
- **A refusal by the child stores nothing.** The file is already copied and listed when the child opens it, so the use case
  removes the copy, the entry and any chunk again, in the order of a delete. A file cancelled or timed out before that point
  stays `queued` or `failed` without index rows, and is removed when `reingest` finds the password.
- **`position` citations (U2).** `UploadFiles` marks chunks without a heading path; the shared chunker and the corpora are
  unchanged. `build_citation` turns the chunk's offsets into the location.
- **Text before the first heading.** `ChildProcessConverter.to_document` puts a level-0 section with an empty heading path in
  front of the H1-H3 sections. The shared chunker, `section_spans` and the corpora are unchanged, so corpus 2 still leaves
  such text out.
- **Not built yet:** the heading-less fallback chunking (U2), Gemini for uploads, switching on the answer check (U2a: measured, off because of false alarms), starting `llama-server` (U2b), page/slide/sheet (U3), the GUI (U4).
