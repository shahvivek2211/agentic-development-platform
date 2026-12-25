"""Fail when a project file is more than MAX_DEPTH folders below the repo root.

Why: The repository limits file depth to keep paths accessible to tooling.
Rule and examples: AGENTS.md > "Rules that cross folders".

Usage (from anywhere; needs only Python 3):
  python scripts/check_depth.py            all project files (uses git if this is a git repo, else walks the folders)
  python scripts/check_depth.py --staged   only files staged for commit (used by .githooks/pre-commit)
Exit code 1 when a file is too deep.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MAX_DEPTH = 7  # folders between the repo root and the file
ROOT = Path(__file__).resolve().parent.parent

# Generated or local-only folders (all in .gitignore); never part of a change.
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", ".next", "out", "__pycache__", ".pytest_cache", ".ruff_cache",
    ".mypy_cache", "dist", "build", ".azure", ".idea", ".vscode",
}


def depth(rel: str) -> int:
    return len(Path(rel).parts) - 1


def _git(*args: str) -> list[str] | None:
    try:
        out = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [line for line in out.splitlines() if line.strip()]


def project_files(staged: bool) -> list[str]:
    if staged:
        return _git("diff", "--cached", "--name-only", "--diff-filter=ACR") or []
    tracked = _git("ls-files", "--cached", "--others", "--exclude-standard")
    if tracked is not None:
        return tracked
    files = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.endswith(".egg-info")]
        rel_dir = Path(dirpath).relative_to(ROOT)
        files += [(rel_dir / f).as_posix() for f in filenames]
    return files


def main(argv: list[str]) -> int:
    staged = "--staged" in argv
    files = project_files(staged)
    too_deep = sorted((f for f in files if depth(f) > MAX_DEPTH), key=depth, reverse=True)
    if too_deep:
        print(f"These files are more than {MAX_DEPTH} folders below the repo root:")
        for f in too_deep:
            print(f"  {depth(f)} folders: {f}")
        print("Move them up a level (see AGENTS.md > Rules that cross folders).")
        return 1
    deepest = max(files, key=depth, default="")
    if not staged:
        print(f"OK: every file is at most {MAX_DEPTH} folders deep (deepest: {depth(deepest) if deepest else 0}, {deepest}).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
