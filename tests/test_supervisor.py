"""The supervisor (decision 0022; spike S7): one driver per driven project under the hub onloopd. A driver that ends is
restarted after its backoff, at most 3 times in 10 minutes, then an alert; stopping a project stops its driver; a hook
for a project's ledger is written to that ledger by the hub. No model is called: the projects have no carrier."""

import json
import subprocess
import sys
import urllib.request

from onloop import procs, registry, wizard
from onloop.daemon import main as daemon
from onloop.daemon import server as srv
from onloop.daemon import supervisor as sup
from onloop.daemon import token
from onloop.overlay.ledger import Ledger

from .test_daemon_process import heartbeat, wait_for


class Proc:
    """A stand-in driver process: alive until it is told to end, or until its stop file appears."""

    n = 0

    def __init__(self, state_dir):
        Proc.n += 1
        self.pid, self.code, self.state_dir = 50000 + Proc.n, None, state_dir

    def poll(self):
        if self.code is None and (self.state_dir / daemon.STOP_FILE).exists():
            self.code = 0
        return self.code


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def supervisor(tmp_path, clock):
    reg = tmp_path / "projects.json"
    spawned = []

    def spawn(argv, **kw):
        p = Proc(__import__("pathlib").Path(kw["cwd"]))
        spawned.append((argv, kw, p))
        return p

    class Cfg:
        tick_s = 1.0

    s = sup.Supervisor(Cfg(), clock=clock, spawn=spawn, reg=reg, halt_s=0.5)
    s.port, s.token = 8793, "t"
    return s, reg, spawned


def test_each_driven_project_gets_its_own_driver_and_stopping_one_stops_it(tmp_path):
    clock = Clock()
    s, reg, spawned = supervisor(tmp_path, clock)
    a = registry.add(reg, tmp_path / "a", "a")
    b = registry.add(reg, tmp_path / "b", "b")
    registry.start(reg, a["id"])
    registry.start(reg, b["id"])
    s.check()
    assert len(spawned) == 2
    argv, kw, _ = spawned[0]
    assert argv[3:6] == ["daemon", "drive", "--ledger"] and "--hub-port" in argv
    assert kw["env"]["ONLOOPD_HUB_TOKEN"] == "t" and "ONLOOP_LEDGER" not in kw["env"]
    registry.stop(reg, a["id"])
    s.check()
    assert spawned[0][2].poll() == 0  # told to stop through its stop file
    assert set(s.status()) == {b["id"]}


def test_an_ended_driver_is_restarted_with_a_backoff_then_given_up_with_an_alert(tmp_path):
    clock = Clock()
    s, reg, spawned = supervisor(tmp_path, clock)
    a = registry.add(reg, tmp_path / "a", "a")
    wizard_free = tmp_path / "a" / ".onloop"
    wizard_free.mkdir(parents=True)
    registry.start(reg, a["id"])
    s.check()
    for wait in (30, 60, 120):
        spawned[-1][2].code = 1  # the driver ends
        clock.t += 1
        s.check()
        assert s.status()[a["id"]]["state"] == "restarting"
        clock.t += wait - 2
        s.check()
        assert len(spawned) == 1 + [30, 60, 120].index(wait)  # not yet
        clock.t += 2
        s.check()
        assert len(spawned) == 2 + [30, 60, 120].index(wait)  # restarted after its backoff
    spawned[-1][2].code = 1
    clock.t += 1
    s.check()
    assert s.status()[a["id"]]["state"] == "given_up" and len(spawned) == 4
    with Ledger(tmp_path / "a" / ".onloop" / "ledger.db") as led:
        alerts = led.select("SELECT title FROM items WHERE kind = 'alert'")
    assert alerts and "onloop stopped restarting it" in alerts[0]["title"]
    clock.t += 10_000
    s.check()
    assert len(spawned) == 4  # it stays given up until the person stops and starts it again


def test_a_real_hub_runs_two_drivers_takes_a_projects_hook_and_stops_a_driver(tmp_path):
    import os

    reg = tmp_path / "projects.json"
    env = {**os.environ, registry.ENV: str(reg), "ONLOOP_SMART": "off"}
    env.pop("ONLOOP_LEDGER", None)
    a = wizard.create(tmp_path / "a", "demo-todo", "a", reg=reg)["project"]
    b = wizard.create(tmp_path / "b", "demo-todo", "b", reg=reg)["project"]
    registry.start(reg, a["id"])
    registry.start(reg, b["id"])
    hub = registry.hub_ledger(reg).parent
    argv = [sys.executable, "-m", "onloop.cli", "daemon", "run", "--port", "0", "--tick", "0.5"]
    proc = procs.start(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env
    )
    try:
        beat = wait_for(lambda: heartbeat(hub), timeout=60)
        port = beat["port"]
        # each project's driver comes up, with no port of its own: its heartbeat names the hub's
        beat_a = wait_for(lambda: heartbeat(tmp_path / "a" / ".onloop"), timeout=60)
        beat_b = wait_for(lambda: heartbeat(tmp_path / "b" / ".onloop"), timeout=60)
        assert (
            beat_a["port"] == port
            and beat_b["port"] == port
            and beat_a["pid"] != beat_b["pid"] != beat["pid"]
        )
        assert token.read(tmp_path / "b" / ".onloop") == token.read(hub)
        # a hook from b's role reaches the hub, which writes it to b's ledger
        from onloop.daemon import hook_client

        stdin = __import__("io").BytesIO(
            json.dumps({"session_id": "s-b", "hook_event_name": "Notification"}).encode()
        )
        hook_client.post("notification", "builder", tmp_path / "b" / ".onloop", stdin, timeout=10)
        with Ledger(tmp_path / "b" / ".onloop" / "ledger.db", readonly=True) as led:
            assert led.select("SELECT 1 FROM events WHERE kind LIKE 'hook.%'")
        with Ledger(tmp_path / "a" / ".onloop" / "ledger.db", readonly=True) as led:
            assert not led.select("SELECT 1 FROM events WHERE kind LIKE 'hook.%'")
        # stopping a stops its driver; b's keeps going
        req = urllib.request.Request(
            f"http://{srv.HOST}:{port}/projects/stop",
            data=json.dumps({"id": a["id"]}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token.read(hub)}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            assert json.loads(r.read())["driven"] == [b["id"]]
        wait_for(lambda: not procs.pid_alive(beat_a["pid"]), timeout=60)
        assert procs.pid_alive(beat_b["pid"])
        overview = json.loads(
            urllib.request.urlopen(f"http://{srv.HOST}:{port}/api/overview", timeout=10).read()
        )
        assert [p["name"] for p in overview["projects"]] == ["b"]
    finally:
        daemon.request_stop(hub, timeout_s=60)
        if proc.poll() is None:
            procs.kill_tree(proc)
    wait_for(
        lambda: not procs.pid_alive(beat_b["pid"]), timeout=60
    )  # the hub stops its drivers when it stops
