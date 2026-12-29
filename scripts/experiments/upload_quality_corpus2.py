"""False-alarm test of the upload quality checks on the accepted corpus-2 documents (U2). Read-only and offline: nothing is
indexed, stored or changed, and only ids, counts and warnings are printed (the texts are not redistributable).

    python scripts/experiments/upload_quality_corpus2.py [folder with the raw files]

Only the files the manifest marks `accepted` are opened; the folder is never listed. Page and image counts are compared with
the manifest, and each conversion is timed with and without the page check.
"""
import hashlib
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from knowledge_assistant.core.exceptions import KnowledgeAssistantError  # noqa: E402
from knowledge_assistant.infrastructure.parsing.child_converter import ChildProcessConverter  # noqa: E402
from knowledge_assistant.infrastructure.parsing.quality_checks import inspect_pdf  # noqa: E402
from knowledge_assistant.infrastructure.parsing.upload_validator import FileUploadValidator  # noqa: E402


def main(folder: Path) -> int:
    documents = json.loads((PROJECT_ROOT / "corpus2" / "manifest.json").read_text(encoding="utf-8"))["documents"]
    accepted = [d for d in documents if d["status"] == "accepted"]
    for document in accepted:
        path = folder / document["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != document["sha256"]:
            raise SystemExit(f"{document['id']}: the file is not the one in the manifest")
        line = f"{document['id']} {path.suffix:<5} {document['language']:<5}"
        try:
            result = ChildProcessConverter().convert(path, FileUploadValidator().validate(path).extension, lambda: False)
        except KnowledgeAssistantError as error:
            print(f"{line} {type(error).__name__}: {str(error).replace(path.name, '<file>')}")
            continue
        line += f" {result.seconds:5.1f} s {result.peak_memory_mb or 0:5.0f} MB"
        if path.suffix.lower() == ".pdf":
            start = time.monotonic()
            pages = inspect_pdf(str(path))
            line += (f"  page check {time.monotonic() - start:4.1f} s, pages {pages.total} (manifest {document['pages']}), "
                     f"images {pages.images} (manifest {document['image_count']})")
        else:
            line += f"  images in the manifest {document['image_count']}"
        print("\n    ".join([line, *(f"WARNING: {warning}" for warning in result.warnings)]), flush=True)
    print(f"{len(accepted)} documents")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT_ROOT / "corpus2" / "incoming"))
