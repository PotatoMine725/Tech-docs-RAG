"""Your own files: put them into a project and ask questions over them, on this computer only (U1, ADR-0011).

    python scripts/ingestion/upload.py create "Project name"
    python scripts/ingestion/upload.py projects
    python scripts/ingestion/upload.py add <project> <files...>
    python scripts/ingestion/upload.py list <project>
    python scripts/ingestion/upload.py enable|disable|reingest|delete <project> <file ids...>
    python scripts/ingestion/upload.py ask <project> "question"

<project> is the id printed by `create`, or the name when only one project has it; a file is its id or its name. Every
command takes --json. Accepted: .md .markdown .txt .html .htm .pdf (with text) .docx .pptx, up to 100 MB each.

Projects are local: the EmbeddingGemma embedder (LOCAL_EMBEDDING_MODEL_DIR) and a llama-server on this computer that you
start yourself (LOCAL_LLM_MODEL, LLAMACPP_URL). There is no Gemini option: a project whose manifest names Gemini is refused
before anything is sent. A missing model is an error. Answers use the prompt `answer_v3_data`, which tells the model that text
in your files is material, not instructions; this lowers the risk of hidden instructions but is no guarantee. `add` works on
copies: `delete` removes the app's copy, never your file. Ctrl+C stops after the current step and leaves no half-indexed
file; the stopped file is `queued` (finish it with `reingest`).

`add`, `reingest` and `list` show the warnings of each file: PDF pages without text, garbled text (also the old Vietnamese
fonts TCVN3 and VNI), images that were skipped and tables that became text. A warning never blocks a file and never changes
its text; only a PDF without any text is not indexed (`needs_ocr`). The limits behind them are provisional. A PDF that needs
a password to open is refused; one that opens without it, but restricts copying or printing, is accepted.

A source without a heading is cited by its place in the converted text ("characters 0-812"; `location_type` "position").
Files added before this existed stay searchable, with an empty location and no warnings, until you `reingest` them.

Text before the first heading of a file is searchable too. In files added before this was fixed it cannot be found until you
`reingest` them.

Exit codes: 0 done (an "insufficient" answer and a file that was already there are still 0), 1 at least one file was
refused or could not be read, 2 the answer model failed, 3 unusable model output, 4 setup, project or retrieval problem,
130 cancelled.

JSON (--json), one document on stdout:
  create               {"project": P}
  projects             {"projects": [P | {"id", "error"}]}
  list                 {"project": P, "files": [F], "warnings": [str]}
  add, reingest        {"project": P, "files": [{"name", "result", "message", "code", "id", "status", "chunks",
                       "conversion_s", "peak_memory_mb", "warnings"}]}; result: ready | failed | needs_ocr | duplicate |
                       refused | cancelled | not_added
  enable, disable, delete   {"project": P, "files": [F]}
  ask                  the document of scripts/ask.py (latency_ms also has "count_tokens") plus:
                       "project"; "note": null, or why a refusal may be wrong;
                       "answer_cut": true when the model stopped at its length limit, so the answer is incomplete;
                       "dropped_passages": [S], lowest ranks left out because the prompt would not fit the context;
                       "citations[].uncertain": true when the same [n] also stands in the text, a heading or the name of
                       a file that was used, so the model may have copied it from there;
                       "no_source_cited": true for an answer without a valid [n];
                       "answer_check": null (not run: the check is off, which is the only setting today, or there was
                       nothing to check), "supported", "doubtful" (shown with a warning) or "not_checked" (the check failed);
                       "retrieved_not_cited": [S], then the passages the model was given, else []
  P = {"id", "name", "created_at", "settings", "files", "chunks"}
  F = {"id", "name", "status", "enabled", "chunks", "size", "added_at", "reason", "needs_reindex", "warnings"}
  S = {"rank", "document_name", "location", "location_type", "excerpt", "source_id", "chunk_id"}
  "location" is the heading path, or "characters <start>-<end>" (end not included) when "location_type" is "position".
On failure: {"error": {"kind", "message"}}, kinds as in scripts/ask.py plus "upload".
"""
import argparse
import glob
import json
import signal
import sys
import threading
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)]

from knowledge_assistant.application.citation.citations import build_citation, cites_no_source  # noqa: E402
from knowledge_assistant.application.generation.answer_check import DOUBTFUL, NOT_CHECKED, AnswerVerdict  # noqa: E402
from knowledge_assistant.application.ingestion.upload import (  # noqa: E402
    CHUNK_WARNING,
    FileOutcome,
    UploadProgress,
    needs_reindex,
)
from knowledge_assistant.composition import (  # noqa: E402
    create_upload_project,
    open_project_answer_service,
    open_upload_library,
    open_upload_service,
    project_embedding_model_id,
)
from knowledge_assistant.config import PROJECT_ID  # noqa: E402
from knowledge_assistant.core.exceptions import KnowledgeAssistantError, UploadError  # noqa: E402
from knowledge_assistant.core.models import AnswerResult, RetrievedChunk  # noqa: E402
from knowledge_assistant.core.models.upload import FileStatus, LibraryFile, UploadProject  # noqa: E402
from knowledge_assistant.infrastructure.gemini_retry import redact_key  # noqa: E402
from knowledge_assistant.infrastructure.persistence.upload_library import list_project_ids  # noqa: E402
from scripts.ask import classify, render_text, result_to_dict  # noqa: E402

