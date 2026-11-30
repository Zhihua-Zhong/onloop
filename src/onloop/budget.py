"""One budget across every driven project (0.8.0, decision 0022; spike S7): one Claude plan, shared.

    Budget(file).claim(project, role, now) -> str | None     a run's slot, or why not (the role's stated wait)
    Budget(file).warn(until, by, seven_day=None)              a usage warning: every project's rate halves until then
    Budget(file).state(now) -> dict                           for the overview: runs this hour, the cap, the plan's
                                                              own seven-day figure when a warning carried it
    Budget(file).configure(per_hour=..., per_day=..., run_cap=..., shares=...)

The file is a small SQLite database next to the registry (`budget.db`). A driver claims its slot right before a run
starts, after the role's own budget, the login and the listing checks, so a run that never starts is not counted. The
claim is one transaction (`BEGIN IMMEDIATE`): two drivers never both take the last slot.

- **The global rate:** runs per hour and per day across projects, and the run cap (runs since `onloop carrier start`
  of the first driven project, here: since the cap was set or reset).
- **Shares:** a weight per project, equal by default. A project may go past its share only while no other project has
  asked for a slot in the last minute and been refused: an idle project wastes nothing, a busy one starves no one.
- **A usage warning,** seen by any driver, halves the global rate for every project until it lifts. The plan's own
  seven-day figure, when the warning carries it, is kept for the overview: it is the person's own limit.
- A refused claim is recorded only when its reason changes, so a wait of an hour is one row, not one every pass.
"""

from __future__ import annotations

import json
import math
import pathlib
import sqlite3
import time
from typing import Any

