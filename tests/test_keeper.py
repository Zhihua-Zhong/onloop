"""The keeper (0.8.0): an onloopd started by `onloop daemon start` is started again after a crash, with the supervisor's
backoff and cap (the guided run: the hub died on a PermissionError and nothing brought it back or said so)."""

import json

from onloop.daemon import keeper
from onloop.daemon import main as daemon


class Child:
    def __init__(self, code):
        self.code = code

    def wait(self):
        return self.code


class Fake:
    """onloopd as the keeper sees it: each start ends with the next exit code."""

    def __init__(self, codes, on_start=None):
        self.codes, self.argv, self.on_start = list(codes), [], on_start

    def __call__(self, argv, **kw):
        self.argv.append(argv)
        if self.on_start:
            self.on_start(len(self.argv))
        return Child(self.codes.pop(0))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_a_crash_is_started_again_after_its_backoff_and_a_clean_stop_ends_the_keeper(tmp_path):
    clock, said = Clock(), []
    fake = Fake([1, 1, 0])
    code = keeper.keep(["onloopd"], tmp_path, said.append, popen=fake, sleep=clock.sleep, clock=clock)
    assert code == 0 and len(fake.argv) == 3
    assert clock.t >= 30 + 60  # 30 s, then 60 s
    assert [s for s in said if "starting it again in" in s] == [
        "onloopd: keeper: onloopd ended unexpectedly (exit 1); starting it again in 30 s",
        "onloopd: keeper: onloopd ended unexpectedly (exit 1); starting it again in 60 s",
    ]
    assert json.loads((tmp_path / keeper.STATE_FILE).read_text())["restarts"] == 2
    assert not (tmp_path / keeper.PID_FILE).exists()


def test_after_three_restarts_in_ten_minutes_it_stops_and_says_so(tmp_path):
    clock, said = Clock(), []
    fake = Fake([1, 1, 1, 1, 0])
    code = keeper.keep(["onloopd"], tmp_path, said.append, popen=fake, sleep=clock.sleep, clock=clock)
    assert code == 1 and len(fake.argv) == 4  # the first start and 3 restarts
    assert "4 times in 10 minutes; it is not started again" in said[-1]
    assert keeper.status(tmp_path)["gave_up"] is True


def test_a_refusal_is_never_fought(tmp_path):
    clock = Clock()
    fake = Fake([2])  # another onloopd holds the ledger, or the port is taken
    assert keeper.keep(["onloopd"], tmp_path, [].append, popen=fake, sleep=clock.sleep, clock=clock) == 2
    assert len(fake.argv) == 1 and clock.t == 0


def test_a_stop_while_it_waits_to_restart_ends_it(tmp_path):
    clock, said = Clock(), []
    (tmp_path / "x").write_text("", encoding="utf-8")

    def stop_soon(s):
        clock.sleep(s)
        if clock.t > 5:
            (tmp_path / keeper.STOP_FILE).write_text("1\n", encoding="utf-8")

    fake = Fake([1, 0])
    code = keeper.keep(["onloopd"], tmp_path, said.append, popen=fake, sleep=stop_soon, clock=clock)
    assert code == 0 and len(fake.argv) == 1 and "stopped while waiting" in said[-1]


def test_daemon_start_runs_onloopd_under_its_keeper(tmp_path):
    seen = []

    class Started:
        def poll(self):
            return 7

    def popen(argv, **kw):
        seen.append(argv)
        return Started()

    daemon.start_detached(tmp_path / "ledger.db", ["--port", "8793"], popen=popen, timeout_s=1)
    assert seen[0][3:5] == ["daemon", "keep"] and "--port" in seen[0]
