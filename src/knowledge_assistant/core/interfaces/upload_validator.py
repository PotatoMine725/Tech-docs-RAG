from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class ValidatedUpload:
    extension: str  # lower case, with the dot, from the allow list
    size: int


class UploadValidator(Protocol):
    def validate(self, path: Path) -> ValidatedUpload:
        """Raises `UploadRejectedError` for a file that may not enter a project. Reads only, stores nothing."""
        ...