FILE = "budget.db"
DEFAULTS = {"per_hour": 30, "per_day": 300, "run_cap": 0}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS claims (at REAL NOT NULL, project TEXT NOT NULL, role TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS claims_at ON claims(at);
CREATE TABLE IF NOT EXISTS refusals (at REAL NOT NULL, project TEXT NOT NULL, role TEXT NOT NULL, why TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS waiting (project TEXT NOT NULL, role TEXT NOT NULL, at REAL NOT NULL, why TEXT NOT NULL,
                                    PRIMARY KEY (project, role));
CREATE TABLE IF NOT EXISTS throttle (id INTEGER PRIMARY KEY CHECK (id = 1), until REAL NOT NULL, by TEXT,
                                     seven_day REAL, seen_at REAL);
"""


def _runs(n: int) -> str:
    return f"{n} run{'' if n == 1 else 's'}"


class Budget:
    def __init__(self, file: pathlib.Path | str):
        self.file = pathlib.Path(file)

    def _con(self) -> sqlite3.Connection:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.file, timeout=10, isolation_level=None)
        con.executescript(_SCHEMA)
        return con

    def _config(self, con: sqlite3.Connection) -> dict[str, Any]:
        cfg: dict[str, Any] = dict(DEFAULTS)
        for k, v in con.execute("SELECT key, value FROM config"):
            cfg[k] = json.loads(v)
        return cfg

    def configure(self, **values: Any) -> None:
        con = self._con()
        try:
            for k, v in values.items():
                con.execute("INSERT OR REPLACE INTO config VALUES (?, ?)", (k, json.dumps(v)))
        finally:
            con.close()

    def claim(
        self, project: str, role: str, now: float | None = None, projects: list[str] | None = None
    ) -> str | None:
        """None: the run may start, and is counted. Else the reason, in plain words for the role's wait."""
        now = time.time() if now is None else now
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            cfg = self._config(con)
            per_hour, per_day, cap = int(cfg["per_hour"]), int(cfg["per_day"]), int(cfg["run_cap"] or 0)
            row = con.execute("SELECT until FROM throttle WHERE id = 1").fetchone()
            halved = bool(row and row[0] > now)
            allowed = max(1, per_hour // 2) if halved else per_hour
            hour = con.execute("SELECT count(*) FROM claims WHERE at > ?", (now - 3600,)).fetchone()[0]
            day = con.execute("SELECT count(*) FROM claims WHERE at > ?", (now - 86400,)).fetchone()[0]
            since = float(cfg.get("cap_since") or 0)
            total = con.execute("SELECT count(*) FROM claims WHERE at > ?", (since,)).fetchone()[0]
            mine = con.execute(
                "SELECT count(*) FROM claims WHERE at > ? AND project = ?", (now - 3600, project)
            ).fetchone()[0]
            weights = cfg.get("shares") or {}
            names = projects or sorted({project, *weights})
            weight = float(weights.get(project, 1))
            share = max(1, math.ceil(allowed * weight / sum(float(weights.get(p, 1)) for p in names)))
            others_waiting = con.execute(
                "SELECT count(*) FROM waiting WHERE project != ? AND at > ?", (project, now - 60)
            ).fetchone()[0]
            why = None
            if cap and total >= cap:
                why = f"global run cap: the cap of {_runs(cap)} across your projects is reached"
            elif hour >= allowed and halved:
                why = (
                    f"usage warning (all projects): the plan's budget is used for this hour ({_runs(hour)}; "
                    f"{allowed} while the usage warning stands)"
                )
            elif hour >= allowed:
                why = f"global budget: the plan's budget across your projects is used for this hour ({hour} of {allowed})"
            elif day >= per_day:
                why = f"global budget: the plan's budget across your projects is used for today ({day} of {per_day})"
            elif mine >= share and others_waiting:
                why = f"global budget: this project has used its share for this hour ({mine} of {share}); another waits"
            if why is None:
                con.execute("INSERT INTO claims VALUES (?, ?, ?)", (now, project, role))
                con.execute("DELETE FROM waiting WHERE project = ? AND role = ?", (project, role))
            else:
                last = con.execute(
                    "SELECT why FROM waiting WHERE project = ? AND role = ?", (project, role)
                ).fetchone()
                if last is None or last[0] != why:  # one row per change of reason, not one per pass
                    con.execute("INSERT INTO refusals VALUES (?, ?, ?, ?)", (now, project, role, why))
                con.execute("INSERT OR REPLACE INTO waiting VALUES (?, ?, ?, ?)", (project, role, now, why))
            con.execute("COMMIT")
            return why
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def warn(self, until: float, by: str, seven_day: float | None = None, now: float | None = None) -> None:
        now = time.time() if now is None else now
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT until, seven_day, seen_at FROM throttle WHERE id = 1").fetchone()
            keep_until = max(until, row[0]) if row else until
            # the plan's seven-day figure and when it was seen: kept until a newer warning carries one
            figure, seen = (
                (seven_day, now) if seven_day is not None else ((row[1], row[2]) if row else (None, None))
            )
            con.execute(
                "INSERT OR REPLACE INTO throttle VALUES (1, ?, ?, ?, ?)", (keep_until, by, figure, seen)
            )
            con.execute("COMMIT")
        finally:
            con.close()

    def throttled_until(self) -> float:
        con = self._con()
        try:
            row = con.execute("SELECT until FROM throttle WHERE id = 1").fetchone()
            return float(row[0]) if row else 0.0
        finally:
            con.close()

    def state(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        con = self._con()
        try:
            cfg = self._config(con)
            row = con.execute("SELECT until, seven_day, seen_at FROM throttle WHERE id = 1").fetchone()
            halved = bool(row and row[0] > now)
            per_hour = int(cfg["per_hour"])
            return {
                "per_hour": per_hour,
                "allowed_per_hour": max(1, per_hour // 2) if halved else per_hour,
                "per_day": int(cfg["per_day"]),
                "run_cap": int(cfg["run_cap"] or 0) or None,
                # the runs the cap has counted since it was set: the page's "12 of 12" and its Raise the cap
                "cap_used": con.execute(
                    "SELECT count(*) FROM claims WHERE at > ?", (float(cfg.get("cap_since") or 0),)
                ).fetchone()[0],
                "this_hour": con.execute(
                    "SELECT count(*) FROM claims WHERE at > ?", (now - 3600,)
                ).fetchone()[0],
                "today": con.execute("SELECT count(*) FROM claims WHERE at > ?", (now - 86400,)).fetchone()[
                    0
                ],
                "throttled_until": row[0] if halved else None,
                "seven_day": row[1] if row and row[1] is not None else None,
                "seven_day_seen_at": row[2] if row else None,
                "waiting": [
                    {"project": p, "role": r, "since": a, "why": w}
                    for p, r, a, w in con.execute("SELECT project, role, at, why FROM waiting ORDER BY at")
                ],
            }
        finally:
            con.close()

    def forget_wait(self, project: str, role: str) -> None:
        """A role that no longer asks (its work went away): it is not counted as waiting for a share."""
        con = self._con()
        try:
            con.execute("DELETE FROM waiting WHERE project = ? AND role = ?", (project, role))
        finally:
            con.close()


def plan_line(seven_day: float | None) -> str | None:
    """The overview's plain line about the person's own plan, when a usage warning carried its seven-day figure."""
    if seven_day is None:
        return None
    pct = round(seven_day * 100) if seven_day <= 1 else round(seven_day)
    return f"Your Claude plan: {pct}% of this week's limit used"


class Shared:
    """What a project's carrier sees of the global budget (carrier.loop's `shared`): its claims, its warnings, and the
    throttle any driver wrote."""

    def __init__(self, budget: Budget, project: str, projects: Any = None):
        self.budget, self.project = budget, project
        self.projects = projects  # a function giving the driven projects' ids, for the shares

    def claim(self, role: str) -> str | None:
        return self.budget.claim(self.project, role, projects=self.projects() if self.projects else None)

    def warn(self, until: float, seven_day: float | None) -> None:
        self.budget.warn(until, self.project, seven_day)

    def throttled_until(self) -> float:
        return self.budget.throttled_until()


def for_registry(reg: pathlib.Path) -> Budget:
    """The one budget.db next to the person's registry."""
    return Budget(reg.parent / FILE)
