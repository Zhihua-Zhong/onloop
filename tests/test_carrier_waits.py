"""0.8.0's weekend-test items in the carrier (decision 0021): a wait is never silent, the run cap stops cleanly and
reports, the driving budget, and onloopd's watchdog that reads the stated reason before it acts."""

import json
import pathlib

from onloop import agents, derive, home
from onloop.carrier import loop
from onloop.daemon import watchdog

from . import carrier_helpers as h


def waits(c):
    return [
        r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
        for r in c.led.select("SELECT payload FROM events WHERE kind = 'role.waiting' ORDER BY seq")
    ]


def test_a_budget_wait_is_logged_once_with_its_kind_and_cleared_when_the_role_moves(tmp_path):
    cfg = h.config(tmp_path, roles={"builder": h.role(cwd=tmp_path, runs_per_hour=1)})
    c = h.carrier(tmp_path, cfg)
    h.start(c)
    h.say(c, "one")
    c.tick()
    assert waits(c) == []  # it moved: nothing to log
    h.say(c, "two")
    c.tick()
    c.tick()  # the same reason again: logged once
    logged = waits(c)
    assert len(logged) == 1 and logged[0]["kind"] == "budget" and logged[0]["role"] == "builder"
    assert logged[0]["reason"].startswith("budget")
    import dataclasses

    # the budget frees up: it moves, and that is logged too
    c.cfg = dataclasses.replace(c.cfg, roles=(dataclasses.replace(c.cfg.roles[0], runs_per_hour=10),))
    c.tick()
    assert waits(c)[-1]["reason"] is None and waits(c)[-1]["kind"] is None


def test_a_usage_warning_wait_says_so_and_until_when(tmp_path):
    cfg = h.config(tmp_path, roles={"builder": h.role(cwd=tmp_path, runs_per_hour=2)})
    c = h.carrier(tmp_path, cfg)
    h.start(c)
    h.say(c, "one")
    c.tick()
    c.rate_factor_until = c.wall() + 3600  # the subscription warned: runs halved for an hour
    h.say(c, "two")
    why = c.tick().waiting["builder"]
    assert why.startswith("usage warning: runs halved until ") and "budget" in why
    last = waits(c)[-1]
    assert last["kind"] == "usage_throttle" and last["until"]


def test_the_last_logged_reason_survives_a_restart_so_nothing_is_logged_twice(tmp_path):
    cfg = h.config(tmp_path, roles={"builder": h.role(cwd=tmp_path, runs_per_hour=1)})
    c = h.carrier(tmp_path, cfg)
    h.start(c)
    h.say(c, "one")
    c.tick()
    h.say(c, "two")
    c.tick()
    c.led.close()
    again = h.carrier(tmp_path, cfg)
    again.tick()
    assert len(waits(again)) == 1


def test_no_due_delivery_waits_without_a_stated_reason(tmp_path):
    """Each way the carrier holds a due delivery back gives the role a reason (the weekend test's gap 1)."""
    cases = {
        "not logged in": dict(login=h.LoggedIn("not logged in: run `claude` once and sign in")),
        "listing": dict(listings=h.Listings(ok=False)),
        "held elsewhere": dict(listings=h.Listings(rows=[{"sessionId": h.SID, "pid": 1, "status": "busy"}])),
    }
    for name, kw in cases.items():
        d = tmp_path / name.replace(" ", "_")
        d.mkdir()
        c = h.carrier(d, h.config(d), **kw)
        h.start(c)
        h.say(c, "hi")
        rep = c.tick()
        assert rep.waiting.get("builder"), name
        assert waits(c) and waits(c)[-1]["reason"] == rep.waiting["builder"], name
        c.led.close()


def test_the_run_cap_stops_new_runs_and_reports_once(tmp_path):
    cfg = h.config(tmp_path, run_cap=1)
    c = h.carrier(tmp_path, cfg)
    h.start(c)
    h.say(c, "one")
    assert c.tick().acted
    h.say(c, "two")
    rep = c.tick()
    assert not rep.acted and rep.waiting["builder"].startswith("run cap: 1 of 1")
    c.tick()
    rows = c.led.select("SELECT payload FROM events WHERE kind = 'carrier.cap_reached'")
    assert len(rows) == 1
    p = rows[0]["payload"] if isinstance(rows[0]["payload"], dict) else json.loads(rows[0]["payload"])
    assert p["cap"] == 1 and p["runs"] == 1 and p["by_role"] == {"builder": 1}
    assert c.led.select("SELECT 1 FROM items WHERE id LIKE 'alert:carrier:cap:%' AND state = 'open'")
    assert waits(c)[-1]["kind"] == "run_cap"


