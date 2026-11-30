"""The human task list, read and written (decision 0013): one order, the cards, the digest, and the writes.

    check_ask(fields, now) -> ask                    an ask's fields checked as the outcome line checks them, with
                                                     `days` turned into `cost_from` (decision 0012); raises AskError
    order_key(task, now) / ordered(tasks, now)       the one order every view uses
    card(task, now) -> dict                          what a view shows for a task, days computed now
    open_tasks(ledger, now) -> [card]                every task not resolved, in order
    digest(ledger, since, now) -> dict               added, resolved (and resolved without you), returned, since
    handle(ledger, rest, body)                       onloopd's write route /tasks/<ask|resolve|keep|visit|withdraw|tidy|merge|unmerge|keep_apart>

The order (decision 0013): weight bands (critical, supporting, unweighted, skippable, then incomplete); in a band, a
cost of delay with a date first, by the days left (a date passed is 0, "costing now"), then a cost not known, then
none; then the oldest; then the id. Days are always computed from `cost_from` when read: no count is stored.

Every write is evidence, not authority (decision 0011): a resolution a person marks is "local user, not verified",
and a task that stands for an approval at the merge gate resolves only on the code host's approval.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from . import disposition, localday
from . import events as ev

BANDS = ("critical", "supporting", "unweighted", "skippable", "incomplete")
RESOLUTIONS_BY_PERSON = ("done", "declined")
RESOLUTIONS = ("done", "declined", "superseded", "expired")
TIDY_NOTE = "format rule, no effect stated"  # the reason a tidied ask carries (0.7.0)
NOTE_CAP = 500
MISSING = {"no_effect": "what it changes", "no_holds": "what waits on it"}  # an incomplete ask, in words
_ROLE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
_TASK = re.compile(r"^t-[0-9a-f]{6,32}$")
_REF = re.compile(r"^[^\s\"]{1,200}$")


class AskError(ValueError):
    pass


class Refused(Exception):
    """A write the route refuses: (HTTP status, one sentence). onloopd turns it into its own refusal."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# -- asking ----------------------------------------------------------------------------------------------------------


def check_ask(fields: Mapping[str, Any], now: str) -> dict[str, Any]:
    """The ask as the ledger keeps it. The same rules as the outcome line's keys, and the same dating."""
    keys = {k: str(v) for k, v in fields.items() if v is not None and v != ""}
    unknown = sorted(set(keys) - set(disposition.ASK_KEYS))
    if unknown:
        raise AskError(f"an ask takes no {', '.join(unknown)}")
    bad = disposition._check_ask(keys, "")
    if bad:
        raise AskError(bad.reason)
    got = disposition.Outcome(
        "blocked", owner="human", ref="x", **{k: keys.get(k) for k in disposition.ASK_KEYS}
    )
    return disposition.frozen_ask(got, now) or {}  # one conversion for the line and for `onloop ask`


def ask_event(
    *, author_role: str, ref: str | None, ask: Mapping[str, Any], title: str | None, source: str
) -> dict[str, Any]:
    if not _ROLE.match(author_role or ""):
        raise AskError("author_role must be a role name")
    if ref is not None and not _REF.match(ref):
        raise AskError("ref has no spaces or quotes, at most 200 characters")
    eid = f"{source}-{uuid.uuid4().hex}"
    from .overlay.human_tasks import task_id

    tid = task_id("cli" if source == "cli" else source, eid)
    return {
        "id": eid,
        "source": source,
        "kind": "task.opened",
        "subject_ref": f"task:{tid}",
        "actor": author_role,
        "payload": {
            "id": tid,
            "origin": "cli",
            "origin_ref": eid,
            "author_role": author_role,
            "ref": ref,
            "ask": dict(ask),
            "title": title,
        },
    }


