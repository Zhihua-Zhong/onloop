"""One onloopd per ledger from the first moment of startup (0.8.0, decision 0021).

Spike S2d found the gap: the pid file is written only once onloopd is listening, so a second onloopd started during
the first one's startup got past the pid check, and its startup recovery released the first one's live run. The lock
is taken before the ledger is opened."""

import subprocess
import sys
import time

from onloop import procs
from onloop.daemon import instance
from onloop.daemon import main as daemon

from .test_daemon_process import heartbeat, start, wait_for


def test_the_lock_is_held_by_one_holder_at_a_time(tmp_path):
    first, _ = instance.acquire(tmp_path)
    assert first is not None
    second, holder = instance.acquire(tmp_path)
    assert second is None and holder is not None  # this process's pid, written outside the locked byte
    assert instance.acquire_probe(tmp_path) is True
    first.release()
    again, _ = instance.acquire(tmp_path)
    assert again is not None
    again.release()
    assert instance.acquire_probe(tmp_path) is False


HOLD = (
    "import pathlib, sys, time\n"
    "from onloop.daemon import instance\n"
    "held, _ = instance.acquire(pathlib.Path(sys.argv[1]))\n"
    "print('held' if held else 'not held', flush=True)\n"
    "time.sleep(60)\n"
)


def started_twice(*_a, **_k):
    raise AssertionError("started twice")


def test_onloopd_refuses_before_it_opens_the_ledger_while_another_holds_the_lock(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    # another onloopd still starting: it holds the lock and has written no pid file yet
    other = procs.start(
        [sys.executable, "-c", HOLD, str(state)], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL
    )
    try:
        assert other.stdout.readline().strip() == b"held"
        said: list[str] = []
        cfg = daemon.DaemonConfig(ledger=state / "ledger.db", port=0, tick_s=0.5, max_ticks=1)
        assert daemon.run(cfg, say=said.append) == 2
        # its pid (a venv launcher may make it a child's)
        assert any("already running as pid" in s for s in said)
        assert not (state / "ledger.db").exists()  # refused before the ledger was opened: nothing recovered
        # `onloop daemon start` leaves it alone too, instead of starting a second
        code, message = daemon.start_detached(state / "ledger.db", popen=started_twice)
        assert code == 0 and "already starting" in message
    finally:
        procs.kill_tree(other)
        other.wait(timeout=10)
    # the OS dropped the lock with the process: no stale lock
    assert instance.acquire_probe(state) is False


def test_two_onloopd_started_together_leave_exactly_one_running(tmp_path):
    a, state = start(tmp_path)
    b, _ = start(tmp_path)  # at once: neither has written its pid file yet
    try:
        wait_for(lambda: heartbeat(state))
        end = time.monotonic() + 30
        while time.monotonic() < end and a.poll() is None and b.poll() is None:
            time.sleep(0.2)
        codes = sorted(p.poll() for p in (a, b) if p.poll() is not None)
        assert codes == [2]  # one refused; the other still runs
        loser = a if a.poll() is not None else b
        assert b"already running" in loser.stdout.read()
    finally:
        daemon.request_stop(state, timeout_s=30)
        for p in (a, b):
            if p.poll() is None:
                p.wait(timeout=15)
