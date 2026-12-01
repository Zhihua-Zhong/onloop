"""The person's projects, and which of them onloop drives (0.8.0, decision 0022).

    path() -> Path                       %LOCALAPPDATA%\\onloop\\projects.json (or ~/.local/share/onloop/projects.json)
    hub_ledger(file) -> Path             onloopd's own ledger in registry mode, next to the registry: never a project's
    read(file) -> Registry               the projects; an absent file is an empty registry
    add(file, folder, name) -> entry     register a project folder (idempotent); it is not driven until started
    start(file, project_id) -> entry     drive it too (at most MAX_DRIVEN at once)
    stop(file, project_id) -> entry      stop driving it: its work waits until it is driven again
    driven(file) -> [entry]              the driven projects, in the order they were started
    ledger_of(entry) -> Path             <folder>/.onloop/ledger.db

Several projects are driven at once, each by a driver of its own under onloopd's supervisor. Looking at a project is
read-only and never starts or stops driving it; only `start` and `stop` do, each after the person's confirm. An onloopd
started with `--ledger` does not read this file at all.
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
MAX_DRIVEN = 3  # 0.8.0's limit: memory, and one Claude plan shared by every driven project


@dataclass
class Registry:
    projects: list[dict[str, Any]] = field(default_factory=list)
    driven: list[str] = field(default_factory=list)


def path() -> pathlib.Path:
    if os.environ.get(ENV):
        return pathlib.Path(os.environ[ENV])
    if sys.platform == "win32":
        base = pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home() / "AppData" / "Local")
    else:
        base = pathlib.Path(os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local" / "share")
    return base / "onloop" / "projects.json"


def hub_ledger(file: pathlib.Path) -> pathlib.Path:
    return file.parent / "onloopd" / "ledger.db"


def read(file: pathlib.Path) -> Registry:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Registry()
    driven = data.get("driven") or []
    if isinstance(driven, str):  # an early 0.8.0 registry held one driven project
        driven = [driven]
    known = {p["id"] for p in data.get("projects") or []}
    return Registry(projects=list(data.get("projects") or []), driven=[d for d in driven if d in known])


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
    _write(file, reg)
    return entry


def _entry(reg: Registry, pid: str, file: pathlib.Path) -> dict[str, Any]:
    entry = next((p for p in reg.projects if p["id"] == pid), None)
    if entry is None:
        raise KeyError(f"no project {pid} in {file}")
    return entry


def start(file: pathlib.Path, pid: str) -> dict[str, Any]:
    reg = read(file)
    entry = _entry(reg, pid, file)
    if entry.get("archived"):
        raise ValueError(f"{entry['name']} is archived; it cannot be driven")
    if pid not in reg.driven:
        if len(reg.driven) >= MAX_DRIVEN:
            names = ", ".join(_entry(reg, d, file)["name"] for d in reg.driven)
            raise ValueError(f"{MAX_DRIVEN} projects are driven already ({names}); stop one first")
        reg.driven.append(pid)
        _write(file, reg)
    return entry


def stop(file: pathlib.Path, pid: str) -> dict[str, Any]:
    reg = read(file)
    entry = _entry(reg, pid, file)
    if pid in reg.driven:
        reg.driven.remove(pid)
        _write(file, reg)
    return entry


def driven(file: pathlib.Path) -> list[dict[str, Any]]:
    reg = read(file)
    return [_entry(reg, d, file) for d in reg.driven]
