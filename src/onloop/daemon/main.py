"""onloopd, the process: the HTTP surface on the loopback address, and an ingest tick into the ledger.

    run(config)            the foreground process (`onloop daemon run`; Task Scheduler will start this)
    start_detached(ledger) `onloop daemon start`: run it in the background, with no console window, and return
    request_stop(state)    ask a running onloopd to stop (`onloop daemon stop`), then wait for its pid to exit

On each tick (every `tick_s`, 10 s by default), when `onloopd.yaml` names a repository, onloopd reads GitHub into
the ledger, which is the only record it serves, every `github.every`. It probes the wakers, runs the detectors, then
rewrites its heartbeat file. (The older stores are imported once, by `onloop overlay import`, not on every tick.) The HTTP server reads the ledger through its own read-only connection.

Files, next to the ledger: `onloopd.token` (drawn at every start; see token.py), `onloopd.pid` (written at start,
removed at a clean stop), `onloopd.heartbeat.json`
(rewritten every tick: pid, port, time, last ledger seq) and `onloopd.stop` (a stop request). A clean stop finishes
the current tick, shuts the server down, closes the ledger and removes the pid file. A console's Ctrl+C or Ctrl+Break
stops it the same way. If it does not exit within the timeout, `request_stop` stops that pid's process tree.
"""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .. import __version__, fsutil, gitutil, goals, localday, procs, sqlitedb
from .. import events as ev
from ..adapters import EventProbe, set_registry
from ..adapters import load as load_adapters
from ..carrier.config import CarrierConfig
from ..detect import core as detect
from ..detect import event_fired, no_outcome, pr_expiry, reconcile, same_goal, schedules, wakers
from ..ingest import github as github_ingest
from ..overlay.ledger import Ledger
from . import hook_receiver, instance, jobs, otlp, sessions_route, sources, task_returns, token
from . import server as srv
from .config import OnloopdConfig
from .routes import Routes

# The write routes onloopd serves: (prefix, handler).
ROUTES: list[tuple[str, Callable[..., dict[str, Any]]]] = [
    ("/hooks/", hook_receiver.handle),
    ("/sources/", sources.handle),
    ("/tasks/", sources.tasks_route),
    ("/v1/", otlp.handle),
    ("/sessions/", sessions_route.handle),
]

# The detectors run on every tick, after the ingest: (name, detector). They record; nothing acts in R2.
DETECTORS: list[tuple[str, detect.Detector]] = [
    (no_outcome.NAME, no_outcome.detect),
    (wakers.NAME, wakers.detect),
    (schedules.NAME, schedules.detect),
    (event_fired.NAME, event_fired.detect),
    (pr_expiry.NAME, pr_expiry.detect),
    (reconcile.NAME, reconcile.detect),
    (same_goal.NAME, same_goal.detect),
]

PID_FILE = "onloopd.pid"
STOP_FILE = "onloopd.stop"
HEARTBEAT_FILE = "onloopd.heartbeat.json"
LOG_FILE = "onloopd.log"  # what a started onloopd prints (`onloop daemon start`), appended


@dataclass
class DaemonConfig:
    ledger: pathlib.Path
    port: int = srv.DEFAULT_PORT
    host: str = srv.HOST
    tick_s: float = 10.0
    max_ticks: int | None = None  # for tests: stop after this many ticks
    watch: OnloopdConfig = field(default_factory=OnloopdConfig)  # onloopd.yaml: what it watches
    detectors: list[tuple[str, Any]] | None = None  # for tests: in place of DETECTORS
    probes: dict[str, Any] | None = None  # for tests: in place of the default waker probes
    adapters: dict[str, Any] | None = None  # for tests: in place of the adapters onloopd.yaml declares
    # started with --ledger or $ONLOOP_LEDGER (decision 0022): it never switches projects. Only `onloop daemon run`
    # with neither, on the registry's driven project, sets this False
    fixed: bool = True
    # a project's driver under the hub onloopd's supervisor (decision 0022): no server and no port of its own. Its
    # heartbeat names the hub's port and its token file holds the hub's token, so its roles' hooks reach the hub
    hub_port: int | None = None
    hub_token: str | None = None
    shared: Any = None  # the global budget across driven projects (budget.Shared), for the carrier

    @property
    def state_dir(self) -> pathlib.Path:
        return self.ledger.resolve().parent


