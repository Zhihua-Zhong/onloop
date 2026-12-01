"""The reconcile loop (0.8.0, decision 0022): drive the project's roadmap toward its goal, level-based.

    Driver(ledger, folder, lock).tick() -> Report    one pass for the driven project, from onloopd's main loop

Each pass:
1. read the roadmap (onloop.yaml) and, from the ledger, what is closed, what was sent, which owners are busy and which
   milestones wait on the person;
2. observe each milestone that was sent or is about to be, at the current generation of the files (evidence.observe),
   outside the ledger's write lock: a check can take minutes. An observation is reused until the files or the review
   turns change, so a 10 s tick does not rerun the tests;
3. close a sent milestone when every condition is True; reopen a closed one when a later change makes one False;
4. send each ready milestone to its owner as a `message` delivery carrying the goal and the milestone. Never twice for
   one generation (the delivery's dedupe key). A milestone whose criteria are all True before any work is not sent:
   its criteria prove nothing (red first), and the person is told to edit them.

Ready work is computed here, outside the agents, and liveness is judged from outside (the weekend test). Nothing runs
until the person has accepted the roadmap (`roadmap.accepted`).
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from . import evidence, snapshot
from . import project as proj
from . import roadmap as rm

OPEN = ("created", "claimed", "delivered", "processing")
RETENTION_S = 30 * 86400
ANSWERED_GRACE_S = (
    120  # a hand-off is offered on the carrier's next tick; past this, an answered send was dropped
)
MAX_SENDS = (
    3  # a milestone sent this many times without closing waits for the person (a retry cap, then the person)
)


@dataclass
class Report:
    sent: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    reopened: list[str] = field(default_factory=list)
    vacuous: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _p(row: dict[str, Any]) -> dict[str, Any]:
    return row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])


def _event(kind: str, milestone: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"{kind}:{milestone}:{uuid.uuid4().hex[:12]}",
        "source": "carrier",
        "kind": kind,
        "subject_ref": f"milestone:{milestone}",
        "actor": "onloopd",
        "payload": {"milestone": milestone, **payload},
    }


def message(project: proj.Project, m: dict[str, Any]) -> str:
    crit = "; ".join(f"{e['kind']}: {e['value']}" for e in m["exit"])
    reviewer = next((e["value"] for e in m["exit"] if e["kind"] == "review"), None)
    lines = [
        f"Milestone {m['id']} of {project.name}: {m['title']}.",
        f"The project's goal: {project.goal}" if project.goal else "",
        f"Exit criteria, which onloop checks itself after you hand off: {crit}.",
        f"When your change is ready, hand it to {reviewer}: `outcome: handoff owner={reviewer} ref={m['id']}`."
        if reviewer
        else f"When it is done, end with `outcome: done ref={m['id']}`.",
        f"If only the person can decide something, end with `outcome: blocked owner=human ref={m['id']} effect=...`.",
    ]
    return "\n".join(x for x in lines if x)


def _dropped(answered: str | None, now: float | None = None) -> bool:
    """A send nobody holds any more, answered long enough ago that a hand-off it led to would have been offered, and
    still not closed: its review was dropped (the dry run: one reviewer run took two hand-offs and answered one), so
    it goes again. The retry cap still counts it."""
    if not answered:
        return False
    at = dt.datetime.fromisoformat(answered.replace("Z", "+00:00")).timestamp()
    return (now if now is not None else time.time()) - at > ANSWERED_GRACE_S


def _holds(status: evidence.Status) -> bool:
    """A closed milestone stays closed while its evidence holds. Its approval was given for the work it closed on:
    later work elsewhere in the project ages that approval, but only a failing test, check or file reopens it (the
    dry run: m2's edits reopened m1)."""
    return all(
        c["status"] == "True" or (c["type"] == "ReviewApproved" and c["reason"] == "ApprovalStale")
        for c in status.conditions
    )


def review_message(project: proj.Project, m: dict[str, Any], by: str) -> str:
    crit = "; ".join(f"{e['kind']}: {e['value']}" for e in m["exit"])
    return "\n".join(
        [
            f"{by} handed milestone {m['id']} of {project.name} to you ({m['title']}), and it has not been answered.",
            f"Exit criteria, which onloop checks itself: {crit}.",
            f"If the change is right, end with `outcome: done ref={m['id']}`; if not, hand it back with your reasons: "
            f"`outcome: handoff owner={by} ref={m['id']}`.",
        ]
    )


class Driver:
    def __init__(self, ledger: Any, folder: pathlib.Path, lock: threading.Lock | None = None):
        self.led, self.folder, self.lock = ledger, folder, lock or threading.Lock()
        self._seen: dict[
            str, tuple[tuple[Any, ...], evidence.Status]
        ] = {}  # milestone -> (key, last observation)

    def _state(self) -> dict[str, Any]:
        led = self.led
        accepted = led.select("SELECT 1 FROM events WHERE kind = 'roadmap.accepted' LIMIT 1")
        last: dict[str, str] = {}
        for r in led.select(
            "SELECT kind, payload FROM events WHERE kind IN ('milestone.closed', 'milestone.reopened') ORDER BY seq"
        ):
            last[_p(r)["milestone"]] = r["kind"]
        sent: dict[str, dict[str, Any]] = {}
        ever: dict[str, int] = {}  # every send of a milestone, for its delivery's own dedupe key
        sends: dict[
            str, int
        ] = {}  # sends since the milestone last closed or reopened: the retry cap counts these
        for r in led.select(
            "SELECT kind, payload, ts_system FROM events WHERE kind IN ('milestone.sent', 'milestone.closed', "
            "'milestone.reopened') ORDER BY seq"
        ):
            p = _p(r)
            if r["kind"] == "milestone.sent":
                sent[p["milestone"]] = {**p, "at": r["ts_system"]}
                sends[p["milestone"]] = sends.get(p["milestone"], 0) + 1
                ever[p["milestone"]] = ever.get(p["milestone"], 0) + 1
            else:
                sends[p["milestone"]] = 0
        # a send whose delivery was closed unsent (cancelled) did not reach its owner: it does not count, so the
        # milestone goes again at this generation (the guided run's dry run: an observe-only carrier)
        undelivered = {r["id"] for r in led.select("SELECT id FROM deliveries WHERE state = 'cancelled'")}
        for mid in [m for m, p in sent.items() if p.get("delivery") in undelivered]:
            del sent[mid]
            sends[mid] = max(0, sends.get(mid, 1) - 1)
        busy = {
            r["to_role"]
            for r in led.select(
                f"SELECT DISTINCT to_role FROM deliveries WHERE state IN ({','.join('?' * len(OPEN))})", OPEN
            )
        }
        busy |= {r["role"] for r in led.select("SELECT DISTINCT role FROM runs WHERE ended_at IS NULL")}
        # a milestone some role still holds (its send, or a hand-off naming it, not yet answered) is in flight: the
        # owner's own edits change the generation, and a review under way must not bring a second send (the dry run)
        in_flight = {
            (r["item_id"] or "").lower()
            for r in led.select(
                f"SELECT DISTINCT item_id FROM deliveries WHERE item_id IS NOT NULL AND state IN ({','.join('?' * len(OPEN))})",
                OPEN,
            )
        }
        blocked = set()
        if led.select("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'human_tasks'"):
            blocked = {
                (r["ref"] or "").lower()
                for r in led.select("SELECT ref FROM human_tasks WHERE resolved_at IS NULL")
            }
        # when each sent milestone was last answered: its send's delivery closed, or a turn naming it ended
        answered: dict[str, str | None] = {}
        for mid, p in sent.items():
            d = led.select(
                f"SELECT state, acked_at FROM deliveries WHERE id = ? AND state NOT IN ({','.join('?' * len(OPEN))})",
                (p.get("delivery"), *OPEN),
            )
            if not d:
                continue  # still open (or unknown): not answered
            t = led.select("SELECT max(ended_at) AS at FROM turns WHERE lower(ref) = lower(?)", (mid,))
            answered[mid] = (
                max(x for x in (d[0]["acked_at"], t[0]["at"] if t else None, "") if x is not None) or None
            )
        # the last turn naming each sent milestone: a hand-off it ended with goes back to whom it was handed
        last_turn: dict[str, dict[str, Any]] = {}
        for mid in sent:
            lt = led.select(
                "SELECT role, outcome, owner, ended_at FROM turns WHERE lower(ref) = lower(?) "
                "ORDER BY ended_at DESC, last_seq DESC LIMIT 1",
                (mid,),
            )
            if lt:
                last_turn[mid] = dict(lt[0])
        turns = led.select("SELECT max(last_seq) AS s FROM turns")
        cs = led.select("SELECT enabled FROM carrier_state WHERE id = 1")
        return {
            "carrier_on": bool(cs and cs[0]["enabled"]),
            "accepted": bool(accepted),
            "closed": {m for m, k in last.items() if k == "milestone.closed"},
            "sent": sent,
            "sends": sends,
            "ever": ever,
            "busy": busy,
            "in_flight": in_flight,
            "answered": answered,
            "last_turn": last_turn,
            "blocked": blocked,
            "turn_seq": int(turns[0]["s"] or 0) if turns else 0,
        }

    def _observe(self, m: dict[str, Any], gen: str, turn_seq: int, checks: dict[str, str]) -> evidence.Status:
        key = (
            gen,
            turn_seq if any(e["kind"] == "review" for e in m["exit"]) else 0,
            json.dumps(m, sort_keys=True),
        )
        hit = self._seen.get(m["id"])
        if hit and hit[0] == key:
            return hit[1]
        st = evidence.observe(self.folder, self.led, m, checks)
        self._seen[m["id"]] = (key, st)
        return st

    def tick(self) -> Report:
        rep = Report()
        try:
            project = proj.load(self.folder)
        except proj.ProjectError as e:
            rep.notes.append(f"the project does not load: {e}"[:300])
            return rep
        if not project.roadmap:
            return rep
        with self.lock:
            st = self._state()
        if not st["accepted"]:
            return rep
        gen, _ = evidence.generation(self.folder)
        ms = {m["id"]: m for m in project.roadmap}
        closed, sent = set(st["closed"]), st["sent"]
        # 2-3: observe what was sent, and what is closed (a later change may reopen it)
        for mid in [i for i in rm.order(project.roadmap) if i in sent or i in closed]:
            status = self._observe(ms[mid], gen, st["turn_seq"], project.checks)
            # what it produced: the files as they close (outside the ledger's lock: git may take a moment)
            trees = {mid: snapshot.tree(self.folder)} if mid not in closed and status.closed else {}
            with self.lock:
                if mid not in closed and status.closed:
                    self.led.append(
                        _event("milestone.closed", mid, {"generation": gen, "tree": trees.get(mid)})
                    )
                    closed.add(mid)
                    rep.closed.append(mid)
                elif mid in closed and not _holds(status):
                    false = [c["criterion"] for c in status.false()]
                    self.led.append(_event("milestone.reopened", mid, {"generation": gen, "false": false}))
                    closed.discard(mid)
                    rep.reopened.append(mid)
                self._log_observed(mid, status)
        if not st[
            "carrier_on"
        ]:  # nothing reaches a role while its carrier is not started: say so, send nothing
            rep.notes.append(
                "the carrier is not started: start driving the project (or `onloop carrier start`)"
            )
            return rep
        # 4: send what is ready, once per generation
        blocked = {i for i in ms if i.lower() in st["blocked"]}
        # parked: a role holds it (in flight), or it went out at this generation and is still being answered; it
        # does not hold its owner, so the owner's next line goes meanwhile
        parked = {
            i
            for i in ms
            if i.lower() in st["in_flight"]
            or (i in sent and sent[i].get("generation") == gen and not _dropped(st["answered"].get(i)))
        }
        for mid in rm.ready(project.roadmap, closed, blocked, st["busy"], parked):
            m = ms[mid]
            if mid.lower() in st["in_flight"]:
                continue  # a role holds it still (the owner, or the reviewer it was handed to)
            if mid in sent and sent[mid].get("generation") == gen and not _dropped(st["answered"].get(mid)):
                continue  # sent at this generation already, and still being worked on: never twice
            if st["sends"].get(mid, 0) >= MAX_SENDS:
                with self.lock:
                    self._escalate(mid, st["sends"][mid])
                rep.notes.append(
                    f"{mid} was sent {st['sends'][mid]} times and is not closed: it waits for the person"
                )
                continue
            owner = m.get("owner")
            if not owner:
                rep.notes.append(f"{mid} has no owner: it waits for the person to name one")
                continue
            status = self._observe(m, gen, st["turn_seq"], project.checks)
            if mid not in sent and status.closed:
                with self.lock:
                    self._log_observed(mid, status, vacuous=evidence.vacuous(status))
                rep.vacuous.append(mid)
                continue  # red first: criteria already met before any work prove nothing
            to, body = owner, message(project, m)
            t = st["last_turn"].get(mid)
            if (
                mid in sent
                and t
                and t["outcome"] in ("handoff", "in_review")
                and t["owner"]
                and t["owner"] != owner
                and (t["ended_at"] or "") >= (sent[mid].get("at") or "")
            ):
                # a hand-off that was dropped goes back to whom it was handed, not to the owner who made it (the dry
                # run: the builder, sent m1 again, could only say it had handed it over already)
                to, body = t["owner"], review_message(project, m, t["role"])
            before = snapshot.tree(
                self.folder
            )  # the files as the work starts: its change is measured from here
            with self.lock:
                from .carrier import deliveries

                did = deliveries.create(
                    self.led,
                    role=to,
                    kind="message",
                    body=body,
                    retention_s=RETENTION_S,
                    # one delivery per send: a resend after a cancelled delivery is a new cause (the loop's own check
                    # keeps it to once per generation otherwise)
                    dedupe_key=f"milestone:{mid}:{gen}:{st['ever'].get(mid, 0)}",
                    step=f"milestone:{mid}",
                    item_id=mid,
                )
                if did:
                    self.led.append(
                        _event(
                            "milestone.sent",
                            mid,
                            {"owner": to, "generation": gen, "delivery": did, "tree": before},
                        )
                    )
                    rep.sent.append(mid)
        return rep

    def _escalate(self, mid: str, sends: int) -> None:
        """One alert per milestone and round of sends: its owner finished turns that did not meet the criteria."""
        item = f"alert:drive:{mid}:{sends}"
        if self.led.select("SELECT 1 FROM items WHERE id = ?", (item,)):
            return
        self.led.append(
            {
                "id": f"item.opened:{item}",
                "source": "carrier",
                "kind": "item.opened",
                "subject_ref": item,
                "actor": "onloopd",
                "payload": {
                    "id": item,
                    "kind": "alert",
                    "state": "open",
                    "title": f"milestone {mid} was sent {sends} times and its criteria still fail: look at it",
                    "owner_role": None,
                    "detail": {"milestone": mid, "sends": sends},
                },
            }
        )

    def _log_observed(self, mid: str, status: evidence.Status, vacuous: list[str] | None = None) -> None:
        """`milestone.observed` when a milestone's conditions changed since the last one logged: what the pages read."""
        summary = [(c["criterion"], c["status"], c["reason"]) for c in status.conditions]
        rows = self.led.select(
            "SELECT payload FROM events WHERE kind = 'milestone.observed' AND subject_ref = ? ORDER BY seq DESC LIMIT 1",
            (f"milestone:{mid}",),
        )
        if rows:
            last = _p(rows[0])
            if [tuple(x) for x in last.get("summary", [])] == summary and last.get("closed") == status.closed:
                return
        payload: dict[str, Any] = {
            "generation": status.generation,
            "closed": status.closed,
            "summary": summary,
            "conditions": status.conditions,
        }
        if vacuous:
            payload["vacuous"] = vacuous
        self.led.append(_event("milestone.observed", mid, payload))
