"""onloopd's watchdog over its own carrier (0.8.0, decision 0021): honest about why nothing moves.

The weekend test's lesson: from outside, a carrier waiting on its budget looks exactly like a dead one, and a watchdog
that cannot tell them apart restarts a healthy carrier in a loop. So this one:

- reads the stated reason first. A role with a logged waiting reason (`role.waiting`) is waiting, not stalled, and a
  role behind another role's run in flight is waiting on that run;
- judges nothing in the grace period after onloopd starts, or after a restart;
- calls the carrier stalled only when its thread has ended, or it has shown no sign of life (a pass, or a run renewing
  its lease every 30 s) for `stale_s`;
- restarts an ended carrier thread with a backoff (30 s, then 60, then 120), at most 3 times in 10 minutes; then it
  escalates to the person (an alert) and restarts nothing more. A thread that is alive but stuck is not restarted (a
  second thread on the same carrier would race the first): it is escalated at once;
- flags a delivery that has been due past the grace period with no run and no stated reason (`watchdog.unexplained_wait`),
  once per delivery, with an alert: that is the case nobody could explain in spike S2d.

Every verdict is an event in the ledger, so the pages and a person reading it later see what the watchdog saw.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from .. import events as ev

GRACE_S = 120.0  # after onloopd starts, and after each restart: no verdict
STALE_S = 300.0  # no sign of life for this long: stalled (a run in flight renews every 30 s)
BACKOFF_S = (30.0, 60.0, 120.0)  # wait before the 1st, 2nd and 3rd restart
MAX_RESTARTS, WINDOW_S = 3, 600.0


def _event(kind: str, subject: str, payload: dict, eid: str | None = None) -> dict:
    return {
        "id": eid or f"{kind}:{uuid.uuid4().hex}",
        "source": "carrier",  # the ledger's source for the carrier and what watches it; the actor says which
        "kind": kind,
        "subject_ref": subject,
        "actor": "watchdog",
        "payload": payload,
    }


class Watchdog:
    def __init__(
        self,
        carrier: Any,
        lock: threading.Lock,
        start_thread: Callable[[], threading.Thread],
        *,
        clock: Callable[[], float] = time.monotonic,
        grace_s: float = GRACE_S,
        stale_s: float = STALE_S,
        backoff_s: tuple[float, ...] = BACKOFF_S,
        max_restarts: int = MAX_RESTARTS,
        window_s: float = WINDOW_S,
        say: Callable[[str], None] = lambda m: None,
    ):
        self.carrier, self.lock, self.start_thread, self.clock = carrier, lock, start_thread, clock
        self.grace_s, self.stale_s, self.backoff_s = grace_s, stale_s, backoff_s
        self.max_restarts, self.window_s, self.say = max_restarts, window_s, say
        self.thread = start_thread()
        self.since = clock()  # the grace period runs from here
        self.restarts: list[float] = []
        self.ended_at: float | None = None  # when the thread was first seen ended
        self.escalated = False
        self.flagged: set[str] = set()  # deliveries already reported as an unexplained wait

    def check(self) -> list[str]:
        """One look. Returns what it did, for onloopd's log."""
        now = self.clock()
        if now - self.since < self.grace_s:
            return []
        done = self._liveness(now)
        if not done:
            done = self._unexplained(now)
        return done

    # -- the carrier thread -----------------------------------------------------------------------------------------

    def _liveness(self, now: float) -> list[str]:
        alive = self.thread.is_alive()
        quiet = now - self.carrier.beat
        if alive and quiet < self.stale_s:
            self.ended_at = None
            return []
        if self.escalated:
            return []
        if alive:  # stuck in a call that does not return: a second thread would race it
            return self._escalate(
                f"the carrier has shown no sign of life for {int(quiet)} s"
                + (f", in {self.carrier.running}'s run" if self.carrier.running else ""),
                {"quiet_s": int(quiet), "thread_alive": True, "running": self.carrier.running},
            )
        if self.ended_at is None:
            self.ended_at = now
            self._log("watchdog.stalled", {"why": "the carrier thread ended", "thread_alive": False})
        self.restarts = [t for t in self.restarts if now - t < self.window_s]
        if len(self.restarts) >= self.max_restarts:
            return self._escalate(
                f"the carrier thread ended again after {len(self.restarts)} restarts in {int(self.window_s / 60)} min",
                {"restarts": len(self.restarts), "window_s": int(self.window_s), "thread_alive": False},
            )
        wait = self.backoff_s[min(len(self.restarts), len(self.backoff_s) - 1)]
        if now - self.ended_at < wait:
            return []
        self.thread = self.start_thread()
        self.restarts.append(now)
        self.ended_at = None
        self.since = now  # a fresh grace period
        self._log("watchdog.restarted", {"n": len(self.restarts), "after_s": int(wait)})
        return [f"restarted the carrier thread ({len(self.restarts)} of {self.max_restarts} in 10 min)"]

    def _escalate(self, why: str, detail: dict) -> list[str]:
        self.escalated = True
        with self.lock:
            self.carrier.led.append(_event("watchdog.escalated", "carrier", {"why": why, **detail}))
            self.carrier._alert(
                f"watchdog:{uuid.uuid4().hex[:8]}",
                f"onloopd's watchdog stopped trying: {why}; restart onloopd once you have looked",
                None,
                detail,
            )
        return [f"escalated to the person: {why}"]

    # -- a delivery due with no reason ------------------------------------------------------------------------------

    def _unexplained(self, now: float) -> list[str]:
        if self.carrier.running:  # every other role waits on that run: a stated reason
            return []
        waits = self.carrier._waits or {}
        done: list[str] = []
        with self.lock:
            led = self.carrier.led
            wall = ev.parse_ts(led.now())
            for role in self.carrier.cfg.roles:
                if waits.get(role.name):  # a stated reason: a wait, not a stall
                    continue
                rows = led.select(
                    "SELECT id, created_at, next_attempt_at FROM deliveries WHERE to_role = ? AND kind IS NOT NULL "
                    "AND state = 'created' ORDER BY created_at, id",
                    (role.name,),
                )
                for d in rows:
                    if d["id"] in self.flagged:
                        continue
                    due_at = max(x for x in (d["created_at"], d["next_attempt_at"]) if x)
                    due_for = (wall - ev.parse_ts(due_at)).total_seconds()
                    if due_for < self.grace_s:
                        continue
                    self.flagged.add(d["id"])
                    payload = {"role": role.name, "delivery": d["id"], "due_for_s": int(due_for)}
                    led.append(_event("watchdog.unexplained_wait", f"role:{role.name}", payload))
                    self.carrier._alert(
                        f"unexplained:{d['id']}",
                        f"{role.name}'s delivery has been due for {int(due_for)} s with no run and no stated reason",
                        None,
                        payload,
                    )
                    done.append(f"{role.name}: delivery {d['id']} due {int(due_for)} s, no run, no reason")
        return done

    def _log(self, kind: str, payload: dict) -> None:
        with self.lock:
            self.carrier.led.append(_event(kind, "carrier", payload))
