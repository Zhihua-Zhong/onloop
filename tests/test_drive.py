"""The reconcile loop (0.8.0, decision 0022) on a real demo project and ledger: nothing before the roadmap is accepted;
ready work goes out on every line; a milestone closes only on evidence and reopens after a later change; never sent
twice for one generation; criteria already met before any work are not driven (red first)."""

import sys
import uuid

import yaml

from onloop import drive, wizard, yamledit
from onloop.overlay.ledger import Ledger

PY = f'"{sys.executable}"'
DUE_TEST = (
    "import unittest\nimport todo\n\n\nclass Due(unittest.TestCase):\n"
    "    def test_due(self):\n        todo.reset()\n        i = todo.add('x', due='2026-01-01')\n"
    "        self.assertEqual(todo.list_tasks()[0]['due'], '2026-01-01')\n"
)


def roadmap():
    return [
        {
            "id": "m1",
            "title": "tasks carry a due date",
            "exit": [{"kind": "tests", "value": f"{PY} -m unittest -q test_due"}],
            "depends_on": [],
            "owner": "builder",
            "estimate": {"o": 0.5, "m": 1, "p": 2},
        },
        {
            "id": "m2",
            "title": "the overdue list",
            "exit": [{"kind": "tests", "value": f"{PY} -m unittest -q test_overdue"}],
            "depends_on": ["m1"],
            "owner": "builder",
        },
        {
            "id": "m3",
            "title": "the README says how to run it",
            "exit": [{"kind": "tests", "value": f"{PY} readme_check.py"}],
            "depends_on": [],
            "owner": "writer",
        },
    ]


def setup(tmp_path, rm=None):
    folder = tmp_path / "demo"
    wizard.create(folder, "demo-todo", "demo to-do", reg=tmp_path / "r.json")
    text = (folder / "onloop.yaml").read_text(encoding="utf-8")
    text = yamledit.edit(text, ["goal"], "add due dates and an overdue list, with tests")
    text = yamledit.edit(
        text, ["roles"], {"builder": {"template": "builder"}, "writer": {"template": "writer"}}
    )
    text = yamledit.edit(text, ["roadmap"], rm or roadmap())
    (folder / "onloop.yaml").write_text(text, encoding="utf-8")
    (folder / "readme_check.py").write_text(
        "import pathlib, sys\nsys.exit(0 if 'how to run' in pathlib.Path('README.md').read_text().lower() else 1)\n",
        encoding="utf-8",
    )
    return folder


def accept(led):
    led.append(
        {
            "id": f"acc-{uuid.uuid4().hex}",
            "source": "ui",
            "kind": "roadmap.accepted",
            "subject_ref": "project",
            "payload": {},
        }
    )


def kinds(led, prefix):
    return [
        (r["kind"], r["subject_ref"])
        for r in led.select(
            "SELECT kind, subject_ref FROM events WHERE kind LIKE ? ORDER BY seq", (prefix + "%",)
        )
    ]


def finish_deliveries(led):
    led.conn.execute("UPDATE deliveries SET state = 'acked'")  # the roles' runs, as if done (test only)


def test_nothing_is_driven_before_the_roadmap_is_accepted(tmp_path):
    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        assert drive.Driver(led, folder).tick().sent == []
        assert kinds(led, "milestone.") == []


def test_ready_work_on_every_line_then_closed_on_evidence_then_reopened(tmp_path):
    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        rep = d.tick()
        assert rep.sent == ["m1", "m3"]  # both lines go out; m2 waits on m1
        to = {r["to_role"]: r for r in led.select("SELECT to_role, dedupe_key FROM deliveries")}
        assert set(to) == {"builder", "writer"}
        body = led.select("SELECT body FROM messages ORDER BY rowid LIMIT 1")[0]["body"]
        assert (
            "Milestone m1 of demo to-do" in body
            and "add due dates" in body
            and "outcome: done ref=m1" in body
        )
        assert d.tick().sent == []  # the owners are busy, and nothing is sent twice for one generation

        # the builder's work lands: the due date and its test; the writer has not finished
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
        rep = d.tick()
        # m1 closed on evidence; m2 is now ready; m3's writer finished a turn without meeting its criterion, and the
        # files changed, so it goes again at this new generation (its second send)
        assert rep.closed == ["m1"] and rep.sent == ["m2", "m3"]
        closed = [s for k, s in kinds(led, "milestone.closed")]
        assert closed == ["milestone:m1"]

        # a later change breaks m1's evidence: it reopens
        (folder / "test_due.py").write_text(
            DUE_TEST.replace("'2026-01-01')\n", "'2026-12-31')\n", 1), encoding="utf-8"
        )
        finish_deliveries(led)
        assert d.tick().reopened == ["m1"]
        observed = led.select("SELECT payload FROM events WHERE kind = 'milestone.observed' ORDER BY seq")
        assert len(observed) >= 2


def test_criteria_already_met_before_any_work_are_not_driven(tmp_path):
    rm = roadmap()[:1]
    rm[0]["exit"] = [{"kind": "tests", "value": f"{PY} -m unittest -q test_todo"}]  # passes already
    folder = setup(tmp_path, rm)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        rep = drive.Driver(led, folder).tick()
        assert rep.sent == [] and rep.vacuous == ["m1"] and rep.closed == []
        obs = led.select("SELECT payload FROM events WHERE kind = 'milestone.observed'")
        assert obs and "vacuous" in (
            obs[0]["payload"]
            if isinstance(obs[0]["payload"], dict)
            else __import__("json").loads(obs[0]["payload"])
        )


def test_a_roadmap_that_does_not_load_drives_nothing_and_says_why(tmp_path):
    folder = setup(tmp_path)
    raw = yaml.safe_load((folder / "onloop.yaml").read_text(encoding="utf-8"))
    raw["roadmap"][0]["owner"] = "ghost"
    (folder / "onloop.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        rep = drive.Driver(led, folder).tick()
        assert rep.sent == [] and "does not load" in rep.notes[0]


def test_a_milestone_that_keeps_failing_waits_for_the_person_after_three_sends(tmp_path):
    folder = setup(tmp_path, [roadmap()[2]])  # m3: the README check, never met here
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        for n in range(drive.MAX_SENDS):
            assert d.tick().sent == ["m3"], n
            finish_deliveries(led)
            (folder / f"note{n}.txt").write_text("a change", encoding="utf-8")  # a new generation each round
        rep = d.tick()
        assert rep.sent == [] and "waits for the person" in rep.notes[0]
        assert led.select(
            "SELECT 1 FROM items WHERE id = ? AND state = 'open'", (f"alert:drive:m3:{drive.MAX_SENDS}",)
        )
        d.tick()
        assert (
            len(led.select("SELECT 1 FROM items WHERE id LIKE 'alert:drive:%'")) == 1
        )  # one alert, not one per tick


def test_onloopd_drives_only_a_projects_ledger(tmp_path):
    from onloop.daemon import main as daemon

    folder = setup(tmp_path)
    assert daemon.project_folder(folder / ".onloop" / "ledger.db") == folder.resolve()
    assert (
        daemon.project_folder(tmp_path / "dogfood" / "ledger.db") is None
    )  # any other ledger: no roadmap driven
