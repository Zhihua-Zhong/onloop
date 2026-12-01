"""The keeper (0.8.0): what keeps an onloopd started by `onloop daemon start` alive, as the guided run starts it by hand.

    keep(run_argv, state, say) -> exit code     run onloopd as a child; start it again when it ends unexpectedly
    stop(state) -> bool                         ask a keeper to stop restarting (`onloop daemon stop` does)
    status(state) -> dict | None                the keeper's last word: restarts, the last exit, whether it gave up

The guided run found the gap: a PermissionError ended the hub, and nothing brought it back or said so. The same rules
as the hub's supervisor for its drivers (decision 0022): after an unexpected exit it waits 30 s, then 60, then 120,
at most 3 restarts in 10 minutes; then it stops, says so in onloopd.log and in keeper.json, and onloopd's next start
reports it. An exit of 0 (onloopd stopped on purpose) or 2 (refused: another onloopd holds the ledger, or the port is
taken) is never restarted. It does not start onloopd at logon: that is the scheduled task's job (docs/configuration.md).
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import time
from collections.abc import Callable
from typing import Any

from .. import events as ev
from .. import fsutil, procs

PID_FILE = "onloopd.keeper.pid"
STOP_FILE = "onloopd.keeper.stop"
STATE_FILE = "keeper.json"
BACKOFF_S = (30, 60, 120)
WINDOW_S = 600
MAX_RESTARTS = 3
NO_RESTART = (0, 2)  # stopped on purpose; refused (another onloopd holds the ledger, or the port is taken)


def _write(state: pathlib.Path, body: dict[str, Any]) -> None:
    try:
        fsutil.write_atomic(state / STATE_FILE, json.dumps(body, sort_keys=True) + "\n", newline="\n")
    except OSError:
        pass  # its log line says the same; a held file must not end the keeper either


def status(state: pathlib.Path) -> dict[str, Any] | None:
    try:
        return json.loads((state / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def stop(state: pathlib.Path) -> bool:
    """Ask a live keeper to restart nothing more; True when there is one."""
    try:
        pid = int((state / PID_FILE).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if not procs.pid_alive(pid):
        return False
    fsutil.write_atomic(state / STOP_FILE, f"{pid}\n", newline="\n")
    return True


def keep(
    run_argv: list[str],
    state: pathlib.Path,
    say: Callable[[str], None],
    *,
    popen: Callable[..., Any] = procs.popen,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    backoff: tuple[float, ...] = BACKOFF_S,
) -> int:
    import os

    state.mkdir(parents=True, exist_ok=True)
    (state / STOP_FILE).unlink(missing_ok=True)
    fsutil.write_atomic(state / PID_FILE, f"{os.getpid()}\n", newline="\n")
    restarts: list[float] = []
    stopped = lambda: (state / STOP_FILE).exists()  # noqa: E731
    try:
        while True:
            child = popen(run_argv, stdin=subprocess.DEVNULL)
            code = child.wait()
            if code in NO_RESTART or stopped():
                if code not in NO_RESTART:
                    say(f"onloopd: keeper: onloopd ended (exit {code}) while being stopped; not restarted")
                return 0 if stopped() else code
            now = clock()
            restarts = [t for t in restarts if now - t < WINDOW_S]
            if len(restarts) >= MAX_RESTARTS:
                say(
                    f"onloopd: keeper: onloopd ended unexpectedly (exit {code}) {MAX_RESTARTS + 1} times in "
                    f"{WINDOW_S // 60} minutes; it is not started again. Start it with `onloop daemon start`."
                )
                _write(
                    state, {"gave_up": True, "at": ev.now_ts(), "last_exit": code, "restarts": len(restarts)}
                )
                return 1
            wait = backoff[min(len(restarts), len(backoff) - 1)]
            restarts.append(now)
            say(
                f"onloopd: keeper: onloopd ended unexpectedly (exit {code}); starting it again in {wait:.0f} s"
            )
            _write(state, {"gave_up": False, "at": ev.now_ts(), "last_exit": code, "restarts": len(restarts)})
            end = clock() + wait
            while clock() < end:
                if stopped():
                    say("onloopd: keeper: stopped while waiting to restart onloopd")
                    return 0
                sleep(min(0.5, max(0.0, end - clock())))
    finally:
        (state / PID_FILE).unlink(missing_ok=True)
        (state / STOP_FILE).unlink(missing_ok=True)