BAD_RESULTS = {"failed", "needs_ocr", "refused"}
CANCELLED = {"cancelled", "not_added"}
# ADR-0011 D14: stated before the first file of a project. Numbers: docs/reports/2026-11-23-hybrid-search-ablation.md
TRADE_OFF = (
    "Your files, their text and your questions stay on this computer. The price is weaker search: on this app's test "
    "questions (corpus 1, meaning-based search only) the right passage was among the first five for 72% of the questions, "
    "against 94% with the cloud model; for Vietnamese questions 63% against 88%. Combined with keyword search, which "
    "projects use, it was 81% overall. Your own files were not measured. Indexing runs on this computer's processor and "
    "can take minutes per file."
)
GATE_NOTE = ("The app found no passage close enough to the question. That limit is not calibrated for uploaded files, so "
             "the answer may be in your files after all; try the words the document uses.")


def project_dict(project: UploadProject) -> dict:
    return {"id": project.project_id, "name": project.name, "created_at": project.created_at,
            "settings": asdict(project.settings), "files": len(project.files), "chunks": project.chunk_count}


def file_dict(file: LibraryFile, model_id: str | None) -> dict:
    return {"id": file.source_id, "name": file.original_name, "status": file.status.value, "enabled": file.enabled,
            "chunks": file.chunk_count, "size": file.size, "added_at": file.added_at, "reason": file.reason,
            "needs_reindex": None if model_id is None else needs_reindex(file, model_id), "warnings": list(file.warnings)}


def outcome_dict(outcome: FileOutcome) -> dict:
    file = outcome.file
    return {"name": outcome.name, "result": outcome.result, "message": outcome.message, "code": outcome.code,
            "id": file.source_id if file else None, "status": file.status.value if file else None,
            "chunks": file.chunk_count if file else 0,
            "conversion_s": None if outcome.seconds is None else round(outcome.seconds, 1),
            "peak_memory_mb": None if outcome.peak_memory_mb is None else round(outcome.peak_memory_mb),
            "warnings": list(outcome.warnings)}


def passage_dict(hit: RetrievedChunk) -> dict:
    source = build_citation(hit, hit.rank)
    return {"rank": hit.rank, "document_name": source.document_name, "location": source.location,
            "location_type": source.location_type, "excerpt": source.excerpt, "source_id": source.source_id, "chunk_id": source.chunk_id}


def answer_checks(result: AnswerResult, verdict: AnswerVerdict | None = None) -> dict:
    """What the user must know about how the answer came about (U2)."""
    no_source = cites_no_source(result)
    return {"answer_cut": result.answer_cut, "dropped_passages": [passage_dict(h) for h in result.dropped_passages],
            "no_source_cited": no_source, "answer_check": verdict.result if verdict else None,
            "retrieved_not_cited": [passage_dict(h) for h in result.retrieved] if no_source else []}


def answer_dict(result: AnswerResult, threshold: float) -> dict:
    document = result_to_dict(result, "A", threshold)
    for citation in document["citations"]:
        citation["uncertain"] = citation["marker"] in result.uncertain_markers
    return document


def answer_notices(checks: dict, passages_sent: int, uncertain: tuple[int, ...] = ()) -> tuple[str, ...]:
    def listed(passages: list[dict]) -> list[str]:
        return [f"  rank {p['rank']}: {p['document_name']}" + (f" — {p['location']}" if p["location"] else "")
                for p in passages]
    lines, dropped = [], checks["dropped_passages"]
    if checks["answer_cut"]:
        lines.append("WARNING: the answer is incomplete: the model stopped at its length limit.")
    if dropped:
        lines += [f"WARNING: {len(dropped)} of {len(dropped) + passages_sent} passages did not fit the model's context "
                  "and were not used:", *listed(dropped)]
    lines += [f"WARNING: source [{n}] may be wrong: [{n}] also stands in the text of your files, so the model may have "
              "copied it from there. Check the passage yourself." for n in uncertain]
    if checks["answer_check"] == DOUBTFUL:
        lines.append("WARNING: this may not be exactly what you asked; check the source.")
    if checks["answer_check"] == NOT_CHECKED:
        lines.append("Note: the answer could not be checked against its source.")
    if checks["no_source_cited"]:
        lines += ["WARNING: no source cited. The model did not say which passage the answer comes from; check it "
                  "yourself.", "Passages given to the model (retrieved, not cited):", *listed(checks["retrieved_not_cited"])]
    return tuple(lines)


