"""One writer per upload project, across processes. The operating system releases the lock when its process ends, so a
crash never leaves a project locked, and crash recovery can tell a dead job from a running one."""
import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

from knowledge_assistant.core.exceptions import UploadError

if os.name == "nt":
    import msvcrt

    def _lock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def project_lock(path: Path) -> Iterator[None]:
    with path.open("ab+") as handle:
        try:
            _lock(handle)
        except OSError as error:
            raise UploadError("another process is changing this project; wait until it has finished") from error
        try:
            yield
        finally:
            _unlock(handle)
