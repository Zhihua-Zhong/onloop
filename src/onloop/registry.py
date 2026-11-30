"""The person's projects, and which one onloopd drives (0.8.0, decision 0022).

    path() -> Path                     %LOCALAPPDATA%\\onloop\\projects.json (or ~/.local/share/onloop/projects.json)
    read(file) -> Registry             the projects; an absent file is an empty registry
    add(file, folder, name) -> entry   register a project folder (idempotent); the first one added is driven
    drive(file, project_id) -> entry   make it the driven project
    driven(file) -> entry | None       the driven project, if any
    ledger_of(entry) -> Path           <folder>/.onloop/ledger.db

One onloopd drives one project at a time. Looking at another project is read-only and never changes what is driven;
only `drive` does. An explicit `--ledger` on `onloop daemon run` does not read this file at all.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
from dataclasses import dataclass, field
from typing import Any

from . import fsutil

ENV = "ONLOOP_REGISTRY"  # for tests and for a second person on one machine: another registry file


@dataclass
class Registry:
    projects: list[dict[str, Any]] = field(default_factory=list)
    driven: str | None = None


def path() -> pathlib.Path:
    if os.environ.get(ENV):
        return pathlib.Path(os.environ[ENV])
    if sys.platform == "win32":
        base = pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home() / "AppData" / "Local")
    else:
        base = pathlib.Path(os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local" / "share")
    return base / "onloop" / "projects.json"


def read(file: pathlib.Path) -> Registry:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Registry()
    return Registry(projects=list(data.get("projects") or []), driven=data.get("driven"))


def _write(file: pathlib.Path, reg: Registry) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"projects": reg.projects, "driven": reg.driven}, indent=1, sort_keys=True) + "\n"
    fsutil.write_atomic(file, text, newline="\n")


def project_id(folder: pathlib.Path) -> str:
    return hashlib.sha256(str(folder.resolve()).lower().encode()).hexdigest()[:12]


def ledger_of(entry: dict[str, Any]) -> pathlib.Path:
    return pathlib.Path(entry["folder"]) / ".onloop" / "ledger.db"


def add(file: pathlib.Path, folder: pathlib.Path, name: str) -> dict[str, Any]:
    reg = read(file)
    pid = project_id(folder)
    entry = next((p for p in reg.projects if p["id"] == pid), None)
    if entry is None:
        entry = {"id": pid, "folder": str(folder.resolve()), "name": name, "archived": False}
        reg.projects.append(entry)
    else:
        entry["name"] = name
    if reg.driven is None:
        reg.driven = pid
    _write(file, reg)
    return entry


def drive(file: pathlib.Path, pid: str) -> dict[str, Any]:
    reg = read(file)
    entry = next((p for p in reg.projects if p["id"] == pid), None)
    if entry is None:
        raise KeyError(f"no project {pid} in {file}")
    if entry.get("archived"):
        raise ValueError(f"{entry['name']} is archived; it cannot be driven")
    reg.driven = pid
    _write(file, reg)
    return entry


def driven(file: pathlib.Path) -> dict[str, Any] | None:
    reg = read(file)
    return next((p for p in reg.projects if p["id"] == reg.driven), None)
