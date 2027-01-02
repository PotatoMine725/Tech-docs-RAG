# U2b: the app downloads and runs the local models

Status: **PROPOSED 2027-01-02.** Approved when the owner merges its PR. Nothing is built or downloaded before that.
Source: ADR-0011 D14 (owner, 2026-12-22), `upload-any-file-plan.md` §7 row U2b. Refines ADR-0006 and ADR-0010 (§8).

## 1. Goal

Today a user must find, download and place three things by hand, edit `.env` and start `llama-server` in a second window. After
U2b: one setup command that asks where to save, then `upload.py add` and `ask` work. U4 puts a window on the same use cases.

**Done when:**
1. In an empty folder, with no model variable set, `setup` then `add` then `ask` work on Windows x64 (one real run, §7).
2. Every missing or damaged part gives an error that names the part and the command that repairs it.
3. No `llama-server` started by the app is left running after the app ends, also when the app is killed.
4. The owner's current setup works unchanged, with no new download and no `reingest`.

Not in U2b: the GUI (U4), unloading when idle and RAM during indexing (U7), an `.exe` package, GPU builds, automatic
updates, other models, the corpora and the evaluation (they keep their configuration).

## 2. What is downloaded

Exactly the files that were measured. Read on 2027-01-02 from the owner's machine and from the public metadata; the two agree.

| Part | Source, pinned | Bytes | Licence |
|---|---|---|---|
| Answer model `gemma-4-E2B-it-Q4_K_M.gguf` | Hugging Face `unsloth/gemma-4-E2B-it-GGUF` @ `0314792d` | 3,106,738,272 | Apache 2.0 |
| Embedder, 3 files: `onnx/model.onnx`, `onnx/model.onnx_data`, `tokenizer.json` | Hugging Face `onnx-community/embeddinggemma-300m-ONNX` @ `5090578d` | 1,255,324,332 | Gemma Terms of Use |
| `llama-b12359-bin-win-cpu-x64.zip` | GitHub `ggml-org/llama.cpp`, release `b12359` | 25,097,509 (64,618,781 unpacked) | MIT |

Total 4,387,160,113 bytes (4.39 GB). No account or token is needed for any of them.

