"""Layer 2: every count a view shows, derived in one place (decision 0018, the overview plan's §12.4).

    has_tasks(ledger) -> bool                              the person's task list exists (schema 7 and later)
    your_tasks(ledger, now) -> list | None                 the person's open tasks in their one order, or None
    waiting_on_you(ledger, now, card_ids) -> dict          the one "waiting on you" count (finding #20)
    turns_per_role(reader, start, end) -> dict[str, int]   turns that ended in [start, end], per role
    timeline(ledger, start, end, now) -> dict              per lane, its four kinds of time and its tokens by step
    your_wait(ledger, start, end, now) -> dict             the person's wait: the one count, each item's age, and the
                                                           share of [start, end] in which anything waited on them
    merged(ledger, start, end) -> list                     the changes merged in [start, end): Home's Delivered
    hours_waited(ledger, start, end) -> float              each ask's open time in [start, end), summed, in hours
    tokens(ledger, start, end) -> dict[str, int]           tokens of the model requests in [start, end), per role
    waits(ledger, end) -> list                             why a role's due work is held back now (decision 0021)

Now, Flow, Activity and the map call these and count nothing on their own, so two views never disagree about the
same thing. `tests/test_agreement.py` holds every view to that on the demo ledger, the generic replay and, on 8793, the
real replay.
"""

from __future__ import annotations

import json
import re
from typing import Any


def has_tasks(ledger: Any) -> bool:
    return bool(ledger.select("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'human_tasks'"))


def your_tasks(ledger: Any, now_ts: str) -> list[dict[str, Any]] | None:
    """The person's open tasks, in the task list's one order (decision 0013); None on a ledger without the list."""
    if not has_tasks(ledger):
        return None
    from . import tasks

    return tasks.open_tasks(ledger, now_ts)


def waiting_on_you(
    ledger: Any, now_ts: str, card_ids: set[str] | frozenset[str] = frozenset()
) -> dict[str, Any]:
    """The one definition of "waiting on you" that every view counts (finding #20): the person's open tasks, the task
    list's system of record. `cards` are the given canvas cards that one of those tasks points at: fewer or more than
    the tasks, since one task (resume a paused role) can hold several cards, and an ask on a document is no card."""
    open_ = your_tasks(ledger, now_ts)
    if open_ is None:
        return {"count": 0, "task_ids": [], "cards": []}
    cards = sorted({t["ref"] for t in open_ if t.get("ref") in card_ids})
    return {"count": len(open_), "task_ids": [t["id"] for t in open_], "cards": cards}


def turns_per_role(reader: Any, start: str, end: str) -> dict[str, int]:
    """How many turns each role ended in [start, end]: Activity's lanes and the map's role counts."""
    rows = reader.select(
        "SELECT role, count(*) AS n FROM turns WHERE ended_at >= ? AND ended_at <= ? GROUP BY role",
        (start, end),
    )
    return {r["role"]: r["n"] for r in rows}


def timeline(ledger: Any, start: str, end: str, now: str | None = None) -> dict[str, Any]:
    """The replay's timeline (decision 0019): per lane, its segments and four kinds of time, its turns, and its tokens
    by recorded step and between steps. See timeline.py."""
    from . import timeline as tl

    return tl.build(ledger, start, end, now)


def your_wait(ledger: Any, start: str, end: str, now: str) -> dict[str, Any]:
    """The person's wait made visible (decision 0019, a7). `count` is `waiting_on_you`'s, the one count every view
    shows; `oldest_s` the longest any open item has waited; `share` the fraction of [start, end] (cut at now) in which
    at least one of the person's tasks was open; `by_role` the open items per role that asked."""
    from . import events as ev

    yours = waiting_on_you(ledger, now)
    out: dict[str, Any] = {
        "count": yours["count"],
        "oldest_s": None,
        "share": 0.0,
        "waited_s": 0.0,
        "by_role": {},
    }
    if not has_tasks(ledger):
        return out
    open_ = ledger.select(
        "SELECT id, author_role, opened_at FROM human_tasks WHERE id IN ({})".format(
            ",".join("?" * len(yours["task_ids"])) or "''"
        ),
        tuple(yours["task_ids"]),
    )
    ages = [(ev.parse_ts(now) - ev.parse_ts(r["opened_at"])).total_seconds() for r in open_]
    out["oldest_s"] = max(ages) if ages else None
    for r in open_:
        role = r["author_role"] or "unattributed"
        out["by_role"][role] = out["by_role"].get(role, 0) + 1
    hi = min(end, now)
    if hi <= start:
        return out
    spans = sorted(
        (max(r["opened_at"], start), min(r["resolved_at"] or hi, hi))
        for r in ledger.select(
            "SELECT opened_at, resolved_at FROM human_tasks WHERE opened_at < ? AND (resolved_at IS NULL OR resolved_at > ?)",
            (hi, start),
        )
    )
    covered, reach = 0.0, None
    for a, b in spans:
        if b <= a:
            continue
        if reach is None or a > reach:
            covered += _secs(a, b)
            reach = b
        elif b > reach:
            covered += _secs(reach, b)
            reach = b
    out["waited_s"] = round(covered, 3)
    out["share"] = round(covered / _secs(start, hi), 4)
    return out


def merged(ledger: Any, start: str, end: str) -> list[dict[str, Any]]:
    """The changes merged in [start, end): one row per change (`pr`, `t` its last merge, `title`), newest first. Home's
    Delivered, its sparkline and the lanes' flags count these; the map's merged stage reads the same events."""
    return ledger.select(
        "SELECT e.subject_ref AS pr, max(COALESCE(e.at, e.ts_system)) AS t, i.title FROM events e "
        "LEFT JOIN items i ON i.id = e.subject_ref WHERE e.kind = 'pr.merged' "
        "AND COALESCE(e.at, e.ts_system) >= ? AND COALESCE(e.at, e.ts_system) < ? "
        "GROUP BY e.subject_ref ORDER BY t DESC",
        (start, end),
    )


def hours_waited(ledger: Any, start: str, end: str) -> float:
    """How long the person's asks waited in [start, end), in hours: each ask's own open time inside the window, summed
    (two asks open for an hour are two hours). `your_wait`'s share is the union instead. Home's "Waited on you" and the
    agreement test read this one figure."""
    if not has_tasks(ledger) or end <= start:
        return 0.0
    rows = ledger.select(
        "SELECT opened_at, resolved_at FROM human_tasks WHERE opened_at < ? AND (resolved_at IS NULL OR resolved_at > ?)",
        (end, start),
    )
    total = sum(_secs(max(r["opened_at"], start), min(r["resolved_at"] or end, end)) for r in rows)
    return round(total / 3600, 3)


