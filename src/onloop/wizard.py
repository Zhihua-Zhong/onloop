"""Create or import a project (0.8.0, decision 0022): the wizard's first step, Connect.

    detect(folder) -> Found                 what a folder holds, read-only: language, test command, CI, git state
    create(folder, template, name) -> dict   a new project from a starter template: its files, `git init`, one commit,
                                             onloop.yaml, its ledger with `project.created`, and the registry entry
    import_folder(folder, name) -> dict      an existing folder: onloop.yaml gains the project keys (its other keys and
                                             comments untouched), its ledger, `project.created`, the registry entry

Nothing is written until the person presses Create or Import: `detect` only reads. The folder must be local; no
GitHub action, no account (plan 0.8.0 §3.1). Every command runs with no console window (procs).
"""

from __future__ import annotations

import json
import pathlib
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from . import fsutil, procs, registry, yamledit
from . import project as proj

TEMPLATES_DIR = pathlib.Path(__file__).parent / "templates" / "projects"
TEMPLATES = {"demo-todo": "demo to-do: a tiny Python to-do list with unittest tests"}
SKIP = {".git", ".onloop", "__pycache__", ".venv", "node_modules"}
GIT_ID = ["-c", "user.name=onloop", "-c", "user.email=onloop@localhost"]  # the template's one commit, generic
HEADER = "# onloop.yaml: this project as onloop drives it (decision 0022); onloop's wizard and your own edits alike.\n"


class WizardError(ValueError):
    pass


@dataclass
class Found:
    folder: str
    exists: bool
    empty: bool
    language: str | None = None
    test_command: str | None = None
    ci: list[str] = field(default_factory=list)
    git: dict[str, Any] = field(default_factory=dict)
    has_onloop_yaml: bool = False
    files: int = 0
    notes: list[str] = field(default_factory=list)


def _git(folder: pathlib.Path, *args: str) -> tuple[int, str]:
    try:
        r = procs.run(
            ["git", *args], cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=30
        )
    except (OSError, ValueError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout or r.stderr).strip()


def detect(folder: pathlib.Path | str) -> Found:
    folder = pathlib.Path(folder)
    if not folder.exists():
        return Found(
            str(folder), exists=False, empty=True, notes=["the folder does not exist yet: Create makes it"]
        )
    files = [
        p for p in folder.rglob("*") if p.is_file() and not SKIP.intersection(p.relative_to(folder).parts)
    ]
    f = Found(str(folder), exists=True, empty=not files, files=len(files))
    f.has_onloop_yaml = (folder / proj.FILE).exists()
    names = {p.name for p in files}
    if "pyproject.toml" in names or "setup.py" in names or any(p.suffix == ".py" for p in files):
        f.language = "Python"
        text = (
            (folder / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
            if (folder / "pyproject.toml").exists()
            else ""
        )
        if "pytest" in text or (folder / "pytest.ini").exists() or (folder / "conftest.py").exists():
            f.test_command = "python -m pytest"
        elif any(p.name.startswith("test") and p.suffix == ".py" for p in files):
            f.test_command = "python -m unittest"
    elif "package.json" in names:
        f.language = "JavaScript"
        try:
            scripts = json.loads((folder / "package.json").read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, ValueError):
            scripts = {}
        if "test" in scripts:
            f.test_command = "npm test"
    elif "go.mod" in names:
        f.language, f.test_command = "Go", "go test ./..."
    elif "Cargo.toml" in names:
        f.language, f.test_command = "Rust", "cargo test"
    if f.language and not f.test_command:
        f.notes.append("no test command found: say which command runs the tests")
    wf = folder / ".github" / "workflows"
    f.ci = sorted(p.name for p in wf.glob("*.y*ml")) if wf.is_dir() else []
    if (folder / ".git").exists():
        code, branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD")
        _, status = _git(folder, "status", "--porcelain")
        f.git = {"repo": True, "branch": branch if code == 0 else None, "clean": not status}
    else:
        f.git = {"repo": False}
    return f


def _onloop_yaml(text: str, name: str, test_command: str | None) -> str:
    text = text or HEADER
    text = yamledit.edit(text, ["name"], name)
    if test_command:
        raw = proj.checks(yamledit_load(text))
        if "tests" not in raw:
            current = list(yamledit_load(text).get("checks") or [])
            text = yamledit.edit(text, ["checks"], [*current, {"name": "tests", "run": test_command}])
    return text


def yamledit_load(text: str) -> dict[str, Any]:
    import yaml

    return yaml.safe_load(text) or {}


def _ledger_event(folder: pathlib.Path, kind: str, payload: dict[str, Any], source: str = "ui") -> None:
    from .overlay.ledger import Ledger

    (folder / ".onloop").mkdir(parents=True, exist_ok=True)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        led.append(
            {
                "id": f"{kind}:{uuid.uuid4().hex}",
                "source": source,
                "kind": kind,
                "subject_ref": "project",
                "actor": "human",
                "payload": payload,
            }
        )


def create(
    folder: pathlib.Path | str, template: str, name: str, *, reg: pathlib.Path | None = None
) -> dict[str, Any]:
    folder = pathlib.Path(folder)
    if template not in TEMPLATES:
        raise WizardError(f"no template {template!r}; the templates are {', '.join(TEMPLATES)}")
    if folder.exists() and any(folder.iterdir()):
        raise WizardError(f"{folder} is not empty: Import it instead, or pick an empty folder")
    src = TEMPLATES_DIR / template
    folder.mkdir(parents=True, exist_ok=True)
    for p in src.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            rel = p.relative_to(src)
            dest = folder / (".gitignore" if rel.as_posix() == "gitignore" else rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
    found = detect(folder)
    fsutil.write_atomic(folder / proj.FILE, _onloop_yaml("", name, found.test_command), newline="\n")
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        [*GIT_ID, "commit", "-q", "-m", f"{name}: start from onloop's template"],
    ):
        code, out = _git(folder, *args)
        if code != 0:
            raise WizardError(f"git {args[-1] if args[0] != '-c' else 'commit'} failed: {out[:200]}")
    proj.load(folder)  # what was written loads
    _ledger_event(folder, "project.created", {"name": name, "how": "template", "template": template})
    entry = registry.add(reg or registry.path(), folder, name)
    return {"project": entry, "found": asdict(detect(folder))}


def import_folder(
    folder: pathlib.Path | str, name: str, test_command: str | None = None, *, reg: pathlib.Path | None = None
) -> dict[str, Any]:
    folder = pathlib.Path(folder)
    if not folder.is_dir():
        raise WizardError(f"{folder} is not a folder")
    found = detect(folder)
    path = folder / proj.FILE
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    after = _onloop_yaml(before, name, test_command or found.test_command)
    problems = proj.validate(yamledit_load(after))
    if problems:
        raise WizardError("; ".join(problems))
    if after != before:
        fsutil.write_atomic(path, after, newline="\n")
    _ledger_event(folder, "project.created", {"name": name, "how": "import"})
    entry = registry.add(reg or registry.path(), folder, name)
    return {"project": entry, "found": asdict(found)}