@dataclass
class TickResult:
    imported: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    detected: dict[str, Any] = field(default_factory=dict)


class LockedReader:
    """The server's view of the ledger: its own read-only connection, one call at a time."""

    def __init__(self, path: pathlib.Path):
        self._ledger = Ledger(path, readonly=True)
        self._lock = threading.Lock()

    def __getattr__(self, name: str) -> Callable[..., Any]:
        fn = getattr(self._ledger, name)

        def call(*a: Any, **kw: Any) -> Any:
            with self._lock:
                return fn(*a, **kw)

        return call

    def close(self) -> None:
        with self._lock:
            self._ledger.close()


class _NoClone:
    """The git side of the GitHub ingest when no clone is configured: every patch id is unknown (fail closed)."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def unavailable(*_a: Any, **_kw: Any) -> Any:
            raise gitutil.GitError("no github.workdir in onloopd.yaml")

        return unavailable


class GitHubSource:
    """The GitHub ingest on onloopd's tick, when it is due."""

    def __init__(self, watch: Any, *, client: Any = None, git: Any = None, policy: Any = None):
        from .. import github
        from .. import policy as pol

        self.watch = watch
        self.client = client or github.GitHub(watch.repo)
        self.git = git or (gitutil.Git(watch.workdir) if watch.workdir else _NoClone())
        self.policy = policy if policy is not None else (pol.load(watch.policy) if watch.policy else None)
        self.next_at = 0.0

    def __repr__(self) -> str:
        return f"github:{self.watch.repo}"

    def __call__(self, ledger: Ledger) -> dict[str, Any] | None:
        now = time.monotonic()
        if now < self.next_at:
            return None
        self.next_at = now + self.watch.every_s
        r = github_ingest.tick(
            ledger, self.watch.repo, self.client, self.git, policy=self.policy, base=self.watch.base
        )
        return {"source": repr(self), "appended": len(r.appended), "not_modified": r.not_modified}


def tick(ledger: Ledger, cfg: DaemonConfig, sources: tuple[Callable[[Ledger], Any], ...] = ()) -> TickResult:
    """Run each due source. A source that cannot be read is reported, not fatal."""
    res = TickResult()
    for source in sources:
        try:
            got = source(ledger)
        except sqlitedb.Locked:
            raise  # one write that waited out every attempt ends the tick: its other writes would wait too
        except Exception as e:  # noqa: BLE001 - as above
            res.errors.append(f"{source!r}: {type(e).__name__}: {e}"[:300])
            continue
        if got is not None:
            res.imported.append(got)
    now = ledger.now()
    if cfg.probes is not None:
        probes = cfg.probes
    else:
        probes = {**wakers.default_probes(dict(cfg.watch.monitors)), "event": EventProbe()}
    try:
        res.detected["probed"] = wakers.probe(ledger, probes, now)
    except sqlitedb.Locked:
        raise
    except Exception as e:  # noqa: BLE001 - the probes failing must not stop the detectors
        res.errors.append(f"waker probes: {type(e).__name__}: {e}"[:300])
    for step, fn in (
        ("adapters", lambda: _read_adapters(ledger, cfg, now)),
        ("task returns", lambda: task_returns.tick(ledger, now, _coordinator(cfg))),
        ("jobs", lambda: jobs.run_due(ledger, cfg.watch.jobs, cfg.state_dir, now)),
    ):
        try:
            got = fn()
            if got:
                res.detected[step.replace(" ", "_")] = got
        except sqlitedb.Locked:
            raise
        except Exception as e:  # noqa: BLE001 - one step failing must not stop the detectors
            res.errors.append(f"{step}: {type(e).__name__}: {e}"[:300])
    rep = detect.run(ledger, cfg.detectors if cfg.detectors is not None else DETECTORS, now)
    res.errors += [f"detector {e}" for e in rep.errors]
    try:  # the map's colours, after the detectors: a block that changed colour is one block.turned event
        from ..detect import blocks

        turned = blocks.turn(ledger, now)
        if turned:
            res.detected["block_turned"] = turned
    except sqlitedb.Locked:
        raise
    except Exception as e:  # noqa: BLE001 - the map's colours failing must not stop the tick
        res.errors.append(f"block.turned: {type(e).__name__}: {e}"[:300])
    res.detected.update({k: v for k, v in rep.as_dict().items() if k != "errors"})
    res.detected = {k: v for k, v in res.detected.items() if v}
    return res


