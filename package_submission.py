"""Package the HackerRank Orchestrate submission into code.zip."""

from __future__ import annotations

import zipfile
from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parent
SUBMISSION_ZIP: Path = PROJECT_ROOT / "code.zip"

INCLUDED_PATHS: list[Path] = [
    PROJECT_ROOT / "code",
    PROJECT_ROOT / "requirements.txt",
    PROJECT_ROOT / "README.md",
]

EXCLUDED_SUFFIXES: tuple[str, ...] = (".pyc",)
EXCLUDED_DIRECTORIES: set[str] = {"__pycache__", ".venv"}


def main() -> None:
    """Create code.zip containing code/, requirements.txt, and README.md."""
    if SUBMISSION_ZIP.exists():
        SUBMISSION_ZIP.unlink()

    with zipfile.ZipFile(SUBMISSION_ZIP, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in INCLUDED_PATHS:
            if not path.exists():
                raise FileNotFoundError(f"Missing submission path: {path}")
            if path.is_dir():
                for file_path in sorted(path.rglob("*")):
                    if _should_include(file_path):
                        archive.write(file_path, file_path.relative_to(PROJECT_ROOT))
            else:
                archive.write(path, path.relative_to(PROJECT_ROOT))

    print(f"Created {SUBMISSION_ZIP} ({SUBMISSION_ZIP.stat().st_size} bytes)")


def _should_include(file_path: Path) -> bool:
    """Return True when a file should be archived, excluding caches and virtual environments."""
    if not file_path.is_file():
        return False
    if file_path.suffix in EXCLUDED_SUFFIXES:
        return False
    if any(part in EXCLUDED_DIRECTORIES for part in file_path.parts):
        return False
    return True


if __name__ == "__main__":
    main()
