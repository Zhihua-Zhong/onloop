"""The projects API (0.8.0, decision 0022): several projects, each driven by its own driver under the hub onloopd.

    GET  /api/projects                  the registry: each project, whether it is driven, its driver's state
    GET  /api/project[?id=]             a project's Home (project_view), read from its own ledger, read-only
    GET  /api/overview                  every driven project in one place: progress, holds, the top decisions ranked
                                        together, the global budget, and the plan's own seven-day figure
    POST /projects/<action>             detect, create, import, goal, propose, roadmap, team, start, stop

Looking is never driving: the pages read a project's ledger read-only. Only `start` and `stop` change what is driven,
each after the person's confirm on the page, and only on a hub (an onloopd started without --ledger, with a
registry). An onloopd with a fixed ledger (the dogfood's) refuses both and drives only its own ledger.

The write actions touch a project's files and ledger, never the hub's own ledger under its write lock: a roadmap
proposal or a team's sessions take seconds. The page's other writes (an answer, a message) and a role's hooks reach
the project's ledger through `target_for`: the hub writes them, and the project's driver reads them on its next pass.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import threading
import uuid
from collections.abc import Sequence
from typing import Any

from .. import budget, fsutil, registry, team, wizard, yamledit
from .. import events as ev
from .. import project as proj
from .server import WriteRefused


def _p(entry: dict[str, Any]) -> pathlib.Path:
    return pathlib.Path(entry["folder"])


def to_drive(view: dict[str, Any]) -> dict[str, str] | None:
    """What a project still needs before driving it means anything, or None when it can be driven: a goal, a team
    whose sessions exist, an accepted roadmap, in the wizard's order. {"words", "step"}: the button and where it goes."""
    if view.get("problem"):
        return {"words": "Fix onloop.yaml to start driving", "step": "goal"}
    steps = {s["key"]: s.get("done_at") for s in view.get("checklist") or []}
    if not view.get("goal"):
        return {"words": "Set the goal to start driving", "step": "goal"}
    if not view.get("roles") or not steps.get("team"):
        return {"words": "Pick the team to start driving", "step": "team"}
    if not view.get("accepted"):
        return {"words": "Accept the roadmap to start driving", "step": "goal"}
    return None


BAD_NAME = ("\\", "/", ":", "*", "?", '"', "<", ">", "|")  # what Windows refuses in a folder's name


def _hidden(p: pathlib.Path) -> bool:
    """A folder Windows marks hidden or system (AppData and its kin): left out of the browser."""
    attrs = getattr(p.stat(), "st_file_attributes", 0)
    return bool(attrs & 0x2 or attrs & 0x4)


def opener(folder: pathlib.Path) -> None:
    """Show a folder in the person's file manager (replaced in tests)."""
    from .. import procs

    procs.reveal(folder)