def _coordinator(cfg: DaemonConfig) -> str | None:
    return cfg.watch.carrier.coordinator if cfg.watch.carrier is not None else None


_next_read: dict[str, float] = {}


def _read_adapters(ledger: Ledger, cfg: DaemonConfig, now: str) -> list[dict[str, Any]]:
    """Each adapter's asks, and each goal through its adapter, when its poll interval has passed (decision 0013)."""
    from ..adapters import ingest as adapter_ingest
    from ..adapters import registry

    adapters = cfg.adapters if cfg.adapters is not None else registry()
    polls = {a["id"]: a.get("poll_s", 300) for a in cfg.watch.adapters}
    out = []
    mono = time.monotonic()
    for aid, adapter in sorted(adapters.items()):
        if mono < _next_read.get(aid, 0.0):
            continue
        _next_read[aid] = mono + polls.get(aid, 300)
        out.append(adapter_ingest.asks(ledger, adapter, now))
        for gid, gadapter, locator in cfg.watch.goals:
            if gadapter == aid:
                out.append(goals.ingest(ledger, gid, adapter, locator, now))
    return [o for o in out if o.get("events")]


def _write_heartbeat(cfg: DaemonConfig, port: int, ledger: Ledger, res: TickResult, failed: int = 0) -> None:
    beat = {
        "pid": os.getpid(),
        "port": port,
        "at": ev.now_ts(),
        "onloop": __version__,
        "last_seq": ledger.last_seq(),
        "imported": res.imported,
        "detected": res.detected,
        "errors": res.errors,
        "heartbeat_failures": failed,
    }
    fsutil.write_atomic(cfg.state_dir / HEARTBEAT_FILE, json.dumps(beat, sort_keys=True) + "\n", newline="\n")


class Heartbeats:
    """The heartbeat file, written each tick. A write that fails (the file held open by a reader, antivirus, the
    indexer, past fsutil's retries) is logged and counted, never fatal: a missed heartbeat is the watchdog's business
    (the guided run: one PermissionError here ended the hub). The count goes into the next heartbeat written."""

    def __init__(self, cfg: DaemonConfig, port: int, ledger: Ledger, lock: threading.Lock, say: Any):
        self.cfg, self.port, self.ledger, self.lock, self.say = cfg, port, ledger, lock, say
        self.failed = 0

    def write(self, res: TickResult) -> bool:
        try:
            with self.lock:
                _write_heartbeat(self.cfg, self.port, self.ledger, res, failed=self.failed)
            return True
        except Exception as e:  # noqa: BLE001 - the heartbeat is a file; its failure is reported, not fatal
            self.failed += 1
            self.say(f"onloopd: heartbeat not written ({self.failed} so far): {type(e).__name__}: {e}"[:300])
            return False


