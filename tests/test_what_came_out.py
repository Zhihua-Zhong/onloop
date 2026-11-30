"""What a milestone produced and what its close rests on (the lead's guided run, items 8 and 9): its files changed and
the diff, from snapshots that never touch the person's branch or index; each check as it ran, with its last output;
the folder and how to run it."""

import shutil
import sys

import pytest

from onloop import drive, evidence, procs, project_view, snapshot
from onloop.overlay.ledger import Ledger

from .test_drive import DUE_TEST, accept, finish_deliveries, setup

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git is not installed")


def git(folder, *args):
    return procs.run(["git", *args], cwd=folder, capture_output=True, text=True, check=True).stdout


def test_a_snapshot_never_touches_the_branch_the_index_or_the_files(tmp_path):
    f = tmp_path / "p"
    f.mkdir()
    git(f, "init", "-q")
    (f / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(f, "add", "a.py")
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]  # scan:allow - a reserved test domain
    git(f, *ident, "commit", "-q", "-m", "one")
    (f / ".onloop").mkdir()
    (f / ".onloop" / "ledger.db").write_text("not the project's work", encoding="utf-8")
    before = (git(f, "status", "--porcelain"), git(f, "rev-parse", "HEAD"), git(f, "diff", "--cached"))
    t1 = snapshot.tree(f)
    (f / "a.py").write_text("x = 2\n", encoding="utf-8")
    (f / "b.py").write_text("y = 1\n", encoding="utf-8")
    t2 = snapshot.tree(f)
    assert t1 and t2 and t1 != t2
    after = (git(f, "status", "--porcelain"), git(f, "rev-parse", "HEAD"), git(f, "diff", "--cached"))
    assert before[1:] == after[1:] and "?? b.py" in after[0]  # HEAD and the index as they were
    c = snapshot.change(f, t1, t2)
    assert c["files"] == [{"status": "changed", "path": "a.py"}, {"status": "added", "path": "b.py"}]
    assert "-x = 1" in c["diff"] and "+x = 2" in c["diff"] and not c["truncated"]
    assert ".onloop" not in c["diff"]


def test_a_folder_that_is_not_a_repository_has_no_snapshot(tmp_path):
    assert snapshot.tree(tmp_path) is None


def test_a_closed_milestone_shows_its_files_its_diff_and_its_evidence(tmp_path):
    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        assert "m1" in d.tick().sent
        (folder / "todo.py").write_text(
            (folder / "todo.py")
            .read_text(encoding="utf-8")
            .replace(
                'def add(title: str) -> int:\n    """Add a task; return its id."""\n    task_id = len(_tasks) + 1\n    _tasks.append({"id": task_id, "title": title, "done": False})',
                'def add(title: str, due: str | None = None) -> int:\n    """Add a task; return its id."""\n    task_id = len(_tasks) + 1\n    _tasks.append({"id": task_id, "title": title, "done": False, "due": due})',
            ),
            encoding="utf-8",
        )
        (folder / "test_due.py").write_text(DUE_TEST, encoding="utf-8")
        finish_deliveries(led)
        assert "m1" in d.tick().closed
        view = project_view.build(led, folder, "2026-11-30T12:00:00.000Z")
    m1 = next(m for m in view["milestones"] if m["id"] == "m1")
    assert m1["state"] == "closed"
    paths = {f["path"]: f["status"] for f in m1["change"]["files"]}
    assert paths == {"todo.py": "changed", "test_due.py": "added"}
    check = m1["evidence"]["checks"][0]
    assert (
        check["status"] == "True" and check["message"].startswith("exit 0 in ") and "OK" in check["message"]
    )
    evs = []
    with Ledger(folder / ".onloop" / "ledger.db", readonly=True) as led:
        for r in led.select(
            "SELECT kind, payload FROM events WHERE subject_ref = 'milestone:m1' ORDER BY seq"
        ):
            evs.append((r["kind"], r["payload"]))
    t = project_view.trees([(k, p) for k, p in evs if k != "milestone.observed"])
    assert "+def add(title: str, due: str | None = None) -> int:" in snapshot.change(folder, *t)["diff"]


def test_a_check_that_passes_keeps_its_last_lines(tmp_path):
    (tmp_path / "check.py").write_text("print('Ran 3 tests')\nprint('OK')\n", encoding="utf-8")
    status, reason, message = evidence._run(f'"{sys.executable}" check.py', tmp_path)
    assert (status, reason) == ("True", "CommandSucceeded") and message.endswith("Ran 3 tests | OK")


def test_how_to_run_it_is_said_only_where_onloop_can_tell(tmp_path):
    class P:
        raw: dict = {}

    assert project_view.run_hint(tmp_path, P()) is None
    (tmp_path / "index.html").write_text("<p>hi</p>", encoding="utf-8")
    assert project_view.run_hint(tmp_path, P()) == "open index.html in your browser"
    (tmp_path / "package.json").write_text('{"scripts": {"dev": "vite"}}', encoding="utf-8")
    assert project_view.run_hint(tmp_path, P()) == "npm run dev"
    P.raw = {"run": "python serve.py, then open the address it prints"}
    assert project_view.run_hint(tmp_path, P()).startswith("python serve.py")


