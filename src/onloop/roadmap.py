"""A project's roadmap (0.8.0, decision 0022): milestones with checkable exit criteria, dependencies and estimates.

    validate(raw) -> [problem]                  every problem, as a plain sentence; empty means it can be driven
    order(milestones) -> [id]                    the dependency order (each after everything it depends on)
    critical_path(milestones) -> Path            PERT: the longest expected chain, and its spread
    ready(milestones, closed, blocked, busy)     the milestones that can go out now (principle 1 of the weekend test)

Pure: no files, no ledger, no model. Spike S1 generated roadmaps of this shape; spike S3 closed them on evidence.

**Exit criteria** are evidence onloop checks itself, never an agent's word:
- `tests`: a command run in the project that must exit 0;
- `check`: a check named in onloop.yaml's `checks:`;
- `review`: a role (or `person`) whose `outcome: done ref=<milestone>` must come after the files' last change;
- `file`: a path that must exist in the project.
A milestone needs at least one criterion that is not a `file` (spike S3: a path alone proves little), and the red-first
rule (a criterion already true when the milestone starts proves nothing) is checked when the milestone is sent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

KINDS = ("tests", "check", "review", "file")
MAX_MILESTONES = 12
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_KEYS = {"id", "title", "exit", "depends_on", "estimate", "owner"}


def validate(raw: Any, roles: set[str] | None = None) -> list[str]:
    """Every problem with a roadmap, in plain sentences. `roles`, when given, are the names an owner may take."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        return ["`roadmap` must be a list of milestones"]
    if len(raw) > MAX_MILESTONES:
        return [f"`roadmap` has {len(raw)} milestones; at most {MAX_MILESTONES}"]
    problems: list[str] = []
    ids: list[str] = []
    for n, m in enumerate(raw, 1):
        where = f"milestone {n}"
        if not isinstance(m, dict):
            problems.append(f"{where} must be a mapping")
            continue
        unknown = sorted(set(m) - _KEYS)
        if unknown:
            problems.append(
                f"{where} has unknown key(s) {', '.join(unknown)}; the keys are {', '.join(sorted(_KEYS))}"
            )
        mid = m.get("id")
        if not isinstance(mid, str) or not _ID.match(mid):
            problems.append(f"{where}: `id` must be a short lowercase name such as m1")
        else:
            where = f"milestone {mid}"
            if mid in ids:
                problems.append(f"{where}: the id is used twice")
            ids.append(mid)
        if not isinstance(m.get("title"), str) or not m["title"].strip() or len(m["title"]) > 120:
            problems.append(f"{where}: `title` must be a line of at most 120 characters")
        exits = m.get("exit")
        if not isinstance(exits, list) or not 1 <= len(exits) <= 4:
            problems.append(f"{where}: `exit` must list 1 to 4 criteria")
            exits = []
        for e in exits:
            if not isinstance(e, dict) or set(e) != {"kind", "value"}:
                problems.append(f"{where}: each exit criterion is {{kind, value}}")
                continue
            if e["kind"] not in KINDS:
                problems.append(f"{where}: exit kind {e['kind']!r} is not one of {', '.join(KINDS)}")
            if not isinstance(e["value"], str) or not e["value"].strip():
                problems.append(f"{where}: an exit criterion's `value` must be text")
        if exits and all(isinstance(e, dict) and e.get("kind") == "file" for e in exits):
            problems.append(f"{where}: needs a criterion other than `file` (tests, check or review)")
        deps = m.get("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            problems.append(f"{where}: `depends_on` must list milestone ids")
        est = m.get("estimate")
        if est is not None and not _estimate_ok(est):
            problems.append(f"{where}: `estimate` must be hours {{o, m, p}} with 0 <= o <= m <= p")
        owner = m.get("owner")
        if owner is not None and (not isinstance(owner, str) or (roles is not None and owner not in roles)):
            problems.append(f"{where}: `owner` must name a role of the project")
    known = set(ids)
    for m in raw:
        if isinstance(m, dict) and isinstance(m.get("depends_on"), list):
            for d in m["depends_on"]:
                if isinstance(d, str) and d not in known:
                    problems.append(f"milestone {m.get('id')}: depends on unknown milestone {d!r}")
    if not problems and len(order(raw)) != len(raw):
        problems.append("the milestones' dependencies form a cycle")
    return problems


def _estimate_ok(est: Any) -> bool:
    return (
        isinstance(est, dict)
        and set(est) == {"o", "m", "p"}
        and all(isinstance(est[k], (int, float)) and not isinstance(est[k], bool) for k in "omp")
        and 0 <= est["o"] <= est["m"] <= est["p"]
    )


def order(milestones: list[dict[str, Any]]) -> list[str]:
    """Each milestone after everything it depends on, in the roadmap's own order where free (Kahn's algorithm). A cycle
    leaves its milestones out."""
    deps = {m["id"]: set(m.get("depends_on") or []) for m in milestones}
    done: list[str] = []
    while True:
        nxt = next((i for i, d in deps.items() if i not in done and d <= set(done)), None)
        if nxt is None:
            return done
        done.append(nxt)


@dataclass
class Path:
    ids: list[str]
    expected_h: float
    sd_h: float
    low_h: float  # the expected length less two standard deviations, at least the optimistic sum
    high_h: float


def critical_path(milestones: list[dict[str, Any]], closed: set[str] = frozenset()) -> Path | None:
    """PERT over what is left: te = (o + 4m + p) / 6, variance ((p - o) / 6)^2, summed along the longest chain of
    milestones not yet closed. None when nothing is left or no estimate is given."""
    left = [m for m in milestones if m["id"] not in closed and _estimate_ok(m.get("estimate"))]
    if not left:
        return None
    by = {m["id"]: m for m in left}
    best: dict[str, tuple[float, float, float, list[str]]] = {}

    def finish(i: str) -> tuple[float, float, float, list[str]]:
        if i not in best:
            m = by[i]
            e = m["estimate"]
            prev = max(
                (finish(d) for d in m.get("depends_on") or [] if d in by),
                default=(0.0, 0.0, 0.0, []),
                key=lambda t: t[0],
            )
            te = (e["o"] + 4 * e["m"] + e["p"]) / 6
            best[i] = (prev[0] + te, prev[1] + ((e["p"] - e["o"]) / 6) ** 2, prev[2] + e["o"], [*prev[3], i])
        return best[i]

    te, var, low, ids = max((finish(i) for i in by), key=lambda t: t[0])
    sd = var**0.5
    return Path(ids, round(te, 1), round(sd, 1), round(max(low, te - 2 * sd), 1), round(te + 2 * sd, 1))


def ready(
    milestones: list[dict[str, Any]],
    closed: set[str],
    blocked: set[str] = frozenset(),
    busy: set[str] = frozenset(),
    parked: set[str] = frozenset(),
) -> list[str]:
    """The milestones that can go out now: not closed, every dependency closed, not waiting on the person (`blocked`),
    and an owner with nothing in flight (`busy`: owners now working). When one line waits on the person, another line's
    ready milestone is still in this list: principle 1 of the weekend test. A `parked` milestone (sent, and held by
    its reviewer or still being answered) is not ready and does not hold its owner: the next line's goes (the
    overnight smoke: a1 waited on an answer and b1, the builder's next, sat with no stated reason)."""
    out = []
    owners: set[str] = set()
    for i in order(milestones):
        m = next(x for x in milestones if x["id"] == i)
        if i in closed or i in blocked or i in parked or not set(m.get("depends_on") or []) <= closed:
            continue
        owner = m.get("owner")
        if owner in busy or owner in owners:
            continue
        out.append(i)
        if owner:
            owners.add(owner)  # one milestone per owner at a time
    return out