class ProjectsAPI:
    def __init__(
        self,
        ledger_path: pathlib.Path,
        fixed: bool,
        claude: Sequence[str] | str = "claude",
        reg: pathlib.Path | None = None,
        supervisor: Any = None,
        first_project: bool = True,
        own_name: str | None = None,
        own_driven: bool = False,
    ):
        self.ledger_path = ledger_path.resolve()
        # the workspace this onloopd serves when no project is looked at: the switcher names it, as a workspace
        # switcher always names the current workspace (never "No project here"). Its folder's name, skipping
        # `.onloop`; "driven" when this onloopd's own carrier runs its roles, else "observed"
        state = self.ledger_path.parent
        self.own_name = (
            own_name or (state.parent.name if state.name == ".onloop" else state.name) or "this workspace"
        )
        self.own_driven = own_driven
        # with nothing driven and none chosen, the pages read the first project (False: this onloopd's own ledger,
        # as the e2e demo serves its demo ledger beside a project it has not set up)
        self.first_project = first_project
        self.fixed = fixed  # an onloopd with one ledger it was given: never starts or stops driving a project
        self.claude = claude
        self.reg = reg or registry.path()
        self.supervisor = supervisor
        team.CUSTOM_DIR = (
            self.reg.parent / "roles"
        )  # the roles the person defines, kept beside the project list
        self.hub_port: int | None = None
        self._readers: dict[str, Any] = {}
        self._writers: dict[str, tuple[Any, threading.Lock]] = {}
        self._open = threading.Lock()

    # -- reading ---------------------------------------------------------------------------------------------------

    def _entry(self, pid: str | None) -> dict[str, Any] | None:
        projects = registry.read(self.reg).projects
        if pid:
            return next((p for p in projects if p["id"] == pid), None)
        return next((p for p in projects if registry.ledger_of(p).resolve() == self.ledger_path), None)

    def _looked_at(self, pid: str | None) -> dict[str, Any] | None:
        """The project a page looks at: the one it names; else the project whose ledger this onloopd serves; else the
        first driven one; else the first project; else none, and the pages read this onloopd's own ledger."""
        reg = registry.read(self.reg)
        live = [p for p in reg.projects if not p.get("archived")]
        return (
            next((p for p in live if p["id"] == pid), None)
            or next((p for p in live if registry.ledger_of(p).resolve() == self.ledger_path), None)
            or next((p for p in live if p["id"] in reg.driven), None)
            or (
                live[0] if live and self.first_project else None
            )  # not driven yet: still the one these pages are about
        )

    def reader_for(self, pid: str | None) -> Any:
        """A read-only reader on the looked-at project's ledger (cached), or None when there is none yet."""
        from .main import LockedReader

        entry = self._looked_at(pid)
        if entry is None or not registry.ledger_of(entry).exists():
            return None
        with self._open:
            r = self._readers.get(entry["id"])
            if r is None:
                r = self._readers[entry["id"]] = LockedReader(registry.ledger_of(entry))
            return r

    def target_for(self, pid: str | None) -> tuple[Any, threading.Lock] | None:
        entry = self._looked_at(pid)
        return self._writer(registry.ledger_of(entry)) if entry else None

    def target_for_ledger(self, path: str) -> tuple[Any, threading.Lock] | None:
        """A hook's ledger, when it is a registered project's; a hook for any other ledger is refused."""
        want = pathlib.Path(path).resolve()
        if want == self.ledger_path:
            return None
        projects = registry.read(self.reg).projects
        entry = next((p for p in projects if registry.ledger_of(p).resolve() == want), None)
        if entry is None:
            raise WriteRefused(404, "this hook names a ledger that is not a registered project's")
        return self._writer(want)

    def _writer(self, path: pathlib.Path) -> tuple[Any, threading.Lock]:
        from ..overlay.ledger import Ledger

        key = str(path.resolve())
        with self._open:
            w = self._writers.get(key)
            if w is None:
                w = self._writers[key] = (Ledger(path), threading.Lock())
            return w

    def _driver_state(self) -> dict[str, dict[str, Any]]:
        return self.supervisor.status() if self.supervisor is not None else {}

    def listing(self, pid: str | None = None) -> dict[str, Any]:
        """`pid`: the page's looked-at project (its cookie), so the listing says which project the pages are about."""
        reg = registry.read(self.reg)
        looked = None if self.fixed else self._looked_at(pid)
        here = self._entry(None)
        drivers = self._driver_state()
        return {
            "projects": [
                {
                    **p,
                    "driven": p["id"] in reg.driven and not self.fixed,
                    "here": bool(here) and p["id"] == here["id"],
                    "driver": drivers.get(p["id"]),
                }
                for p in reg.projects
                if not p.get("archived")
            ],
            "driven": [] if self.fixed else list(reg.driven),
            "here": here["id"] if here else None,
            "looked_at": looked["id"] if looked else None,
            # what the pages read when no project is looked at: this onloopd's own ledger, by its name
            # a hub's own state ledger is nobody's workspace: with no project yet, the switcher says so
            "own": None
            if looked or self.ledger_path == registry.hub_ledger(self.reg).resolve()
            else {"name": self.own_name, "state": "driven" if self.own_driven else "observed"},
            "fixed": self.fixed,
            "max_driven": registry.MAX_DRIVEN,
            "templates": {  # the wizard's Team step shows these, word for word (team.py): the four and the person's own
                name: {
                    k: t.get(k) for k in ("responsibility", "does", "pick", "temperament", "tools", "custom")
                }
                for name, t in team.templates().items()
            },
            "starters": dict(wizard.TEMPLATES),
        }

    def _build(self, entry: dict[str, Any], now: str) -> dict[str, Any]:
        from .. import project_view
        from ..overlay.ledger import Ledger

        reg = registry.read(self.reg)
        driven = entry["id"] in reg.driven and not self.fixed
        path = registry.ledger_of(entry)
        base = {"id": entry["id"], "here": path.resolve() == self.ledger_path}
        if not path.exists():
            return {
                **base,
                "name": entry["name"],
                "driven": driven,
                "problem": "this project has no ledger yet",
            }
        led = Ledger(path, readonly=True)  # looking is read-only
        try:
            view = project_view.build(led, _p(entry), now, driven)
        finally:
            led.close()
        return {**view, **base, "driver": self._driver_state().get(entry["id"]), "to_drive": to_drive(view)}

    def view(self, _reader: Any, pid: str | None) -> dict[str, Any] | None:
        entry = self._entry(pid) if pid else self._looked_at(None)
        return self._build(entry, ev.now_ts()) if entry else None

    def change(self, pid: str | None, mid: str) -> dict[str, Any] | None:
        """A closed milestone's files and diff (snapshot.py), read from its own ledger's sent and closed events."""
        from .. import project_view, snapshot
        from ..overlay.ledger import Ledger

        entry = self._entry(pid) if pid else self._looked_at(None)
        if entry is None or not registry.ledger_of(entry).exists():
            return None
        led = Ledger(registry.ledger_of(entry), readonly=True)
        try:
            evs = [
                (r["kind"], r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"]))
                for r in led.select(
                    "SELECT kind, payload FROM events WHERE kind IN ('milestone.sent', 'milestone.closed', "
                    "'milestone.reopened') AND subject_ref = ? ORDER BY seq",
                    (f"milestone:{mid}",),
                )
            ]
        finally:
            led.close()
        t = project_view.trees(evs)
        return snapshot.change(pathlib.Path(entry["folder"]), *t) if t else None

    def overview(self) -> dict[str, Any]:
        """Every driven project in one place (decision 0022): how each is moving, and what needs the person."""
        from .. import decisions as decisions_mod
        from ..overlay.ledger import Ledger

        reg = registry.read(self.reg)
        now = ev.now_ts()
        rows, decisions = [], []
        for pid in [] if self.fixed else reg.driven:
            entry = self._entry(pid)
            if entry is None:
                continue
            v = self._build(entry, now)
            keys = ("id", "name", "goal", "progress", "held", "driver", "problem", "accepted")
            row = {k: v.get(k) for k in keys}
            row["states"] = [
                m["state"] for m in v.get("milestones") or []
            ]  # one bar, the project page's meaning
            mine = []
            path = registry.ledger_of(entry)
            if path.exists():
                led = Ledger(path, readonly=True)
                try:
                    # the Decisions page's own count (its badge), not every open card: one number, one meaning
                    mine = [
                        {**t, "project": entry["id"], "project_name": entry["name"]}
                        for t in decisions_mod.open_decisions(led, now)[0]
                    ]
                finally:
                    led.close()
            # what needs the person here, counted: the decisions themselves are listed once, on the project's pages
            row["waiting_on_you"] = len(mine)
            row["oldest_s"] = max((t.get("age_s") or 0 for t in mine), default=None)
            rows.append(row)
            decisions += mine
        # every project's decisions in one order, the longest waiting first; the rows follow the same order
        decisions.sort(key=lambda t: -(t.get("age_s") or 0))
        rows.sort(key=lambda r: -(r["oldest_s"] or -1))
        st = budget.for_registry(self.reg).state()
        return {
            "now": now,
            "projects": rows,
            "decisions": decisions[:10],
            "decisions_total": len(decisions),
            "budget": st,
            "plan_line": budget.plan_line(st.get("seven_day")),
            "fixed": self.fixed,
        }

    # -- writing ---------------------------------------------------------------------------------------------------

    def handle(self, _ledger: Any, rest: str, body: dict[str, Any]) -> dict[str, Any]:
        action = rest.strip("/")
        fn = getattr(self, f"_do_{action}", None)
        if fn is None:
            raise WriteRefused(404, f"no project action {action!r}")
        try:
            return fn(body if isinstance(body, dict) else {})
        except (wizard.WizardError, proj.ProjectError, yamledit.Refused, ValueError, KeyError) as e:
            raise WriteRefused(422, str(e)) from e

    def _project(self, body: dict[str, Any]) -> tuple[dict[str, Any], pathlib.Path]:
        entry = self._entry(body.get("id")) if body.get("id") else None
        if entry is None:
            raise WriteRefused(404, "no such project")
        return entry, _p(entry)

    # -- the folder browser (the guided run: typing a path is not acceptable) ------------------------------------------

    def places(self) -> list[dict[str, str]]:
        """Where the folder browser starts: home, Desktop, Documents, the folders of recent projects, and on Windows
        each drive. Only folders that exist."""
        home = pathlib.Path.home()
        out = [("Home", home), ("Desktop", home / "Desktop"), ("Documents", home / "Documents")]
        for p in registry.read(self.reg).projects[-5:][::-1]:
            out.append((f"near {p['name']}", pathlib.Path(p["folder"]).parent))
        if os.name == "nt":
            out += [(f"{d}:", pathlib.Path(f"{d}:/")) for d in "CDEFGH" if pathlib.Path(f"{d}:/").exists()]
        seen, places = set(), []
        for label, path in out:
            key = str(path).lower()
            if key not in seen and path.is_dir():
                seen.add(key)
                places.append({"label": label, "path": str(path)})
        return places

    def folders(self, path: str | None) -> dict[str, Any]:
        """GET /api/folders: a folder's subfolders, for the browser. Folders only, never a file's name; hidden ones
        (a leading dot, or hidden on Windows) left out."""
        places = self.places()
        here = (
            pathlib.Path(path) if path else pathlib.Path(places[0]["path"] if places else pathlib.Path.home())
        )
        if not here.is_absolute() or not here.is_dir():
            raise WriteRefused(404, "that folder is not there")
        subs = []
        try:
            for c in sorted(here.iterdir(), key=lambda x: x.name.lower()):
                try:
                    if c.is_dir() and not c.name.startswith(".") and not _hidden(c):
                        subs.append({"name": c.name, "path": str(c)})
                except OSError:
                    continue
        except OSError as e:
            raise WriteRefused(403, f"onloop cannot read that folder ({type(e).__name__})") from e
        return {
            "path": str(here),
            "parent": str(here.parent) if here.parent != here else None,
            "folders": subs[:500],
            "more": len(subs) > 500,
            "places": places,
        }

    def _do_role_template(self, body: dict[str, Any]) -> dict[str, Any]:
        """Add a role: the person's own, kept as a template for this project and the next (team.save_template)."""
        tools = body.get("tools")
        try:
            t = team.save_template(
                str(body.get("name") or "").strip(),
                str(body.get("responsibility") or ""),
                str(body.get("temperament") or ""),
                list(tools) if isinstance(tools, list) else [],
                str(body.get("pattern") or ""),
            )
        except ValueError as e:
            raise WriteRefused(422, str(e)) from e
        return {"template": t}

    def _do_mkdir(self, body: dict[str, Any]) -> dict[str, Any]:
        """New folder, from the browser: one name inside a folder that exists."""
        parent, name = pathlib.Path(str(body.get("in") or "")), str(body.get("name") or "").strip()
        if not parent.is_absolute() or not parent.is_dir():
            raise WriteRefused(404, "the folder to make it in is not there")
        if not name or name in (".", "..") or any(c in name for c in BAD_NAME) or len(name) > 120:
            raise WriteRefused(422, "a folder name is one name, with none of " + " ".join(BAD_NAME))
        new = parent / name
        if new.exists():
            raise WriteRefused(409, f"{name} is there already")
        new.mkdir()
        return {"path": str(new)}

    def _do_detect(self, body: dict[str, Any]) -> dict[str, Any]:
        folder = body.get("folder")
        if not isinstance(folder, str) or not folder.strip():
            raise WriteRefused(422, "say which folder")
        return dataclasses.asdict(wizard.detect(pathlib.Path(folder)))

    def _do_create(self, body: dict[str, Any]) -> dict[str, Any]:
        return wizard.create(
            pathlib.Path(body["folder"]), body.get("template", "demo-todo"), body["name"], reg=self.reg
        )

    def _do_import(self, body: dict[str, Any]) -> dict[str, Any]:
        return wizard.import_folder(
            pathlib.Path(body["folder"]), body["name"], body.get("test_command"), reg=self.reg
        )

    def _write(self, folder: pathlib.Path, path: list[str], value: Any) -> None:
        f = folder / proj.FILE
        text = f.read_text(encoding="utf-8")
        fsutil.write_atomic(f, yamledit.edit(text, path, value), newline="\n")

    def _do_goal(self, body: dict[str, Any]) -> dict[str, Any]:
        _, folder = self._project(body)
        goal = body.get("goal")
        problems = proj.validate({"goal": goal}) if goal else ["write the goal in one sentence"]
        if problems:
            raise WriteRefused(422, problems[0])
        self._write(folder, ["goal"], goal)
        return {"goal": goal}

    def _ledger(self, folder: pathlib.Path) -> Any:
        from ..overlay.ledger import Ledger

        return Ledger(folder / ".onloop" / "ledger.db")

    def _do_propose(self, body: dict[str, Any]) -> dict[str, Any]:
        from .. import brief, roadmap_gen

        _, folder = self._project(body)
        p = proj.load(folder)
        if not p.goal:
            raise WriteRefused(422, "write the goal first")
        roles = list(p.roles) or ["builder", "reviewer"]
        found = dataclasses.asdict(wizard.detect(folder))
        led = self._ledger(folder)
        try:
            return roadmap_gen.propose(led, p.goal, found, roles, list(p.checks), claude=self.claude)
        except brief.Off as e:
            return {"off": str(e), "milestones": []}
        finally:
            led.close()

    def _do_roadmap(self, body: dict[str, Any]) -> dict[str, Any]:
        _, folder = self._project(body)
        p = proj.load(folder)
        milestones = body.get("milestones")
        problems = proj.validate({**p.raw, "roadmap": milestones})
        if problems:
            raise WriteRefused(422, "; ".join(problems[:5]))
        self._write(folder, ["roadmap"], milestones)
        if body.get("accept"):
            led = self._ledger(folder)
            try:
                led.append(
                    {
                        "id": f"roadmap.accepted:{uuid.uuid4().hex}",
                        "source": "ui",
                        "kind": "roadmap.accepted",
                        "subject_ref": "project",
                        "actor": "human",
                        "payload": {"milestones": [m["id"] for m in milestones]},
                    }
                )
            finally:
                led.close()
        return {"milestones": len(milestones), "accepted": bool(body.get("accept"))}

    def _do_team(self, body: dict[str, Any]) -> dict[str, Any]:
        _, folder = self._project(body)
        picks = body.get("picks")
        if not isinstance(picks, dict) or not picks:
            raise WriteRefused(422, "pick at least one role: {name: template}")
        team.configure(folder, picks)  # onloop.yaml's roles first, so the roadmap's owners load
        led = self._ledger(folder)
        try:
            return {"roles": team.create_sessions(folder, picks, led, claude=self.claude)}
        finally:
            led.close()

    def _start_carrier(self, entry: dict[str, Any]) -> None:
        """Starting to drive a project starts its carrier, as `onloop carrier start` does: the person's explicit act.
        Without it the roles stay observe-only and the first milestone's delivery is closed unsent (the guided run's
        dry run found this)."""
        from ..carrier import guards

        state = registry.ledger_of(entry).parent
        (state / guards.KILL_FILE).unlink(missing_ok=True)
        led, lock = self._writer(registry.ledger_of(entry))
        with lock:
            for kind in ("carrier.enabled", "carrier.resumed"):
                led.append(
                    {
                        "id": f"ui-{uuid.uuid4().hex}",
                        "source": "ui",
                        "kind": kind,
                        "subject_ref": "carrier",
                        "actor": "human",
                        "payload": {"by": "ui", "why": "start driving"},
                    }
                )

    def _do_open_folder(self, body: dict[str, Any]) -> dict[str, Any]:
        """The project's folder in the file manager: the person asked for that window (Reveal in File Explorer)."""
        entry, folder = self._project(body)
        if not folder.is_dir():
            raise WriteRefused(404, f"the folder is not there any more: {folder}")
        opener(folder)
        return {"opened": str(folder)}

    def _do_budget(self, body: dict[str, Any]) -> dict[str, Any]:
        """The run cap, from the page (the person confirmed it there): `raise_by` more runs, counted from the same
        start as before, or `run_cap: 0` for no cap. The CLI's `onloop budget --run-cap` sets a new cap from now."""
        b = budget.for_registry(self.reg)
        st = b.state()
        if "raise_by" in body:
            n = body["raise_by"]
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 1000:
                raise WriteRefused(422, "raise the cap by a whole number of runs, from 1 to 1000")
            b.configure(run_cap=(st["run_cap"] or st["cap_used"]) + n)
        elif body.get("run_cap") == 0:
            b.configure(run_cap=0)
        else:
            raise WriteRefused(422, "say raise_by (runs), or run_cap: 0 for no cap")
        st = b.state()
        return {"budget": st, "plan_line": budget.plan_line(st.get("seven_day"))}

    def _do_start(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._drive(body, start=True)

    def _do_stop(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._drive(body, start=False)

    def _drive(self, body: dict[str, Any], start: bool) -> dict[str, Any]:
        if self.fixed:
            raise WriteRefused(
                409, "this onloopd runs one ledger it was given (--ledger): it does not drive other projects"
            )
        entry, _ = self._project(body)
        if start:
            missing = self._build(entry, ev.now_ts()).get("to_drive")
            if missing:  # driving a project with no goal, team or roadmap would mean nothing, and overstate
                raise WriteRefused(409, missing["words"])
            self._start_carrier(entry)
        (registry.start if start else registry.stop)(self.reg, entry["id"])
        if self.supervisor is not None:  # now, not at its next look
            threading.Thread(target=self.supervisor.check, name="onloopd-supervisor-now", daemon=True).start()
        return {"driven": list(registry.read(self.reg).driven), "project": entry["id"], "started": start}
