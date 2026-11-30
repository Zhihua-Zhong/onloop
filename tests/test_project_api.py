"""The projects API (decision 0022): the wizard's steps end to end, looking at another project is read-only, and only
an onloopd without a fixed ledger switches what it drives."""

import pytest

from onloop import registry
from onloop.daemon import project_route
from onloop.daemon.server import WriteRefused
from onloop.overlay.ledger import Ledger

ROADMAP = [
    {
        "id": "m1",
        "title": "tasks carry a due date",
        "exit": [{"kind": "tests", "value": "python -m unittest test_due"}],
        "depends_on": [],
        "owner": "builder",
        "estimate": {"o": 0.5, "m": 1, "p": 2},
    }
]


def ok_sessions(argv, stdin, env, cwd, timeout):
    return 0, "OK", ""


@pytest.fixture
def api(tmp_path, monkeypatch):
    from onloop import brief

    monkeypatch.setattr(brief, "_run", ok_sessions)  # no session is really created
    here = tmp_path / "here" / ".onloop" / "ledger.db"
    here.parent.mkdir(parents=True)
    stops = []
    a = project_route.ProjectsAPI(
        here, fixed=False, reg=tmp_path / "projects.json", stop=lambda: stops.append(1)
    )
    a.stops = stops
    return a


def test_the_wizard_through_the_api(api, tmp_path):
    folder = tmp_path / "demo"
    found = api.handle(None, "detect", {"folder": str(folder)})
    assert found["exists"] is False
    pid = api.handle(None, "create", {"folder": str(folder), "template": "demo-todo", "name": "demo to-do"})[
        "project"
    ]["id"]
    assert api.handle(None, "goal", {"id": pid, "goal": "add due dates, with tests"}) == {
        "goal": "add due dates, with tests"
    }
    with pytest.raises(WriteRefused) as e:
        api.handle(None, "goal", {"id": pid, "goal": "two\nlines"})
    assert e.value.status == 422
    off = api.handle(
        None, "propose", {"id": pid}
    )  # the smart layer is off in tests: the person writes the milestones
    assert off["milestones"] == [] and "smart" in off["off"]
    team = api.handle(None, "team", {"id": pid, "picks": {"builder": "builder", "reviewer": "reviewer"}})
    assert all(r["ok"] for r in team["roles"].values())
    with pytest.raises(WriteRefused, match="owner"):
        api.handle(
            None, "roadmap", {"id": pid, "milestones": [{**ROADMAP[0], "owner": "ghost"}], "accept": True}
        )
    assert api.handle(None, "roadmap", {"id": pid, "milestones": ROADMAP, "accept": True}) == {
        "milestones": 1,
        "accepted": True,
    }
    view = api.view(None, pid)
    assert view["here"] is False and view["name"] == "demo to-do" and view["accepted"] is True
    assert [s["key"] for s in view["checklist"] if s["done_at"]] == ["created", "team", "roadmap"]
    assert next(s for s in view["checklist"] if s["next"])["key"] == "handoff"
    assert view["milestones"][0]["state"] == "ready" and view["progress"] == {
        "closed": 0,
        "total": 1,
        "left_h": {"low": 0.6, "high": 1.6, "expected": 1.1},  # PERT: 1.1 h, two sigma each way
        "critical": ["m1"],
    }


def test_looking_is_read_only_and_driving_switches_with_a_stop(api, tmp_path):
    a = api.handle(None, "create", {"folder": str(tmp_path / "a"), "template": "demo-todo", "name": "a"})[
        "project"
    ]
    b = api.handle(None, "create", {"folder": str(tmp_path / "b"), "template": "demo-todo", "name": "b"})[
        "project"
    ]
    assert registry.driven(api.reg)["id"] == a["id"]
    with Ledger(tmp_path / "b" / ".onloop" / "ledger.db") as led:
        before = led.select("SELECT count(*) AS n FROM events")[0]["n"]
    api.view(None, b["id"])  # looking at b
    with Ledger(tmp_path / "b" / ".onloop" / "ledger.db") as led:
        assert led.select("SELECT count(*) AS n FROM events")[0]["n"] == before
    assert registry.driven(api.reg)["id"] == a["id"] and api.stops == []  # looking changed nothing
    out = api.handle(None, "drive", {"id": b["id"]})
    assert out == {"driven": b["id"], "switching": True, "stopped_driving": "a"}
    assert registry.driven(api.reg)["id"] == b["id"] and api.stops == [1]
    assert (api.ledger_path.parent / project_route.SWITCH_FILE).read_text().strip() == b["id"]
    listing = api.listing()
    assert listing["driven"] == b["id"] and listing["fixed"] is False
    assert {p["name"]: p["driven"] for p in listing["projects"]} == {"a": False, "b": True}


def test_an_onloopd_with_a_fixed_ledger_never_switches(tmp_path):
    fixed = project_route.ProjectsAPI(tmp_path / "dogfood" / "ledger.db", fixed=True, reg=tmp_path / "p.json")
    pid = registry.add(tmp_path / "p.json", tmp_path / "x", "x")["id"]
    with pytest.raises(WriteRefused) as e:
        fixed.handle(None, "drive", {"id": pid})
    assert e.value.status == 409 and "fixed ledger" in str(e.value)
    assert not (tmp_path / "dogfood" / project_route.SWITCH_FILE).exists()


def test_a_project_not_driven_says_so_as_a_wait_of_its_own_kind(api, tmp_path):
    a = api.handle(None, "create", {"folder": str(tmp_path / "a"), "template": "demo-todo", "name": "a"})[
        "project"
    ]
    b = api.handle(None, "create", {"folder": str(tmp_path / "b"), "template": "demo-todo", "name": "b"})[
        "project"
    ]
    api.handle(None, "team", {"id": b["id"], "picks": {"builder": "builder"}})
    api.handle(None, "roadmap", {"id": b["id"], "milestones": ROADMAP, "accept": True})
    view = api.view(None, b["id"])  # a is driven: b's ready milestone waits, and says why
    assert view["driven"] is False
    assert [(h["role"], h["kind"]) for h in view["held"]] == [("builder", "not_driven")]
    assert view["held"][0]["words"] == "this project is not driven; its work waits until you drive it again"
    assert a["id"] == registry.driven(api.reg)["id"]