def _read_beat(state: pathlib.Path) -> dict[str, Any] | None:
    """The heartbeat onloopd left when it last ran, before this run writes its own."""
    try:
        return json.loads((state / HEARTBEAT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class SmartLayer:
    """The smart layer on onloopd's tick (brief.py): at most one pass at a time, in a thread of its own, since a call to
    the model takes tens of seconds and the tick must not wait. The pass reads and writes the ledger under onloopd's one
    writer lock, never while it waits on the model. Off with `smart: off` in onloopd.yaml or ONLOOP_SMART=off; without
    a `claude` CLI every call fails over to the facts, logged and debounced (brief.DEBOUNCE_S)."""

    def __init__(self, ledger: Any, lock: Any, claude: tuple[str, ...], on: bool, say: Callable[[str], None]):
        self.ledger, self.lock, self.claude, self.on, self.say = ledger, lock, claude, on, say
        self._thread: threading.Thread | None = None

    def tick(self, now: str) -> None:
        from .. import brief

        if not self.on or not brief.enabled() or (self._thread is not None and self._thread.is_alive()):
            return

        def one_pass() -> None:
            try:
                done = brief.refresh(self.ledger, now, claude=self.claude, guard=lambda: self.lock)
                made = {k: v for k, v in done.items() if v in ("generated", "rejected", "failed")}
                if made:
                    self.say(f"onloopd: smart layer: {made}")
            except Exception as e:  # noqa: BLE001 - the smart layer failing leaves the facts on every page
                self.say(f"onloopd: smart layer: {type(e).__name__}: {e}"[:300])

        self._thread = threading.Thread(target=one_pass, name="onloopd-smart", daemon=True)
        self._thread.start()


class Asker:
    """⌘K's questions (POST /ui/ask) to the smart layer: the ledger read and written under onloopd's writer lock, the
    model called outside it. Off with `smart: off` or ONLOOP_SMART=off."""

    def __init__(self, ledger: Any, lock: Any, claude: tuple[str, ...], on: bool):
        self.ledger, self.lock, self.claude, self.on = ledger, lock, claude, on

    def __call__(self, q: Any) -> dict[str, Any]:
        from .. import brief

        if not self.on:
            raise brief.Off("onloop's smart layer is off (smart: off)")
        return brief.ask(self.ledger, ev.now_ts(), str(q or ""), claude=self.claude, guard=lambda: self.lock)


class RoleDescriptions:
    """Each role's `description` from onloop.yaml, for Agents (0.7.0): the policy file the GitHub ingest reads, else the
    onloop.yaml beside the ledger's `.onloop` folder. Read again only when the file changes; a file that does not load
    gives none (onloopd's own checks report it), and nothing is ever made up."""

    def __init__(self, cfg: Any, state: pathlib.Path):
        github = getattr(cfg.watch, "github", None)
        given = getattr(github, "policy", None) if github else None
        self.path = pathlib.Path(given) if given else state.parent / "onloop.yaml"
        self._seen: tuple[float, dict[str, str]] | None = None

    def __call__(self) -> dict[str, str]:
        from .. import policy as pol

        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return {}
        if self._seen is None or self._seen[0] != mtime:
            try:
                self._seen = (mtime, pol.descriptions(pol.load(self.path)))
            except Exception:  # noqa: BLE001 - a policy that does not load gives no descriptions here
                self._seen = (mtime, {})
        return dict(self._seen[1])


def run(cfg: DaemonConfig, *, say: Callable[[str], None] = print) -> int:
    """Run onloopd in the foreground until a stop request, a console interrupt or `max_ticks`. Returns an exit code."""
    host = srv.check_host(cfg.host)
    state = cfg.state_dir
    state.mkdir(parents=True, exist_ok=True)
    pid_path, stop_path = state / PID_FILE, state / STOP_FILE
    if pid_path.exists():
        other = _read_pid(pid_path)
        if other and other != os.getpid() and procs.pid_alive(other):
            say(f"onloopd: already running as pid {other} ({pid_path})")
            return 2
    # one onloopd per ledger from here on, before the ledger is opened: the pid file above is written only once
    # onloopd is listening, so a second start during the first one's startup is stopped here (decision 0021)
    held, holder = instance.acquire(state)
    if held is None:
        who = f"pid {holder}" if holder else "another process"
        say(f"onloopd: already running as {who}, still starting or stopping ({state / instance.LOCK_FILE})")
        return 2
    try:
        return _run_locked(cfg, say, host, state, pid_path, stop_path)
    finally:
        held.release()


def _run_locked(
    cfg: DaemonConfig,
    say: Callable[[str], None],
    host: str,
    state: pathlib.Path,
    pid_path: pathlib.Path,
    stop_path: pathlib.Path,
) -> int:
    """`run`, once this process holds the ledger's instance lock."""
    stop_path.unlink(missing_ok=True)
    stopping = threading.Event()

    def on_signal(signum: int, _frame: Any) -> None:
        stopping.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), on_signal)

    try:
        ingest_sources = (GitHubSource(cfg.watch.github),) if cfg.watch.github else ()
    except Exception as e:  # noqa: BLE001 - a policy that does not load stops onloopd before it starts (fail closed)
        say(f"onloopd: does not start: github: {type(e).__name__}: {e}"[:300])
        return 2
    ledger = Ledger(cfg.ledger)  # creates or migrates the file; the one writer
    # the zone `days=<n>` is turned into a date in, and KPIs count days in (decisions 0012, 0014); set before the
    # spool is read, so a spooled ask is dated as any other
    localday.set_zone(localday.parse_zone(cfg.watch.kpi_timezone) if cfg.watch.kpi_timezone else None)
    if sources.declare_setting(ledger, "kpi.timezone", cfg.watch.kpi_timezone):
        say(f"onloopd: kpi.timezone is now {cfg.watch.kpi_timezone or 'the machine offset'}")
    from .. import derive

    derive.set_stuck(dict(cfg.watch.overview_stuck))  # the map's stuck thresholds, as onloopd.yaml gives them
    spooled = hook_receiver.ingest_spool(ledger, state)
    if spooled:
        say(f"onloopd: logged {spooled} hook event(s) spooled while it was away")
    gap = jobs.boot_gap(ledger, _read_beat(state), ledger.now())
    if gap:
        from . import keeper

        kept = keeper.status(state)
        cause = gap["cause"] or (
            f"it ended with exit {kept['last_exit']}, and its keeper started it again"
            if kept and not kept.get("gave_up") and kept.get("at", "") >= gap["from"]
            else "cause unknown"
        )
        say(f"onloopd: it was down from {gap['from']} to {gap['to']} ({cause})")
    try:
        adapter_set = load_adapters(cfg.watch.adapters)
    except Exception as e:  # noqa: BLE001 - an adapter that does not load stops onloopd before it starts (fail closed)
        say(f"onloopd: does not start: adapters: {type(e).__name__}: {e}"[:300])
        ledger.close()
        return 2
    set_registry(adapter_set)
    for gid, gadapter, locator in cfg.watch.goals:
        ledger.append(goals.declare_event(gid, gadapter, locator))
    declared = sources.declare(
        ledger, [s.declaration() for s in cfg.watch.schedules] + [j.declaration() for j in cfg.watch.jobs]
    )
    if declared:
        marks = ",".join("?" * len(declared))
        rows = ledger.select(f"SELECT payload FROM events WHERE seq IN ({marks})", tuple(declared))
        names = ", ".join(sorted({r["payload"]["id"] for r in rows}))
        say(f"onloopd: declared {len(declared)} new or changed schedule(s): {names}")
    if sources.declare_setting(ledger, "heartbeat_schedule", cfg.watch.heartbeat_schedule):
        say(f"onloopd: heartbeat_schedule is now {cfg.watch.heartbeat_schedule or 'not set'}")
    reader = LockedReader(cfg.ledger)
    write_lock = threading.Lock()  # the tick and the write routes take turns on the one writer
    routes = Routes(ledger, write_lock)
    for prefix, handler in ROUTES:
        routes.add(prefix, handler)
    if cfg.watch.carrier is not None:
        from . import messages_route

        routes.add("/messages/", messages_route.make(cfg.watch.carrier.message_retention_s))
    from . import project_route

    projects = None
    supervisor = None
    if cfg.hub_port is None:
        if not cfg.fixed:
            from . import supervisor as sup

            supervisor = sup.Supervisor(cfg, say=say)
        projects = project_route.ProjectsAPI(
            cfg.ledger,
            cfg.fixed,
            claude=cfg.watch.carrier.claude if cfg.watch.carrier is not None else CarrierConfig().claude,
            supervisor=supervisor,
            own_driven=cfg.watch.carrier is not None,  # its own carrier runs this ledger's roles
        )
        routes.add("/projects/", projects.handle, locked=False)  # it never writes this ledger under its lock
    from .. import email_signin
    from . import notify_route

    channel = None
    # the person's channel lives with the onloopd that serves the pages; off in 0.8.0 (email_signin.enabled)
    if cfg.hub_port is None and email_signin.enabled():
        channel = email_signin.Channel(
            email_signin.Client.from_config(cfg.watch.email), ledger, state, 0, write_lock=write_lock
        )
        routes.add("/notify/", notify_route.make(channel), locked=False)  # it takes the lock only to log
    secret, warning = token.issue(state, token=cfg.hub_token)
    if warning:
        say(f"onloopd: warning: {warning}")
    server = None
    thread = None
    try:
        if cfg.hub_port is not None:
            raise _NoServer
        server = srv.make_server(
            reader,
            port=cfg.port,
            host=host,
            writer=routes,
            token=secret,
            heartbeat=state / HEARTBEAT_FILE,
            carrier=cfg.watch.carrier,
            tick_s=cfg.tick_s,
            descriptions=RoleDescriptions(cfg, state),
            asker=Asker(
                ledger,
                write_lock,
                cfg.watch.carrier.claude if cfg.watch.carrier is not None else CarrierConfig().claude,
                cfg.watch.smart,
            ),
            projects=projects,
        )
    except _NoServer:
        pass  # a driver: the hub serves this project's pages and takes its hooks
    except srv.PortInUse as e:
        say(f"onloopd: does not start: {e}")
        reader.close()
        ledger.close()
        return 2
    if server is not None:
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, name="onloopd-http", daemon=True)
        thread.start()
        if projects is not None:
            projects.hub_port = port
        if channel is not None:
            channel.port = port  # the sign-in's redirect is this port's /oauth/callback
            server.notify = channel
        if supervisor is not None:
            supervisor.start(port, secret)
    else:
        port = int(cfg.hub_port)
    dog = None
    if cfg.watch.carrier is not None:
        from ..carrier import loop as carrier_loop
        from . import watchdog

        carrier = carrier_loop.Carrier(
            ledger, cfg.watch.carrier, state, lock=write_lock, say=say, shared=cfg.shared
        )
        for note in carrier.boot():
            say(f"onloopd: carrier: {note}")

        def carrier_thread() -> threading.Thread:
            t = threading.Thread(
                target=carrier_loop.run_thread,
                args=(carrier, stopping),
                kwargs={"say": say},
                name="onloopd-carrier",
                daemon=True,
            )
            t.start()
            return t

        dog = watchdog.Watchdog(carrier, write_lock, carrier_thread, say=say)  # starts the thread
    drive_thread = _start_driver(cfg, ledger, write_lock, stopping, say)
    fsutil.write_atomic(pid_path, f"{os.getpid()}\n", newline="\n")
    if cfg.hub_port is None:
        say(
            f"onloopd {__version__}: listening on http://{host}:{port}, ledger {cfg.ledger}, pid {os.getpid()}"
        )
        from . import ui as ui_mod

        if ui_mod.build_state(server.ui_dir if server is not None else ui_mod.UI_DIR).get("fresh") is False:
            say(
                "onloopd: warning: the UI it serves was built from older sources than those beside it: "
                "run `npm run build` in web/, then restart onloopd"
            )
    else:  # a driver serves nothing: its line says what it drives, and for which hub
        say(f"onloopd {__version__}: driving {cfg.ledger} for the hub on port {port}, pid {os.getpid()}")
    from .. import brief

    brief.set_denylist(cfg.watch.smart_denylist)  # no prompt that matches it is sent (brief.denylist_hits)
    smart = SmartLayer(
        ledger,
        write_lock,
        cfg.watch.carrier.claude if cfg.watch.carrier is not None else CarrierConfig().claude,
        cfg.watch.smart,
        say,
    )
    ticks = 0
    failed_ticks = 0
    last_tick = ledger.now()
    beats = Heartbeats(cfg, port, ledger, write_lock, say)
    try:
        while not stopping.is_set():
            try:
                with write_lock:
                    # a gap while running: the machine slept, or the process was suspended (finding #14)
                    due = ev.shift_ts(
                        last_tick, int(cfg.tick_s)
                    )  # when the next tick was due; a long --tick is no gap
                    gap = jobs.boot_gap(ledger, {"at": due}, ledger.now(), while_running=True)
                    if gap:
                        say(
                            f"onloopd: no tick from {gap['from']} to {gap['to']} ({gap['cause'] or 'cause unknown'})"
                        )
                    hook_receiver.ingest_spool(ledger, state)
                    res = tick(ledger, cfg, ingest_sources)
                    last_tick = ledger.now()
                smart.tick(last_tick)  # outside the lock: it takes the lock for each of its own writes
                if dog is not None:
                    try:
                        for did in dog.check():  # outside the lock too (decision 0021)
                            say(f"onloopd: watchdog: {did}")
                    except Exception as e:  # noqa: BLE001 - the watchdog must not take onloopd down
                        say(f"onloopd: watchdog: {type(e).__name__}: {e}"[:300])
                for err in res.errors:
                    say(f"onloopd: ingest: {err}")
                beats.write(res)
            except sqlitedb.Locked as e:
                # another process held the ledger's write lock through every attempt: this tick is skipped, not
                # onloopd (counted in /health's receipts as a failed write). The heartbeat is still written, so a
                # blocked tick never reads as a dead onloopd.
                say(f"onloopd: tick skipped: {e}")
                beats.write(TickResult(errors=[f"tick skipped: {e}"[:300]]))
            except Exception as e:  # noqa: BLE001 - one failed tick is logged and counted; onloopd goes on
                failed_ticks += 1
                say(f"onloopd: tick failed ({failed_ticks} so far): {type(e).__name__}: {e}"[:300])
                beats.write(TickResult(errors=[f"tick failed: {type(e).__name__}: {e}"[:300]]))
            ticks += 1
            if cfg.max_ticks is not None and ticks >= cfg.max_ticks:
                break
            deadline = time.monotonic() + cfg.tick_s
            while not stopping.is_set() and time.monotonic() < deadline:
                if stop_path.exists():
                    stopping.set()
                    break
                stopping.wait(min(0.5, max(0.0, deadline - time.monotonic())))
    finally:
        stopping.set()
        if dog is not None:
            dog.thread.join(timeout=60)
        if drive_thread is not None:
            drive_thread.join(
                timeout=60
            )  # a check in flight is ended by its own time limit  # a live run is ended by the kill of its job when onloopd exits
        if supervisor is not None:
            supervisor.stop()  # each driver finishes its tick and stops; one that does not is stopped by its tree
        if server is not None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        reader.close()
        ledger.close()
        stop_path.unlink(missing_ok=True)
        if _read_pid(pid_path) == os.getpid():
            pid_path.unlink(missing_ok=True)
        say("onloopd: stopped")
    return 0