- The list (full revision, URL, size, SHA-256) goes into `config/local-models.json`; code names no model (CLAUDE.md rule 6).
- **The hash is the pin, not the URL.** The GitHub release is a prerelease and can be changed by its publisher.
- Only FP32 is offered for the embedder: the 0.5417 gate was tuned for it alone.
- The setup shows each part's licence and link first. **EmbeddingGemma's [terms](https://ai.google.dev/gemma/terms) bind whoever uses it**, so the user
  confirms them before the download. Files come straight from the publishers, so the app redistributes nothing. Bundling them in
  an installer would be redistribution and needs its own licence check.

## 3. Setup

New script `scripts/models.py`; the logic is a use case in `application/`, behind interfaces in `core/`, so U4 can reuse it.

| Command | Does |
|---|---|
| `status` | What is installed, where, and what is missing. Needs no network |
| `setup --dir <folder>` | Shows parts, sizes, licences, target and free space; asks; downloads what is missing |
| `use --llm <file> --embedder <folder> --runtime <folder>` | Registers files that are already there, after checking them. Downloads nothing |
| `verify` | Computes all hashes again |

- **The folder has no default.** Without `--dir` the command asks; `--yes` skips the questions only when `--dir` and
  `--accept-gemma-terms` are also given. The folder must be writable and outside the repository.
- Layout: `<folder>/llm/<model id>/`, `<folder>/embeddinggemma/gemma1/`, `<folder>/llama.cpp/b12359-cpu/`. The embedder folder gets the same `REVISION` file
  as today. Without it the embedding model id would change and existing projects would need a `reingest`.
- **Download:** HTTPS, standard library, no new dependency. Written to `<name>.part`; size and SHA-256 are checked before the
  file gets its real name. Ctrl+C keeps the `.part` and the next run continues it, asking the original URL again because
  the redirect may expire. A wrong hash deletes the `.part` and is reported, never accepted. Free space is checked first.
- An existing file with the right hash is kept and not downloaded. One with another hash is **never overwritten**: the setup stops and names it.
- The zip is opened only after its hash is right, and only plain file names are unpacked (no folders, no `..`).
- **What leaves the computer:** requests for these public files only. No project text, question or file name.
- **No network, or a file is gone:** the message gives the URL, the SHA-256, where to put the file, and the `use` command.

**What is remembered.** `data/settings/local-models.json` (git-ignored) holds the paths, plus the size and time of each checked file.
Every start compares size and time, which is quick; a difference asks for `verify`.

**Environment variables win.** If `LOCAL_EMBEDDING_MODEL_DIR` is set, it is used. If `LLAMACPP_URL` is set, the app uses that
server and starts none, as today. So an existing `.env` keeps its behavior. The saved settings apply to upload projects only.

## 4. Running the server

- Started at the first question of a command, not for `add` or `list`, so indexing does not hold the 2.9 GB. Stopped when the
  command ends. For the CLI each `ask` therefore pays the load time; it is measured in §7. The U4 window will keep one server open.
- **Settings as measured:** `-c 4096 -t 4 -ngl 0 --parallel 1 --jinja --seed 42 --cache-ram 0`, and the alias from the config.
- **Added for safety:** `--host 127.0.0.1`, a free port chosen at start, `--offline`, `--no-webui`, `--no-slots`, and a random key for each start.
  The key goes through the environment (`LLAMA_API_KEY`), not the command line, and is never logged. So another program or a web page
  on the same computer cannot use the server or read prompts from it. Other `LLAMA_*` variables are removed from its environment.
- **Ready** means: the process lives, `/health` answers 200, and `/props`, asked with the key, answers. Limit 120 s, then stop and report the log's last lines.
- **Always stopped:** on Windows a Job Object that ends the server when the app ends, even if the app is killed. `child_limits.py` already
  uses one for conversion; the shared part is moved, not copied. The app only stops a server it started itself.
- **One at a time:** a lock for the computer's user. A second command stops with a message that names the process holding it, so there are never two 2.9 GB servers.
- Less free RAM than 3.5 GB gives a warning before the start, not a refusal.
- The log goes to `data/logs/`, without questions, passages or the key. What `llama-server` writes at its normal level is checked for this.
- If the server dies during an answer, the question fails with a clear error. No automatic restart, and never a switch to Gemini (D14).

## 5. Errors

| Situation | Message leads to |
|---|---|
| Nothing set up | `models.py setup` |
| One part missing, also `model.onnx_data`, which today's check does not notice | the file's path, then `setup` |
| File changed or damaged | `verify`, then `setup` |
| Python packages for the embedder missing | `pip install -e ".[local]"` |
| `llama-server` does not start because the Microsoft Visual C++ runtime is missing | Microsoft's download page. The app does not install it |
| Blocked by antivirus or Windows policy (the files are not signed by their publisher) | says so; the app never turns a protection off |
| Not Windows x64 | download llama.cpp yourself, then `use --runtime` |
| Not enough disk space | needed and free bytes |

The VC++ case is likely on a clean Windows and is **not tested**: the owner's machine has the runtime. `setup` therefore ends
with `llama-server --version`, so the user learns it at setup and not at the first question.

## 6. Pull requests

| PR | Content | Tests, all offline |
|---|---|---|
| 1 | `config/local-models.json`, `models.py`, download, registration, settings file, missing-file errors, ADR changes | Local HTTP server with small files: resume, cut connection, server without Range, wrong hash, full disk, zip with a bad path, existing other file, env wins |
| 2 | Server start and stop, key in the adapter, use in `upload.py ask`, README and `.env.example` | A small fake server process: ready, slow, crash at start and during an answer, port taken, second command, parent killed |

## 7. One real run (needs the owner's yes at that time)

On the owner's machine, after PR 2, **in a folder the owner names then**: a full download of 4.39 GB including one interruption, `add` and `ask` with a generated file,
killing the app while the server runs, and the time and RAM of a start. Model variables are unset for that process only. The existing model folder is not touched,
and the test folder is deleted only if the owner agrees. Still not covered: a clean Windows and a real gen-10 / 8 GB machine.

## 8. What the owner decides by merging

1. The app may download these pinned files after the user chose a folder and confirmed. This replaces ADR-0006's "the app never downloads a model".
2. This includes a program, `llama-server`, which its publisher does not sign. The protection is the pinned hash. The alternative is that
   users download it themselves and run `use --runtime`; that is safer against our own mistakes, and harder for students.
3. The app starts and stops the server itself (replaces "started outside the app" in ADR-0010 D1).
4. New dependencies: none.
