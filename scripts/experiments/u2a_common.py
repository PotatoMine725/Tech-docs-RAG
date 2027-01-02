"""Shared by the two U2a run scripts: the local server, the settings of a checkout, and result files that can be resumed.

The server rules are those of the earlier scripts: the script starts its own llama-server (context 4096, `-t 4 -ngl 0`),
refuses to start when the port is taken, and stops only the process it started.
"""
import contextlib
import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)]

from scripts.experiments.file_number_forms import MODEL, PORT, SERVER  # noqa: E402

RESULTS = PROJECT_ROOT / "data/experiments/memory"  # git-ignored: replies and corpus-2 text stay out of the repository
PROMPTS = PROJECT_ROOT / "config/prompts"
DATA_PATHS = {"CHROMA_PATH": "data/chroma", "CHUNKS_DIR": "data/processed/chunks", "KEYWORD_INDEX_DIR": "data/keyword"}


class RunRefused(SystemExit):
    """The run would break a rule that was fixed before it."""


def use_checkout(checkout: Path) -> None:
    """The .env and the indexes of another checkout, for a run from a worktree, which has neither."""
    from dotenv import load_dotenv
    load_dotenv(checkout / ".env")
    for name, default in DATA_PATHS.items():
        os.environ[name] = str(checkout / (os.getenv(name) or default))  # an absolute path stays as it is


@dataclass
class LocalModel:
    llm: object
    raw_reply: Callable[[], str | None]  # the body of the last chat reply
    peak_mib: Callable[[], int | None]


@contextlib.contextmanager
def local_model(folder: Path, reuse_prompts: bool = True) -> Iterator[LocalModel]:
    """llama-server with the app's adapter. `reuse_prompts=False` turns the server's prompt cache off: in the app the check
    follows an answer whose prompt starts differently, so nothing of the check prompt is in the cache."""
    from scripts.benchmark.local_llm_bench import peak_memory_bytes, wait_until_ready
    os.environ.update(LLAMACPP_URL=f"http://127.0.0.1:{PORT}", LOCAL_LLM_MODEL=MODEL, LOCAL_LLM_MAX_OUTPUT_TOKENS="512")
    from knowledge_assistant.infrastructure.llm.llamacpp.llamacpp_llm import LlamaCppLLM, direct_transport
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise RunRefused(f"port {PORT} is in use; not touching that program")
    last: list[str | None] = [None]

    def transport(url: str, body: bytes | None, timeout_s: float) -> tuple[int, bytes]:
        last[0] = None  # so a failed call never keeps the reply of the one before it
        if body is not None and not reuse_prompts:
            body = json.dumps({**json.loads(body), "cache_prompt": False}).encode("utf-8")
        status, reply = direct_transport(url, body, timeout_s)
        if url.endswith("/chat/completions"):
            last[0] = reply.decode("utf-8", "replace")
        return status, reply

    def peak() -> int | None:
        found = peak_memory_bytes(process)
        return found and round(found / 2**20)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "server.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(SERVER, stdout=log, stderr=subprocess.STDOUT)
        try:
            wait_until_ready(f"http://127.0.0.1:{PORT}", process, 300)
            yield LocalModel(LlamaCppLLM(transport=transport), lambda: last[0], peak)
        finally:
            process.terminate()
            process.wait(timeout=30)


def read_rows(path: Path) -> list[dict]:
    """The finished rows. A last line cut off by a crash is removed from the file, so its question is asked again."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1]:
        path.write_text("".join(line + "\n" for line in lines[:-1]), encoding="utf-8", newline="\n")
    return [json.loads(line) for line in lines[:-1]]


def code_version() -> str:
    """The commit the answers were made with, marked when tracked files were changed."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, check=True).stdout.strip()
    return git("rev-parse", "--short", "HEAD") + ("-dirty" if git("status", "--porcelain", "--untracked-files=no") else "")


def finish(main: Callable[[], int]) -> int:
    """Runs a script; a failed model call ends it with a message instead of a traceback."""
    from knowledge_assistant.core.exceptions import KnowledgeAssistantError
    from knowledge_assistant.infrastructure.gemini_retry import redact_key
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        return main()
    except KnowledgeAssistantError as error:
        print(redact_key(f"STOPPED: {type(error).__name__}: {error}\nFinished answers are saved; start again with the same "
                         "command."), file=sys.stderr)
        return 1


def add_row(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def same_inputs(path: Path, inputs: dict) -> None:
    """Records the hashes of everything a run depends on at its first start; a later start with other inputs is refused."""
    if not path.exists():
        write_json(path, inputs)
    elif (before := json.loads(path.read_text(encoding="utf-8"))) != inputs:
        changed = sorted(key for key in {*before, *inputs} if before.get(key) != inputs.get(key))
        raise RunRefused(f"{path.name}: these inputs changed since the run started: {', '.join(changed)}")