def project_folder(ledger_path: pathlib.Path) -> pathlib.Path | None:
    """The project whose ledger this is (decision 0022): <folder>/.onloop/ledger.db with <folder>/onloop.yaml. None for
    any other ledger, the dogfood's among them: onloopd then drives no roadmap."""
    state = ledger_path.resolve().parent
    folder = state.parent
    return folder if state.name == ".onloop" and (folder / "onloop.yaml").exists() else None


def _start_driver(
    cfg: DaemonConfig,
    ledger: Ledger,
    lock: threading.Lock,
    stopping: threading.Event,
    say: Callable[[str], None],
) -> threading.Thread | None:
    """The reconcile loop's thread (decision 0022), for a project's ledger with a carrier configured. Its own thread: a
    check can run for minutes, and onloopd's own tick and heartbeat must not wait on it."""
    folder = project_folder(cfg.ledger)
    if folder is None or cfg.watch.carrier is None:
        return None
    from .. import drive

    driver = drive.Driver(ledger, folder, lock)
    last_notes: list[list[str]] = [[]]

    def loop() -> None:
        while not stopping.is_set():
            try:
                rep = driver.tick()
                for mid in rep.sent:
                    say(f"onloopd: drive: sent {mid}")
                for mid in rep.closed:
                    say(f"onloopd: drive: {mid} closed on evidence")
                for mid in rep.reopened:
                    say(f"onloopd: drive: {mid} reopened")
                if rep.notes != last_notes[0]:  # once per change, not every pass
                    for note in rep.notes:
                        say(f"onloopd: drive: {note}")
                    last_notes[0] = list(rep.notes)
            except Exception as e:  # noqa: BLE001 - the loop must not take onloopd down
                say(f"onloopd: drive: {type(e).__name__}: {e}"[:300])
            stopping.wait(cfg.tick_s)

    t = threading.Thread(target=loop, name="onloopd-drive", daemon=True)
    t.start()
    return t


