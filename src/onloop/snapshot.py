"""What a milestone produced (0.8.0): the project's files as a git tree, taken when the milestone is sent and when it
closes, so a closed milestone shows its changed files and its diff (GitHub's "Files changed" for a pull request).

    tree(folder) -> sha | None             the working files as a tree object; never touches the branch, the index or
                                           the files (a separate index under .git, `git add -A` into it, write-tree)
    change(folder, a, b) -> dict | None    {files: [{status, path}], diff, truncated} between two trees

The roles have no shell, so nothing commits their work; onloop does not commit it either. A project that is not a git
repository, or a machine with no git, has no snapshots, and the page says so.
"""

from __future__ import annotations

import os
import pathlib
import shutil
from typing import Any

from . import procs

INDEX = "onloop-snapshot-index"  # under .git: git's own index is never used
MAX_DIFF = 200_000  # characters of diff a page is sent
TIMEOUT_S = 60
_cache: dict[tuple[str, str, str], dict[str, Any]] = {}


def _git(folder: pathlib.Path, *args: str, env: dict[str, str] | None = None) -> tuple[int, str]:
    git = shutil.which("git")
    if not git:
        return 127, ""
    try:
        r = procs.run(
            [git, *args],
            cwd=folder,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_S,
            env={**os.environ, **(env or {})},
        )
    except Exception:  # noqa: BLE001 - no snapshot is a fact the page shows, not a failure of the loop
        return 1, ""
    return r.returncode, r.stdout


def tree(folder: pathlib.Path) -> str | None:
    if not (folder / ".git").exists():
        return None
    index = folder / ".git" / INDEX
    env = {"GIT_INDEX_FILE": str(index)}
    code, _ = _git(folder, "read-tree", "HEAD", env=env)
    if code != 0:  # a repository with no commit yet: start from an empty index
        index.unlink(missing_ok=True)
    code, _ = _git(folder, "add", "-A", env=env)
    if code != 0:
        return None
    # onloop's own folder never goes in, whatever .gitignore says: the ledger is not the project's work
    _git(folder, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", ".onloop", env=env)
    code, out = _git(folder, "write-tree", env=env)
    return out.strip() if code == 0 and out.strip() else None


def change(folder: pathlib.Path, a: str, b: str) -> dict[str, Any] | None:
    key = (str(folder), a, b)
    if key in _cache:
        return _cache[key]
    # git's raw form, one line a file: ":mode mode sha sha S<TAB>path", S the status letter
    code, listing = _git(folder, "diff-tree", "-r", "--no-renames", a, b)
    if code != 0:
        return None
    files = []
    for line in listing.splitlines():
        meta, _, path = line.partition("\t")
        status = meta.split()[-1] if meta.split() else ""
        if path:
            files.append({"status": {"A": "added", "D": "deleted"}.get(status, "changed"), "path": path})
    code, diff = _git(folder, "diff-tree", "-p", "-r", "--no-renames", "--no-color", a, b)
    out = {
        "files": files,
        "diff": diff[:MAX_DIFF] if code == 0 else "",
        "truncated": code == 0 and len(diff) > MAX_DIFF,
    }
    _cache[key] = out
    return out