def resolve_event(
    task: Mapping[str, Any],
    resolution: str,
    *,
    by: str,
    channel: str,
    note: str | None = None,
    answer: str | None = None,
) -> dict[str, Any]:
    if resolution not in RESOLUTIONS and not (resolution == "dismissed" and note == TIDY_NOTE):
        raise AskError(f"a resolution is one of {', '.join(RESOLUTIONS)}")
    options = _list(task.get("options"))
    if answer is not None:
        if resolution != "done":
            raise AskError("an answer comes with done")
        if answer not in options:
            raise AskError(f"the answer is one of the ask's options: {' | '.join(options) or 'it has none'}")
    if task.get("stage") == "resolved":
        raise AskError(f"task {task['id']} is already resolved ({task.get('resolution')})")
    if task.get("origin") == "gate" and resolution == "done":
        raise AskError("an approval at the merge gate is done only when the code host shows the approval")
    if note is not None and len(note) > NOTE_CAP:
        raise AskError(f"a note is at most {NOTE_CAP} characters")
    evidence = f"human:{channel}" if by == "human" else f"{channel}:{by}"
    return _event(
        channel,
        "task.resolved",
        task["id"],
        {
            "id": task["id"],
            "resolution": resolution,
            "evidence": evidence,
            "by": by,
            "note": note,
            "answer": answer,
            "verified": False,
            "superseded_by": f"{channel}:{by}" if resolution == "superseded" else None,
        },
    )


def withdraw_event(task: Mapping[str, Any], *, channel: str, ledger: Any) -> dict[str, Any]:
    """The person takes back their answer before it reached the role that asked (0.7.0 plan, section 2, Undo)."""
    if task.get("stage") != "resolved" or task.get("resolved_by") != "human":
        raise AskError(f"task {task['id']} has no answer of yours to withdraw")
    if task.get("delivered_at"):
        raise AskError(
            f"your answer reached {task.get('author_role') or 'the asker'} at {task['delivered_at']}; "
            "a change of mind is a new answer"
        )
    if task.get("subject_key") and ledger.select(
        "SELECT 1 FROM human_tasks WHERE stage <> 'resolved' AND subject_key = ?", (task["subject_key"],)
    ):
        raise AskError("a newer ask on the same subject is open: answer that one")
    return _event(channel, "task.unresolved", task["id"], {"id": task["id"], "by": "human"})


def merge_event(ledger: Any, keep: Any, merge: Any, *, channel: str) -> dict[str, Any]:
    """The person confirms that two open decisions are one (0.7.0 plan, section 4.3: proposed, never done by itself):
    `merge` closes as superseded by `keep`, and its asks are counted in `keep`."""
    a, b = get(ledger, str(keep or "")), get(ledger, str(merge or ""))
    if a is None or b is None or a["id"] == b["id"]:
        raise AskError("merge names two decisions: keep and merge")
    if a["stage"] == "resolved" or b["stage"] == "resolved":
        raise AskError("both decisions must be open to merge them")
    return _event(
        channel, "task.merged", b["id"], {"id": b["id"], "keep": a["id"], "merge": b["id"], "by": "human"}
    )


def merge_of(ledger: Any, tid: str) -> dict[str, Any] | None:
    """The merge that closed `tid`, while it can be undone: {keep, merge_event}, or None."""
    t = get(ledger, tid)
    ev_ = str((t or {}).get("evidence") or "")
    if (
        not t
        or t["stage"] != "resolved"
        or t["resolution"] != "superseded"
        or not ev_.startswith("human:merge:")
    ):
        return None
    keep = str(t.get("superseded_by") or "").removeprefix("task:")
    k = get(ledger, keep)
    if k is None or k["stage"] == "resolved":
        return None  # the decision it went into is answered: the merge stands
    return {"keep": keep, "merge_event": ev_.removeprefix("human:merge:")}


def unmerge_event(ledger: Any, tid: Any, *, channel: str) -> dict[str, Any]:
    """Undo a merge, from the toast or from Decisions · Done, until the decision it went into is answered."""
    m = merge_of(ledger, str(tid or ""))
    if m is None:
        raise AskError(
            "no merge to undo: either it was never merged, or the decision it went into is answered"
        )
    return _event(channel, "task.unmerged", str(tid), {"id": str(tid), **m, "by": "human"})


