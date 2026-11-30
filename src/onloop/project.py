"""A project's own keys in onloop.yaml (0.8.0, decision 0022), read without the merge gate's identities.

    validate(raw) -> [problem]       the project keys' problems, as plain sentences
    load(folder) -> Project           the project in `folder`'s onloop.yaml; ProjectError if it cannot be driven
    checks(raw) -> {name: run}        the commands a `check` criterion names

The merge gate, the audit and the GitHub ingest read the same file through `policy`, which still requires `human`,
`reviewer`, `agents` and `paths` with the same messages. A local project with no GitHub holds none of them, and this
loader does not ask for them: no placeholder identity is ever written.
"""

from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from . import roadmap as rm

FILE = "onloop.yaml"
TEMPLATES = ("builder", "reviewer", "tester", "writer")
_ROLE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")


class ProjectError(ValueError):
    pass


@dataclass
class Project:
    folder: pathlib.Path
    name: str
    goal: str | None
    roadmap: list[dict[str, Any]] = field(default_factory=list)
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)
    checks: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


def _line(v: Any, n: int) -> bool:
    return isinstance(v, str) and bool(v.strip()) and "\n" not in v and len(v) <= n


def validate(raw: Any) -> list[str]:
    if not isinstance(raw, dict):
        return ["onloop.yaml is not a mapping"]
    problems: list[str] = []
    if raw.get("name") is not None and not _line(raw["name"], 80):
        problems.append("`name` must be a line of at most 80 characters")
    if raw.get("goal") is not None and not _line(raw["goal"], 300):
        problems.append("`goal` must be one sentence of at most 300 characters")
    if raw.get("run") is not None and not _line(raw["run"], 200):
        problems.append("`run` must be one line: how to run what the project makes")
    roles = raw.get("roles") or {}
    if not isinstance(roles, dict):
        problems.append("`roles` must map each role's name to its settings")
        roles = {}
    for name, spec in roles.items():
        if not isinstance(name, str) or not _ROLE.match(name):
            problems.append(f"role {name!r}: a name is lowercase letters, digits, - and _")
            continue
        if spec is None:
            continue
        if not isinstance(spec, dict):
            problems.append(f"role `{name}` must map to a mapping (use `{name}: {{}}` for no settings)")
            continue
        if spec.get("responsibility") is not None and not _line(spec["responsibility"], 120):
            problems.append(f"role `{name}`: `responsibility` must be a line of at most 120 characters")
        # one of the four, or a role the person defined (team.py keeps those beside the project list)
        if spec.get("template") is not None and not (
            isinstance(spec["template"], str) and _ROLE.match(spec["template"])
        ):
            problems.append(
                f"role `{name}`: `template` names a role template ({', '.join(TEMPLATES)}, or your own)"
            )
    checks = raw.get("checks") or []
    if not isinstance(checks, list) or not all(
        isinstance(c, dict) and c.get("name") and c.get("run") for c in checks
    ):
        problems.append("`checks` must be a list of {name, run}")
    problems.extend(rm.validate(raw.get("roadmap"), set(roles)))
    return problems


def checks(raw: dict[str, Any]) -> dict[str, str]:
    return {str(c["name"]): str(c["run"]) for c in raw.get("checks") or [] if isinstance(c, dict)}


def load(folder: pathlib.Path | str) -> Project:
    folder = pathlib.Path(folder)
    path = folder / FILE
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as e:
        raise ProjectError(f"cannot read {path}: {e}") from e
    except yaml.YAMLError as e:
        raise ProjectError(f"{path} does not parse: {e}") from e
    problems = validate(raw)
    if problems:
        raise ProjectError("; ".join(problems))
    return Project(
        folder=folder,
        name=raw.get("name") or folder.name,
        goal=raw.get("goal"),
        roadmap=list(raw.get("roadmap") or []),
        roles={k: dict(v or {}) for k, v in (raw.get("roles") or {}).items()},
        checks=checks(raw),
        raw=raw,
    )
