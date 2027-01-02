"""An upload project on disk (ADR-0011 D2): `manifest.json`, `library/<sha256>.<ext>`, `converted/<sha256>.md`.

Every write goes to a temporary file in the same folder and is then renamed over the target, so a crash leaves the old
or the new content, never half. Paths are built from the project id, the sha256 and the extension only; all three are
checked when the manifest is read, so an edited manifest cannot point outside the project.
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from knowledge_assistant.config import PROJECT_ID, UPLOAD_PROMPT_VERSION, ProjectPaths, get_projects_dir
from knowledge_assistant.core.exceptions import UploadError
from knowledge_assistant.core.models.upload import FileStatus, LibraryFile, ProjectSettings, UploadProject

SCHEMA_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")
_EXTENSION = re.compile(r"\.[a-z0-9]{1,10}")
_SOURCE_ID = re.compile(r"u-[0-9a-f]{12,64}")
_BLOCK = 1024 * 1024
_REPLACE_ATTEMPTS, _REPLACE_WAIT_S = 20, 0.05


def list_project_ids() -> list[str]:
    """Ids of the projects on this machine (folders with a manifest), sorted."""
    root = get_projects_dir()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if PROJECT_ID.fullmatch(p.name) and (p / "manifest.json").is_file())


def _replace(source: Path, target: Path) -> None:
    """`os.replace`, retried: Windows refuses it while another process has the target open for a moment."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_WAIT_S)


def _write_atomic(target: Path, data: bytes) -> None:
    temporary = target.with_name(f".{uuid.uuid4().hex[:8]}.tmp")
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


class JsonUploadLibrary:
    def __init__(self, paths: ProjectPaths) -> None:
        self.paths = paths
        self._lock = threading.RLock()  # read-modify-write of the manifest within this process

    @classmethod
    def create(cls, paths: ProjectPaths, name: str, settings: ProjectSettings) -> "JsonUploadLibrary":
        if paths.manifest.exists():
            raise UploadError(f"project {paths.project_id} already exists")
        for folder in (paths.root, paths.library, paths.converted):
            folder.mkdir(parents=True, exist_ok=True)
        library = cls(paths)
        library._write(UploadProject(paths.project_id, name, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                     settings))
        return library

    def load(self) -> UploadProject:
        try:
            data = json.loads(self.paths.manifest.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise UploadError(f"there is no project {self.paths.project_id}") from None
        except ValueError as error:
            raise self._broken(error) from error
        try:
            if data["schema_version"] != SCHEMA_VERSION:
                raise ValueError(f"schema_version {data['schema_version']!r}, expected {SCHEMA_VERSION}")
            # The prompt is the app's, not the project's: a manifest from before U2a still says answer_v3.
            settings = ProjectSettings(**{**data["settings"], "prompt_version": UPLOAD_PROMPT_VERSION})
            return UploadProject(self.paths.project_id, data["name"], data["created_at"], settings,
                                 tuple(_file(entry) for entry in data["files"]))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise self._broken(error) from error

    def _broken(self, error: Exception) -> UploadError:
        return UploadError(f"the manifest of project {self.paths.project_id} is not usable: {error}")

    def _write(self, project: UploadProject) -> None:
        data = {
            "schema_version": SCHEMA_VERSION,
            "project_id": project.project_id,
            "name": project.name,
            "created_at": project.created_at,
            "settings": asdict(project.settings),
            "files": [{**asdict(file), "status": file.status.value} for file in project.files],
        }
        _write_atomic(self.paths.manifest, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def _update(self, change) -> None:
        with self._lock:
            project = self.load()
            self._write(UploadProject(project.project_id, project.name, project.created_at, project.settings,
                                      tuple(change(project.files))))

    def save_file(self, file: LibraryFile) -> None:
        def change(files):
            if any(known.source_id == file.source_id for known in files):
                return [file if known.source_id == file.source_id else known for known in files]
            return [*files, file]
        self._update(change)

    def remove_file(self, source_id: str) -> None:
        self._update(lambda files: [file for file in files if file.source_id != source_id])

    def import_file(self, path: Path, extension: str) -> tuple[str, int]:
        self.paths.library.mkdir(parents=True, exist_ok=True)
        temporary = self.paths.library / f".{uuid.uuid4().hex[:8]}.tmp"
        digest, size = hashlib.sha256(), 0
        try:
            with Path(path).open("rb") as source, temporary.open("wb") as copy:
                while block := source.read(_BLOCK):
                    digest.update(block)
                    size += len(block)
                    copy.write(block)
                copy.flush()
                os.fsync(copy.fileno())
            target = self.paths.library / f"{digest.hexdigest()}{extension}"
            if not target.exists():
                _replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return digest.hexdigest(), size

    def library_path(self, file: LibraryFile) -> Path:
        return self.paths.library / f"{file.sha256}{file.extension}"

    def converted_path(self, file: LibraryFile) -> Path:
        return self.paths.converted / f"{file.sha256}.md"

    def write_converted(self, file: LibraryFile, text: str) -> None:
        self.paths.converted.mkdir(parents=True, exist_ok=True)
        _write_atomic(self.converted_path(file), text.encode("utf-8"))

    def read_converted(self, file: LibraryFile) -> str:
        return self.converted_path(file).read_bytes().decode("utf-8")

    def delete_content(self, file: LibraryFile) -> None:
        self.converted_path(file).unlink(missing_ok=True)
        self.library_path(file).unlink(missing_ok=True)

    def remove_orphans(self) -> None:
        files = self.load().files
        owned = {self.library_path(file) for file in files} | {self.converted_path(file) for file in files}
        for folder in (self.paths.library, self.paths.converted):
            for path in folder.iterdir() if folder.is_dir() else ():
                if path.is_file() and path not in owned:
                    path.unlink()


def _file(entry: dict) -> LibraryFile:
    file = LibraryFile(**{**entry, "status": FileStatus(entry["status"]), "warnings": tuple(entry["warnings"])})
    for pattern, value in ((_SHA256, file.sha256), (_EXTENSION, file.extension), (_SOURCE_ID, file.source_id)):
        if not pattern.fullmatch(value):
            raise ValueError(f"unexpected value {value!r}")
    return file
