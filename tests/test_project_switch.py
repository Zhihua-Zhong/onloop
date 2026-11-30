"""Switching the driven project with a real onloopd (decision 0022): onloopd started with no --ledger drives the
registry's project; "drive B" stops it, and it comes back on B's ledger by itself, in the background. An onloopd with
--ledger refuses to switch."""

import json
import subprocess
import sys
import time
import urllib.request

from onloop import procs, registry, wizard
from onloop.daemon import main as daemon
from onloop.daemon import server as srv
from onloop.daemon import token

from .test_daemon_process import heartbeat, wait_for


def post(port, path, body, tok):
    req = urllib.request.Request(
        f"http://{srv.HOST}:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def start(env, *args):
    argv = [sys.executable, "-m", "onloop.cli", "daemon", "run", "--port", "0", "--tick", "0.5", *args]
    return procs.start(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env
    )


def test_driving_another_project_moves_onloopd_onto_its_ledger(tmp_path, monkeypatch):
    import os

    reg = tmp_path / "projects.json"
    env = {**os.environ, registry.ENV: str(reg), "ONLOOP_SMART": "off"}
    env.pop("ONLOOP_LEDGER", None)
    a = wizard.create(tmp_path / "a", "demo-todo", "a", reg=reg)["project"]
    b = wizard.create(tmp_path / "b", "demo-todo", "b", reg=reg)["project"]
    state_a, state_b = tmp_path / "a" / ".onloop", tmp_path / "b" / ".onloop"
    proc = start(env)  # no --ledger: the driven project, a
    try:
        beat = wait_for(lambda: heartbeat(state_a))
        listing = json.loads(
            urllib.request.urlopen(f"http://{srv.HOST}:{beat['port']}/api/projects", timeout=5).read()
        )
        assert listing["here"] == a["id"] and listing["fixed"] is False
        code, out = post(beat["port"], "/projects/drive", {"id": b["id"]}, token.read(state_a))
        assert code == 200 and out["switching"] is True and out["stopped_driving"] == "a"
        assert proc.wait(timeout=60) == 0  # a's onloopd stopped ...
        beat_b = wait_for(lambda: heartbeat(state_b), timeout=60)  # ... and one came back on b, by itself
        assert registry.driven(reg)["id"] == b["id"]
        listing = json.loads(
            urllib.request.urlopen(f"http://{srv.HOST}:{beat_b['port']}/api/projects", timeout=5).read()
        )
        assert listing["here"] == b["id"]
        out_a = proc.stdout.read().decode("utf-8", errors="replace")
        assert "switched projects: onloopd started as pid" in out_a
    finally:
        daemon.request_stop(state_b, timeout_s=30)
        if proc.poll() is None:
            procs.kill_tree(proc)


def test_an_onloopd_with_an_explicit_ledger_refuses_to_switch(tmp_path):
    import os

    reg = tmp_path / "projects.json"
    env = {**os.environ, registry.ENV: str(reg), "ONLOOP_SMART": "off"}
    b = wizard.create(tmp_path / "b", "demo-todo", "b", reg=reg)["project"]
    own = tmp_path / "dogfood" / "ledger.db"
    proc = start(env, "--ledger", str(own))
    try:
        beat = wait_for(lambda: heartbeat(own.parent))
        code, out = post(beat["port"], "/projects/drive", {"id": b["id"]}, token.read(own.parent))
        assert code == 409 and "fixed ledger" in out["error"]
        time.sleep(1.5)
        assert proc.poll() is None  # still running, on its own ledger
    finally:
        daemon.request_stop(own.parent, timeout_s=30)
        proc.wait(timeout=30)