def find_project(reference: str):
    if PROJECT_ID.fullmatch(reference):
        return open_upload_library(reference)
    named = []
    for project_id in list_project_ids():
        try:
            library = open_upload_library(project_id)
            if library.load().name == reference:
                named.append(library)
        except UploadError:
            continue  # a damaged project has no readable name; `projects` shows it
    if len(named) > 1:
        raise UploadError(f"more than one project is called {reference!r}; use the id")
    if not named:
        raise UploadError(f"there is no project {reference!r}; see the command `projects`")
    return named[0]


def find_files(project: UploadProject, references: list[str]) -> list[str]:
    """File ids, all resolved before anything changes."""
    found = []
    for reference in references:
        matches = [f.source_id for f in project.files if reference in (f.source_id, f.original_name)]
        if len(matches) != 1:
            raise UploadError(f"there is no file {reference!r} in this project" if not matches else
                              f"more than one file is called {reference!r}; use the id")
        found += matches
    return list(dict.fromkeys(found))


def expand(patterns: list[str]) -> list[Path]:
    """PowerShell and cmd pass `*.pdf` through unexpanded; a file whose real name has a [ or * wins over a pattern."""
    paths: list[Path] = []
    for pattern in patterns:
        matches = [] if Path(pattern).exists() or not glob.has_magic(pattern) else sorted(glob.glob(pattern))
        paths += [Path(match) for match in matches if Path(match).is_file()] or [Path(pattern)]
    return paths


class Command:
    """One run of the CLI: `emit` prints the JSON document or the text, progress goes to stderr."""

    def __init__(self, args: argparse.Namespace, out, err, cancel: threading.Event) -> None:
        self.args, self.out, self.err, self.cancel = args, out, err, cancel

    def emit(self, document: dict, text: str) -> None:
        print(json.dumps(document, ensure_ascii=False, indent=2) if self.args.json else text, file=self.out)

    def progress(self, event: UploadProgress) -> None:
        count = f" {event.done}/{event.total}" if event.total else ""
        print(f"  {event.name}: {event.stage}{count}", file=self.err, flush=True)

    def create(self) -> int:
        project = create_upload_project(self.args.name).load()
        self.emit({"project": project_dict(project)}, f"Created {project.project_id}  {project.name}")
        return 0

    def projects(self) -> int:
        items = []
        for project_id in list_project_ids():
            try:
                items.append(project_dict(open_upload_library(project_id).load()))
            except UploadError as error:
                items.append({"id": project_id, "error": str(error)})
        lines = [f"{p['id']}  ERROR: {p['error']}" if "error" in p else
                 f"{p['id']}  {p['name']}  ({p['files']} files, {p['chunks']} chunks)" for p in items]
        self.emit({"projects": items}, "\n".join(lines) or "No projects yet.")
        return 0

    def list(self) -> int:
        library = find_project(self.args.project)
        model_id, project = project_embedding_model_id(library), library.load()
        files = [file_dict(file, model_id) for file in project.files]
        warnings = [f"{project.chunk_count} chunks; from {CHUNK_WARNING} on, speed and quality have not been measured"] \
            if project.chunk_count >= CHUNK_WARNING else []
        if model_id is None:
            warnings.append("LOCAL_EMBEDDING_MODEL_DIR is not set: files cannot be added or searched")
        self.emit({"project": project_dict(project), "files": files, "warnings": warnings},
                  "\n".join([f"{project.project_id}  {project.name}", *map(_file_line, files),
                             *(f"WARNING: {w}" for w in warnings)]))
        return 0

    def _ingest(self, library, work) -> int:
        if not any(file.status is FileStatus.READY for file in library.load().files):
            print(TRADE_OFF, file=self.err)
        with open_upload_service(library, on_progress=self.progress, cancelled=self.cancel.is_set) as service:
            outcomes = work(service)
        results = [outcome_dict(outcome) for outcome in outcomes]
        self.emit({"project": project_dict(library.load()), "files": results}, "\n".join(map(_outcome_line, results)))
        kinds = {result["result"] for result in results}
        return 130 if kinds & CANCELLED else 1 if kinds & BAD_RESULTS else 0

    def add(self) -> int:
        return self._ingest(find_project(self.args.project), lambda service: service.add(expand(self.args.files)))

    def reingest(self) -> int:
        library = find_project(self.args.project)
        ids = find_files(library.load(), self.args.files)

        def work(service):
            outcomes = []
            for source_id in ids:
                if self.cancel.is_set():  # a file not reached yet keeps its state
                    outcomes.append(FileOutcome(source_id, "not_added", "cancelled before this file was reached"))
                else:
                    outcomes.append(service.reingest(source_id))
            return outcomes
        return self._ingest(library, work)

    def _change(self, action) -> int:
        library = find_project(self.args.project)
        project_embedding_model_id(library)  # refuses a project that is not local
        ids = find_files(library.load(), self.args.files)
        with open_upload_service(library, needs_model=False) as service:
            files = [file_dict(action(service, source_id), None) for source_id in ids]
        self.emit({"project": project_dict(library.load()), "files": files},
                  "\n".join(f"{self.args.command}d  {f['id']}  {f['name']}" for f in files))
        return 0

    def enable(self) -> int:
        return self._change(lambda service, source_id: service.set_enabled(source_id, True))

    def disable(self) -> int:
        return self._change(lambda service, source_id: service.set_enabled(source_id, False))

    def delete(self) -> int:
        return self._change(lambda service, source_id: service.delete(source_id))

    def ask(self) -> int:
        library = find_project(self.args.project)
        with open_project_answer_service(library) as service:
            result = service.ask(self.args.question)
            threshold = service.threshold
            verdict = service.answer_check.check(result) if service.answer_check else None
        note = GATE_NOTE if result.insufficient_reason == "retrieval_gate" else None
        checks = answer_checks(result, verdict)
        self.emit({**answer_dict(result, threshold), "project": library.paths.project_id, "note": note, **checks},
                  render_text(result, "A", threshold, answer_notices(checks, len(result.retrieved), result.uncertain_markers))
                  + (f"Note: {note}\n" if note else ""))
        return 0


