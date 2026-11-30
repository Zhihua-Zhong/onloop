"""Writing a file so a reader never sees half of it."""

from __future__ import annotations

import os
import pathlib
import threading
import time

# On Windows, os.replace fails with "Access is denied" while another process (a reader, antivirus, the search
# indexer) has the target open without FILE_SHARE_DELETE. Atomic writers on Windows retry it with a short backoff
# (git, npm's write-file-atomic); so does this, about 2 seconds in all, then reports.
REPLACE_WAITS_S = (0.01, 0.02, 0.05, 0.1, 0.1, 0.2, 0.2, 0.3, 0.5, 0.5)


def write_atomic(path: str | os.PathLike, text: str, *, newline: str | None = None) -> None:
    """Write `text` (UTF-8) to `path` through a temporary file beside it, then rename it into place.

    A reader sees the old file or the new one, never a part. The parent folder is made if needed. The temporary name
    carries the process and thread, so two writers of one path do not share it. `newline` is passed to `open`: None
    writes the platform's line ending, "\\n" writes LF everywhere.
    """
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline=newline) as f:
        f.write(text)
    replace(tmp, p)


def replace(src: pathlib.Path, dst: pathlib.Path, waits: tuple[float, ...] = REPLACE_WAITS_S) -> None:
    """os.replace, retried while the target is held open (PermissionError); the temporary file is removed when it
    finally fails, so a failed write leaves the old file and nothing else."""
    for wait in (*waits, None):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if wait is None:
                try:
                    os.unlink(src)
                except OSError:
                    pass
                raise
            time.sleep(wait)