def tokens(ledger: Any, start: str, end: str) -> dict[str, int]:
    """Tokens of the model requests in [start, end), per role (the request's actor), from `cost.request` telemetry:
    input, output and cache creation, as the timeline counts them (cache reads apart, so not here)."""
    from . import timeline as tl

    out: dict[str, int] = {}
    for r in ledger.select(
        "SELECT actor, payload FROM events WHERE kind = 'cost.request' AND ts_system >= ? AND ts_system < ?",
        (start, end),
    ):
        p = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"] or "{}")
        role = r["actor"] or "(no role)"
        out[role] = out.get(role, 0) + tl.tokens_of(p)[0]
    # the carrier's runs send no telemetry; each run's result reports its own usage (`run.ended`). A role with no
    # telemetry in the window is counted from its runs, the same total (input, output, cache creation): never both
    # (the guided run: 12 turns, "0 tokens this week")
    runs: dict[str, int] = {}
    for r in ledger.select(
        "SELECT subject_ref, payload FROM events WHERE kind = 'run.ended' AND ts_system >= ? AND ts_system < ?",
        (start, end),
    ):
        p = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"] or "{}")
        u = p.get("usage") or {}
        role = (r["subject_ref"] or "").removeprefix("role:") or "(no role)"
        n = sum(u.get(k) if isinstance(u.get(k), int) else 0 for k in ("input", "output", "cache_creation"))
        if n:
            runs[role] = runs.get(role, 0) + n
    for role, n in runs.items():
        if role not in out:
            out[role] = n
    return out


# -- the map, zoom 0 (decision 0018; the overview plan's §12.2 and §12.3) ---------------------------------------------

# How long an agents' step may go without a move before it is red (Q12: days by default; Q17: a team that moves in
# hours sets hours in onloopd.yaml, `overview: stuck:`). A step that is the person's is never red: it waits on you.
DEFAULT_STUCK_S = {
    "given": 2 * 86400,  # a feedback item given, with nothing done on it yet
    "declared": 3 * 86400,  # a stage a team's export declares, unmoved for this long
    "checklist": 5 * 86400,  # a checklist item in progress, with no move
    "pr": 3 * 86400,  # an open change, with no push, check or review
    "wait": 86400,  # a wait on a role or a resource
}
_STUCK_S = dict(DEFAULT_STUCK_S)


def set_stuck(overrides: dict[str, int]) -> None:
    """onloopd sets the thresholds onloopd.yaml gives (`overview: stuck:`); a step not given keeps its default."""
    _STUCK_S.clear()
    _STUCK_S.update({**DEFAULT_STUCK_S, **overrides})


def stuck_thresholds() -> dict[str, int]:
    return dict(_STUCK_S)


COLOURS = ("red", "amber", "moving", "grey")  # worst first; a block is the worst of its children
SHAPES = {"red": "!", "amber": "◆", "moving": "▶", "grey": "□", "done": "■"}
LABELS = {"red": "jammed", "amber": "waits on you", "moving": "moving", "grey": "not started", "done": "done"}
CHANGE_STAGES = ("opened", "checks", "review")  # an open change's stages; merged ones have left the flow


def plain_title(slug: str) -> str:
    """A goal's id in plain words, when its source gives no title: "release-plan" reads "Release plan"."""
    words = slug.replace("_", " ").replace("-", " ").split()
    return " ".join(words).capitalize() if words else slug