def keep_apart_event(ledger: Any, a: Any, b: Any, apart: Any, *, channel: str) -> dict[str, Any]:
    """The person says two decisions the smart layer proposed to merge are not one: the proposal stops, in every
    browser. `apart: false` undoes it."""
    x, y = get(ledger, str(a or "")), get(ledger, str(b or ""))
    if x is None or y is None or x["id"] == y["id"]:
        raise AskError("keep_apart names two decisions: a and b")
    pair = sorted((x["id"], y["id"]))
    return _event(
        channel,
        "task.kept_apart",
        pair[0],
        {"id": pair[0], "a": pair[0], "b": pair[1], "apart": bool(apart), "by": "human"},
    )


def kept_apart(ledger: Any) -> set[tuple[str, str]]:
    """The pairs the person keeps apart now (the last word per pair)."""
    last: dict[tuple[str, str], bool] = {}
    for r in ledger.select("SELECT payload FROM events WHERE kind = 'task.kept_apart' ORDER BY seq"):
        p = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
        last[(p["a"], p["b"])] = bool(p.get("apart", True))
    return {k for k, v in last.items() if v}


def tidy_events(ledger: Any, ids: Iterable[str], *, channel: str) -> list[dict[str, Any]]:
    """Set aside asks that broke the format rule (no effect stated): each resolved `dismissed` with the reason, never
    given an effect onloop made up. Only an open, incomplete ask can be tidied."""
    out = []
    for tid in ids:
        task = get(ledger, str(tid))
        if task is None:
            raise Refused(404, f"no task {tid!r}")
        if task.get("stage") == "resolved" or not task.get("incomplete") or task.get("effect"):
            raise AskError(f"task {tid} is not an open ask without an effect")
        out.append(resolve_event(task, "dismissed", by="human", channel=channel, note=TIDY_NOTE))
    return out


def keep_event(task: Mapping[str, Any], *, reason: str, by: str, channel: str) -> dict[str, Any]:
    if task.get("stage") == "resolved":
        raise AskError(f"task {task['id']} is resolved; there is nothing to keep")
    if not reason or not reason.strip():
        raise AskError("a keep says why")
    return _event(
        channel, "task.kept", task["id"], {"id": task["id"], "reason": reason.strip()[:NOTE_CAP], "by": by}
    )


def visit_event(channel: str) -> dict[str, Any]:
    return _event(channel, "visit.recorded", "human", {"person": "human", "channel": channel})


def _event(source: str, kind: str, subject: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": f"{source}-{uuid.uuid4().hex}",
        "source": source,
        "kind": kind,
        "subject_ref": f"task:{subject}" if kind.startswith("task.") else subject,
        "actor": payload.get("by") or source,
        "payload": dict(payload),
    }


# -- the order and the cards -----------------------------------------------------------------------------------------


def band(task: Mapping[str, Any]) -> str:
    if task.get("weight") == "critical":
        return "critical"  # an incomplete critical ask keeps its place, flagged
    if task.get("incomplete"):
        return "incomplete"
    return task.get("weight") or "unweighted"


def days_left(task: Mapping[str, Any], now: str) -> int | None:
    return localday.days_left(task["cost_from"], now) if task.get("cost_from") else None


def order_key(task: Mapping[str, Any], now: str) -> tuple:
    left = days_left(task, now)
    cost_class = 0 if left is not None else (1 if task.get("cost_unknown") else 2)
    return (
        BANDS.index(band(task)),
        cost_class,
        left if left is not None else 0,
        task["opened_at"],
        task["id"],
    )


def ordered(tasks: Iterable[Mapping[str, Any]], now: str) -> list[Mapping[str, Any]]:
    return sorted(tasks, key=lambda t: order_key(t, now))


def _list(value: Any) -> list[str]:
    if isinstance(value, list):
        return value
    return json.loads(value) if value else []


