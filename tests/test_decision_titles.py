"""A decision's title is plain words, never a raw outcome line (fix (a) of the guided run's dry run, where the project
page showed "outcome: blocked owner=human ref=m1 effect=...")."""

import importlib.util
import pathlib

from onloop import decisions, events
from onloop import tasks as T
from onloop.daemon import hook_receiver as hr
from onloop.overlay.ledger import Ledger
from onloop.tasks import headline, plain_effect

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_ledger", ROOT / "tools" / "demo_ledger.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def blocked(led, line, prompt="p1"):
    hr.handle(
        led,
        "stop",
        {
            "role": "builder",
            "payload": {
                "session_id": "s-builder",
                "prompt_id": prompt,
                "hook_event_name": "Stop",
                "stop_hook_active": False,
                "last_assistant_message": f"The format is yours to choose.\n\n{line}",
            },
        },
    )


def test_a_blocked_outcome_becomes_a_title_in_plain_words(tmp_path):
    with Ledger(tmp_path / "l.db") as led:
        blocked(led, "outcome: blocked owner=human ref=m1 effect=approve-the-file-format")
        blocked(led, "outcome: blocked owner=human ref=m3", prompt="p2")
        shown = {d["ref"]: d["title"] for d in decisions.view(led, events.now_ts())["open"]}
        assert shown == {
            "m1": "Approve the file format, so m1 can go on"
        }  # m3 states no effect: a rule alert
        heads = {c["ref"]: c["headline"] for c in T.open_tasks(led, events.now_ts())}
        assert heads["m3"] == "An ask with no effect stated, about: m3"
        assert not [h for h in heads.values() if h.lower().startswith("outcome:")]
        assert not [t for t in shown.values() if t.lower().startswith("outcome:")]


def test_no_decision_title_in_the_demo_starts_with_outcome(tmp_path):
    path = tmp_path / "ledger.db"
    demo.build(path)
    with Ledger(path) as led:
        view = decisions.view(led, events.now_ts())
        titles = [d["title"] for d in view["open"]]
        assert titles and not [t for t in titles if t.lower().startswith("outcome:")]


def test_a_raw_line_is_never_the_title_and_a_written_effect_is_kept():
    raw = "outcome: blocked owner=human ref=m1"
    assert headline({"title": raw, "ref": "m1"}) == "An ask with no effect stated, about: m1"
    assert plain_effect("reviewer-verdict-for-m1", "m1") == "Reviewer verdict for m1"
    assert (
        plain_effect("approve the schema change", "pr#7") == "approve the schema change"
    )  # as the asker wrote it