def plain_age(age_s: float | None, lower_bound: bool = False) -> str:
    """ "3 days", "14 h", "1 h 38 min", "40 min"; with "≥ " in front when onloop cannot see when it began."""
    if age_s is None:
        return "an unknown time"
    if age_s < 3600:
        text = f"{max(1, int(age_s // 60))} min"
    elif age_s < 10 * 3600:
        h, m = int(age_s // 3600), int(age_s % 3600 // 60)
        text = f"{h} h {m} min" if m else f"{h} h"
    elif age_s < 86400:
        text = f"{int(age_s // 3600)} h"
    else:
        days = int(age_s // 86400)
        text = "1 day" if days == 1 else f"{days} days"
    return f"≥ {text}" if lower_bound else text


def coarse_age(age_s: float | None) -> str:
    """An age in the buckets the smart layer's facts use, so a text is rewritten when a bucket changes, not every hour:
    "under an hour", "hours", "over a day", "3 days"."""
    if age_s is None:
        return "an unknown time"
    if age_s < 3600:
        return "under an hour"
    if age_s < 86400:
        return "hours"
    if age_s < 2 * 86400:
        return "over a day"
    return f"{int(age_s // 86400)} days"


_AGE = re.compile(r"(?:≥ )?(?:\d+ h(?: \d+ min)?|\d+ min|\b1 day\b)")


def coarse_text(text: str | None) -> str | None:
    """A page sentence with each plain_age in it put in its bucket ("waited 5 h 20 min" → "waited hours")."""
    if text is None:
        return None
    return _AGE.sub(
        lambda m: (
            "under an hour"
            if m.group(0).endswith(" min") and " h" not in m.group(0)
            else "over a day"
            if m.group(0).endswith("1 day")
            else "hours"
        ),
        text,
    )


def ago(age_s: float | None) -> str:
    """When, relative and coarse, for a sentence on a page: "under an hour ago", "5 hours ago", "4 days ago"."""
    if age_s is None:
        return "at an unknown time"
    if age_s < 3600:
        return "under an hour ago"
    if age_s < 86400:
        h = int(age_s // 3600)
        return "1 hour ago" if h == 1 else f"{h} hours ago"
    d = int(age_s // 86400)
    return "1 day ago" if d == 1 else f"{d} days ago"


def _secs(a: str, b: str) -> float:
    from . import events as ev

    return max(0.0, (ev.parse_ts(b) - ev.parse_ts(a)).total_seconds())


def worst(colours: list[str]) -> str:
    """A block's colour: the worst of its children's, in the order red, amber, moving, grey. A block whose every
    child is done is done; a block with no children is not started."""
    live = [c for c in colours if c != "done"]
    if not live:
        return "done" if colours else "grey"
    return min(live, key=COLOURS.index)


IDLE_S = 7 * 86400  # an open change with no move this long is idle: parked or abandoned, not in the queue


def _live(leaves: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The leaves every count of stuck work reads: idle ones are set apart at every level (the lead's ruling on
    e320db4, mock-up v2). An idle change keeps its red, but it is not jammed: it is parked or abandoned."""
    return [lf for lf in leaves if not lf.get("idle")]


def colour_of(leaves: list[dict[str, Any]]) -> str:
    """A block's or a stage's colour: the worst of its live children; grey when all it holds is idle work."""
    live = _live(leaves)
    if leaves and not live:
        return "grey"
    return worst([lf["colour"] for lf in live])


def _has_table(ledger: Any, name: str) -> bool:
    return bool(ledger.select("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)))


def _leaf(lid: str, title: str, colour: str, **more: Any) -> dict[str, Any]:
    return {"id": lid, "title": title, "colour": colour, "shape": SHAPES[colour], **more}


def _reason(block_colour: str, leaves: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one line under a red or amber block: which live child, and why. The oldest such child is named; an idle
    one never is, however old."""
    if block_colour not in ("red", "amber"):
        return None
    pick = max(
        (lf for lf in _live(leaves) if lf["colour"] == block_colour),
        key=lambda lf: (lf.get("age_s") or 0, lf["id"]),
    )
    return {
        "child": pick["id"],
        "title": pick["title"],
        # the child by its title, unless the reason already names it (a change with no title: "approve pr#7")
        "text": f"{pick['who']}: {pick['why']}"
        if pick["id"] in pick["why"]
        else f"{pick['who']}: {pick['title']} — {pick['why']}",
        "lower_bound": bool(pick.get("lower_bound")),
    }


def _tally(leaves: list[dict[str, Any]]) -> dict[str, int]:
    live = _live(leaves)
    return {
        **{c: sum(1 for lf in live if lf["colour"] == c) for c in (*COLOURS, "done")},
        "idle": len(leaves) - len(live),
    }


def _tasks_by_ref(open_tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for t in open_tasks:
        for key in (t.get("ref"), t.get("goal")):
            if key and key not in out:
                out[key] = t
    return out


def wait_lower_bound(ledger: Any, w: dict[str, Any] | None) -> bool:
    """A wait's age is only a lower bound when onloop cannot see its start: the thing it waits on was never seen
    opening, and nothing about it is older than the wait (a team's export repeats an open wait with its old since)."""
    if not w:
        return False
    ref = w.get("ref") or w.get("item_id")
    if not ref:
        return False
    opened = ledger.select(
        "SELECT 1 FROM events WHERE subject_ref = ? AND kind IN ('pr.opened', 'item.opened') LIMIT 1", (ref,)
    )
    if opened:
        return False
    row = ledger.select(
        "SELECT min(COALESCE(at, ts_system)) AS t FROM events WHERE subject_ref = ? AND kind NOT LIKE 'wait.%'",
        (ref,),
    )
    first = row[0]["t"] if row else None
    return first is None or first >= w["since"]


MARKED = "marked yours by the team"
LABEL_MARKED = "marked yours"  # the block's short label; its tally line says by whom


def _yours(lf: dict[str, Any]) -> bool:
    """An amber leaf that is the person's own: one of their tasks, or a wait on them. Only these say "waits on you",
    so a block's words add up to no more than the header's count."""
    return lf["colour"] == "amber" and lf.get("who") == "you"


def _label(colour: str, leaves: list[dict[str, Any]]) -> str:
    if colour == "grey" and leaves and not [lf for lf in _live(leaves) if lf["colour"] != "done"]:
        if any(lf.get("idle") for lf in leaves):
            return "idle"  # all it holds that is open is parked or abandoned
    if colour == "grey" and any(lf["colour"] == "done" for lf in leaves):
        return "nothing moving"  # a grey block with done items is not "not started": the rest has not begun
    if colour == "amber" and not any(_yours(lf) for lf in leaves):
        return LABEL_MARKED
    return LABELS[colour]


def tally_text(leaves: list[dict[str, Any]]) -> str:
    """A block's children in words, worst first, without zeros: "3 jammed · 2 idle · 1 moving"."""
    idle = sum(1 for lf in leaves if lf.get("idle"))
    leaves = _live(leaves)
    red = sum(1 for lf in leaves if lf["colour"] == "red")
    you = sum(1 for lf in leaves if _yours(lf))
    marked = sum(1 for lf in leaves if lf["colour"] == "amber" and not _yours(lf))
    moving = sum(1 for lf in leaves if lf["colour"] == "moving")
    grey = sum(1 for lf in leaves if lf["colour"] == "grey")
    parts = []
    if red:
        parts.append(f"{red} jammed")
    if idle:
        parts.append(f"{idle} idle")
    if you:
        parts.append(f"{you} {'waits' if you == 1 else 'wait'} on you")
    if marked:
        parts.append(f"{marked} {MARKED}")
    if moving:
        parts.append(f"{moving} moving")
    if grey:
        parts.append(f"{grey} not started")
    return " · ".join(parts) or ("all done" if leaves else "nothing in it yet" if not idle else "")


def _block(bid: str, kind: str, title: str, leaves: list[dict[str, Any]], bar: dict, **more: Any) -> dict:
    colour = colour_of(leaves)
    return {
        "id": bid,
        "kind": kind,
        "title": title,
        "colour": colour,
        "shape": SHAPES[colour],
        # a grey block with done items is not "not started": the rest has not begun
        "label": _label(colour, leaves),
        "bar": bar,
        "tally": _tally(leaves),
        "tally_text": tally_text(leaves),
        "reason": _reason(colour, leaves),
        "leaves": leaves,
        **more,
    }


def _checklists(ledger: Any, now: str, mine: dict[str, Any], stuck: dict[str, int]) -> list[dict[str, Any]]:
    if not _has_table(ledger, "goals"):
        return []
    out = []
    for g in ledger.select("SELECT id, title FROM goals ORDER BY id"):
        items = ledger.select(
            "SELECT number, checked FROM goal_items WHERE goal_id = ? AND removed_at IS NULL ORDER BY number",
            (g["id"],),
        )
        den = ledger.select(
            "SELECT count, at FROM goal_denominators WHERE goal_id = ? ORDER BY at DESC LIMIT 1", (g["id"],)
        )
        leaves = []
        for it in items:
            key = f"{g['id']}/{it['number']}"
            title = f"item {it['number']}"
            if it["checked"]:
                leaves.append(_leaf(key, title, "done", stage="done"))
                continue
            task = mine.get(key)
            moved = ledger.select(
                "SELECT max(seen_at) AS t FROM links WHERE goal_id = ? AND goal_item = ? AND withdrawn_at IS NULL",
                (g["id"], it["number"]),
            )[0]["t"]
            if task:
                why = f"{task.get('effect') or task.get('title')}, {plain_age(task['age_s'])}"
                leaves.append(
                    _leaf(
                        key,
                        title,
                        "amber",
                        stage="in progress",
                        who="you",
                        why=why,
                        age_s=task["age_s"],
                        task_backed=True,
                    )
                )
            elif moved:
                age = _secs(moved, now)
                colour = "red" if age > stuck["checklist"] else "moving"
                why = f"no move for {plain_age(age)} on {title}"
                leaves.append(
                    _leaf(key, title, colour, stage="in progress", who="the team", why=why, age_s=age)
                )
            else:
                leaves.append(_leaf(key, title, "grey", stage="to do"))
        done = sum(1 for lf in leaves if lf["colour"] == "done")
        of = den[0]["count"] if den else len(items)
        bar = {
            "done": done,
            "of": of,
            "label": f"{done} of {of} items done",
            "as_of": den[0]["at"] if den else None,
        }
        out.append(_block(f"goal:{g['id']}", "checklist", g["title"] or plain_title(g["id"]), leaves, bar))
    return out


def _day(ts: str) -> str:
    from . import events as ev

    d = ev.parse_ts(ts)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _batches(ledger: Any, now: str, mine: dict[str, Any], stuck: dict[str, int]) -> list[dict[str, Any]]:
    if not _has_table(ledger, "feedback"):
        return []
    import json

    out = []
    for b in ledger.select("SELECT * FROM feedback_batches ORDER BY given_at, id"):
        stages = json.loads(b["stages"]) if b["stages"] else None
        team_batch = b["origin_ref"].split(":", 1)[-1]
        leaves = []
        for f in ledger.select("SELECT * FROM feedback WHERE batch_id = ? ORDER BY position", (b["id"],)):
            title = f["title"] or f"item {f['position']}"
            task = mine.get(f"feedback:{f['id']}")
            past_last = stages is not None and (f["declared_stage_index"] or 0) >= len(stages)
            if f["resolution"] == "accepted" or (f["declared_by"] and past_last):
                leaves.append(_leaf(f["id"], title, "done", stage="accepted"))
                continue
            if f["declared_by"]:
                first = ledger.select(
                    "SELECT min(at) AS t FROM events WHERE kind = 'feedback.item.reported' AND subject_ref = ?",
                    (f"feedback:{team_batch}/{f['origin_ref']}",),
                )[0]["t"]
                lower = first is not None and f["declared_since"] == first
                age = _secs(f["declared_since"], now)
                stage = f["declared_stage"]
                if f["declared_waits_on"] == "human":
                    # the person's step as the team declares it: amber, but not one of the person's tasks, so it
                    # never says "waits on you" with a number the header does not count (the lead's fix 2)
                    who = "you" if task else MARKED
                    colour, why = "amber", f"at '{stage}' for {plain_age(age, lower)}"
                elif age > stuck["declared"]:
                    colour, who, why = "red", "the team", f"no move for {plain_age(age, lower)} at '{stage}'"
                else:
                    colour, who, why = "moving", "the team", f"at '{stage}' for {plain_age(age, lower)}"
                leaves.append(
                    _leaf(
                        f["id"],
                        title,
                        colour,
                        stage=stage,
                        who=who,
                        why=why,
                        age_s=age,
                        lower_bound=lower,
                        reported_by_team=True,
                        task_backed=bool(task),
                    )
                )
                continue
            age = _secs(b["given_at"], now)
            if task:
                why = f"{task.get('effect') or task.get('title')}, {plain_age(task['age_s'])}"
                leaves.append(
                    _leaf(
                        f["id"],
                        title,
                        "amber",
                        stage="given",
                        who="you",
                        why=why,
                        age_s=task["age_s"],
                        task_backed=True,
                    )
                )
            elif age > stuck["given"]:
                why = f"no move for {plain_age(age)} since it was given"
                leaves.append(_leaf(f["id"], title, "red", stage="given", who="the team", why=why, age_s=age))
            else:
                leaves.append(_leaf(f["id"], title, "grey", stage="given", age_s=age))
        done = sum(1 for lf in leaves if lf["colour"] == "done")
        who = b["given_by"] or "the person"
        title = (
            b["title"] or f"Feedback from {'you' if who == 'human' else 'the ' + who}, {_day(b['given_at'])}"
        )
        bar = {"done": done, "of": len(leaves), "label": f"{done} of {len(leaves)} accepted"}
        reported = any(lf.get("reported_by_team") for lf in leaves)
        out.append(_block(f"batch:{b['id']}", "feedback", title, leaves, bar, reported_by_team=reported))
    return out


def _changes(ledger: Any, now: str, mine: dict[str, Any], stuck: dict[str, int]) -> dict[str, Any]:
    """Changes in flight: every open pull request, and every one a wait names that onloop never saw opening."""
    from . import verdicts  # a review's kind is the verdicts helper's to name

    have = {
        r["kind"]
        for r in ledger.select(
            "SELECT DISTINCT kind FROM events WHERE kind IN ('check.completed', ?)", (verdicts.KIND,)
        )
    }
    reported = {"opened": True, "checks": "check.completed" in have, "review": verdicts.KIND in have}
    prs = {
        i["id"]: i
        for i in ledger.select(
            "SELECT id, title, updated_at, owner_role FROM items WHERE id LIKE 'pr#%' AND state <> 'done'"
        )
    }
    waits = [w for w in ledger.waits() if (w.get("ref") or w.get("item_id") or "").startswith("pr#")]
    for w in waits:
        ref = w.get("ref") or w["item_id"]
        prs.setdefault(ref, {"id": ref, "title": None, "updated_at": w["since"], "owner_role": None})
    leaves = []
    for ref, pr in sorted(prs.items()):
        ev_ = ledger.select(
            "SELECT max(COALESCE(at, ts_system)) AS t, sum(kind = 'check.completed') AS checks, "
            "sum(kind = ?) AS reviews FROM events WHERE subject_ref = ?",
            (verdicts.KIND, ref),
        )[0]
        stage = "review" if ev_["reviews"] else "checks" if ev_["checks"] else "opened"
        title = pr["title"] or f"change {ref}"
        task = mine.get(ref)
        on_you = sorted(
            (w for w in waits if (w.get("ref") or w["item_id"]) == ref and w["on_kind"] == "human"),
            key=lambda x: x["since"],
        )
        on_other = sorted(
            (w for w in waits if (w.get("ref") or w["item_id"]) == ref and w["on_kind"] != "human"),
            key=lambda x: x["since"],
        )
        if task or on_you:
            w = on_you[0] if on_you else None
            lower = wait_lower_bound(ledger, w)
            age = _secs(w["since"], now) if w else task["age_s"]
            what = (task or {}).get("effect") or f"answer on {ref}"
            leaves.append(
                _leaf(
                    ref,
                    title,
                    "amber",
                    stage=stage,
                    who="you",
                    why=f"{what}, {plain_age(age, lower)}",
                    age_s=age,
                    lower_bound=lower,
                    task_backed=bool(task),
                )
            )
        elif on_other:
            w = on_other[0]
            lower = wait_lower_bound(ledger, w)
            age = _secs(w["since"], now)
            colour = "red" if age > stuck["wait"] else "moving"
            why = f"holding it for {plain_age(age, lower)}"
            leaves.append(
                _leaf(
                    ref,
                    title,
                    colour,
                    stage=stage,
                    who=holder_name(w["on_ref"]),
                    why=why,
                    age_s=age,
                    lower_bound=lower,
                )
            )
        else:
            age = _secs(ev_["t"] or pr["updated_at"] or now, now)
            colour = "red" if age > stuck["pr"] else "moving"
            why = f"no move on {ref} for {plain_age(age)}"
            leaves.append(
                _leaf(ref, title, colour, stage=stage, who=opener(pr.get("owner_role")), why=why, age_s=age)
            )
    for lf in leaves:  # an opened change with no move for a week is idle; the person's own task never is
        if lf["stage"] == "opened" and lf.get("who") != "you" and (lf.get("age_s") or 0) >= IDLE_S:
            lf["idle"] = True
    stages = []
    for s in CHANGE_STAGES:
        here = [lf for lf in leaves if lf["stage"] == s]
        stages.append(
            {
                "stage": s,
                "reported": reported[s],
                "count": len(here) if reported[s] else None,  # "not reported", never zero (Q24)
                "colour": colour_of(here) if reported[s] and here else None,
            }
        )
    bar = {"done": None, "of": len(leaves), "label": f"{len(leaves)} open"}
    return _block("changes", "changes", "Changes in flight", leaves, bar, stages=stages)


TEAM = "the team"


def holder_name(ref: str | None) -> str:
    """The one name of a holder on every view. A team's export says `team`, or nothing, for work its team holds as a
    whole; both read "the team" to a person, so both are one holder (the lead's finding on bebf0b9: "team" and "the
    team" were two rows of the grid)."""
    return TEAM if not ref or ref in ("team", TEAM) else ref


def opener(role: str | None) -> str:
    """Who holds a change that waits on nobody: the role that opened it, as a team's export says (contract 1.2's `by`).
    "The team" only when the export does not say, or says `team`; never a role made up."""
    if holder_name(role) == TEAM:
        return TEAM
    if role == "human":
        return "you (opened it)"
    return role


def _waits_by_holder(ledger: Any, now: str, open_tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ranked bars, oldest first: the one place a holder is named. The person's row counts their open tasks, the
    one count every view shows; another holder's row counts the waits on it."""
    rows: dict[str, dict[str, Any]] = {}
    waits = {w["id"]: w for w in ledger.waits()}
    if open_tasks:
        ids = [t["id"] for t in open_tasks]
        marks = ",".join("?" * len(ids))
        wait_of = {
            r["id"]: r["wait_id"]
            for r in ledger.select(f"SELECT id, wait_id FROM human_tasks WHERE id IN ({marks})", ids)
        }
        oldest = max(open_tasks, key=lambda t: (t["age_s"], t["id"]))
        w = waits.get(wait_of.get(oldest["id"]) or "")
        rows["you"] = {
            "holder": "you",
            "kind": "human",
            "count": len(open_tasks),
            "oldest_s": _secs(w["since"], now) if w else oldest["age_s"],
            "lower_bound": wait_lower_bound(ledger, w),
            "oldest_ref": oldest.get("ref"),
            "oldest_text": oldest.get("effect") or oldest.get("headline") or oldest.get("title"),
        }
    for w in waits.values():
        if w["on_kind"] == "human":
            continue
        age = _secs(w["since"], now)
        name = holder_name(w["on_ref"])
        row = rows.setdefault(
            name,
            {"holder": name, "kind": w["on_kind"], "count": 0, "oldest_s": -1.0, "lower_bound": False},
        )
        row["count"] += 1
        if age > row["oldest_s"]:
            row.update(
                oldest_s=age,
                lower_bound=wait_lower_bound(ledger, w),
                oldest_ref=w.get("ref") or w.get("item_id"),
                oldest_text=f"{w.get('ref') or w.get('item_id')} waits on it"
                if (w.get("ref") or w.get("item_id"))
                else w["reason"].replace("_", " "),
            )
    out = sorted(rows.values(), key=lambda r: (-r["oldest_s"], r["holder"]))
    for r in out:
        r["age_text"] = plain_age(r["oldest_s"], r["lower_bound"])
        r["note"] = "began before the first export" if r["lower_bound"] else None
    return out


def _team_quiet(ledger: Any, now: str, hours: int = 24) -> dict[str, Any] | None:
    """Q17, "team quiet at most": the longest stretch in the data's last day when no role had a turn running or
    ending. An item's own "no move" is its reason line, never this. So the answer
    ("nothing has stalled for more than 2 h") never depends on a threshold. It ends at the data's end (a replay's
    last export), as Activity does, and a stretch still going at the end counts."""
    from . import events as ev

    as_of = data_as_of(ledger)
    end = min(now, as_of) if as_of else now
    start = ev.shift_ts(end, -hours * 3600)
    rows = ledger.select(
        "SELECT COALESCE(started_at, ended_at) AS s, ended_at AS e FROM turns WHERE ended_at >= ? AND ended_at <= ? "
        "ORDER BY s",
        (start, end),
    )
    if not rows:
        return None
    # before the first turn there is no data, which is not a pause: the window's start counts only when a turn ended
    # before it
    before = ledger.select("SELECT max(ended_at) AS t FROM turns WHERE ended_at < ?", (start,))[0]["t"]
    lead_in = before is not None and rows[0]["s"] > start
    best = {"from": start, "to": rows[0]["s"] if lead_in else start}
    reach = max(start, rows[0]["e"])
    for r in rows[1:]:
        if r["s"] > reach and _secs(reach, r["s"]) > _secs(best["from"], best["to"]):
            best = {"from": reach, "to": r["s"]}
        reach = max(reach, r["e"])
    if _secs(reach, end) > _secs(best["from"], best["to"]):
        best = {"from": reach, "to": end}
    seconds = _secs(best["from"], best["to"])
    roles = len(
        {
            r["role"]
            for r in ledger.select(
                "SELECT DISTINCT role FROM turns WHERE ended_at >= ? AND ended_at <= ?", (start, end)
            )
        }
    )
    return {
        "seconds": seconds,
        "from": best["from"],
        "to": best["to"],
        "ongoing": best["to"] == end,
        "text": plain_age(seconds),
        "as_of": end,
        "team_activity": {"turns": len(rows), "roles": roles, "hours": hours},
    }


def data_as_of(ledger: Any) -> str | None:
    """The latest export time among the replayed events, when this ledger holds a team's daily snapshots; else None."""
    row = ledger.select(
        "SELECT max(json_extract(payload, '$.imported.exporttime')) AS t FROM events WHERE source = 'import'"
    )
    return row[0]["t"] if row and row[0]["t"] else None


_data_as_of = data_as_of


def zoom0(ledger: Any, now: str, stuck: dict[str, int] | None = None) -> dict[str, Any]:
    """The map's top level: the signals, a block per goal grouped by origin (never by role), and the waits."""
    stuck = {**_STUCK_S, **(stuck or {})}
    open_tasks = your_tasks(ledger, now) or []
    mine = _tasks_by_ref(open_tasks)
    blocks = [
        *_checklists(ledger, now, mine, stuck),
        *_batches(ledger, now, mine, stuck),
        _changes(ledger, now, mine, stuck),
    ]
    leaves = [lf for b in blocks for lf in b["leaves"]]
    return {
        "now": now,
        "level": 0,
        "path": [],
        "data_as_of": _data_as_of(ledger),  # a replay's last export time; None on a live ledger
        "signals": {
            "waiting_on_you": waiting_on_you(ledger, now)["count"],
            "stuck": sum(1 for lf in _live(leaves) if lf["colour"] == "red"),
            "idle": sum(1 for lf in leaves if lf.get("idle")),
            "team_quiet": _team_quiet(ledger, now),
        },
        "blocks": blocks,
        "waits": _waits_by_holder(ledger, now, open_tasks),
        "thresholds_s": stuck,
        "legend": [{"colour": c, "shape": SHAPES[c], "label": LABELS[c]} for c in (*COLOURS, "done")],
    }


# -- the map, zoom 1 and zoom 2 (decision 0018; the overview plan's §12.2) ---------------------------------------------

CHECKLIST_STAGES = ("to do", "in progress", "done")
FEEDBACK_STAGES = ("given", "researched", "specified", "spec accepted", "built", "shown", "accepted")
MERGED_WINDOW_S = 7 * 86400  # zoom 1's "merged" stage: the changes merged in the data's last week
FAILED = ("failure", "timed_out", "cancelled", "action_required", "startup_failure")


class MapPathError(LookupError):
    """A map path that names no block or stage: the sentence says which."""


def check_summary(ledger: Any, pr: str) -> dict[str, Any] | None:
    """A change's checks, by the lead's ruling: skipped runs are counted, never named; a name appears only for a check
    that failed or is still running, exactly as recorded (a skipped run's name can be an unexpanded `${{ … }}`). The
    latest run of each check counts."""
    rows = ledger.select(
        "SELECT payload, COALESCE(at, ts_system) AS t FROM events WHERE kind = 'check.completed' AND subject_ref = ? "
        "ORDER BY t",
        (pr,),
    )
    if not rows:
        return None
    import json

    latest: dict[str, str | None] = {}
    for r in rows:
        p = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
        latest[str(p.get("name"))] = p.get("conclusion")
    passed = sum(1 for c in latest.values() if c in ("success", "neutral"))
    skipped = sum(1 for c in latest.values() if c == "skipped")
    failed = sorted(n for n, c in latest.items() if c in FAILED)
    running = sorted(n for n, c in latest.items() if not c)
    parts = []
    if failed:  # named, exactly as recorded
        parts.append(f"{len(failed)} failed ({', '.join(failed)})")
    if running:
        parts.append(f"{len(running)} running ({', '.join(running)})")
    if passed:
        parts.append(f"{passed} passed")
    if skipped:
        parts.append(f"{skipped} skipped")
    return {
        "passed": passed,
        "skipped": skipped,
        "failed": failed,
        "running": running,
        "text": "checks: " + (" · ".join(parts) or "none finished"),
    }


def _stage_entry(name: str, leaves: list[dict[str, Any]], reported: bool = True) -> dict[str, Any]:
    if not reported:
        return {
            "stage": name,
            "reported": False,
            "count": None,
            "colour": None,
            "shape": None,
            "label": None,
            "tally_text": "not reported by this team's export",
            "reason": None,
            "oldest": None,
            "leaves": [],
        }
    colour = colour_of(leaves) if leaves else None
    oldest = max(leaves, key=lambda lf: (lf.get("age_s") or 0, lf["id"])) if leaves else None
    return {
        "stage": name,
        "reported": True,
        "count": len(leaves),
        "colour": colour,
        "shape": SHAPES[colour] if colour else None,
        "label": _label(colour, leaves) if colour else "empty",
        "tally_text": tally_text(leaves) if leaves else "empty",
        "reason": _reason(colour, leaves) if colour else None,
        "oldest": {
            "id": oldest["id"],
            "age_s": oldest.get("age_s"),
            "age_text": plain_age(oldest.get("age_s"), bool(oldest.get("lower_bound"))),
            "lower_bound": bool(oldest.get("lower_bound")),
        }
        if oldest and oldest.get("age_s") is not None
        else None,
        "leaves": leaves,
    }


def _merged(ledger: Any, now: str) -> list[dict[str, Any]]:
    from . import events as ev

    since = ev.shift_ts(_data_as_of(ledger) or now, -MERGED_WINDOW_S)
    rows = ledger.select(
        "SELECT e.subject_ref AS pr, max(COALESCE(e.at, e.ts_system)) AS t, i.title FROM events e "
        "LEFT JOIN items i ON i.id = e.subject_ref WHERE e.kind = 'pr.merged' AND COALESCE(e.at, e.ts_system) >= ? "
        "GROUP BY e.subject_ref ORDER BY t DESC",
        (since,),
    )
    return [
        _leaf(r["pr"], r["title"] or f"change {r['pr']}", "done", stage="merged", age_s=_secs(r["t"], now))
        for r in rows
    ]


def _find_block(z: dict[str, Any], block_id: str) -> dict[str, Any]:
    b = next((b for b in z["blocks"] if b["id"] == block_id), None)
    if b is None:
        raise MapPathError(f"no goal {block_id!r} on the map")
    return b


def stages_of(ledger: Any, now: str, b: dict[str, Any]) -> list[dict[str, Any]]:
    import json

    leaves = b["leaves"]
    if b["kind"] == "checklist":
        return [_stage_entry(n, [lf for lf in leaves if lf.get("stage") == n]) for n in CHECKLIST_STAGES]
    if b["kind"] == "changes":
        rep = {s["stage"]: s["reported"] for s in b.get("stages") or []}
        for lf in leaves:
            if lf["id"].startswith("pr#"):
                lf["checks"] = check_summary(ledger, lf["id"])
        out = [
            _stage_entry(n, [lf for lf in leaves if lf.get("stage") == n], rep.get(n, True))
            for n in CHANGE_STAGES
        ]
        return [*out, _stage_entry("merged", _merged(ledger, now))]
    batch = ledger.select("SELECT stages FROM feedback_batches WHERE id = ?", (b["id"].split(":", 1)[1],))
    team = json.loads(batch[0]["stages"]) if batch and batch[0]["stages"] else None
    names = [*team, "accepted"] if team else list(FEEDBACK_STAGES)
    out = [_stage_entry(n, [lf for lf in leaves if lf.get("stage") == n]) for n in names]
    known = set(names)
    other = [lf for lf in leaves if lf.get("stage") not in known]
    if other:  # a stage the team declared outside its own list is shown, never dropped
        out.append(_stage_entry("other", other))
    return out


def zoom1(ledger: Any, now: str, block_id: str, stuck: dict[str, int] | None = None) -> dict[str, Any]:
    """One goal's stages, in order: each with its count, colour, oldest item and, when red or amber, why."""
    z = zoom0(ledger, now, stuck)
    b = _find_block(z, block_id)
    stages = stages_of(ledger, now, b)
    return {
        "now": now,
        "level": 1,
        "path": [block_id],
        "data_as_of": z["data_as_of"],
        "signals": z["signals"],
        "block": {k: v for k, v in b.items() if k != "leaves"},
        "stages": stages,
        "thresholds_s": z["thresholds_s"],
        "legend": z["legend"],
    }


def _holder(lf: dict[str, Any]) -> tuple[str, str]:
    who = lf.get("who")
    if who == "you":
        return "you", "you"
    if who == MARKED:
        return MARKED, "marked"  # the same words as zoom 0 and 1: one phrase, one meaning
    if holder_name(who) == TEAM:
        return TEAM, "team"
    return who, "role"


def _link(block: dict[str, Any], lf: dict[str, Any]) -> dict[str, str]:
    if lf.get("task_backed") or lf.get("who") == "you":
        return {"kind": "your task", "view": "now", "ref": lf["id"]}
    if lf["id"].startswith("pr#"):
        return {"kind": "the change", "view": "audit", "ref": lf["id"]}
    if block["kind"] == "checklist":
        return {"kind": "the goal's history", "view": "audit", "ref": block["id"]}
    return {"kind": "the item's history", "view": "audit", "ref": lf["id"]}


ITEM_ORDER = (*COLOURS, "done")  # red, amber, moving, grey, then done

# -- the stage x role grid (mock-up v2): who holds what, across all of a goal's stages at once ------------------------

IDLE = "idle"


def _first_in_window(ledger: Any, kind: str, start: str, end: str) -> int:
    """How many changes reached a stage inside [start, end]: their first event of `kind` falls in it."""
    return ledger.select(
        "SELECT count(*) AS n FROM (SELECT subject_ref, min(COALESCE(at, ts_system)) AS t FROM events "
        "WHERE kind = ? AND subject_ref LIKE 'pr#%' GROUP BY subject_ref) WHERE t >= ? AND t <= ?",
        (kind, start, end),
    )[0]["n"]


def _item(lf: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": lf["id"],
        "title": lf.get("title"),
        "colour": lf["colour"],
        "idle": bool(lf.get("idle")),
        "shape": SHAPES.get(lf["colour"], ""),
        "why": lf.get("why"),
        "age_s": lf.get("age_s"),
        "lower_bound": bool(lf.get("lower_bound")),
        "age_text": plain_age(lf.get("age_s"), bool(lf.get("lower_bound")))
        if lf.get("age_s") is not None
        else None,
    }


def grid(ledger: Any, now: str, block: dict[str, Any], stages: list[dict[str, Any]]) -> dict[str, Any]:
    """A goal's open work as one table: a column per stage, a row per holder, each cell its count and worst colour.
    For changes, Opened is split: a change with no move for IDLE_S is idle (its own column, first), the rest wait in
    the queue; Merged counts the window's merges by the role that opened each. Each column says how many changes
    reached it in the window. Every count is the same leaves zoom 1 counts, so the two always agree."""
    from . import events as ev
    from . import verdicts

    changes = block["kind"] == "changes"
    end = _data_as_of(ledger) or now
    start = ev.shift_ts(end, -MERGED_WINDOW_S)
    names = [s["stage"] for s in stages]
    cols = ([IDLE] if changes else []) + names
    rows: dict[str, dict[str, Any]] = {}

    def put(holder: str, kind: str, col: str, lf: dict[str, Any]) -> None:
        r = rows.setdefault(holder, {"holder": holder, "kind": kind, "cells": {}})
        r["cells"].setdefault(col, []).append(_item(lf))

    for st in stages:
        for lf in st["leaves"]:
            if changes and st["stage"] == "merged":
                continue  # by the opener, below
            col = st["stage"]
            if lf.get("idle"):
                col = IDLE  # _changes marks it: opened, no move for IDLE_S, and never the person's own task
            put(*_holder(lf), col, lf)
    if changes:
        merged = next((s for s in stages if s["stage"] == "merged"), None)
        refs = [lf["id"] for lf in (merged or {}).get("leaves", [])]
        owners = (
            {
                r["id"]: r["owner_role"]
                for r in ledger.select(
                    f"SELECT id, owner_role FROM items WHERE id IN ({','.join('?' * len(refs))})", tuple(refs)
                )
            }
            if refs
            else {}
        )
        for lf in (merged or {}).get("leaves", []):
            put(*_holder({**lf, "who": opener(owners.get(lf["id"]))}), "merged", lf)
    out_rows = []
    for r in rows.values():
        cells = {}
        for col, items in r["cells"].items():
            items.sort(
                key=lambda i: (
                    bool(i.get("idle")),
                    ITEM_ORDER.index(i["colour"]),
                    -(i.get("age_s") or 0),
                    i["id"],
                )
            )
            colour = colour_of(items)
            cells[col] = {"count": len(items), "colour": colour, "shape": SHAPES[colour], "items": items}
        live_red = sum(
            1
            for c, v in cells.items()
            if c not in (IDLE, "merged")
            for i in v["items"]
            if i["colour"] == "red"
        )
        idle = cells.get(IDLE, {}).get("count", 0)
        open_n = sum(v["count"] for c, v in cells.items() if c != "merged")
        out_rows.append({**r, "cells": cells, "live_red": live_red, "idle": idle, "open": open_n})
    # The row holding the item the block's reason line names comes first, so the glance (zoom 0) and the grid point
    # at the same holder; then worst first: the most live jammed work, then the most idle, the most open, the name.
    named = (block.get("reason") or {}).get("child")

    def leads(r: dict[str, Any]) -> bool:
        return any(
            i["id"] == named for c, v in r["cells"].items() if c not in (IDLE, "merged") for i in v["items"]
        )

    out_rows.sort(key=lambda r: (not leads(r), -r["live_red"], -r["idle"], -r["open"], r["holder"]))
    stage_by = {s["stage"]: s for s in stages}
    columns = []
    for c in cols:
        here = [r["cells"][c] for r in out_rows if c in r["cells"]]
        n = sum(x["count"] for x in here)
        reported = True if c == IDLE else stage_by[c]["reported"]
        flow = None
        if changes and c in ("opened", "checks", "review"):
            kind = {"opened": "pr.opened", "checks": "check.completed", "review": verdicts.KIND}[c]
            flow = _first_in_window(ledger, kind, start, end) if reported else None
        elif changes and c == "merged":
            flow = n
        red = sum(1 for x in here for i in x["items"] if i["colour"] == "red")
        columns.append(
            {"stage": c, "reported": reported, "count": n if reported else None, "red": red, "flow": flow}
        )
    live = [c for c in columns if c["stage"] not in (IDLE, "merged", "done", "accepted")]
    jam = max(live, key=lambda c: c["red"], default=None)
    declared = (
        [r["id"] for r in ledger.select("SELECT id FROM roles ORDER BY id")]
        if _has_table(ledger, "roles")
        else []
    )
    held = {r["holder"] for r in out_rows}
    return {
        "columns": columns,
        "rows": out_rows,
        "idle_after_s": IDLE_S if changes else None,
        "window": {"from": start, "to": end} if changes else None,
        "bottleneck": jam["stage"] if jam and jam["red"] else None,
        "roles_with_nothing": [r for r in declared if r not in held],
    }


def where_held(ledger: Any, now: str, holder: str) -> dict[str, Any] | None:
    """The map's cell that holds `holder` (a resource such as merge-check, a role, or "you"): the first goal and stage
    whose zoom 2 has a row for it, as {"path": [goal, stage], "who": holder}. Now's constraint links here (decision 0019,
    section 4: Flow's trace moves to the map). None when no stage holds it."""
    for b in zoom0(ledger, now)["blocks"]:
        try:
            z1 = zoom1(ledger, now, b["id"])
        except MapPathError:
            continue
        for st in z1["stages"]:
            if not st.get("leaves"):
                continue
            z2 = zoom2(ledger, now, b["id"], st["stage"])
            if any(h["holder"] == holder for h in z2["holders"]):
                return {"path": [b["id"], st["stage"]], "who": holder}
    return None


def item_detail(ledger: Any, now: str, item_id: str) -> dict[str, Any] | None:
    """What Flow's card panel showed, for the map's zoom 2 (decision 0019, section 4): the item's owner, its source
    link, its default and expiry, what it waits on (and why, and for how long), and the command to copy when one moves
    it. None for an id that is no item (a team's imported leaf)."""
    rows = ledger.select("SELECT id, owner_role, ref, detail FROM items WHERE id = ?", (item_id,))
    if not rows:
        return None
    r = rows[0]
    d = r["detail"] if isinstance(r["detail"], dict) else json.loads(r["detail"] or "{}")
    waits = [
        {
            "on": "you" if w["on_kind"] == "human" else w["on_ref"],
            "reason": w["reason"],
            "age_s": _secs(w["since"], now) if w["since"] else None,
        }
        for w in ledger.select(
            "SELECT on_kind, on_ref, reason, since FROM waits WHERE cleared_at IS NULL AND (item_id = ? OR waiter = ?) "
            "ORDER BY since",
            (item_id, item_id),
        )
    ]
    commands = []
    if any(w["reason"] == "missing_evidence" for w in waits):
        commands.append(f"onloop item evidence {item_id} <ref>")
    if any(w["reason"] == "paused_by_human" for w in waits) and r["owner_role"]:
        commands.append(f"onloop role resume {r['owner_role']}")
    ref = r["ref"] if isinstance(r["ref"], str) and r["ref"].startswith(("http://", "https://")) else None
    return {
        "owner_role": r["owner_role"],
        "url": ref,
        "default": d.get("default"),
        "expires": d.get("expires"),
        "waits": waits,
        "commands": commands,
    }


def zoom2(
    ledger: Any, now: str, block_id: str, stage: str, stuck: dict[str, int] | None = None
) -> dict[str, Any]:
    """Who holds each item in one stage: the person, the team or a role, with what it waits on and since when."""
    z1 = zoom1(ledger, now, block_id, stuck)
    st = next((s for s in z1["stages"] if s["stage"] == stage), None)
    if st is None:
        raise MapPathError(f"no stage {stage!r} in {z1['block']['title']}")
    groups: dict[str, dict[str, Any]] = {}
    for lf in st["leaves"]:
        name, kind = _holder(lf)
        g = groups.setdefault(name, {"holder": name, "kind": kind, "items": []})
        g["items"].append(
            {
                **lf,
                "age_text": plain_age(lf.get("age_s"), bool(lf.get("lower_bound")))
                if lf.get("age_s") is not None
                else None,
                "link": _link(z1["block"], lf),
                "detail": item_detail(ledger, now, lf["id"]),
            }
        )
    holders = []
    for g in groups.values():
        # live work first, worst then oldest, so the item a reason line names leads its holder; idle work after it
        g["items"].sort(
            key=lambda i: (
                bool(i.get("idle")),
                ITEM_ORDER.index(i["colour"]),
                -(i.get("age_s") or 0),
                i["id"],
            )
        )
        colour = colour_of(g["items"])
        holders.append(
            {
                **g,
                "count": len(g["items"]),
                "colour": colour,
                "shape": SHAPES[colour],
                "tally_text": tally_text(g["items"]),
                "oldest_s": max((i.get("age_s") or 0) for i in g["items"]),
            }
        )
    holders.sort(key=lambda h: (([*COLOURS, "done"]).index(h["colour"]), -h["oldest_s"], h["holder"]))
    return {
        "now": now,
        "level": 2,
        "path": [block_id, stage],
        "data_as_of": z1["data_as_of"],
        "signals": z1["signals"],
        "block": z1["block"],
        "stage": {k: v for k, v in st.items() if k != "leaves"},
        "holders": holders,
        "grid": grid(ledger, now, z1["block"], z1["stages"]),
        "thresholds_s": z1["thresholds_s"],
        "legend": z1["legend"],
    }


def map_level(ledger: Any, now: str, path: list[str], stuck: dict[str, int] | None = None) -> dict[str, Any]:
    """GET /api/map?path=<goal>/<stage>: one level per call."""
    if not path:
        return zoom0(ledger, now, stuck)
    if len(path) == 1:
        return zoom1(ledger, now, path[0], stuck)
    if len(path) == 2:
        return zoom2(ledger, now, path[0], path[1], stuck)
    raise MapPathError("zoom 3 (a role's turns) and zoom 4 (a turn's tool calls) come with the tool events")


# -- why a role's due work is held back (0.8.0, decision 0021) -----------------------------------------------------

_PER_HOUR = re.compile(r"of (\d+) runs in the last hour")
_PER_DAY = re.compile(r"of (\d+) runs in the last day")
_CAP = re.compile(r"of (\d+) runs since")


def _runs(n: str) -> str:
    return f"{n} run{'' if n == '1' else 's'}"


def held_words(kind: str | None, reason: str, role: str = "the role") -> str:
    """A waiting reason as a plain sentence for the person: what it means, and what they can do, if anything. The
    time it lifts, when known, is the page's to add in local time; the carrier's own words stay in `detail`."""
    if kind == "usage_throttle" and "(all projects)" in reason:
        return "your Claude plan is near its limit, so every driven project runs half as often; it goes on by itself"
    if kind == "global_budget":
        if reason.startswith("global run cap"):
            n = re.search(r"the cap of (\d+) run", reason)
            cap = f"the run cap of {n.group(1)}" if n else "the run cap you set"
            return f"work is paused: {cap} across your projects is reached; raise it to go on"
        if "its share" in reason:
            return "this project has used its share of the plan for this hour, while another waits; it goes on by itself"
        return "the plan's budget across your projects is used for now; it goes on by itself"
    if kind == "usage_throttle":
        n = _PER_HOUR.search(reason)
        return (
            f"your Claude plan is near its limit, {_runs(n.group(1))} an hour"
            if n
            else ("your Claude plan is near its limit, so it runs half as often")
        )
    if kind == "budget":
        if (n := _PER_HOUR.search(reason)) is not None:
            return f"it has used its {_runs(n.group(1))} for this hour; it goes on by itself"
        if (n := _PER_DAY.search(reason)) is not None:
            return f"it has used its {_runs(n.group(1))} for today; it goes on by itself"
        if "across roles" in reason:
            return "the team has used its run time for today; it goes on by itself"
        return "it has used its run time for today; it goes on by itself"
    if kind == "run_cap":
        n = _CAP.search(reason)
        cap = f" of {_runs(n.group(1))}" if n else ""
        return f"the run cap{cap} you set is reached; `onloop carrier start` lets it go on"
    return {
        "not_logged_in": "Claude is signed out on this computer; sign in to Claude Code once and it goes on",
        "listing": "onloop can't see Claude's sessions just now; it tries again by itself",
        "held_elsewhere": "its session is open in another window; close it there and it goes on",
        "lease": "another onloop is already delivering to it",
        "kill_switch": "the stop switch is on; `onloop carrier start` lets it go on",
        "carrier_off": "onloop is not sending messages yet; `onloop carrier start` turns it on",
        "carrier_paused": "onloop paused sending; `onloop carrier start` lets it go on",
        "not_opted_in": "it has not opted in to messages from onloop",
        "role_paused": f"you paused it; `onloop role resume {role}` lets it go on",
        "not_driven": "this project is not driven; its work waits until you drive it again",
    }.get(kind or "", reason)


_HALVED = re.compile(r"^usage warning: runs halved until \d\d:\d\d UTC; ")


def held_detail(reason: str) -> str:
    """The carrier's reason for the page's tooltip, without a clock time of its own (the page gives `until` in the
    person's time)."""
    if _HALVED.match(reason):
        return "the Claude plan reported a usage warning, so its runs an hour are halved; " + _HALVED.sub(
            "", reason
        )
    return reason


def waits(ledger: Any, end: str) -> list[dict[str, Any]]:
    """Each role whose due work the carrier holds back as of `end`, and why: its last `role.waiting` when that has a
    reason and a delivery to it is still due. A wait is never silent, and a stale one is never shown."""
    if not ledger.select("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deliveries'"):
        return []
    last: dict[str, dict[str, Any]] = {}
    for r in ledger.select(
        "SELECT payload, ts_system FROM events WHERE kind = 'role.waiting' AND ts_system <= ? ORDER BY seq",
        (end,),
    ):
        p = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
        last[p["role"]] = {**p, "since": r["ts_system"]}
    out = []
    for role, p in sorted(last.items()):
        if not p.get("reason"):
            continue
        due = ledger.select(
            "SELECT count(*) AS n FROM deliveries WHERE to_role = ? AND kind IS NOT NULL AND state = 'created'",
            (role,),
        )[0]["n"]
        if not due:
            continue
        out.append(
            {
                "role": role,
                "kind": p.get("kind"),
                "reason": p["reason"],
                "words": held_words(p.get("kind"), p["reason"], role),
                "detail": held_detail(p["reason"]),
                "until": p.get("until"),
                "since": p["since"],
                "due": due,
            }
        )
    return out