def test_open_the_folder_opens_that_projects_folder_on_the_persons_click(tmp_path, monkeypatch):
    from onloop.daemon import project_route

    from .test_project_api import Supervisor

    opened = []
    monkeypatch.setattr(project_route, "opener", opened.append)
    api = project_route.ProjectsAPI(
        tmp_path / "hub" / "ledger.db", fixed=False, reg=tmp_path / "p.json", supervisor=Supervisor()
    )
    pid = api.handle(
        None, "create", {"folder": str(tmp_path / "demo"), "template": "demo-todo", "name": "demo"}
    )["project"]["id"]
    assert api.handle(None, "open_folder", {"id": pid}) == {"opened": str(tmp_path / "demo")}
    assert opened == [tmp_path / "demo"]


def test_the_live_step_line_and_the_estimate_from_actuals(tmp_path):
    """Items 10 and 11 of the guided run: what the owner is doing now, from the run's last tool call; and time left
    learned from what has closed, saying so, rather than the plan's range ("11.8-17.5 h left" after m1 took minutes)."""
    import json as _json

    from onloop import roadmap as rm

    folder = tmp_path / "p"
    (folder / ".onloop").mkdir(parents=True)
    now = "2026-11-30T12:00:00.000Z"
    (folder / ".onloop" / "activity.json").write_text(
        _json.dumps(
            {
                "role": "builder",
                "run": "r1",
                "at": "2026-11-30T11:58:00.000Z",
                "tool": "Edit",
                "target": str(folder / "src" / "server.py"),
            }
        ),
        encoding="utf-8",
    )
    a = project_view.activity(folder, now)
    assert a["words"] == "editing src/server.py" and a["role"] == "builder" and 110 < a["age_s"] < 130
    assert (
        project_view.activity(folder, "2026-11-30T13:00:00.000Z") is None
    )  # older than half an hour: not now
    roadmap = [
        {
            "id": "m1",
            "title": "a",
            "exit": [],
            "depends_on": [],
            "owner": "b",
            "estimate": {"o": 1, "m": 2, "p": 3},
        },
        {
            "id": "m2",
            "title": "b",
            "exit": [],
            "depends_on": ["m1"],
            "owner": "b",
            "estimate": {"o": 1, "m": 2, "p": 3},
        },
    ]
    events = {
        "m1": [
            ("milestone.sent", {"at": "2026-11-30T10:00:00.000Z"}),
            ("milestone.closed", {"at": "2026-11-30T10:06:00.000Z"}),
        ]
    }
    actuals = project_view._actuals(roadmap, events, {"m1"})
    assert actuals == [{"id": "m1", "took_h": 0.1, "planned_h": 2.0}]
    left = project_view._left(rm.critical_path(roadmap, {"m1"}), actuals)
    assert left["basis"] == "actuals" and left["expected"] < 0.2 and left["from"][0]["id"] == "m1"
    plan = project_view._left(rm.critical_path(roadmap, set()), [])
    assert plan["basis"] == "plan" and plan["from"] == []


def test_a_runs_tool_call_is_its_latest_activity():
    from onloop.carrier.stream import Stream

    s = Stream()
    line = {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "text", "text": "x"},
                {"type": "tool_use", "name": "Edit", "input": {"file_path": "todo.py"}},
            ]
        },
    }
    assert s.feed(__import__("json").dumps(line)) == "tool" and s.activity == {
        "tool": "Edit",
        "target": "todo.py",
    }
    assert (
        s.feed('{"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}}') == "other"
    )


def test_a_closed_milestones_evidence_is_what_it_closed_on():
    """The guided run: m1 read "closed on evidence" while its review check showed a red fail, re-judged against later
    work. A closed milestone shows the observation it closed on (a commit's checks stay that commit's)."""
    failing = {"closed": False, "conditions": [{"criterion": "review: reviewer", "status": "False"}]}
    passing = {"closed": True, "conditions": [{"criterion": "review: reviewer", "status": "True"}]}
    aged = {
        "closed": False,
        "conditions": [{"criterion": "review: reviewer", "status": "False", "reason": "ApprovalStale"}],
    }
    # the loop logs the close, then the observation that made it, then later work ages the approval
    evs = [
        ("milestone.sent", {}),
        ("milestone.observed", failing),
        ("milestone.closed", {}),
        ("milestone.observed", passing),
        ("milestone.observed", aged),
    ]
    assert project_view._at_close(evs) is passing
    # an older ledger, where the closing observation came first
    assert project_view._at_close([("milestone.observed", passing), ("milestone.closed", {})]) is passing
    assert project_view._at_close([("milestone.observed", failing)]) is None  # never closed