def test_the_driving_budget_and_a_roles_own_limit(tmp_path):
    cfg = h.config(
        tmp_path,
        roles={
            "builder": h.role(cwd=tmp_path),
            "reviewer": h.role(sid=h.SID2, cwd=tmp_path, runs_per_hour=7),
        },
        budget="drive",
    )
    by = {r.name: (r.runs_per_hour, r.runs_per_day) for r in cfg.roles}
    assert by == {"builder": (30, 300), "reviewer": (7, 300)}
    assert h.config(tmp_path).roles[0].runs_per_hour == 4  # the default stays 4 an hour


# Each reason the carrier gives (loop.py, guards.py), its kind, and the plain sentence the person reads.
REASONS = [
    (
        "usage warning: runs halved until 02:30 UTC; budget: 2 of 2 runs in the last hour",
        "usage_throttle",
        "your Claude plan is near its limit, 2 runs an hour",
    ),
    (
        "run cap: 60 of 60 runs since the carrier was started",
        "run_cap",
        "the run cap of 60 runs you set is reached; `onloop carrier start` lets it go on",
    ),
    (
        "budget: 4 of 4 runs in the last hour",
        "budget",
        "it has used its 4 runs for this hour; it goes on by itself",
    ),
    (
        "budget: 24 of 24 runs in the last day",
        "budget",
        "it has used its 24 runs for today; it goes on by itself",
    ),
    (
        "budget: 7300 s of 7200 s of wall time in the last day",
        "budget",
        "it has used its run time for today; it goes on by itself",
    ),
    (
        "budget: the carrier used 15000 s of its 14400 s across roles in the last day",
        "budget",
        "the team has used its run time for today; it goes on by itself",
    ),
    (
        "held_elsewhere: the session is open in another process",
        "held_elsewhere",
        "its session is open in another window; close it there and it goes on",
    ),
    (
        "the agents listing could not be read (claude agents --json exited 1); nothing is spawned",
        "listing",
        "onloop can't see Claude's sessions just now; it tries again by itself",
    ),
    ("the session is leased by another carrier", "lease", "another onloop is already delivering to it"),
    (
        "the kill switch is on (carrier.off)",
        "kill_switch",
        "the stop switch is on; `onloop carrier start` lets it go on",
    ),
    (
        "observe-only: the carrier is not started (`onloop carrier start`)",
        "carrier_off",
        "onloop is not sending messages yet; `onloop carrier start` turns it on",
    ),
    (
        "paused: not_logged_in",
        "not_logged_in",
        "Claude is signed out on this computer; sign in to Claude Code once and it goes on",
    ),
    (
        "`claude auth status` says the CLI is not logged in; log in with `claude` then `/login`",
        "not_logged_in",
        "Claude is signed out on this computer; sign in to Claude Code once and it goes on",
    ),
    (
        "paused: usage_limited",
        "carrier_paused",
        "onloop paused sending; `onloop carrier start` lets it go on",
    ),
    (
        "observe-only: builder has not opted in to messages",
        "not_opted_in",
        "it has not opted in to messages from onloop",
    ),
    (
        "builder is paused by the human",
        "role_paused",
        "you paused it; `onloop role resume builder` lets it go on",
    ),
    (
        "not_driven: another project is the driven one",
        "not_driven",
        "this project is not driven; its work waits until you drive it again",
    ),
    (
        "global budget: the plan's budget across your projects is used for this hour (2 of 2)",
        "global_budget",
        "the plan's budget across your projects is used for now; it goes on by itself",
    ),
    (
        "global budget: this project has used its share for this hour (3 of 2); another waits",
        "global_budget",
        "this project has used its share of the plan for this hour, while another waits; it goes on by itself",
    ),
    (
        "global run cap: the cap of 60 runs across your projects is reached",
        "global_budget",
        "work is paused: the run cap of 60 across your projects is reached; raise it to go on",
    ),
    (
        "usage warning (all projects): the plan's budget is used for this hour (2 runs; 1 while the usage warning stands)",
        "usage_throttle",
        "your Claude plan is near its limit, so every driven project runs half as often; it goes on by itself",
    ),
    ("something new", "other", "something new"),
]
SYSTEM_WORDS = (
    "usage warning",
    "observe-only",
    "budget:",
    "lease",
    "listing",
    "held_elsewhere",
    "carrier.off",
)