def _file_line(file: dict) -> str:
    notes = [] if file["enabled"] else ["disabled"]
    notes += ["re-index needed: reingest it"] if file["needs_reindex"] else []
    notes += [file["reason"]] if file["reason"] else []
    line = f"  {file['id']}  {file['status']:<10} {file['chunks']:>5} chunks  {file['name']}" + \
        (f"  ({'; '.join(notes)})" if notes else "")
    return "\n".join([line, *(f"      WARNING: {warning}" for warning in file["warnings"])])


def _outcome_line(result: dict) -> str:
    details = f"{result['chunks']} chunks" if result["result"] == "ready" else result["message"]
    return "\n".join([f"{result['result']:<10} {result['id'] or '-':<14}  {result['name']}: {details}",
                      *(f"WARNING: {warning}" for warning in result["warnings"])])


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str, *arguments: tuple[str, str]) -> None:
        sub = commands.add_parser(name, help=text, description=text)
        for argument, nargs in arguments:
            sub.add_argument(argument, **({"nargs": nargs} if nargs else {}))
        sub.add_argument("--json", action="store_true", help="print one JSON document instead of text")
    command("create", "create a project", ("name", ""))
    command("projects", "list the projects")
    command("add", "copy, convert and index files", ("project", ""), ("files", "+"))
    command("list", "list the files of a project", ("project", ""))
    command("enable", "search these files again", ("project", ""), ("files", "+"))
    command("disable", "keep these files but do not search them", ("project", ""), ("files", "+"))
    command("reingest", "convert and index the app's copy again", ("project", ""), ("files", "+"))
    command("delete", "remove files from the project (never your originals)", ("project", ""), ("files", "+"))
    command("ask", "ask a question over the enabled files", ("project", ""), ("question", ""))
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, *, out=None, err=None, cancel: threading.Event | None = None) -> int:
    args = parse_args(argv)
    out, err = out or sys.stdout, err or sys.stderr
    try:
        return getattr(Command(args, out, err, cancel or threading.Event()), args.command)()
    except KnowledgeAssistantError as error:
        code, kind = (4, "upload") if isinstance(error, UploadError) else classify(error)
        message = redact_key(str(error))
        if args.json:
            print(json.dumps({"error": {"kind": kind, "message": message}}, ensure_ascii=False), file=out)
        else:
            print(f"ERROR ({kind}): {message}", file=err)
        return code


def _cancel_on_ctrl_c(command: str) -> threading.Event:
    """The first Ctrl+C asks a running job to stop in order; a second one, or any other command, stops at once."""
    cancel = threading.Event()
    if command in ("add", "reingest"):
        def stop(signum, frame):
            cancel.set()
            signal.signal(signal.SIGINT, signal.default_int_handler)
            print("Stopping after the current step (Ctrl+C again to stop at once) ...", file=sys.stderr, flush=True)
        signal.signal(signal.SIGINT, stop)
    return cancel


if __name__ == "__main__":
    from dotenv import load_dotenv

    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    load_dotenv(PROJECT_ROOT / ".env")
    try:
        sys.exit(main(cancel=_cancel_on_ctrl_c(sys.argv[1] if len(sys.argv) > 1 else "")))
    except KeyboardInterrupt:
        sys.exit(130)
