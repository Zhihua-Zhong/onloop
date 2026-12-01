"""One budget across every driven project (decision 0022; spike S7): the global rate, the shares, a usage warning that
halves every project's rate, the plan's own seven-day figure, and one row per change of reason."""

import sqlite3
import threading

from onloop import budget

T = 1_000_000.0


def b(tmp_path, **cfg):
    x = budget.Budget(tmp_path / "budget.db")
    x.configure(**({"per_hour": 2, "per_day": 10} | cfg))
    return x


def test_the_global_rate_is_shared_by_every_project(tmp_path):
    x = b(tmp_path)
    assert x.claim("a", "builder", T) is None
    assert x.claim("b", "builder", T + 1) is None
    why = x.claim("a", "builder", T + 2)
    assert why == "global budget: the plan's budget across your projects is used for this hour (2 of 2)"
    assert x.claim("a", "builder", T + 3601) is None  # the hour moved on


def test_a_usage_warning_halves_every_projects_rate_and_keeps_the_plans_figure(tmp_path):
    x = b(tmp_path, per_hour=4)
    x.warn(T + 600, by="a", seven_day=0.87, now=T)
    assert x.claim("b", "builder", T + 1) is None
    assert x.claim("b", "builder", T + 2) is None
    why = x.claim("a", "builder", T + 3)
    assert (
        why
        == "usage warning (all projects): the plan's budget is used for this hour (2 runs; 2 while the usage warning stands)"
    )
    st = x.state(T + 4)
    assert st["allowed_per_hour"] == 2 and st["seven_day"] == 0.87 and st["throttled_until"] == T + 600
    assert budget.plan_line(st["seven_day"]) == "Your Claude plan: 87% of this week's limit used"
    x.warn(
        T + 300, by="b", now=T + 5
    )  # a later warning without a figure keeps the earlier one, and the later end
    st = x.state(T + 6)
    assert st["seven_day"] == 0.87 and st["throttled_until"] == T + 600
    assert x.state(T + 601)["throttled_until"] is None


def test_a_busy_project_keeps_to_its_share_only_while_another_waits(tmp_path):
    x = b(tmp_path, per_hour=4)
    assert x.claim("a", "builder", T, ["a", "b"]) is None
    assert x.claim("a", "builder", T + 1, ["a", "b"]) is None
    assert x.claim("a", "builder", T + 2, ["a", "b"]) is None  # past its share of 2: no one else asked
    x.configure(per_hour=4, run_cap=0)
    con = sqlite3.connect(tmp_path / "budget.db")
    con.execute("INSERT OR REPLACE INTO waiting VALUES ('b', 'builder', ?, 'x')", (T + 3,))
    con.commit()
    con.close()
    why = x.claim("a", "builder", T + 4, ["a", "b"])
    assert why == "global budget: this project has used its share for this hour (3 of 2); another waits"


def test_the_global_run_cap(tmp_path):
    x = b(tmp_path, per_hour=100, run_cap=2, cap_since=T - 1)
    assert x.claim("a", "r", T) is None and x.claim("b", "r", T + 1) is None
    assert x.claim("a", "r", T + 2) == "global run cap: the cap of 2 runs across your projects is reached"


def test_a_refusal_is_recorded_once_per_change_of_reason(tmp_path):
    x = b(tmp_path, per_hour=1)
    x.claim("a", "builder", T)
    for n in range(5):
        x.claim("b", "builder", T + 1 + n)
    x.warn(T + 600, by="a", now=T + 10)
    x.claim("b", "builder", T + 11)
    con = sqlite3.connect(tmp_path / "budget.db")
    rows = con.execute("SELECT why FROM refusals").fetchall()
    con.close()
    assert len(rows) == 2 and rows[1][0].startswith("usage warning")


def test_two_drivers_never_both_take_the_last_slot(tmp_path):
    x = b(tmp_path, per_hour=1)
    got = []

    def go(p):
        got.append(x.claim(p, "builder"))

    ts = [threading.Thread(target=go, args=(p,)) for p in ("a", "b", "c", "d")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert got.count(None) == 1


def test_onloop_budget_shows_and_sets_the_shared_budget(tmp_path, monkeypatch, capsys):
    from onloop import cli, registry

    monkeypatch.setenv(registry.ENV, str(tmp_path / "projects.json"))
    assert cli.main(["budget", "--per-hour", "12", "--run-cap", "60"]) == 0
    out = capsys.readouterr().out
    assert "runs this hour: 0 of 12" in out and "run cap: 60" in out
    assert cli.main(["budget", "--per-hour", "0"]) == 2
