# Knowledge Assistant

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![GUI: PySide6](https://img.shields.io/badge/GUI-PySide6-41cd52)
![Vector store: ChromaDB](https://img.shields.io/badge/vector%20store-ChromaDB-orange)
![LLM: Gemini or llama.cpp](https://img.shields.io/badge/LLM-Gemini%20%7C%20llama.cpp-8e75b2)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A desktop RAG (Retrieval-Augmented Generation) assistant that answers questions from a set of documents, cites the
passage behind each answer, and says so when the documents do not contain the answer. Ask in English or Vietnamese. It
runs with the Gemini API or fully on your own CPU.

![The desktop app: an answer with numbered citations and the cited passage](docs/assets/gui.png)

*The app in offline demo mode (`--fake`), with sample data.* A [video demo](https://drive.google.com/file/d/13ErbcoNjaPEP2Iwn0ny1NXbF0bItY5Qn/view?usp=sharing)
shows v1.0.

## Features

- **Cited answers.** Every source shows the document, its heading path and the original excerpt. An uploaded file
  without headings shows a character range instead.
- **Honest refusals.** If the best match scores too low, the LLM is not called. The LLM can also report that the
  passages are not enough.
- **English and Vietnamese.** The answer follows the language of the question.
- **Cloud or local.** Embedding and answer models are chosen separately: Gemini (default), or EmbeddingGemma and a
  GGUF model through llama.cpp, with no GPU needed.
- **Three search modes.** Dense (default), keyword (SQLite FTS5 BM25), or hybrid.
- **Your own files** (command line only for now). Add Markdown, text, HTML, PDF, DOCX or PPTX files to a project and
  ask about them. This path uses local models only, so the text stays on your computer.
- **Measured quality.** 108 frozen evaluation questions, with published reports, including the experiments that failed.

## Quick start

You need Python 3.10 or later. Development and testing are done on Windows.

```bash
git clone https://github.com/PotatoMine725/Tech-docs-RAG.git
cd Tech-docs-RAG
python -m venv .venv
# PowerShell: .venv\Scripts\Activate.ps1  |  Git Bash: source .venv/Scripts/activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
pip install -e ".[dev]"
```

**Try the window first**, with no API key and no index:

```bash
python -m knowledge_assistant.presentation.desktop.app --fake
```

**Run it for real** with a [Gemini API key](https://aistudio.google.com/):

```bash
cp .env.example .env                               # then set GEMINI_API_KEY in .env
python scripts/ingestion/build_index.py --arm A    # once: 709 embedding requests, at least 7 minutes
python -m knowledge_assistant.presentation.desktop.app
```

Add `--dry-run` to `build_index.py` to see the cost without calling the API. Embeddings are cached, so a rebuild of the
same text sends no new requests.

## Usage

### Ask from the command line

```bash
python scripts/ask.py "What is dependency injection?"
python scripts/ask.py "Cách sử dụng async void trong C#?" --json
```

### Run with local models

1. Install the extra packages and download the embedding model to a folder outside the repository:

   ```bash
   pip install -e ".[local]"
   python scripts/benchmark/download_embedding_models.py --models-dir <folder> --models gemma1 --variants fp32
   ```

2. Get `gemma-4-E2B-it-Q4_K_M.gguf` (3.1 GB) from
   [unsloth/gemma-4-E2B-it-GGUF](https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF) and a
   [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) build, then start the server and leave it running:

   ```bash
   llama-server -m <path>/gemma-4-E2B-it-Q4_K_M.gguf --alias gemma-4-e2b-it-q4_k_m -c 4096 -t 4 -ngl 0 --parallel 1 --jinja --seed 42 --cache-ram 0
   ```

3. Set these in `.env`:

   ```ini
   EMBEDDING_PROVIDER=embeddinggemma
   LOCAL_EMBEDDING_MODEL_DIR=<folder>/gemma1
   LLM_PROVIDER=llamacpp
   LOCAL_LLM_MODEL=gemma-4-e2b-it-q4_k_m
   RETRIEVAL_MODE=hybrid
   ```

4. Build the index again, because each embedding model has its own: `python scripts/ingestion/build_index.py --arm A`

### Ask about your own files

This needs the local models above, with `llama-server` running.

```bash
python scripts/ingestion/upload.py create "My course"
python scripts/ingestion/upload.py add "My course" notes.pdf slides.pptx
python scripts/ingestion/upload.py ask "My course" "What is covered in week 3?"
```

The app works on copies, up to 100 MB per file, and never changes your originals. Scanned PDFs without text are not
supported yet. The header of [`upload.py`](scripts/ingestion/upload.py) lists every command.

### Configuration

All settings are environment variables, read from `.env`. [`.env.example`](.env.example) describes each one.

| Variable | Default | Options |
|---|---|---|
| `EMBEDDING_PROVIDER` | `gemini` | `embeddinggemma` |
| `LLM_PROVIDER` | `gemini` | `llamacpp` |
| `RETRIEVAL_MODE` | `dense` | `sparse`, `hybrid` |
| `RERANK_PROVIDER` | `none` | `cross-encoder` (experimental, slow on CPU) |

## How it works

```mermaid
flowchart LR
    D[Documents] --> P[Parse to Markdown] --> C[Chunk by heading] --> E[Embed]
    E --> V[(ChromaDB)]
    C --> K[(SQLite FTS5)]
    Q[Question] --> R[Retrieve top 5]
    V --> R
    K -. "sparse or hybrid" .-> R
    R --> G{Score gate}
    G -- too low --> N[Insufficient information]
    G -- pass --> L[Gemini or llama.cpp]
    L --> A[Answer + citations]
    L -- passages not enough --> N
```

The code has four layers: `presentation → application → core ← infrastructure`. The core does not know about PySide6,
ChromaDB or any model provider, and [a test](tests/unit/test_project_structure.py) enforces this. See
[`docs/architecture/`](docs/architecture/) for the design and
[`docs/architecture/decisions/`](docs/architecture/decisions/) for the decision records.

## Dataset

The built-in collection is 24 English pages about C#, .NET testing, ASP.NET Core and EF Core, mostly from Microsoft
Learn. They are in [`corpus/sources/`](corpus/sources/), and [`corpus/manifest.json`](corpus/manifest.json) gives the
source URL and SHA-256 of each page. A second collection of 24 study documents is used for evaluation only. Its files
cannot be redistributed, so the repository holds just [its manifest](corpus2/manifest.json).

## Results

**Answers: cloud and local.** 94 answerable and 14 unanswerable questions over both collections. Both models got the
same passages, found by local hybrid search. An LLM judge graded the answers and the owner spot-checked its verdicts.

| Answer model | Correct or partly correct | Fully correct | Made-up answers to unanswerable questions |
|---|---|---|---|
| `gemini-3.5-flash-lite` | 75/94 | 69/94 | 0/14 |
| `gemma-4-e2b-it` Q4, CPU only | 79/94 | 59/94 | 1/14 |

These runs had the score gate off, to compare the models alone. With the local embedder's default gate, 21 of the 94
answerable questions are refused before reaching the model, and the first column drops to 58/94 and 63/94.
[Full report](docs/reports/2026-12-03-answer-v4-eval-confirmation.md)

**Retrieval.** Share of questions whose evidence is in the top 5 passages, with heading-based chunks:

| Setup | Built-in collection | Second collection |
|---|---|---|
| Gemini embeddings, dense | 30/32 | not measured in this report |
| EmbeddingGemma, dense | 23/32 | 44/52 |
| EmbeddingGemma, hybrid | 26/32 | 48/52 |

[Full report](docs/reports/2026-11-25-corpus2-retrieval-eval.md)

**Local resources.** With 4 CPU threads on an i7-12700H, the app and the gemma server together peaked at no more than
3.7 GiB of RAM, and the first word took a median of 5.8 s on real prompts.
[Full report](docs/reports/2026-12-05-gemma-v3-resource-check.md)

**Chunking experiment.** Heading-based and fixed-size chunks showed no reliable difference in answer quality on 36
questions, but fixed-size chunks cut a code block 45% of the time, against 3%.
[Full report](docs/reports/epics/EPIC-06-experiment.md)

## Limitations

- The score gate is strict with the local embedder and refuses some questions it could answer.
- Vietnamese typed without diacritics can be mistaken for English, and the answer then comes in English.
- Local speed and memory were measured on one development machine, not on a low-end one.
- The LLM judge and the Gemini answer model are the same model, so its grades may favour Gemini.
- Uploaded files have no quality score, and the prompt's rule against instructions hidden inside them lowers the risk
  without removing it.
- Uploads are not in the desktop window yet, and you start `llama-server` yourself.

## Roadmap

- [x] Cited answers, desktop app and evaluation (v1.0)
- [x] Local embedding, hybrid search and local LLM
- [x] Upload projects from the command line
- [ ] Safer answers from uploaded files
- [ ] Uploads in the desktop app
- [ ] Page, slide and sheet citations; more formats; optional OCR

Details: [local RAG plan](docs/plans/local-rag-upgrade-plan.md) and [upload plan](docs/plans/upload-any-file-plan.md).

## Development

```bash
python -m pytest -q    # offline: no API key or network needed
```

Live Gemini tests are deselected by default. On Linux one upload test fails, because the memory it checks is only
measured on Windows.

| Folder | Contents |
|---|---|
| [`src/`](src/knowledge_assistant/) | The application |
| [`scripts/`](scripts/) | Command-line tools: ingestion, evaluation, experiments, benchmarks |
| [`config/`](config/) | Chunking settings, prompts, messages |
| [`data/`](data/) | Chunks, evaluation questions and results |
| [`tests/`](tests/) | Test suite |
| [`docs/`](docs/) | Specs, architecture, plans and reports |

**Contributing:** branch from `dev` and open the pull request against `dev`; `main` holds stable versions only. Read
[`CLAUDE.md`](CLAUDE.md) for the project rules. To reproduce the evaluation, see the
[evaluation spec](docs/specs/evaluation-spec.md).

**AI assistance:** this project is built with Claude Code. [`AI_WORKLOG.md`](AI_WORKLOG.md) records what the AI did, what
it got wrong and how that was found. The README of the v1.0 submission is kept in
[`docs/snapshots/`](docs/snapshots/readme-v1.0-submission.md).

## License

The code is released under the [MIT License](LICENSE). It does not cover the documents in `corpus/`, or text taken from
them such as the chunks in `data/`: these belong to their original authors. Models and libraries keep their own licenses.
