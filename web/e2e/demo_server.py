"""onloopd's HTTP server over a fresh demo ledger, for the browser tests and the screenshots.

    python e2e/demo_server.py [PORT]

It builds the demo ledger (tools/demo_ledger.py, generic sample data) as of now in a new directory of its own under
web/.demo/ (gitignored, inside the checkout, so a server that is killed leaves nothing outside it). The directory's name
is unique per start, so a reused pid never collides with a leftover, and it holds a marker with its server's pid and
start time. It is removed when the server stops; one left by a server that was killed is removed by the next start,
once its marker shows that server is gone. Only marked directories are ever removed. It writes
a heartbeat next to it every few seconds as onloopd does, and serves it with the real server (its Host check, its CSP,
its routes, the message route the compose box posts to) and the built UI (src/onloop/ui). Loopback only. It stops on Ctrl+C or when its parent closes it.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import secrets
import shutil
import stat
import sys
import tempfile
import threading

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import demo_ledger  # noqa: E402

from onloop import events as ev  # noqa: E402
from onloop.daemon import main as daemon  # noqa: E402
from onloop.daemon import messages_route, notify_route  # noqa: E402
from onloop.daemon import server as srv  # noqa: E402
from onloop.daemon.routes import Routes  # noqa: E402
from onloop.daemon.server import WriteRefused  # noqa: E402
from onloop.overlay.ledger import Ledger  # noqa: E402


def demo_carrier(tmp: pathlib.Path) -> object:
    """The demo's carrier: block, as the demo ledger's story has it (builder and designer take messages; the reviewer
    is carried but has opted in to nothing)."""
    from onloop.carrier import config as carrier_config

    problems: list[str] = []
    roles = {
        name: {
            "session_id": f"00000000-0000-4000-8000-00000000000{n}",
            "cwd": str(tmp),
            "tools": ["Read"],
            "opt_in": opt,
        }
        for n, (name, opt) in enumerate(
            (("builder", ["message", "corrective"]), ("designer", ["message", "event"]), ("reviewer", []))
        )
    }
    cfg = carrier_config.parse({"roles": roles}, problems)
    assert not problems, problems
    return cfg


MARKER = "demo-server.json"


def remove(d: pathlib.Path) -> bool:
    """Remove a demo directory, its marker last, so one that cannot be removed in full keeps its marker and is tried
    again by the next start. The demo's git repository has read-only object files, which Windows will not delete
    until they are made writable."""

    def writable(func, path, _exc) -> None:
        os.chmod(path, stat.S_IWRITE)
        func(path)

    how = {"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}
    try:
        for child in d.iterdir():
            if child.name == MARKER:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, **how)
            else:
                writable(os.unlink, child, None)
        (d / MARKER).unlink(missing_ok=True)
        d.rmdir()
        return True
    except OSError:
        return False


def sweep(root: pathlib.Path) -> list[str]:
    """Remove the directories earlier demo servers left when they were killed: only those with a marker, and only once
    the process the marker names is gone (its pid and start time, so a reused pid is not mistaken for it)."""
    from onloop.carrier import jobs

    gone = []
    for d in sorted(root.glob("*/")) if root.exists() else []:
        try:
            mark = json.loads((d / MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # no marker: not made by this scheme; left alone
        if not jobs.alive(mark.get("pid"), mark.get("created")) and remove(d):
            gone.append(d.name)
    return gone


def make_dir(root: pathlib.Path) -> pathlib.Path:
    from onloop.carrier import jobs

    root.mkdir(parents=True, exist_ok=True)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=root))
    mark = {"pid": os.getpid(), "created": jobs.creation_time(os.getpid())}
    (tmp / MARKER).write_text(json.dumps(mark), encoding="utf-8")
    return tmp


def demo_email(ledger, tmp: pathlib.Path, port: int):
    """The email channel against tools/fake_oauth.py on the loopback address, and a secure store in memory: the demo never
    reaches a real provider or the computer's own store. 0.8.0 ships with email off (email_signin.enabled), so the demo
    wires it only with ONLOOP_DEMO_EMAIL=on, or =no_client for the page before a client ID; else the page says it is
    coming."""
    from onloop import email_signin, secure_store

    kept: dict[str, str] = {}
    secure_store.put = lambda account, token, state_dir: kept.__setitem__(account, token) or "os_store"
    secure_store.get = lambda account, state_dir: kept.get(account)
    secure_store.delete = lambda account, state_dir: kept.pop(account, None) and None
    secure_store.check = lambda state_dir=None: secure_store.Status(
        True, "demo.memory", "Sign-ins are kept in memory."
    )
    client = None
    if os.environ.get("ONLOOP_DEMO_EMAIL") != "no_client":
        spec = importlib.util.spec_from_file_location(
            "fake_oauth", HERE.parent.parent / "tools" / "fake_oauth.py"
        )
        fake_oauth = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fake_oauth)
        fake = fake_oauth.FakeProvider()
        fake.start()
        (tmp / "fake-oauth.url").write_text(fake.base, encoding="utf-8")  # the e2e test reads what was "sent"
        client = email_signin.Client.from_config({"client_id": "demo-client", "endpoints": fake.endpoints()})
    return email_signin.Channel(client, ledger, tmp, port)


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8792
    root = HERE.parent / ".demo"
    swept = sweep(root)
    if swept:
        print(f"removed {len(swept)} demo folder(s) left by killed demo servers", flush=True)
    tmp = make_dir(root)
    try:
        # a driven project (decision 0022), for the 0.8.0 frames and project tests: ONLOOP_DEMO_PROJECT=on puts the demo
        # ledger in a project folder, with a registry of its own holding it and a second, new project to look at
        as_project = os.environ.get("ONLOOP_DEMO_PROJECT") == "on"
        folder = tmp / "project"
        path = folder / ".onloop" / "ledger.db" if as_project else tmp / "ledger.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        demo_ledger.build(path)
        from onloop import registry, wizard
        from onloop.daemon import project_route

        reg = tmp / "projects.json"  # the demo's own registry: never the person's
        if as_project:
            demo_ledger.project(path, folder)
            registry.start(reg, registry.add(reg, folder, "demo to-do")["id"])  # the driven one
        # one project in the registry from the start: the switcher's other row
        second = wizard.create(tmp / "second", "demo-todo", "website refresh", reg=reg)["project"]
        if (
            as_project
        ):  # two driven projects for the overview, and the plan's own figure, as a warning would carry it
            import time

            from onloop import budget

            demo_ledger.second_project(tmp / "second")  # set up and started, so driving it means something
            registry.start(reg, second["id"])
            budget.for_registry(reg).warn(time.time() + 3600, by="demo", seven_day=0.87)
        # the wizard never creates a real session or calls the model here: a stand-in claude answers. Without
        # ONLOOP_DEMO_PROJECT the registry starts empty and the demo ledger is no project's, so Home is as it was
        fake = [sys.executable, str(HERE / "fake_claude.py")]
        projects = project_route.ProjectsAPI(
            path,
            fixed=False,
            reg=reg,
            claude=fake,
            first_project=as_project,
            own_name="demo",  # the demo ledger's workspace (its refs are demo/<n>); its folder is a temporary one
            own_driven=True,  # its carrier below runs its roles
        )
        # the folder browser shows temporary folders only: never the person's own (the lead's rule)
        pick = tmp / "pick"
        for sub in ("work", "work/demo-shop", "notes", ".hidden"):
            (pick / sub).mkdir(parents=True, exist_ok=True)
        projects.places = lambda: [{"label": "Demo folders", "path": str(pick)}]
        # the smart layer's recorded texts (no call to the model); ONLOOP_DEMO_TEXTS=off shows the facts-only pages
        if os.environ.get("ONLOOP_DEMO_TEXTS", "on") != "off":
            demo_ledger.texts(path)
        # a held role (decision 0021), for the 0.8.0 frames and the held test: ONLOOP_DEMO_HELD=on
        if os.environ.get("ONLOOP_DEMO_HELD") == "on":
            demo_ledger.held(path)
        beat = demo_ledger.heartbeat(path, ev.now_ts())
        reader = daemon.LockedReader(path)
        writer_ledger = Ledger(path)
        routes = Routes(writer_ledger, threading.Lock())
        cfg = demo_carrier(tmp)
        # A browser test can make the demo look like a default install, with no carrier: block, by writing
        # `demo-no-carrier` next to the ledger (and removing it after); the real onloopd reads onloopd.yaml.
        off = tmp / "demo-no-carrier"
        take = messages_route.make()

        def messages(led, rest, body):
            if off.exists():
                raise WriteRefused(
                    404, "messages are off: no carrier configured (a carrier: block in onloopd.yaml)"
                )
            return take(led, rest, body)

        routes.add("/messages/", messages)
        # the task list's writes, as onloopd serves them (the page's /ui/tasks/* and /ui/visits become these)
        routes.add("/tasks/", dict(daemon.ROUTES)["/tasks/"])
        if (
            projects is not None
        ):  # the wizard's steps and the switch, as onloopd serves them (no restart here)
            routes.add("/projects/", projects.handle, locked=False)
        channel = None
        if os.environ.get("ONLOOP_DEMO_EMAIL") in (
            "on",
            "no_client",
        ):  # decision 0023, against the fake provider
            channel = demo_email(writer_ledger, tmp, port)
            routes.add("/notify/", notify_route.make(channel), locked=False)
        server = srv.make_server(
            reader,
            port=port,
            heartbeat=beat,
            writer=routes,
            token=secrets.token_urlsafe(32),
            carrier=lambda: None if off.exists() else cfg,
            descriptions=demo_ledger.DESCRIPTIONS,  # as a team's onloop.yaml would say them
            asker=demo_ledger.asker(path),  # ⌘K: the recorded answer, never the model
            projects=projects,
        )
        server.notify = channel
        stop = threading.Event()

        def beating() -> None:
            while not stop.wait(5):
                demo_ledger.heartbeat(path, ev.now_ts())

        threading.Thread(target=beating, daemon=True).start()
        print(f"demo onloopd on http://localhost:{port}, ledger {path}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            server.server_close()
            reader.close()
            writer_ledger.close()
    finally:
        remove(tmp)  # its own directory, made above; if that fails, the next start sweeps it
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
