"""One onloopd per ledger, from the first moment of startup (0.8.0, decision 0021).

The pid file is written only once onloopd is listening, so it cannot stop a second onloopd that starts while the first
is still coming up; the second would then recover the first one's live run as orphaned. This lock is taken before the
ledger is opened and held until onloopd exits. The operating system drops it when the process ends, however it ends,
so a crash leaves no stale lock.

The lock file is `onloopd.lock` in the state directory, next to the ledger. Byte 0 is the locked byte; the holder's pid
is written after it, at an offset outside the lock, because Windows does not let another process read a locked range.
"""

from __future__ import annotations

import os
import pathlib

LOCK_FILE = "onloopd.lock"
_PID_AT = 16  # the holder's pid is written here, outside the locked byte


class Held:
    """The lock, held. `release()` lets it go (also done by the OS at exit)."""

    def __init__(self, fd: int, path: pathlib.Path):
        self.fd, self.path = fd, path

    def release(self) -> None:
        if self.fd < 0:
            return
        try:
            _unlock(self.fd)
        except OSError:
            pass
        os.close(self.fd)
        self.fd = -1


def acquire(state_dir: pathlib.Path) -> tuple[Held | None, int | None]:
    """Take the lock. Returns (held, None), or (None, the holder's pid if it wrote one) when another process holds it."""
    path = state_dir / LOCK_FILE
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        _lock(fd)
    except OSError:
        holder = _holder(fd)
        os.close(fd)
        return None, holder
    os.lseek(fd, _PID_AT, os.SEEK_SET)
    os.write(fd, f"{os.getpid()}\n".ljust(16).encode())
    os.fsync(fd)
    return Held(fd, path), None


def acquire_probe(state_dir: pathlib.Path) -> bool:
    """True when another process holds the lock now (taking it for a moment, and letting it go, if free)."""
    held, _ = acquire(state_dir)
    if held is None:
        return True
    held.release()
    return False


def holder(state_dir: pathlib.Path) -> int | None:
    """The pid the lock's holder wrote, or None. It may be a process that has since ended; check that it is alive."""
    try:
        fd = os.open(state_dir / LOCK_FILE, os.O_RDONLY)
    except OSError:
        return None
    try:
        return _holder(fd)
    finally:
        os.close(fd)


def _holder(fd: int) -> int | None:
    try:
        os.lseek(fd, _PID_AT, os.SEEK_SET)
        return int(os.read(fd, 16).decode("ascii", "replace").strip() or "x")
    except (OSError, ValueError):
        return None


if os.name == "nt":
    import msvcrt

    def _lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # raises OSError at once when another process holds byte 0

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
