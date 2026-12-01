"""A milestone's exit criteria, observed by onloop itself (0.8.0, decision 0022; spike S3).

    generation(root) -> (fingerprint, newest change)    the project's files, as one short hash
    observe(root, ledger, milestone, checks) -> Status  each criterion as a condition, at the current generation
    command(value) -> argv | problem                    a `tests` or `check` command, split with no shell

Each criterion becomes a condition, as a Kubernetes controller reports status: a type, a status (True, False or
Unknown), a reason, a message, and the generation it was observed at.
- `tests` and `check`: onloop runs the command in the project (no console window, no shell, a time limit, no Claude
  or Anthropic variable in its environment) and reads its exit code, never a role's claim that tests pass.
- `file`: the path exists in the project.
- `review`: the ledger holds `outcome: done ref=<milestone>` from that role, ended after the files last changed; an
  approval of an older version is stale.
A milestone is closed only when every condition is True at the current generation. Each pass re-reads every criterion
(level-based); nothing is remembered from an event.

A criterion that is True already when the milestone is sent proves nothing (red first, spike S3): `vacuous()` names
them, and the reconcile loop does not send a milestone whose criteria are all vacuous.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import pathlib
import shlex
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any

from . import procs

SKIP = {".git", "__pycache__", ".onloop", ".venv", "node_modules"}
TIMEOUT_S = 300
_SHELL = set("|&;<>`$")


@dataclass
class Status:
    milestone: str
    generation: str
    closed: bool
    conditions: list[dict[str, Any]] = field(default_factory=list)

    def false(self) -> list[dict[str, Any]]:
        return [c for c in self.conditions if c["status"] != "True"]


def generation(root: pathlib.Path) -> tuple[str, float]:
    """A fingerprint of the project's files (paths and contents) and the newest change among them."""
    h, newest = hashlib.sha256(), 0.0
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if SKIP.intersection(rel.parts) or not p.is_file():
            continue
        h.update(rel.as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
        newest = max(newest, p.stat().st_mtime)
    return h.hexdigest()[:12], newest


def command(value: str) -> list[str] | str:
    """A criterion's command as an argv, or why it is refused: a project command, never a shell line."""
    if any(c in _SHELL for c in value):
        return "a criterion runs one command with no shell: pipes, redirects and `;` are refused"
    try:
        argv = shlex.split(value, posix=True)
    except ValueError as e:
        return f"the command does not parse: {e}"
    return argv or "the command is empty"


def _run(value: str, root: pathlib.Path) -> tuple[str, str, str]:
    argv = command(value)
    if isinstance(argv, str):
        return "Unknown", "Refused", argv
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}
    env["PYTHONPATH"] = str(root)  # as a test runner does: the project's root on the import path
    t = time.monotonic()
    try:
        # a fresh bytecode folder for each check: Python trusts a .pyc while the source's size and its mtime (whole
        # seconds) match, so a test changed to the same size within a second would run as it was (CI on 0.8.0). The
        # project's own folder gets no __pycache__ from onloop either.
        with tempfile.TemporaryDirectory(prefix="onloop-pyc-") as pyc:
            env["PYTHONPYCACHEPREFIX"] = pyc
            r = procs.run(
                argv,
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_S,
            )
    except FileNotFoundError:
        return "Unknown", "NotFound", f"{argv[0]} was not found"
    except Exception as e:  # noqa: BLE001 - a broken check is shown as broken, never as "not done"
        return "Unknown", "Broken", f"{type(e).__name__}: {e}"[:200]
    tail = " | ".join((r.stdout + r.stderr).strip().splitlines()[-3:])[:200]
    took = round(time.monotonic() - t, 1)
    if r.returncode == 0:  # its last lines too: the evidence a person opens ("Ran 8 tests | OK")
        return "True", "CommandSucceeded", f"exit 0 in {took} s" + (f": {tail}" if tail else "")
    return "False", "CommandFailed", f"exit {r.returncode} in {took} s: {tail}"


def observe(
    root: pathlib.Path, ledger: Any, milestone: dict[str, Any], checks: dict[str, str] | None = None
) -> Status:
    gen, newest = generation(root)
    now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    out = []
    for e in milestone["exit"]:
        kind, value = e["kind"], e["value"]
        if kind == "tests":
            status, reason, message = _run(value, root)
            ctype = "TestsPassing"
        elif kind == "check":
            ctype = "ChecksPassing"
            run = (checks or {}).get(value)
            if run is None:
                status, reason, message = (
                    "Unknown",
                    "NotConfigured",
                    f"no check named {value!r} in onloop.yaml",
                )
            else:
                status, reason, message = _run(run, root)
        elif kind == "file":
            ctype = "FilesPresent"
            ok = (root / value).exists()
            status, reason, message = ("True", "Found", value) if ok else ("False", "Missing", value)
        else:
            ctype = "ReviewApproved"
            status, reason, message = _review(ledger, value, milestone["id"], newest)
        out.append(
            {
                "type": ctype,
                "criterion": f"{kind}: {value}",
                "status": status,
                "reason": reason,
                "message": message,
                "observed_generation": gen,
                "last_observed": now,
            }
        )
    return Status(milestone["id"], gen, all(c["status"] == "True" for c in out), out)


def _review(ledger: Any, role: str, milestone: str, newest: float) -> tuple[str, str, str]:
    if ledger is None:
        return "Unknown", "NoLedger", ""
    rows = ledger.select(
        "SELECT ended_at FROM turns WHERE role = ? AND outcome = 'done' AND lower(ref) = lower(?) "
        "ORDER BY ended_at DESC LIMIT 1",
        (role, milestone),
    )
    if not rows:
        return "False", "NoApproval", f"no `outcome: done ref={milestone}` from {role} yet"
    at = rows[0]["ended_at"]
    approved = dt.datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    if approved >= newest:
        return "True", "Approved", f"{role} approved"  # when: the condition's own time, in the page's words
    return "False", "ApprovalStale", f"{role} approved, before the files last changed"


def vacuous(status: Status) -> list[str]:
    """The criteria already True when the milestone is sent: they prove nothing about its work."""
    return [c["criterion"] for c in status.conditions if c["status"] == "True"]
