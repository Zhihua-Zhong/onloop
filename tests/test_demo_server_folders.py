"""web/e2e/demo_server.py's folders: one per start, removed when it stops, swept by the next start once its server is
gone. Only marked folders are ever removed, and a read-only file (the demo git repository's objects) does not stop it."""

import importlib.util
import json
import os
import pathlib
import stat
import subprocess
import sys

from onloop import procs
from onloop.carrier import jobs

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load():
    spec = importlib.util.spec_from_file_location("demo_server", ROOT / "web" / "e2e" / "demo_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def demo_folder(root, name, mark):
    d = root / name
    (d / "demo-repo" / ".git" / "objects").mkdir(parents=True)
    obj = d / "demo-repo" / ".git" / "objects" / "ab"
    obj.write_text("x", encoding="utf-8")
    os.chmod(obj, stat.S_IREAD)  # as git writes its objects
    (d / "ledger.db").write_text("x", encoding="utf-8")
    if mark is not None:
        (d / "demo-server.json").write_text(json.dumps(mark), encoding="utf-8")
    return d


def test_the_sweep_removes_only_marked_folders_whose_server_is_gone(tmp_path):
    ds = load()
    gone = procs.start([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL)
    created = jobs.creation_time(gone.pid)
    gone.wait(timeout=30)
    dead = demo_folder(tmp_path, "1-dead", {"pid": gone.pid, "created": created})
    live = demo_folder(tmp_path, "2-live", {"pid": os.getpid(), "created": jobs.creation_time(os.getpid())})
    old = demo_folder(tmp_path, "4711", None)  # an old-style folder: no marker, never touched
    assert ds.sweep(tmp_path) == ["1-dead"]
    assert not dead.exists() and live.exists() and old.exists()
    assert (old / "ledger.db").exists()


def test_each_start_gets_its_own_marked_folder_and_removes_it_in_full(tmp_path):
    ds = load()
    a, b = ds.make_dir(tmp_path), ds.make_dir(tmp_path)
    assert a != b and a.name.startswith(f"{os.getpid()}-")
    mark = json.loads((a / ds.MARKER).read_text(encoding="utf-8"))
    assert mark["pid"] == os.getpid() and mark["created"] == jobs.creation_time(os.getpid())
    (a / "demo-repo").mkdir()
    ro = a / "demo-repo" / "pack"
    ro.write_text("x", encoding="utf-8")
    os.chmod(ro, stat.S_IREAD)
    assert ds.remove(a) is True and not a.exists() and b.exists()