class _NoServer(Exception):
    """A driver serves nothing: the hub onloopd serves its project's pages and takes its hooks."""


def _read_pid(path: pathlib.Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def start_detached(
    ledger: pathlib.Path,
    run_args: list[str] | None = None,
    *,
    timeout_s: float = 20.0,
    popen: Callable[..., Any] | None = None,
    python: str = sys.executable,
    hub: bool = False,
) -> tuple[int, str]:
    """`onloop daemon start`: start `onloop daemon run` in the background and return once it has written its pid file.

    It has no console window and no terminal (CREATE_NO_WINDOW and its own process group on Windows, its own session
    elsewhere), so it neither pops up nor dies with the terminal that started it; its children inherit the hidden
    console. What it prints is appended to onloopd.log next to the ledger. Returns (exit code, message): 0 started or
    already running, 2 it did not come up."""
    state = ledger.resolve().parent
    state.mkdir(parents=True, exist_ok=True)
    old = _read_pid(state / PID_FILE)
    if old and procs.pid_alive(old):
        return 0, f"onloopd is already running as pid {old}"
    starting = instance.holder(state)
    if starting and procs.pid_alive(starting) and instance.acquire_probe(state):
        return 0, f"onloopd is already starting or stopping as pid {starting}"
    log = state / LOG_FILE
    # a hub is started with no --ledger: given one, it would run that ledger alone (decision 0022). It is started
    # under its keeper, which starts it again if it ends unexpectedly (keeper.py): nobody else keeps it alive
    where = [] if hub else ["--ledger", str(ledger)]
    argv = [python, "-m", "onloop", "daemon", "keep", *where, *(run_args or [])]
    kw: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "cwd": str(state),
        "env": {**os.environ, "PYTHONUTF8": "1"},
    }
    if procs.on_windows():
        kw["creationflags"] = procs.CREATE_NEW_PROCESS_GROUP  # procs adds CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True  # POSIX: its own session, and no creationflags
    with open(log, "a", encoding="utf-8") as out:
        child = (popen or procs.popen)(argv, stdout=out, stderr=subprocess.STDOUT, **kw)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        pid = _read_pid(state / PID_FILE)
        if pid and pid != old and procs.pid_alive(pid):
            return 0, f"onloopd started as pid {pid}, in the background with no console (log: {log})"
        code = child.poll()
        if code is not None:
            return 2, f"onloopd stopped at once (exit {code}); its log: {log}"
        time.sleep(0.2)
    return 2, f"onloopd wrote no pid file within {timeout_s:.0f} s; its log: {log}"


