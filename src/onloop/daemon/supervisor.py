"""The supervisor: one driver per driven project, under the hub onloopd (0.8.0, decision 0022; spike S7).

    Supervisor(cfg).start(port, token)   watch the registry's driven projects every few seconds
    .status() -> {project_id: {...}}     each driver's state, for the overview
    .stop()                              stop every driver (the hub is stopping)

A driver is `onloop daemon drive --ledger <project>`: that project's tick, carrier, reconcile loop and watchdog, in a
child process of its own, windowless (procs), with no server and no port. It holds its ledger's lock. One driver
crashing, hanging or looping never stops another.

- **Started** for each project the registry says is driven; **stopped** (its stop file, then its process tree after
  30 s) when the person stops driving it.
- **Judged from outside:** a driver whose process ended, or whose heartbeat is older than `stale_s` after its grace
  period, is down. It is restarted after 30 s, then 60, then 120, at most 3 times in 10 minutes; then the supervisor
  stops trying, writes an alert into that project's ledger, and the overview shows it. Starting the project again
  (stop, then start) gives it a fresh count.
- **Adopted:** a driver still running from an earlier hub (it holds its ledger's lock) is watched, not doubled.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from .. import procs, registry
from . import instance

GRACE_S = 120.0
STALE_S = 180.0
BACKOFF_S = (30.0, 60.0, 120.0)
MAX_RESTARTS, WINDOW_S = 3, 600.0
EVERY_S = 5.0
DRIVER_LOG = "driver.log"


class _Driver:
    def __init__(self, pid_: str, entry: dict[str, Any]):
        self.id, self.entry = pid_, entry
        self.proc: subprocess.Popen[Any] | None = None
        self.pid: int | None = None
        self.started = 0.0
        self.down_since: float | None = None
        self.restarts: list[float] = []
        self.given_up = False
        self.log: Any = None

    @property
    def state_dir(self) -> pathlib.Path:
        return registry.ledger_of(self.entry).parent


class Supervisor:
    def __init__(
        self,
        cfg: Any,
        *,
        say: Callable[[str], None] = lambda m: None,
        clock: Callable[[], float] = time.time,
        spawn: Callable[..., subprocess.Popen[Any]] | None = None,
        reg: pathlib.Path | None = None,
        python: str = sys.executable,
        halt_s: float = 30.0,
    ):
        self.cfg, self.say, self.clock = cfg, say, clock
        self.halt_s = halt_s  # how long a driver gets to finish its tick and stop before its tree is stopped
        self.spawn = spawn or procs.start
        self.reg = reg or registry.path()
        self.python = python
        self.drivers: dict[str, _Driver] = {}
        self.port: int | None = None
        self.token: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.lock = threading.Lock()

    # -- the loop --------------------------------------------------------------------------------------------------

    def start(self, port: int, token: str) -> None:
        self.port, self.token = port, token
        self._thread = threading.Thread(target=self._loop, name="onloopd-supervisor", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception as e:  # noqa: BLE001 - the supervisor must not take the hub down
                self.say(f"onloopd: supervisor: {type(e).__name__}: {e}"[:300])
            self._stop.wait(EVERY_S)

    def check(self) -> None:
        """One look: start what should be driven, stop what should not, restart what is down."""
        wanted = {e["id"]: e for e in registry.driven(self.reg)}
        with self.lock:
            for pid_, d in list(self.drivers.items()):
                if pid_ not in wanted:
                    self._halt(d)
                    del self.drivers[pid_]
            for pid_, entry in wanted.items():
                d = self.drivers.get(pid_)
                if d is None:
                    d = self.drivers[pid_] = _Driver(pid_, entry)
                    self._launch(d, first=True)
                    continue
                self._judge(d)

    def _beat(self, d: _Driver) -> dict[str, Any] | None:
        try:
            return json.loads((d.state_dir / "onloopd.heartbeat.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _alive(self, d: _Driver) -> bool:
        if d.proc is not None:
            return d.proc.poll() is None
        return bool(d.pid and procs.pid_alive(d.pid))

    def _judge(self, d: _Driver) -> None:
        now = self.clock()
        if d.given_up:
            return
        alive = self._alive(d)
        stale = False
        if alive and now - d.started > GRACE_S:
            beat = self._beat(d)
            at = _epoch(beat.get("at")) if beat else None
            stale = at is None or now - at > STALE_S
        if alive and not stale:
            d.down_since = None
            return
        if d.down_since is None:
            d.down_since = now
            if alive:  # silent: stop it, so a second one never races it
                self._halt(d)
            self.say(
                f"onloopd: supervisor: {d.entry['name']}'s driver is down ({'silent' if alive else 'ended'})"
            )
        d.restarts = [t for t in d.restarts if now - t < WINDOW_S]
        if len(d.restarts) >= MAX_RESTARTS:
            d.given_up = True
            self._alert(
                d,
                f"{d.entry['name']}'s driver stopped {len(d.restarts) + 1} times in 10 minutes; onloop "
                "stopped restarting it. Look at driver.log in its .onloop folder, then stop and start driving it.",
            )
            return
        wait = BACKOFF_S[min(len(d.restarts), len(BACKOFF_S) - 1)]
        if now - d.down_since >= wait:
            d.restarts.append(now)
            self._launch(d)

    def _launch(self, d: _Driver, first: bool = False) -> None:
        holder = instance.holder(d.state_dir)
        if first and holder and procs.pid_alive(holder) and instance.acquire_probe(d.state_dir):
            d.proc, d.pid, d.started = (
                None,
                holder,
                self.clock(),
            )  # an earlier hub's driver: watched, not doubled
            self.say(f"onloopd: supervisor: {d.entry['name']}: adopted its running driver (pid {holder})")
            return
        argv = [
            self.python,
            "-m",
            "onloop",
            "daemon",
            "drive",
            "--ledger",
            str(registry.ledger_of(d.entry)),
            "--hub-port",
            str(self.port),
            "--tick",
            str(self.cfg.tick_s),
        ]
        env = {**os.environ, "PYTHONUTF8": "1", "ONLOOPD_HUB_TOKEN": self.token or ""}
        env.pop("ONLOOP_LEDGER", None)
        d.state_dir.mkdir(parents=True, exist_ok=True)
        if d.log is None:
            d.log = open(d.state_dir / DRIVER_LOG, "a", encoding="utf-8")  # noqa: SIM115 - held for the child's life
        d.proc = self.spawn(
            argv,
            stdout=d.log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            cwd=str(d.state_dir),
            env=env,
        )
        d.pid, d.started, d.down_since = d.proc.pid, self.clock(), None
        self.say(f"onloopd: supervisor: {d.entry['name']}: driver started (pid {d.pid})")

    def _halt(self, d: _Driver) -> None:
        from .main import STOP_FILE

        if not self._alive(d):
            return
        try:
            (d.state_dir / STOP_FILE).write_text(f"{d.pid}\n", encoding="utf-8")
        except OSError:
            pass
        end = time.monotonic() + self.halt_s
        while time.monotonic() < end and self._alive(d):
            time.sleep(0.2)
        if self._alive(d):
            if d.proc is not None:
                procs.kill_tree(d.proc)
            elif d.pid:
                from ..carrier import jobs

                jobs.kill_pid_tree(d.pid, None)

    def _alert(self, d: _Driver, title: str) -> None:
        from ..overlay.ledger import Ledger

        item = f"alert:supervisor:{d.id}:{int(self.clock())}"
        self.say(f"onloopd: supervisor: {title}")
        try:
            with Ledger(registry.ledger_of(d.entry)) as led:
                led.append(
                    {
                        "id": f"item.opened:{item}:{uuid.uuid4().hex[:8]}",
                        "source": "carrier",
                        "kind": "item.opened",
                        "subject_ref": item,
                        "actor": "onloopd",
                        "payload": {
                            "id": item,
                            "kind": "alert",
                            "state": "open",
                            "title": title,
                            "owner_role": None,
                            "detail": {"restarts": len(d.restarts)},
                        },
                    }
                )
        except Exception as e:  # noqa: BLE001 - the alert is best effort; the overview shows it anyway
            self.say(f"onloopd: supervisor: could not write the alert: {type(e).__name__}: {e}"[:300])

    # -- for the pages and the hub's stop ------------------------------------------------------------------------

    def status(self) -> dict[str, dict[str, Any]]:
        now = self.clock()
        out = {}
        with self.lock:
            for pid_, d in self.drivers.items():
                if d.given_up:
                    state = "given_up"
                elif d.down_since is not None:
                    state = "restarting"
                elif now - d.started < GRACE_S and not self._beat(d):
                    state = "starting"
                else:
                    state = "running"
                out[pid_] = {"state": state, "pid": d.pid, "restarts": len(d.restarts)}
        return out

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        with self.lock:
            for d in self.drivers.values():
                self._halt(d)
                if d.log is not None:
                    d.log.close()


def _epoch(ts: Any) -> float | None:
    import datetime as dt

    try:
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
