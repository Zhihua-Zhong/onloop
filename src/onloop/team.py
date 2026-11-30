"""The team: roles from templates, and their Claude Code sessions (0.8.0, decision 0022): the wizard's Team step.

    TEMPLATES                                   builder, reviewer, tester, writer: charter, tools, opt-in, pattern
    configure(folder, picks) -> None            onloop.yaml's roles (responsibility, template) and .onloop/onloopd.yaml's
                                                carrier block (each role's tools, opt-in, budget: drive)
    create_sessions(folder, picks, ...) -> {}   one headless call per role: a new session told its charter (~4 s each,
                                                spike S2); `role.session_created` for each

A role is a real Claude Code session that onloop carries (decision 0010), never an in-process agent. No role ever gets
a shell (the carrier refuses one). Sessions are created on the subscription, with no API key, no window, no MCP
servers and only the project's own settings.
"""

from __future__ import annotations

import pathlib
import shutil
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import yaml

from . import fsutil, yamledit
from . import project as proj

OUTCOME = """End every turn with an outcome line, the last line of your final message, on its own, not in a code block:
  outcome: handoff owner=<role> ref=<milestone>   when another role now owns the work
  outcome: done ref=<milestone>                    when the milestone is finished from your side
  outcome: blocked owner=human ref=<milestone> effect=<what changes when the person answers>   when only the person can
You have no shell: you cannot run commands. onloop runs the milestone's checks itself."""

TEMPLATES: dict[str, dict[str, Any]] = {
    "builder": {
        "responsibility": "builds what each milestone asks, with tests",
        "temperament": "careful and direct; small changes, each with its tests",
        "tools": ["Read", "Grep", "Glob", "Edit", "Write"],
        "opt_in": ["message", "event", "corrective"],
        "charter": "You are the builder. You implement what the milestone asks with the file tools, in this folder "
        "only, and add or update tests for what you change. When your change is ready, hand it to the reviewer; when "
        "the reviewer hands it back with a reason, fix what they asked and hand it back.",
    },
    "reviewer": {
        "responsibility": "reviews each change against its milestone",
        "temperament": "exacting and fair; names the one or two things that matter",
        "tools": ["Read", "Grep", "Glob"],
        "opt_in": ["message", "event"],
        "charter": "You are the reviewer. When a milestone is handed to you, read the change and check it against the "
        "milestone: is the behaviour right, are the edge cases handled, are there tests. You do not edit files. If it "
        "is right, finish the milestone; if not, hand it back with one or two concrete reasons.",
    },
    "tester": {
        "responsibility": "writes the tests a milestone needs first",
        "temperament": "sceptical; a test that cannot fail proves nothing",
        "tools": ["Read", "Grep", "Glob", "Edit", "Write"],
        "opt_in": ["message", "event"],
        "charter": "You are the tester. Before the builder starts a milestone, write the tests that show it is done, "
        "so they fail now and pass when the work is right. Then hand the milestone to the builder.",
    },
    "writer": {
        "responsibility": "keeps the README and the docs true to the code",
        "temperament": "plain and brief; writes for the person who reads it next",
        "tools": ["Read", "Grep", "Glob", "Edit", "Write"],
        "opt_in": ["message", "event"],
        "charter": "You are the writer. Keep the README and the docs true to what the code does: what it is, how to run "
        "it, what changed. You touch documentation only.",
    },
}

Runner = Callable[[list[str], str, dict[str, str], str, float], tuple[int, str, str]]


def charter(role: str, template: str, project_name: str) -> str:
    t = TEMPLATES[template]
    return (
        f"This session is the role `{role}` of the project {project_name!r}, driven by onloop.\n\n"
        f"{t['charter']}\n\nYour temperament: {t['temperament']}.\n\n{OUTCOME}\n\nReply with the single word OK."
    )


def configure(folder: pathlib.Path, picks: dict[str, str], sessions: dict[str, str] | None = None) -> None:
    """Write the team into onloop.yaml (responsibility, template) and .onloop/onloopd.yaml (the carrier's roles).
    `picks` maps a role's name to its template. Only the changed keys change; comments stay."""
    for template in picks.values():
        if template not in TEMPLATES:
            raise ValueError(f"no template {template!r}; the templates are {', '.join(TEMPLATES)}")
    path = folder / proj.FILE
    text = path.read_text(encoding="utf-8")
    for role, template in picks.items():
        text = yamledit.edit(text, ["roles", role, "responsibility"], TEMPLATES[template]["responsibility"])
        text = yamledit.edit(text, ["roles", role, "template"], template)
    fsutil.write_atomic(path, text, newline="\n")
    dpath = folder / ".onloop" / "onloopd.yaml"
    dpath.parent.mkdir(parents=True, exist_ok=True)
    dtext = (
        dpath.read_text(encoding="utf-8")
        if dpath.exists()
        else "# onloopd.yaml: how onloopd drives this project\n"
    )
    dtext = yamledit.edit(dtext, ["carrier", "budget"], "drive")
    for role, template in picks.items():
        t = TEMPLATES[template]
        spec: dict[str, Any] = {
            "cwd": folder.resolve().as_posix(),
            "tools": list(t["tools"]),
            "opt_in": list(t["opt_in"]),
        }
        current = ((yaml.safe_load(dtext) or {}).get("carrier") or {}).get("roles", {}).get(role) or {}
        sid = (sessions or {}).get(role) or current.get("session_id")
        if not sid:
            continue  # the carrier needs a session: a role is carried only once its session exists
        dtext = yamledit.edit(dtext, ["carrier", "roles", role], {"session_id": sid, **spec})
    fsutil.write_atomic(dpath, dtext, newline="\n")


def create_sessions(
    folder: pathlib.Path,
    picks: dict[str, str],
    ledger: Any,
    run: Runner | None = None,
    claude: str | Sequence[str] = "claude",
) -> dict[str, dict[str, Any]]:
    """One new session per role, told its charter. Logs `role.session_created`; writes each session id."""
    from . import brief

    prefix = [claude] if isinstance(claude, str) else list(claude)
    prefix[0] = shutil.which(prefix[0]) or prefix[0]
    name = proj.load(folder).name
    out: dict[str, dict[str, Any]] = {}
    for role, template in picks.items():
        sid = str(uuid.uuid4())
        argv = [
            *prefix,
            "-p",
            "--session-id",
            sid,
            "--setting-sources",
            "project",
            "--tools",
            "",
            "--strict-mcp-config",
        ]
        started = time.monotonic()
        try:
            code, stdout, stderr = (run or brief._run)(
                argv, charter(role, template, name), brief._env(), str(folder), 240
            )
        except Exception as e:  # noqa: BLE001 - reported per role, never fatal to the others
            code, stdout, stderr = 1, "", f"{type(e).__name__}: {e}"
        s = round(time.monotonic() - started, 1)
        ok = code == 0
        out[role] = {
            "session_id": sid if ok else None,
            "ok": ok,
            "s": s,
            "error": None if ok else (stderr or stdout)[:200],
        }
        if ok:
            ledger.append(
                {
                    "id": f"role.session_created:{role}:{sid}",
                    "source": "carrier",
                    "kind": "role.session_created",
                    "subject_ref": f"role:{role}",
                    "actor": "onloopd",
                    "payload": {"role": role, "template": template, "session_id": sid, "s": s},
                }
            )
    configure(folder, picks, {r: v["session_id"] for r, v in out.items() if v["ok"]})
    return out
