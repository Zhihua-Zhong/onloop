"""The roadmap generator (0.8.0; spike S1): one headless call, checked with no model before anyone sees it, logged as
the smart layer's texts are; off, the denylist or a bad answer leave the person to write the milestones."""

import json

import pytest

from onloop import brief, roadmap_gen
from onloop.overlay.ledger import Ledger

FOUND = {"language": "Python", "test_command": "python -m unittest", "ci": [], "files": 3}
ROLES = ["builder", "reviewer"]
GOOD = {
    "milestones": [
        {
            "id": "m1",
            "title": "tasks carry a due date",
            "exit": [{"kind": "tests", "value": "python -m unittest test_due"}],
            "depends_on": [],
            "owner": "builder",
            "estimate": {"o": 0.5, "m": 1, "p": 2},
        },
        {
            "id": "m2",
            "title": "the overdue tasks are listed",
            "exit": [{"kind": "tests", "value": "python -m unittest test_overdue"}],
            "depends_on": ["m1"],
            "owner": "builder",
            "estimate": {"o": 0.5, "m": 1, "p": 2},
        },
        {
            "id": "m3",
            "title": "the list exports to JSON, reviewed",
            "exit": [
                {"kind": "tests", "value": "python -m unittest"},
                {"kind": "review", "value": "reviewer"},
            ],
            "depends_on": ["m2"],
            "owner": "builder",
            "estimate": {"o": 1, "m": 1.5, "p": 3},
        },
    ]
}


def answer(output):
    def run(argv, stdin, env, cwd, timeout):
        run.seen = {"argv": argv, "stdin": stdin, "env": env}
        return 0, json.dumps({"result": json.dumps(output), "usage": {"output_tokens": 600}}), ""

    return run


def texts(led):
    return [
        (r["kind"], r["subject_ref"]) for r in led.select("SELECT kind, subject_ref FROM events ORDER BY seq")
    ]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("ONLOOP_SMART", "on")
    brief.set_denylist([])


def test_a_checked_roadmap_is_proposed_and_logged(tmp_path, on):
    with Ledger(tmp_path / "l.db") as led:
        run = answer(GOOD)
        out = roadmap_gen.propose(
            led, "add due dates and an overdue list, with tests", FOUND, ROLES, ["tests"], run=run
        )
        assert [m["id"] for m in out["milestones"]] == ["m1", "m2", "m3"]
        assert texts(led) == [("text.generated", "text:roadmap")]
    assert "--tools" in run.seen["argv"] and "ANTHROPIC_API_KEY" not in run.seen["env"]
    assert "language: Python" in run.seen["stdin"] and "test command: python -m unittest" in run.seen["stdin"]


def test_a_roadmap_that_fails_its_checks_is_not_shown(tmp_path, on):
    bad = json.loads(json.dumps(GOOD))
    bad["milestones"][0]["exit"] = [{"kind": "tests", "value": "python -m unittest | tee log"}]
    bad["milestones"][1]["owner"] = "ghost"
    with Ledger(tmp_path / "l.db") as led:
        with pytest.raises(brief.Off, match="did not pass its checks"):
            roadmap_gen.propose(led, "goal", FOUND, ROLES, run=answer(bad))
        assert texts(led) == [("text.rejected", "text:roadmap")]
    assert any("no shell" in p for p in roadmap_gen.check(bad, ROLES))
    assert "2 milestones, not 3 to 6" in roadmap_gen.check({"milestones": GOOD["milestones"][:2]}, ROLES)


def test_off_and_the_denylist_send_nothing(tmp_path, monkeypatch):
    with Ledger(tmp_path / "l.db") as led:
        with pytest.raises(brief.Off, match="smart: off"):
            roadmap_gen.propose(led, "goal", FOUND, ROLES, run=answer(GOOD))  # conftest: ONLOOP_SMART=off
        monkeypatch.setenv("ONLOOP_SMART", "on")
        deny = tmp_path / "deny.txt"
        deny.write_text("secret-project-word\n", encoding="utf-8")
        brief.set_denylist([str(deny)])
        try:
            sent = answer(GOOD)
            with pytest.raises(brief.Off, match="denylist"):
                roadmap_gen.propose(led, "ship the secret-project-word feature", FOUND, ROLES, run=sent)
            assert not hasattr(sent, "seen")  # never called
        finally:
            brief.set_denylist([])
        assert texts(led) == [("text.rejected", "text:roadmap")]


def test_the_milestones_are_written_in_the_goals_language():
    """The lead's guided run: a goal in Chinese got Chinese milestones. The prompt says so, so it stays that way."""
    from onloop import roadmap_gen

    goal = "\u505a\u4e00\u4e2a\u5c0f\u578b\u7684\u5546\u54c1\u7ba1\u7406\u7f51\u7ad9"  # Chinese on purpose, as escapes: the repo's text is English only
    text = roadmap_gen.prompt(goal, {}, ["builder"], [])
    assert "in the language the goal is written in" in text and goal in text
