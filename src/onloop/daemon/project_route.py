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


class ProjectsAPI:
    def __init__(
        self,
        ledger_path: pathlib.Path,
        fixed: bool,
        claude: Sequence[str] | str = "claude",
        reg: pathlib.Path | None = None,
        supervisor: Any = None,
    ):
        self.ledger_path = ledger_path.resolve()
        self.fixed = fixed  # an onloopd with one ledger it was given: never starts or stops driving a project
        self.claude = claude
        self.reg = reg or registry.path()
        self.supervisor = supervisor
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
        first driven one; else none, and the pages read this onloopd's own ledger."""
        reg = registry.read(self.reg)
        live = [p for p in reg.projects if not p.get("archived")]
        return (
            next((p for p in live if p["id"] == pid), None)
            or next((p for p in live if registry.ledger_of(p).resolve() == self.ledger_path), None)
            or next((p for p in live if p["id"] in reg.driven), None)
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

    def listing(self) -> dict[str, Any]:
        reg = registry.read(self.reg)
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
            "fixed": self.fixed,
            "max_driven": registry.MAX_DRIVEN,
            "templates": {  # the wizard's Team step shows these, word for word (team.py)
                name: {k: t[k] for k in ("responsibility", "temperament", "tools")}
                for name, t in team.TEMPLATES.items()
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
        return {**view, **base, "driver": self._driver_state().get(entry["id"])}

    def view(self, _reader: Any, pid: str | None) -> dict[str, Any] | None:
        entry = self._entry(pid) if pid else self._looked_at(None)
        return self._build(entry, ev.now_ts()) if entry else None

    def overview(self) -> dict[str, Any]:
        """Every driven project in one place (decision 0022): how each is moving, and what needs the person."""
        from .. import derive
        from ..overlay.ledger import Ledger

        reg = registry.read(self.reg)
        now = ev.now_ts()
        rows, decisions = [], []
        for pid in [] if self.fixed else reg.driven:
            entry = self._entry(pid)
            if entry is None:
                continue
            v = self._build(entry, now)
            keys = ("id", "name", "goal", "progress", "held", "in_the_way", "driver", "problem", "accepted")
            rows.append({k: v.get(k) for k in keys})
            path = registry.ledger_of(entry)
            if path.exists():
                led = Ledger(path, readonly=True)
                try:
                    for t in derive.your_tasks(led, now) or []:
                        decisions.append({**t, "project": entry["id"], "project_name": entry["name"]})
                finally:
                    led.close()
        # every project's decisions in one order: the longest waiting first
        decisions.sort(key=lambda t: -(t.get("age_s") or 0))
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
        (registry.start if start else registry.stop)(self.reg, entry["id"])
        if self.supervisor is not None:  # now, not at its next look
            threading.Thread(target=self.supervisor.check, name="onloopd-supervisor-now", daemon=True).start()
        return {"driven": list(registry.read(self.reg).driven), "project": entry["id"], "started": start}