def test_each_reason_has_its_kind_and_a_plain_sentence():
    assert loop.wait_kind(None) is None
    for reason, kind, words in REASONS:
        assert loop.wait_kind(reason) == kind, reason
        said = derive.held_words(kind, reason, "builder")
        assert said == words, (reason, said)
        if kind != "other":
            assert not any(w in said for w in SYSTEM_WORDS), said


def test_the_tooltip_keeps_the_carriers_reason_without_its_utc_clock():
    assert derive.held_detail(REASONS[0][0]) == (
        "the Claude plan reported a usage warning, so its runs an hour are halved; budget: 2 of 2 runs in the last hour"
    )
    assert (
        derive.held_detail("budget: 4 of 4 runs in the last hour") == "budget: 4 of 4 runs in the last hour"
    )


# -- the watchdog --------------------------------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Thread:
    def __init__(self, alive=True):
        self.alive = alive

    def is_alive(self):
        return self.alive


def dog(c, clock, threads, **kw):
    made = iter(threads)
    return watchdog.Watchdog(c, c.lock, lambda: next(made), clock=clock, **kw)


def wd_kinds(c):
    return [
        r["kind"] for r in c.led.select("SELECT kind FROM events WHERE kind LIKE 'watchdog.%' ORDER BY seq")
    ]


def test_the_watchdog_judges_nothing_in_its_grace_period(tmp_path):
    c = h.carrier(tmp_path)
    clock = Clock()
    w = dog(c, clock, [Thread(alive=False)])
    clock.t += watchdog.GRACE_S - 1
    assert w.check() == [] and wd_kinds(c) == []


def test_an_ended_carrier_thread_is_restarted_with_a_backoff_then_escalated_after_three(tmp_path):
    c = h.carrier(tmp_path)
    clock = Clock()
    w = dog(c, clock, [Thread(alive=False) for _ in range(4)], grace_s=0)
    c.beat = clock.t
    assert w.check() == []  # seen ended: waits 30 s first
    assert wd_kinds(c) == ["watchdog.stalled"]
    clock.t += 30
    assert "restarted" in w.check()[0]  # the 1st, after 30 s
    for wait in (60, 120):  # each new thread ends too: the 2nd after 60 s, the 3rd after 120
        clock.t += 1
        assert w.check() == []
        clock.t += wait - 1
        assert w.check() == []
        clock.t += 1
        assert "restarted" in w.check()[0]
    assert len(w.restarts) == 3
    clock.t += 1
    did = w.check()
    assert did and did[0].startswith("escalated to the person")
    assert wd_kinds(c).count("watchdog.restarted") == 3 and wd_kinds(c)[-1] == "watchdog.escalated"
    assert c.led.select("SELECT 1 FROM items WHERE id LIKE 'alert:carrier:watchdog:%' AND state = 'open'")
    clock.t += 1000
    assert w.check() == []  # once escalated, it stops trying


def test_a_live_but_silent_carrier_is_escalated_not_restarted(tmp_path):
    c = h.carrier(tmp_path)
    clock = Clock()
    w = dog(c, clock, [Thread(alive=True)], grace_s=0)
    c.beat = clock.t
    clock.t += watchdog.STALE_S - 1
    assert w.check() == []
    c.running = "builder"
    clock.t += 2
    did = w.check()
    assert did and "no sign of life" in did[0] and "builder's run" in did[0]
    assert w.restarts == [] and wd_kinds(c) == ["watchdog.escalated"]


def test_a_stated_reason_is_a_wait_and_a_due_delivery_with_none_is_flagged_once(tmp_path):
    cfg = h.config(tmp_path, roles={"builder": h.role(cwd=tmp_path, runs_per_hour=1)})
    c = h.carrier(tmp_path, cfg)
    h.start(c)
    h.say(c, "one")
    c.tick()
    h.say(c, "two")
    c.tick()  # waits on its budget: a stated reason
    clock = Clock()
    w = dog(c, clock, [Thread()], grace_s=0)
    c.beat = clock.t
    assert w.check() == [] and wd_kinds(c) == []
    c._waits["builder"] = None  # as if the carrier said nothing holds it back, yet the delivery stays due
    did = w.check()
    assert len(did) == 1 and "no run, no reason" in did[0]
    assert w.check() == [] and wd_kinds(c) == ["watchdog.unexplained_wait"]
    assert c.led.select("SELECT 1 FROM items WHERE id LIKE 'alert:carrier:unexplained:%' AND state = 'open'")