def request_stop(state_dir: pathlib.Path, *, timeout_s: float = 30.0) -> tuple[int, str]:
    """Ask the onloopd whose pid file is in `state_dir` to stop, and wait for that pid to exit.

    Returns (exit code, message): 0 stopped cleanly, 1 not running, 3 had to be stopped by its process tree."""
    from . import keeper

    kept = keeper.stop(state_dir)  # first, so the keeper does not start it again
    pid = _read_pid(state_dir / PID_FILE)
    if not pid or not procs.pid_alive(pid):
        if kept:
            kpid = _read_pid(state_dir / keeper.PID_FILE)
            end = time.monotonic() + timeout_s
            while kpid and procs.pid_alive(kpid) and time.monotonic() < end:
                time.sleep(0.2)
            return 0, "onloopd was waiting to be started again by its keeper; the keeper stopped"
        return 1, f"onloopd is not running (no live pid in {state_dir / PID_FILE})"
    fsutil.write_atomic(state_dir / STOP_FILE, f"{pid}\n", newline="\n")
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if not procs.pid_alive(pid):
            if kept:  # and its keeper, which ends when onloopd does
                kpid = _read_pid(state_dir / keeper.PID_FILE)
                while kpid and procs.pid_alive(kpid) and time.monotonic() < end:
                    time.sleep(0.2)
            return 0, f"onloopd (pid {pid}) stopped"
        time.sleep(0.2)
    how = _kill_tree(pid)
    return 3, f"onloopd (pid {pid}) did not stop within {timeout_s:.0f} s; stopped by its pid: {how}"


def _kill_tree(pid: int) -> str:
    if sys.platform == "win32":
        r = procs.run_text(["taskkill", "/PID", str(pid), "/T", "/F"])
        return f"taskkill /PID {pid} /T /F (exit {r.returncode})"
    try:
        os.killpg(pid, signal.SIGKILL)
        return f"killpg {pid} SIGKILL"
    except OSError:
        os.kill(pid, signal.SIGKILL)
        return f"kill {pid} SIGKILL"
