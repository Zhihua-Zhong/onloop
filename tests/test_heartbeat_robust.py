"""A held file never ends onloopd (the guided run: the hub died on one PermissionError from os.replace while another
process had its heartbeat file open). fsutil retries the replace with a short backoff, as atomic writers on Windows
do; a heartbeat that still cannot be written is logged and counted, and the loop goes on."""

import os
import sys
import threading
import time

import pytest

from onloop import fsutil
from onloop.daemon import main as daemon


def test_a_replace_refused_a_few_times_still_writes(tmp_path, monkeypatch):
    target = tmp_path / "beat.json"
    target.write_text("old", encoding="utf-8")
    real, refused = os.replace, [3]

    def flaky(src, dst):
        if refused[0]:
            refused[0] -= 1
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(fsutil.os, "replace", flaky)
    fsutil.write_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "new" and refused[0] == 0
    assert [p.name for p in tmp_path.iterdir()] == ["beat.json"]  # no temporary file left


def test_a_replace_refused_every_time_reports_and_leaves_the_old_file(tmp_path, monkeypatch):
    target = tmp_path / "beat.json"
    target.write_text("old", encoding="utf-8")

    def never(src, dst):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(fsutil.os, "replace", never)
    monkeypatch.setattr(fsutil, "REPLACE_WAITS_S", (0.0, 0.0))
    with pytest.raises(PermissionError):
        fsutil.replace(tmp_path / "x.tmp", target, waits=(0.0, 0.0))
    (tmp_path / ".beat.json.tmp").write_text("t", encoding="utf-8")
    with pytest.raises(PermissionError):
        fsutil.write_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        ".beat.json.tmp",
        "beat.json",
    ]  # its own temp is gone


@pytest.mark.skipif(
    sys.platform != "win32", reason="Windows refuses to replace a file another handle holds open"
)
def test_a_target_held_open_by_another_reader_is_written_once_it_lets_go(tmp_path):
    target = tmp_path / "beat.json"
    target.write_text("old", encoding="utf-8")
    held = open(
        target, encoding="utf-8"
    )  # Python opens without FILE_SHARE_DELETE: a replace is refused meanwhile
    threading.Timer(0.3, held.close).start()
    t = time.monotonic()
    fsutil.write_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "new" and time.monotonic() - t >= 0.25


def test_a_heartbeat_that_keeps_failing_does_not_stop_onloopd(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    real = fsutil.write_atomic

    def no_heartbeat(path, text, **kw):
        if str(path).endswith(daemon.HEARTBEAT_FILE):
            raise PermissionError(5, "Access is denied")
        return real(path, text, **kw)

    monkeypatch.setattr(fsutil, "write_atomic", no_heartbeat)
    said: list[str] = []
    cfg = daemon.DaemonConfig(ledger=state / "ledger.db", port=0, tick_s=0.2, max_ticks=3)
    assert daemon.run(cfg, say=said.append) == 0  # every tick ran; onloopd stopped only at max_ticks
    failures = [s for s in said if "heartbeat not written" in s]
    assert len(failures) == 3 and "(3 so far)" in failures[-1]
