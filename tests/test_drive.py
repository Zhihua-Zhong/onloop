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


def accept(led, carrier=True):
    """The roadmap accepted, and (as Start driving does) the project's carrier started."""
    kinds = ["roadmap.accepted"] + (["carrier.enabled", "carrier.resumed"] if carrier else [])
    for kind in kinds:
        led.append(
            {
                "id": f"{kind}-{uuid.uuid4().hex}",
                "source": "ui",
                "kind": kind,
                "subject_ref": "project" if kind == "roadmap.accepted" else "carrier",
                "payload": {},
            }
        )


def test_nothing_is_sent_while_the_projects_carrier_is_not_started(tmp_path):
    """The guided run's dry run: an observe-only carrier closes a delivery unsent, so the loop sends nothing and says
    why; once the carrier starts, the milestone goes out at the same generation."""
    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led, carrier=False)
        d = drive.Driver(led, folder)
        rep = d.tick()
        assert rep.sent == [] and "the carrier is not started" in rep.notes[0]
        for kind in ("carrier.enabled", "carrier.resumed"):
            led.append(
                {"id": f"{kind}-x", "source": "cli", "kind": kind, "subject_ref": "carrier", "payload": {}}
            )
        assert d.tick().sent == ["m1", "m3"]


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


def test_a_milestone_whose_delivery_was_cancelled_goes_out_again(tmp_path):
    """The guided run's dry run: an observe-only carrier cancelled m1's delivery; the resend at the same generation
    was refused by the delivery's dedupe key, and m1 sat unsent."""
    from onloop.carrier import deliveries as dlv

    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        assert d.tick().sent == ["m1", "m3"]
        first = led.select("SELECT id FROM deliveries WHERE to_role = 'builder'")[0]["id"]
        led.append(dlv._event("delivery.cancelled", "builder", {"id": first, "why": "observe-only"}))
        assert d.tick().sent == ["m1"]  # sent again: the cancelled one never reached its owner
        assert len(led.select("SELECT id FROM deliveries WHERE to_role = 'builder'")) == 2
        assert d.tick().sent == []  # and not a third time


def test_a_milestone_under_review_is_not_sent_to_its_owner_again(tmp_path):
    """The guided run's dry run: the builder handed m1 to the reviewer; its edits had changed the files' generation,
    and the loop sent m1 to the builder again while the review was under way."""
    from onloop.carrier import deliveries as dlv

    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        assert d.tick().sent == ["m1", "m3"]
        held = led.select("SELECT item_id FROM deliveries WHERE to_role = 'builder'")[0]["item_id"]
        assert held == "m1"  # the loop's own send names its milestone
        finish_deliveries(led)  # the builder's turn ended with a hand-off...
        dlv.create(
            led,
            role="reviewer",
            kind="event",
            body="review m1",
            item_id="m1",
            dedupe_key="handoff:m1",
            retention_s=60,
        )
        (folder / "todo.py").write_text("# the builder's edit\n", encoding="utf-8")  # ...and a new generation
        assert "m1" not in d.tick().sent  # the reviewer holds it
        finish_deliveries(led)  # the review ended without closing m1: the loop may send it again
        assert d.tick().sent == ["m1"]


def test_a_closed_milestone_reopens_on_failing_evidence_not_on_an_aged_approval():
    """The dry run: m2's edits made m1's approval older than the files, and m1 reopened with nothing broken."""
    from onloop import evidence

    def status(*conds):
        cs = [{"type": t, "status": s, "reason": r, "criterion": t} for t, s, r in conds]
        return evidence.Status("m1", "g", all(c["status"] == "True" for c in cs), cs)

    tests_ok = ("TestsPassing", "True", "CommandSucceeded")
    aged = ("ReviewApproved", "False", "ApprovalStale")
    assert drive._holds(status(tests_ok, aged))  # later work elsewhere: m1 stays closed
    assert not drive._holds(
        status(("TestsPassing", "False", "CommandFailed"), aged)
    )  # a regression reopens it
    assert not drive._holds(status(tests_ok, ("ReviewApproved", "False", "NoApproval")))


def test_a_send_answered_without_closing_and_held_by_nobody_goes_again(tmp_path):
    """The dry run: the builder handed m1 over with no change to the files; one reviewer run took two hand-offs and
    answered only the other. m1 was sent at this generation, nobody held it, and it would have waited for ever."""
    import datetime as dt

    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        assert d.tick().sent == ["m1", "m3"]
        just_now = dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        led.conn.execute("UPDATE deliveries SET state = 'acked', acked_at = ?", (just_now,))
        assert "m1" not in d.tick().sent  # just answered: a hand-off it led to may not be offered yet
        earlier = (
            (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=5))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        led.conn.execute("UPDATE deliveries SET acked_at = ?", (earlier,))
        rep = d.tick()
        assert "m1" in rep.sent  # answered five minutes ago, not closed, held by nobody: it goes again
        assert "m1" not in d.tick().sent  # and that send is in flight


def test_a_dropped_hand_off_goes_back_to_whom_it_was_handed(tmp_path, monkeypatch):
    """The dry run, second part: sent again to the builder, m1 came back as `blocked owner=human`, since the builder
    had handed it over already. A dropped hand-off goes to the reviewer it was handed to."""
    import time

    from onloop.daemon import hook_receiver as hr

    folder = setup(tmp_path)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        assert d.tick().sent == ["m1", "m3"]
        hr.handle(
            led,
            "stop",
            {
                "role": "builder",
                "payload": {
                    "session_id": "s-builder",
                    "prompt_id": "p1",
                    "hook_event_name": "Stop",
                    "stop_hook_active": False,
                    "last_assistant_message": "Ready.\n\noutcome: handoff owner=reviewer ref=m1",
                },
            },
        )
        led.conn.execute("UPDATE deliveries SET state = 'acked' WHERE to_role = 'builder'")
        later = time.time() + 300  # five minutes on: the hand-off was never offered or never answered
        monkeypatch.setattr(drive.time, "time", lambda: later)
        assert "m1" in d.tick().sent
        last = led.select(
            "SELECT d.to_role, m.body FROM deliveries d JOIN messages m ON m.delivery_id = d.id "
            "WHERE d.item_id = 'm1' ORDER BY d.created_at DESC LIMIT 1"
        )
        assert "builder handed milestone m1" in last[0]["body"]
        assert last[0]["to_role"] == "reviewer"


def test_a_milestone_waiting_on_an_answer_does_not_hold_its_owners_next_line(tmp_path):
    """The overnight smoke: a1 went to the builder, whose turn ended with no outcome; for 2.5 minutes b1, the builder's
    milestone on the other line, sat unsent with no stated reason, because a1 held the builder's one slot."""
    rm2 = [
        {
            "id": "a1",
            "title": "save to a file",
            "exit": [{"kind": "tests", "value": f"{PY} -m unittest -q test_a"}],
            "depends_on": [],
            "owner": "builder",
        },
        {
            "id": "b1",
            "title": "due dates",
            "exit": [{"kind": "tests", "value": f"{PY} -m unittest -q test_b"}],
            "depends_on": [],
            "owner": "builder",
        },
    ]
    folder = setup(tmp_path, rm2)
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        accept(led)
        d = drive.Driver(led, folder)
        assert d.tick().sent == ["a1"]  # one milestone per owner at a time
        assert d.tick().sent == []  # the builder is working on a1
        finish_deliveries(led)  # its turn ended, a1 not closed, just answered
        assert d.tick().sent == ["b1"]  # a1 is parked: the builder takes the other line meanwhile
