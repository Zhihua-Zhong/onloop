"""Agents says one true word per role (the guided run: "working" on a role that waited on the run cap), and lists the
whole team, a role with nothing done yet as not started, with what it waits for."""

import importlib.util
import pathlib

from onloop import agents
from onloop import events as ev
from onloop.overlay.ledger import Ledger

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_ledger", ROOT / "tools" / "demo_ledger.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def test_a_held_role_is_waiting_never_working_and_the_team_is_listed_whole(tmp_path):
    path = tmp_path / "l.db"
    demo.build(path)
    demo.held(path)
    with Ledger(path) as led:
        c = agents.cards(
            led,
            ev.now_ts(),
            team={"tester": {"description": "writes the tests first", "after": "m4, after m3"}},
        )
    by = {a["role"]: a for a in c["agents"]}
    held = [a for a in c["agents"] if a["held"]]
    assert held and all(a["state"] == "waiting" and a["words"] == "waiting" for a in held)
    assert (
        by["tester"]["state"] == "not_started" and by["tester"]["words"] == "not started yet (m4, after m3)"
    )
    assert by["tester"]["description"] == "writes the tests first" and by["tester"]["turns"] == 0
    assert c["agents"][-1]["role"] == "tester"  # not started comes last
    for a in c["agents"]:
        assert a["state"] in ("working", "waiting", "idle", "paused", "stopped", "not_started")
