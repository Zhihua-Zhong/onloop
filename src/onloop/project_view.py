"""GET /api/project (0.8.0, decision 0022): a project's Home, outcome first. How far from the goal, what is in the way,
and the first-project checklist. Reads the ledger and onloop.yaml only; runs nothing (the loop observes, this reads
what it logged).

    build(ledger, folder, now, driven) -> dict
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from . import derive
from . import events as ev
from . import project as proj
from . import roadmap as rm
from .tasks import headline

CHECKLIST = [
    {
        "key": "created",
        "title": "Create or import a project",
        "do": "Pick a folder, or start from the demo template.",
        "see": "onloop says what it found first: the language, the test command, CI and git.",
        "alone": "With Claude Desktop alone you describe the project again in each chat.",
    },
    {
        "key": "team",
        "title": "Pick the team",
        "do": "Choose the roles; onloop creates a Claude Code session for each.",
        "see": "Each role with what it is responsible for, ready to take work.",
        "alone": "With Claude Desktop alone one agent plays every part in one chat.",
    },
    {
        "key": "roadmap",
        "title": "Set the goal and accept the roadmap",
        "do": "Write the goal in one sentence, edit the proposed milestones, accept them.",
        "see": "Milestones with checks onloop runs itself, and a range for how long it may take.",
        "alone": "With Claude Desktop alone the plan lives in a chat, and done is the agent's word.",
    },
    {
        "key": "handoff",
        "title": "See the first hand-off",
        "do": "Nothing: onloop sends the first milestone to its owner.",
        "see": "The owner hands its change to the reviewer, with no message from you.",
        "alone": "With Claude Desktop alone you carry each step to the next yourself.",
    },
    {
        "key": "closed",
        "title": "The first milestone closes on evidence",
        "do": "Answer a decision if one comes; otherwise wait.",
        "see": "onloop runs the checks itself and closes the milestone only when they pass.",
        "alone": "With Claude Desktop alone you check the work yourself, or take its word.",
    },
]


VERBS = {
    "Edit": "editing",
    "MultiEdit": "editing",
    "Write": "writing",
    "NotebookEdit": "editing",
    "Read": "reading",
    "Grep": "searching for",
    "Glob": "looking for",
}
ACTIVITY_FRESH_S = 1800  # a step line older than this is not "now"


def activity(folder: pathlib.Path, now: str) -> dict[str, Any] | None:
    """What a role is doing on its milestone right now, from the carrier's last tool call (carrier/loop.py's
    activity.json): "editing todo.py", with when. None when there is none, or it is older than half an hour."""
    try:
        a = json.loads((folder / ".onloop" / "activity.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        age = (ev.parse_ts(now) - ev.parse_ts(a["at"])).total_seconds()
    except (KeyError, ValueError, ev.EventError):
        return None
    if age > ACTIVITY_FRESH_S:
        return None
    target = a.get("target")
    if target:
        try:
            target = pathlib.Path(target).resolve().relative_to(folder.resolve()).as_posix()
        except (ValueError, OSError):
            target = pathlib.Path(target).name or target
    verb = VERBS.get(a.get("tool", ""), f"using {a.get('tool', 'a tool')}")
    return {
        "role": a.get("role"),
        "words": f"{verb} {target}" if target else verb,
        "at": a["at"],
        "age_s": age,
    }


def _actuals(roadmap: list[dict[str, Any]], events: dict[str, Any], closed: set[str]) -> list[dict[str, Any]]:
    """How long each closed milestone took, from its first send to its close, against the plan's estimate: the basis
    of a remaining-time estimate once there is one (progress UIs and CI learn from observed durations)."""
    out = []
    for m in roadmap:
        if m["id"] not in closed or not (m.get("estimate") or {}).get("m"):
            continue
        evs = events.get(m["id"], [])
        sent = next((e["at"] for k, e in evs if k == "milestone.sent"), None)
        done = next((e["at"] for k, e in reversed(evs) if k == "milestone.closed"), None)
        if sent and done:
            took = max(0.0, (ev.parse_ts(done) - ev.parse_ts(sent)).total_seconds() / 3600)
            out.append({"id": m["id"], "took_h": round(took, 3), "planned_h": float(m["estimate"]["m"])})
    return out


def _left(path: Any, actuals: list[dict[str, Any]]) -> dict[str, Any]:
    """The time left on the longest chain: the plan's range while nothing has closed; once milestones have, the plan
    scaled by how long they really took, and says so (the guided run: "11.8-17.5 h left" after m1 took minutes)."""
    out = {"low": path.low_h, "high": path.high_h, "expected": path.expected_h, "basis": "plan", "from": []}
    planned = sum(a["planned_h"] for a in actuals)
    if actuals and planned > 0:
        ratio = sum(a["took_h"] for a in actuals) / planned
        out.update(
            expected=round(path.expected_h * ratio, 3),
            low=round(path.low_h * ratio, 3),
            high=round(path.high_h * ratio, 3),
            basis="actuals",
            ratio=round(ratio, 3),
            **{"from": actuals},
        )
    return out


def run_hint(folder: pathlib.Path, p: Any) -> str | None:
    """How to run what the project makes, where onloop can tell (Vercel's preview, for a local folder): onloop.yaml's
    own `run:` first, else what the folder shows (a package.json script, Django's manage.py, a Flask app.py, an
    index.html). None when it cannot tell: no guess is shown."""
    given = (getattr(p, "raw", None) or {}).get("run")
    if isinstance(given, str) and given.strip():
        return given.strip()
    pkg = folder / "package.json"
    if pkg.exists():
        try:
            scripts = json.loads(pkg.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, ValueError):
            scripts = {}
        for name in ("dev", "start"):
            if name in scripts:
                return f"npm run {name}" if name != "start" else "npm start"
    if (folder / "manage.py").exists():
        return "python manage.py runserver, then open http://127.0.0.1:8000"  # scan:allow
    app = folder / "app.py"
    try:
        if app.exists() and "Flask" in app.read_text(encoding="utf-8", errors="replace"):
            return "python app.py, then open http://127.0.0.1:5000"  # scan:allow
    except OSError:
        pass
    if (folder / "index.html").exists():
        return "open index.html in your browser"
    return None


def _at_close(evs: list[tuple[str, dict[str, Any]]]) -> dict[str, Any] | None:
    """The observation a milestone closed on. The loop logs the close, then the observation that made it (drive.py),
    so: the first observation after its last close that says closed; else the last closed one before it."""
    closes = [i for i, (k, _) in enumerate(evs) if k == "milestone.closed"]
    if not closes:
        return None
    i = closes[-1]
    for k, e in evs[i + 1 :]:
        if k in ("milestone.reopened", "milestone.sent"):
            break
        if k == "milestone.observed" and e.get("closed"):
            return e
    return next((e for k, e in reversed(evs[:i]) if k == "milestone.observed" and e.get("closed")), None)


def trees(evs: list[tuple[str, dict[str, Any]]]) -> tuple[str, str] | None:
    """The trees a closed milestone's change runs between: its first send since it last closed or reopened, and its
    last close."""
    start = end = None
    for k, e in evs:
        if k == "milestone.reopened":
            start = None
        elif k == "milestone.sent" and start is None:
            start = e.get("tree")
        elif k == "milestone.closed":
            end = e.get("tree")
    return (start, end) if start and end else None


def _change(folder: pathlib.Path, evs: list[tuple[str, dict[str, Any]]]) -> dict[str, Any] | None:
    from . import snapshot

    t = trees(evs)
    if t is None:
        return None
    c = snapshot.change(folder, *t)
    return {"files": c["files"]} if c else None


def _verdict_turn(ledger: Any, c: dict[str, Any], mid: str) -> str | None:
    """A review's turn: the reviewer's `done` naming this milestone, for the link to it on the Timeline."""
    if not c.get("criterion", "").startswith("review: "):
        return None
    role = c["criterion"][len("review: ") :]
    r = ledger.select(
        "SELECT id FROM turns WHERE role = ? AND outcome = 'done' AND lower(ref) = lower(?) ORDER BY ended_at DESC LIMIT 1",
        (role, mid),
    )
    return r[0]["id"] if r else None


def _p(row: dict[str, Any]) -> dict[str, Any]:
    return row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])


def _first(ledger: Any, sql: str, args: tuple = ()) -> str | None:
    rows = ledger.select(sql, args)
    return rows[0]["at"] if rows and rows[0]["at"] else None


def checklist(ledger: Any, roles: list[str]) -> list[dict[str, Any]]:
    created = {
        r["role"]: r["at"]
        for r in ledger.select(
            "SELECT json_extract(payload, '$.role') AS role, min(ts_system) AS at FROM events "
            "WHERE kind = 'role.session_created' GROUP BY role"
        )
    }
    team_at = max(created.values()) if roles and all(r in created for r in roles) else None
    done = {
        "created": _first(ledger, "SELECT min(ts_system) AS at FROM events WHERE kind = 'project.created'"),
        "roadmap": _first(ledger, "SELECT min(ts_system) AS at FROM events WHERE kind = 'roadmap.accepted'"),
        "team": team_at,
        "handoff": _first(ledger, "SELECT min(ended_at) AS at FROM turns WHERE outcome = 'handoff'"),
        "closed": _first(ledger, "SELECT min(ts_system) AS at FROM events WHERE kind = 'milestone.closed'"),
    }
    out = [{**step, "done_at": done[step["key"]]} for step in CHECKLIST]
    nxt = next((s for s in out if not s["done_at"]), None)
    for s in out:
        s["next"] = s is nxt
    return out


def build(ledger: Any, folder: pathlib.Path, now: str, driven: bool = True) -> dict[str, Any]:
    try:
        p = proj.load(folder)
        problem = None
    except proj.ProjectError as e:
        p, problem = None, str(e)
    if p is None:
        return {"now": now, "folder": str(folder), "problem": problem, "driven": driven}
    events: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for r in ledger.select(
        "SELECT kind, COALESCE(at, ts_system) AS ts_system, payload FROM events WHERE kind LIKE 'milestone.%' ORDER BY seq"
    ):
        events.setdefault(_p(r)["milestone"], []).append((r["kind"], {**_p(r), "at": r["ts_system"]}))
    accepted = bool(ledger.select("SELECT 1 FROM events WHERE kind = 'roadmap.accepted' LIMIT 1"))
    closed = {
        m
        for m, evs in events.items()
        if [k for k, _ in evs if k in ("milestone.closed", "milestone.reopened")][-1:] == ["milestone.closed"]
    }
    blocked_refs: dict[str, list[dict[str, Any]]] = {}
    if derive.has_tasks(ledger):
        for t in ledger.select(
            "SELECT id, title, effect, ref, author_role, opened_at FROM human_tasks WHERE resolved_at IS NULL AND ref IS NOT NULL"
        ):
            row = dict(t)
            row["title"] = headline(row)  # plain words, never a raw outcome line
            row.pop("effect")
            blocked_refs.setdefault(t["ref"].lower(), []).append(row)
    open_deliveries = (
        {
            r["to_role"]
            for r in ledger.select(
                "SELECT DISTINCT to_role FROM deliveries WHERE state IN ('created', 'claimed', 'delivered', 'processing')"
            )
        }
        if ledger.select("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deliveries'")
        else set()
    )
    milestones = []
    in_the_way: list[dict[str, Any]] = []
    now_line = activity(folder, now)
    for mid in rm.order(p.roadmap):
        m = next(x for x in p.roadmap if x["id"] == mid)
        evs = events.get(mid, [])
        observed = next((e for k, e in reversed(evs) if k == "milestone.observed"), None)
        sent = [e for k, e in evs if k == "milestone.sent"]
        waits_on_you = blocked_refs.get(mid.lower(), [])
        deps_open = [d for d in m.get("depends_on") or [] if d not in closed]
        if mid in closed:
            state = "closed"
        elif waits_on_you:
            state = "waits_on_you"
        elif observed and observed.get("vacuous") and not sent:
            state = "vacuous"
        elif sent and m.get("owner") in open_deliveries:
            state = "in_flight"
        elif sent:
            state = "checking"  # its owner finished a turn; the criteria are not all met yet
        elif deps_open:
            state = "after"
        else:
            state = "ready" if accepted else "planned"
        false = (
            [c for c in (observed or {}).get("conditions", []) if c["status"] != "True"] if observed else []
        )
        shown = (_at_close(evs) or observed) if state == "closed" else observed
        milestones.append(
            {
                "id": mid,
                "title": m["title"],
                "owner": m.get("owner"),
                "state": state,
                "depends_on": m.get("depends_on") or [],
                "exit": m["exit"],
                "estimate": m.get("estimate"),
                "sends": len(sent),
                "closed_at": next((e["at"] for k, e in reversed(evs) if k == "milestone.closed"), None)
                if state == "closed"
                else None,
                "false": [
                    {"criterion": c["criterion"], "reason": c["reason"], "message": c["message"]}
                    for c in false
                ],
                # what its owner is doing on it now, from the run's last tool call: CI's live step line
                "now": (
                    now_line
                    if state == "in_flight" and now_line and now_line.get("role") == m.get("owner")
                    else None
                ),
                # what it produced: the files changed from its send to its close (snapshot.py), for "Show the change"
                "change": _change(folder, evs) if state == "closed" else None,
                # what onloop last observed, each check as it ran: what "closed on evidence" rests on
                "evidence": {
                    "at": shown["at"],
                    # a closed milestone's evidence is what it closed on, as a commit's checks are that commit's;
                    # work after it is a quiet note, never a red fail (the guided run's m1)
                    "as_closed": state == "closed",
                    "changed_since": state == "closed" and shown is not observed,
                    "checks": [
                        {
                            "criterion": c["criterion"],
                            "status": c["status"],
                            "reason": c["reason"],
                            "message": c["message"],
                            "at": c.get("last_observed") or shown["at"],
                            "turn": _verdict_turn(ledger, c, mid),
                        }
                        for c in shown.get("conditions", [])
                    ],
                }
                if shown
                else None,
                "decisions": [
                    {"id": t["id"], "title": t["title"], "from": t["author_role"]} for t in waits_on_you
                ],
            }
        )
        if state == "waits_on_you":
            in_the_way += [
                {"kind": "decision", "milestone": mid, "id": t["id"], "title": t["title"]}
                for t in waits_on_you
            ]
        elif state == "vacuous":
            in_the_way.append(
                {
                    "kind": "vacuous",
                    "milestone": mid,
                    "title": f"{mid}'s checks already pass before any work: edit them",
                }
            )
        elif state == "checking" and false:
            in_the_way.append(
                {
                    "kind": "check",
                    "milestone": mid,
                    "title": f"{mid}: {false[0]['criterion']} {false[0]['reason']}",
                }
            )
    path = rm.critical_path(p.roadmap, closed)
    actuals = _actuals(p.roadmap, events, closed)
    held = derive.waits(ledger, now)
    if not driven and accepted:  # decision 0022: a project not driven says so, as a wait of its own kind
        owners = sorted({m["owner"] for m in milestones if m["state"] == "ready" and m["owner"]})
        held += [
            {
                "role": owner,
                "kind": "not_driven",
                "reason": "not_driven: another project is the driven one",
                "words": "this project is not driven; its work waits until you drive it again",
                "detail": "onloopd drives one project at a time; another one is driven now",
                "until": None,
                "since": now,
                "due": 0,
            }
            for owner in owners
            if owner not in {h["role"] for h in held}
        ]
    return {
        "now": now,
        "folder": str(folder),
        "run_hint": run_hint(folder, p),
        "name": p.name,
        "goal": p.goal,
        "driven": driven,
        "accepted": accepted,
        "progress": {
            "closed": len(closed & {m["id"] for m in p.roadmap}),
            "total": len(p.roadmap),
            "left_h": _left(path, actuals) if path else None,
            "critical": path.ids if path else [],
        },
        "milestones": milestones,
        "in_the_way": in_the_way,
        "roles": [
            {"name": n, "responsibility": s.get("responsibility"), "template": s.get("template")}
            for n, s in p.roles.items()
        ],
        "checklist": checklist(ledger, list(p.roles)),
        "held": held,
    }
