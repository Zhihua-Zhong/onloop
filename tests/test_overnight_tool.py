"""tools/overnight.py's judge (0.8.0 plan §7.2): what is ready, what the plan's figure is, why a role waits. Read from
the ledger only, as the run's outside judge does; no model and no process here."""

import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("overnight", ROOT / "tools" / "overnight.py")
overnight = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(overnight)


def state(milestones=(), blocked=(), runs=(), waiting=()):
    return {
        "milestones": [(k, m, "t") for k, m in milestones],
        "blocked": [{"ref": r} for r in blocked],
        "runs": list(runs),
        "waiting": [{"payload": json.dumps(w), "ts_system": "t"} for w in waiting],
        "open": [],
    }


def test_ready_follows_the_lines_and_leaves_the_persons_milestone_alone():
    assert overnight.ready(state(blocked=["a1"])) == [
        "b1"
    ]  # a1 waits on the person; a2 after it; b1 starts line B
    s = state([("milestone.sent", "b1"), ("milestone.closed", "b1")], blocked=["a1"])
    assert overnight.ready(s) == ["b2"]
    s = state([("milestone.closed", "b1"), ("milestone.reopened", "b1")], blocked=["a1"])
    assert overnight.ready(s) == ["b1"]  # reopened: ready again


def test_the_plans_figure_is_the_last_runs_and_a_wait_is_its_last_reason():
    runs = [
        {"rate_limit": json.dumps({"utilization": {"seven_day": 0.88}})},
        {"rate_limit": None},
        {"rate_limit": json.dumps({"utilization": {"seven_day": 0.9}})},
    ]
    assert overnight.seven_day(state(runs=runs)) == 0.9 and overnight.seven_day(state()) is None
    w = [
        {"role": "builder", "reason": "usage warning"},
        {"role": "reviewer", "reason": "x"},
        {"role": "builder", "reason": None},
    ]
    assert overnight.stated(state(waiting=w), "builder") is None  # moving again
    assert overnight.stated(state(waiting=w[:2]), "builder") == "usage warning"


def test_the_default_schedule_has_every_fault_the_plan_names():
    kinds = {f["kind"] for f in overnight.FAULTS}
    assert kinds == {"blocked", "kill_role", "kill_driver", "kill_hub", "restart", "throttle"}
    assert overnight.STOP_SEVEN_DAY == 0.95 and overnight.PORT == 8792


def test_the_port_and_the_start_time_are_options():
    """The night of 2026-12-01: 8793 is the lead's own hub and 8790 the dogfood, so the run takes --port (8792 by
    default) and refuses theirs; --start-at waits until a local time, and a time just past starts at once."""
    import datetime as dt

    import pytest

    a = overnight.parser().parse_args(
        ["run", "x", "--port", "8792", "--start-at", "22:00", "--run-cap", "60"]
    )
    assert (a.port, a.start_at, a.run_cap, a.keeper) == (8792, "22:00", 60, "script")
    assert a.stop_at == 0.95  # the default; the lead's daily pace sets it per night
    b = overnight.parser().parse_args(["run", "x", "--stop-at", "0.14"])
    assert b.stop_at == 0.14
    assert overnight.parser().parse_args(["prepare", "x"]).port == 8792
    for taken in ("8790", "8793"):
        with pytest.raises(SystemExit, match="another hub"):
            overnight.main(["prepare", "x", "--port", taken])
    tz = dt.timezone(dt.timedelta(hours=9))
    now = dt.datetime(2026, 12, 1, 19, 30, tzinfo=tz)
    assert overnight.seconds_until("22:00", now) == 2.5 * 3600
    assert overnight.seconds_until("19:00", now) == 0
