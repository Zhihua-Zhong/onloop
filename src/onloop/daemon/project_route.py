"""The projects API (0.8.0, decision 0022): the switcher, a project's Home, and the wizard's steps.

    GET  /api/projects                  the registry: each project, which is driven, which this onloopd serves
    GET  /api/project[?id=]             a project's Home (project_view); another project's is read-only
    POST /projects/<action>             detect, create, import, goal, propose, roadmap, team, drive

Looking is never driving: reading another project opens its ledger read-only and changes nothing. Only `drive` changes
the driven project, and only for an onloopd started without --ledger: one with a fixed ledger (the dogfood's) refuses
to switch, so nothing moves it off its ledger. A switch stops this onloopd, which then starts on the new project.

The write actions touch another project's files and ledger, never this onloopd's own ledger under its write lock: a
roadmap proposal (~7 s) or a team's sessions (~4 s each) must not hold the carrier up.
"""

from __future__ import annotations

import dataclasses
import pathlib
import uuid
from collections.abc import Sequence
from typing import Any

from .. import events as ev
from .. import fsutil, registry, team, wizard, yamledit
from .. import project as proj
from .server import WriteRefused

SWITCH_FILE = "onloopd.switch"


def _p(entry: dict[str, Any]) -> pathlib.Path:
    return pathlib.Path(entry["folder"])


class ProjectsAPI:
    def __init__(
        self,
        ledger_path: pathlib.Path,
        fixed: bool,
        claude: Sequence[str] | str = "claude",
        reg: pathlib.Path | None = None,
        stop: Any = None,
    ):
        self.ledger_path = ledger_path.resolve()
        self.fixed = fixed  # started with --ledger or $ONLOOP_LEDGER: never switches
        self.claude = claude
        self.reg = reg or registry.path()
        self.stop = stop  # called to stop this onloopd for a switch

    # -- reading ---------------------------------------------------------------------------------------------------

    def _entry(self, pid: str | None) -> dict[str, Any] | None:
        projects = registry.read(self.reg).projects
        if pid:
            return next((p for p in projects if p["id"] == pid), None)
        return next((p for p in projects if registry.ledger_of(p).resolve() == self.ledger_path), None)

    def listing(self) -> dict[str, Any]:
        reg = registry.read(self.reg)
        here = self._entry(None)
        return {
            "projects": [
                {**p, "driven": p["id"] == reg.driven, "here": bool(here) and p["id"] == here["id"]}
                for p in reg.projects
                if not p.get("archived")
            ],
            "driven": reg.driven,
            "here": here["id"] if here else None,
            "fixed": self.fixed,
            "templates": {  # the wizard's Team step shows these, word for word (team.py)
                name: {k: t[k] for k in ("responsibility", "temperament", "tools")}
                for name, t in team.TEMPLATES.items()
            },
            "starters": dict(wizard.TEMPLATES),
        }

    def view(self, reader: Any, pid: str | None) -> dict[str, Any] | None:
        from .. import project_view
        from ..overlay.ledger import Ledger

        reg = registry.read(self.reg)
        entry = self._entry(pid)
        now = ev.now_ts()
        if entry is None:
            return None
        driven = entry["id"] == reg.driven and not self.fixed
        if registry.ledger_of(entry).resolve() == self.ledger_path:
            return {**project_view.build(reader, _p(entry), now, driven), "id": entry["id"], "here": True}
        path = registry.ledger_of(entry)
        if not path.exists():
            return {
                "id": entry["id"],
                "name": entry["name"],
                "problem": "this project has no ledger yet",
                "here": False,
            }
        led = Ledger(path, readonly=True)  # looking is read-only
        try:
            return {**project_view.build(led, _p(entry), now, driven), "id": entry["id"], "here": False}
        finally:
            led.close()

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
        entry = self._entry(body.get("id"))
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

    def _do_drive(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.fixed:
            raise WriteRefused(
                409,
                "this onloopd runs a fixed ledger (--ledger): it does not switch projects; start one without it",
            )
        entry, _ = self._project(body)
        reg = registry.read(self.reg)
        before = next((p for p in reg.projects if p["id"] == reg.driven), None)
        registry.drive(self.reg, entry["id"])
        if registry.ledger_of(entry).resolve() == self.ledger_path:
            return {"driven": entry["id"], "switching": False}
        fsutil.write_atomic(self.ledger_path.parent / SWITCH_FILE, entry["id"] + "\n", newline="\n")
        if self.stop:
            self.stop()
        return {
            "driven": entry["id"],
            "switching": True,
            "stopped_driving": before["name"] if before else None,
        }
