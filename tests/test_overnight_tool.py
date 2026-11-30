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
    assert overnight.STOP_SEVEN_DAY == 0.95 and overnight.PORT == 8793