def cost_text(task: Mapping[str, Any], now: str) -> str | None:
    left = days_left(task, now)
    if left is not None:
        return "costing now" if left == 0 else f"costs in {left} d (from {task['cost_from']})"
    if task.get("cost_unknown"):
        return "costs from a day not known"
    return None


_REF_IS_CODE = re.compile(r"^(t-|f-|b-|pr#|issue#|task:|turn:|#|[a-z][a-z0-9_-]*/\d+$)")


def plain_effect(effect: str, ref: Any = None) -> str:
    """An effect as the asker wrote it; one written as a single token (`effect=approve-the-file-format`, as the
    outcome grammar allows) in words, with what it lets go on: "Approve the file format, so m1 can go on"."""
    effect = effect.strip()
    if re.search(r"\s", effect) or not re.search(r"[-_]", effect):
        return effect
    words = re.sub(r"[-_]+", " ", effect).strip()
    words = words[:1].upper() + words[1:]
    if ref and str(ref).lower() not in words.lower():
        words += f", so {ref} can go on"
    return words


def headline(task: Mapping[str, Any]) -> str:
    """What the task is, in plain words: its effect; else a sentence built from what is known. An outcome line is
    never the headline (finding #26): it is kept as `raw_line`, for hover and the drill-down."""
    title, ref = task.get("title"), task.get("ref")
    if task.get("effect"):
        return plain_effect(str(task["effect"]), ref)
    if title and not str(title).startswith("outcome:"):
        return f"An ask with no effect stated: {title}"
    if ref and not _REF_IS_CODE.match(str(ref)):
        return f"An ask with no effect stated, about: {ref}"
    if ref:
        return f"An ask with no effect stated ({ref})"
    return "An ask with no effect stated"


def asked_by(task: Mapping[str, Any]) -> str | None:
    role = task.get("author_role")
    return f"the {role}" if role else None