def test_roles_behind_a_run_in_flight_are_waiting_on_it(tmp_path):
    c = h.carrier(tmp_path)
    h.start(c)
    h.say(c, "hi")
    clock = Clock()
    w = dog(c, clock, [Thread()], grace_s=0)
    c.beat, c.running = clock.t, "reviewer"
    assert w.check() == [] and wd_kinds(c) == []


def test_the_carrier_shows_signs_of_life_on_each_pass(tmp_path):
    c = h.carrier(tmp_path)
    c.beat = 0.0
    c.tick()
    assert c.beat > 0 and c.running is None


# -- what the pages show -------------------------------------------------------------------------------------------


def test_home_and_the_agent_card_say_why_a_role_is_held_and_drop_it_when_it_moves(tmp_path):
    cfg = h.config(tmp_path, roles={"builder": h.role(cwd=tmp_path, runs_per_hour=2)})
    c = h.carrier(tmp_path, cfg)
    h.start(c)
    h.say(c, "one")
    c.tick()
    h.say(c, "two")
    c.tick()
    h.say(c, "three")
    c.rate_factor_until = c.wall() + 3600
    c.tick()
    now = c.led.now()
    held = derive.waits(c.led, now)
    assert [(w["role"], w["kind"], w["words"]) for w in held] == [
        ("builder", "usage_throttle", "your Claude plan is near its limit, 1 run an hour")
    ]
    assert held[0]["until"] and held[0]["due"] == 1
    assert home.build(c.led, now)["held"] == held
    card = next(a for a in agents.cards(c.led, now)["agents"] if a["role"] == "builder")
    assert card["held"] == held[0]
    c.rate_factor_until = 0.0
    import dataclasses

    c.cfg = dataclasses.replace(c.cfg, roles=(dataclasses.replace(c.cfg.roles[0], runs_per_hour=10),))
    c.tick()  # it moves: the run takes the delivery
    assert derive.waits(c.led, c.led.now()) == []


def test_the_carriers_settings_file_is_absolute_even_from_a_relative_state_folder(tmp_path, monkeypatch):
    """Spike S7: a driver given a relative folder passed a relative settings path, which the run, started in the role's
    own folder, could not find (exit 1 in under a second)."""
    monkeypatch.chdir(tmp_path)
    c = h.carrier(tmp_path)
    rel = loop.Carrier(c.led, c.cfg, pathlib.Path("."))
    assert rel.settings_file(c.cfg.roles[0]).is_absolute()


class Shared:
    """A stand-in for the global budget (decision 0022)."""

    def __init__(self, why=None, until=0.0):
        self.why, self.until, self.claims, self.warned = why, until, [], []

    def claim(self, role):
        self.claims.append(role)
        return self.why

    def warn(self, until, seven_day):
        self.warned.append((until, seven_day))

    def throttled_until(self):
        return self.until


def test_the_global_budget_is_claimed_at_the_lease_and_a_refusal_is_a_stated_wait(tmp_path):
    shared = Shared(
        why="global budget: the plan's budget across your projects is used for this hour (2 of 2)"
    )
    c = h.carrier(tmp_path, shared=shared)
    h.start(c)
    h.say(c, "hi")
    rep = c.tick()
    assert not rep.acted and shared.claims == ["builder"]
    assert waits(c)[-1]["kind"] == "global_budget"
    shared.why = None
    assert c.tick().acted  # the slot is free: the run starts


def test_no_slot_is_claimed_for_a_run_that_cannot_start(tmp_path):
    shared = Shared()
    c = h.carrier(tmp_path, shared=shared, login=h.LoggedIn("not logged in"))
    h.start(c)
    h.say(c, "hi")
    c.tick()
    assert shared.claims == []  # signed out: no slot was taken


def test_another_projects_usage_warning_slows_this_one(tmp_path):
    shared = Shared(until=10**10)
    cfg = h.config(tmp_path, roles={"builder": h.role(cwd=tmp_path, runs_per_hour=2)})
    c = h.carrier(tmp_path, cfg, shared=shared)
    h.start(c)
    h.say(c, "one")
    c.tick()
    h.say(c, "two")
    assert (
        c.tick().waiting["builder"].startswith("usage warning")
    )  # halved to 1 an hour by the shared warning