def ago(age_s: float) -> str:
    if age_s < 3600:
        return f"{max(1, int(age_s // 60))} min ago"
    if age_s < 86400:
        return f"{int(age_s // 3600)} h ago"
    days = int(age_s // 86400)
    return "1 day ago" if days == 1 else f"{days} days ago"


def card(task: Mapping[str, Any], now: str) -> dict[str, Any]:
    reasons = _list(task.get("incomplete_reasons"))
    goal = (
        "process"
        if task.get("goal_none")
        else (f"{task['goal_id']}/{task['goal_item']}" if task.get("goal_id") else None)
    )
    return {
        "id": task["id"],
        "band": band(task),
        "origin": task["origin"],
        "author_role": task.get("author_role"),
        "ref": task.get("ref"),
        "title": task.get("title"),
        "headline": headline(task),
        "asked_by": asked_by(task),
        "raw_line": task.get("title") if str(task.get("title") or "").startswith("outcome:") else None,
        "effect": task.get("effect"),
        "goal": goal,
        "weight": task.get("weight"),
        "holds": task.get("holds"),
        "cost_from": task.get("cost_from"),
        "cost_unknown": bool(task.get("cost_unknown")),
        "cost_given": task.get("cost_given"),
        "days_left": days_left(task, now),
        "cost_text": cost_text(task, now),
        "default": task.get("default_text"),
        "stage": task["stage"],
        "opened_at": task["opened_at"],
        "age_s": max(0.0, (ev.parse_ts(now) - ev.parse_ts(task["opened_at"])).total_seconds()),
        "return_author_at": task.get("return_author_at"),
        "return_coordinator_at": task.get("return_coordinator_at"),
        "returned_at": task.get("returned_at"),
        "incomplete": bool(task.get("incomplete")),
        "incomplete_reasons": reasons,
        "flags": _list(task.get("flags")),
        "kept_reason": task.get("kept_reason"),
        "resolution": task.get("resolution"),
        "resolved_at": task.get("resolved_at"),
        "resolved_by": task.get("resolved_by"),
        "evidence": task.get("evidence"),
        "without_you": task.get("resolution") is not None and task.get("resolved_by") not in ("human",),
        "action": "approve on the code host" if task["origin"] == "gate" else "mark",
    }


def _rows(ledger, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    return ledger.select(sql, args)


def open_tasks(ledger, now: str) -> list[dict[str, Any]]:
    rows = _rows(ledger, "SELECT * FROM human_tasks WHERE stage <> 'resolved'")
    return [card(t, now) for t in ordered(rows, now)]


def get(ledger, tid: str) -> dict[str, Any] | None:
    rows = _rows(ledger, "SELECT * FROM human_tasks WHERE id = ?", (tid,))
    return rows[0] if rows else None


def last_visit(ledger, *, before: str | None = None) -> str | None:
    if before:
        rows = _rows(ledger, "SELECT at FROM visits WHERE at < ? ORDER BY at DESC LIMIT 1", (before,))
    else:
        rows = _rows(ledger, "SELECT at FROM visits ORDER BY at DESC LIMIT 1")
    return rows[0]["at"] if rows else None


def digest(ledger, since: str | None, now: str) -> dict[str, Any]:
    """What changed on the list since `since` (the last visit), then the ordered list."""
    since = since or "0000-01-01T00:00:00.000Z"
    added = _rows(ledger, "SELECT * FROM human_tasks WHERE opened_at > ? ORDER BY opened_at, id", (since,))
    resolved = _rows(
        ledger, "SELECT * FROM human_tasks WHERE resolved_at > ? ORDER BY resolved_at, id", (since,)
    )
    returned = _rows(
        ledger,
        "SELECT * FROM human_tasks WHERE returned_at > ? AND stage <> 'resolved' ORDER BY returned_at, id",
        (since,),
    )
    cards = [card(t, now) for t in resolved]
    gaps = [
        {**e["payload"], "at": e["ts_system"]}
        for e in _rows(
            ledger, "SELECT * FROM events WHERE kind = 'daemon.gap' AND ts_system > ? ORDER BY seq", (since,)
        )
    ]
    ticks = _rows(
        ledger,
        "SELECT goal_id, number, kind, at FROM goal_ticks WHERE at > ? ORDER BY at, goal_id, number",
        (since,),
    )
    return {
        "since": None if since.startswith("0000") else since,
        "now": now,
        "added": [card(t, now) for t in added],
        "resolved": [c for c in cards if not c["without_you"]],
        "resolved_without_you": [c for c in cards if c["without_you"]],
        "returned": [card(t, now) for t in returned],
        "ticks": ticks,
        "gaps": gaps,
        "open": open_tasks(ledger, now),
    }


# -- onloopd's write route -------------------------------------------------------------------------------------------


def handle(ledger, rest: str, body: dict[str, Any]) -> dict[str, Any]:
    """`POST /tasks/<action>` with the write token (`onloop ask`, `onloop task`, `onloop digest`), or through
    `/ui/tasks/...` with the page's session (server.py checks those). Raises Refused."""
    action = rest.strip("/")
    channel = body.get("channel", "cli")
    if channel not in ("cli", "ui"):
        raise Refused(422, "channel is cli or ui")
    events: list[dict[str, Any]] = []
    try:
        if action == "ask":
            ask = check_ask(body.get("ask") or {}, ledger.now())
            if not ask.get("effect"):
                raise AskError(
                    "an ask says what it changes for the person: give effect (onloop ask --effect)"
                )
            from .overlay.human_tasks import subject_key

            key = subject_key(body.get("ref"))
            same = (
                ledger.select(
                    "SELECT id, author_role, asks FROM human_tasks WHERE stage <> 'resolved' AND subject_key = ?",
                    (key,),
                )
                if key
                else []
            )
            if same:
                t = same[0]
                raise Refused(
                    409,
                    f"already open as {t['id']} (asked by {t['author_role'] or 'someone'}, {t['asks']}x): "
                    f"answer or wait on that one, or restate it with ref=task:{t['id']}",
                )
            event = ask_event(
                author_role=body.get("author_role") or "",
                ref=body.get("ref"),
                ask=ask,
                title=body.get("title"),
                source="cli",
            )
        elif action == "merge":
            event = merge_event(ledger, body.get("keep"), body.get("merge"), channel=channel)
        elif action == "unmerge":
            event = unmerge_event(ledger, body.get("id"), channel=channel)
        elif action == "keep_apart":
            event = keep_apart_event(
                ledger, body.get("a"), body.get("b"), body.get("apart", True), channel=channel
            )
        elif action == "tidy":
            ids = body.get("ids")
            if not isinstance(ids, list) or not ids or len(ids) > 500:
                raise AskError("tidy takes ids: the asks to set aside, at most 500")
            events = tidy_events(ledger, ids, channel=channel)
            event = events[0]
        elif action in ("resolve", "keep", "withdraw"):
            task = get(ledger, str(body.get("id") or ""))
            if task is None:
                raise Refused(404, f"no task {body.get('id')!r}")
            by = body.get("by") or "human"
            if not _ROLE.match(by):
                raise AskError("by is a role name, or human")
            if action == "resolve":
                if channel == "ui" and body.get("resolution") not in RESOLUTIONS_BY_PERSON:
                    raise AskError("the page marks done or declined")
                event = resolve_event(
                    task,
                    body.get("resolution") or "",
                    by=by,
                    channel=channel,
                    note=body.get("note"),
                    answer=body.get("answer"),
                )
            elif action == "withdraw":
                event = withdraw_event(task, channel=channel, ledger=ledger)
            else:
                event = keep_event(task, reason=body.get("reason") or "", by=by, channel=channel)
        elif action == "visit":
            event = visit_event(channel)
        else:
            raise Refused(
                404,
                "a task write is /tasks/ask, /tasks/resolve, /tasks/keep, /tasks/visit, /tasks/withdraw, /tasks/tidy, "
                "/tasks/merge, /tasks/unmerge or /tasks/keep_apart",
            )
    except AskError as e:
        raise Refused(422, str(e)) from e
    if channel == "ui":
        for one in events or [event]:
            one["source"] = "ui"
    if action == "tidy":
        seqs = ledger.append_batch(events)  # every ask set aside, or none
        return {
            "logged": sum(1 for q in seqs if q is not None),
            "ids": [x["payload"]["id"] for x in events],
            "verified": False,
        }
    seq = ledger.append(event)
    return {
        "logged": seq is not None,
        "id": event["payload"].get("id"),
        "event": event["id"],
        "verified": False,
    }


def quiet(ledger, now: str) -> dict[str, Any] | None:
    """When nothing has happened for a day: is the team idle, or is someone waiting on someone?"""
    # onloopd's own records (settings, declarations, its gaps) are not the team's work
    last = ledger.select("SELECT MAX(ts_system) AS t FROM events WHERE source <> 'config'")[0]["t"]
    if not last or (ev.parse_ts(now) - ev.parse_ts(last)).total_seconds() < 86400:
        return None
    latest = ledger.select(
        "SELECT t.role, t.outcome FROM turns t WHERE NOT EXISTS (SELECT 1 FROM turns u WHERE u.role = t.role AND "
        "(u.ended_at > t.ended_at OR (u.ended_at = t.ended_at AND u.last_seq > t.last_seq))) ORDER BY t.role"
    )
    waits = ledger.select(
        "SELECT waiter, on_kind, on_ref, since FROM waits WHERE cleared_at IS NULL AND on_kind IN ('role', 'human') "
        "ORDER BY since"
    )
    idle = bool(latest) and all(r["outcome"] == "idle" for r in latest) and not waits
    return {
        "since": last,
        "state": "idle" if idle else "waiting",
        "waits": [{"waiter": w["waiter"], "on": w["on_ref"], "since": w["since"]} for w in waits],
    }
