"""The projects API (decision 0022): the wizard's steps end to end, looking at another project is read-only, and only
an onloopd without a fixed ledger switches what it drives."""

import pathlib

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


class Supervisor:
    def __init__(self):
        self.checks = 0

    def check(self):
        self.checks += 1

    def status(self):
        return {}


@pytest.fixture
def api(tmp_path, monkeypatch):
    from onloop import brief

    monkeypatch.setattr(brief, "_run", ok_sessions)  # no session is really created
    here = tmp_path / "hub" / "ledger.db"
    here.parent.mkdir(parents=True)
    return project_route.ProjectsAPI(
        here, fixed=False, reg=tmp_path / "projects.json", supervisor=Supervisor()
    )


def ready(api, tmp_path, name):
    """A project that can be driven: a goal, a team whose sessions exist, an accepted roadmap."""
    pid = api.handle(None, "create", {"folder": str(tmp_path / name), "template": "demo-todo", "name": name})[
        "project"
    ]["id"]
    api.handle(None, "goal", {"id": pid, "goal": "add due dates, with tests"})
    api.handle(None, "team", {"id": pid, "picks": {"builder": "builder"}})
    api.handle(None, "roadmap", {"id": pid, "milestones": ROADMAP, "accept": True})
    return {"id": pid, "name": name}


def test_start_driving_waits_until_a_project_can_be_driven_and_says_what_is_missing(api, tmp_path):
    pid = api.handle(None, "create", {"folder": str(tmp_path / "p"), "template": "demo-todo", "name": "p"})[
        "project"
    ]["id"]
    for words, act in (
        ("Set the goal to start driving", lambda: api.handle(None, "goal", {"id": pid, "goal": "a goal"})),
        (
            "Pick the team to start driving",
            lambda: api.handle(None, "team", {"id": pid, "picks": {"builder": "builder"}}),
        ),
        (
            "Accept the roadmap to start driving",
            lambda: api.handle(None, "roadmap", {"id": pid, "milestones": ROADMAP, "accept": True}),
        ),
    ):
        assert api.view(None, pid)["to_drive"]["words"] == words
        with pytest.raises(WriteRefused) as e:
            api.handle(None, "start", {"id": pid})
        assert e.value.status == 409 and str(e.value) == words
        act()
    assert api.view(None, pid)["to_drive"] is None
    assert api.handle(None, "start", {"id": pid})["driven"] == [pid]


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
        "left_h": {
            "low": 0.6,
            "high": 1.6,
            "expected": 1.1,
            "basis": "plan",
            "from": [],
        },  # PERT: 1.1 h, 2 sigma each way
        "critical": ["m1"],
    }


def test_looking_is_read_only_and_driving_is_started_and_stopped(api, tmp_path):
    a = ready(api, tmp_path, "a")
    b = ready(api, tmp_path, "b")
    assert registry.driven(api.reg) == []
    with Ledger(tmp_path / "b" / ".onloop" / "ledger.db") as led:
        before = led.select("SELECT count(*) AS n FROM events")[0]["n"]
    assert api.view(None, b["id"])["driven"] is False  # looking at b
    with Ledger(tmp_path / "b" / ".onloop" / "ledger.db") as led:
        assert led.select("SELECT count(*) AS n FROM events")[0]["n"] == before
    assert registry.driven(api.reg) == []  # looking changed nothing
    import time

    assert api.handle(None, "start", {"id": a["id"]})["driven"] == [a["id"]]
    assert api.handle(None, "start", {"id": b["id"]})["driven"] == [a["id"], b["id"]]
    time.sleep(0.2)
    assert api.supervisor.checks >= 1  # the supervisor looks at once, not at its next pass
    listing = api.listing()
    assert listing["driven"] == [a["id"], b["id"]] and {
        p["name"]: p["driven"] for p in listing["projects"]
    } == {
        "a": True,
        "b": True,
    }
    assert api.handle(None, "stop", {"id": a["id"]})["driven"] == [b["id"]]
    over = api.overview()
    assert [r["name"] for r in over["projects"]] == ["b"] and over["plan_line"] is None


def test_the_pages_read_the_looked_at_project_and_its_writes_go_to_it(api, tmp_path):
    a = ready(api, tmp_path, "a")
    b = ready(api, tmp_path, "b")
    # nothing driven: the first project, so Home answers "how far from the goal" before driving starts too
    assert api.reader_for(None).health()["path"].endswith(str(pathlib.Path("a", ".onloop", "ledger.db")))
    api.handle(None, "start", {"id": b["id"]})
    assert api.reader_for(None).health()["path"].endswith(str(pathlib.Path("b", ".onloop", "ledger.db")))
    assert api.reader_for(a["id"]).health()["path"].endswith(str(pathlib.Path("a", ".onloop", "ledger.db")))
    led, _lock = api.target_for(a["id"])
    assert str(led.path).endswith(str(pathlib.Path("a", ".onloop", "ledger.db")))
    assert (
        api.target_for_ledger(str(tmp_path / "b" / ".onloop" / "ledger.db"))[0].path.parent.parent.name == "b"
    )
    with pytest.raises(WriteRefused, match="not a registered project"):
        api.target_for_ledger(str(tmp_path / "elsewhere" / "ledger.db"))


def test_an_onloopd_with_a_fixed_ledger_drives_nothing_else(tmp_path):
    fixed = project_route.ProjectsAPI(tmp_path / "dogfood" / "ledger.db", fixed=True, reg=tmp_path / "p.json")
    pid = registry.add(tmp_path / "p.json", tmp_path / "x", "x")["id"]
    for action in ("start", "stop"):
        with pytest.raises(WriteRefused) as e:
            fixed.handle(None, action, {"id": pid})
        assert e.value.status == 409 and "one ledger it was given" in str(e.value)
    assert registry.driven(tmp_path / "p.json") == []
    assert fixed.overview()["projects"] == []


def test_the_overview_shows_the_plans_own_seven_day_figure(api, tmp_path):
    from onloop import budget

    budget.for_registry(api.reg).warn(10**10, by="a", seven_day=0.87)
    assert api.overview()["plan_line"] == "Your Claude plan: 87% of this week's limit used"


def test_a_project_not_driven_says_so_as_a_wait_of_its_own_kind(api, tmp_path):
    a = ready(api, tmp_path, "a")
    b = ready(api, tmp_path, "b")
    api.handle(None, "start", {"id": a["id"]})
    api.handle(None, "team", {"id": b["id"], "picks": {"builder": "builder"}})
    api.handle(None, "roadmap", {"id": b["id"], "milestones": ROADMAP, "accept": True})
    view = api.view(None, b["id"])  # a is driven, b is not: b's ready milestone waits, and says why
    assert view["driven"] is False
    assert [(h["role"], h["kind"]) for h in view["held"]] == [("builder", "not_driven")]
    assert view["held"][0]["words"] == "this project is not driven; its work waits until you drive it again"
    assert [p["id"] for p in registry.driven(api.reg)] == [a["id"]]


def test_start_driving_starts_the_projects_carrier(api, tmp_path):
    """The guided run's dry run: without it, the roles stayed observe-only and the first milestone went nowhere."""
    a = ready(api, tmp_path, "a")
    (tmp_path / "a" / ".onloop" / "carrier.off").write_text("stopped", encoding="utf-8")
    api.handle(None, "start", {"id": a["id"]})
    with Ledger(tmp_path / "a" / ".onloop" / "ledger.db") as led:
        assert led.select("SELECT enabled FROM carrier_state WHERE id = 1")[0]["enabled"] == 1
    assert not (
        tmp_path / "a" / ".onloop" / "carrier.off"
    ).exists()  # starting to drive is the person's own act


def test_raise_the_cap_from_the_page_counts_from_the_same_start(api, tmp_path):
    from onloop import budget

    b = budget.for_registry(api.reg)
    b.configure(run_cap=2, cap_since=0)
    for _ in range(2):
        assert b.claim("p", "builder") is None
    assert b.claim("p", "builder").startswith("global run cap")
    st = b.state()
    assert (st["run_cap"], st["cap_used"]) == (2, 2)
    out = api.handle(None, "budget", {"raise_by": 3})
    assert (out["budget"]["run_cap"], out["budget"]["cap_used"]) == (5, 2)  # 3 more, the 2 used still counted
    assert b.claim("p", "builder") is None
    for bad in ({"raise_by": 0}, {"raise_by": "5"}, {"raise_by": True}, {}):
        with pytest.raises(WriteRefused):
            api.handle(None, "budget", bad)
    assert api.handle(None, "budget", {"run_cap": 0})["budget"]["run_cap"] is None


def test_home_and_agents_read_the_first_project_before_any_is_driven(api, tmp_path):
    ready(api, tmp_path, "a")
    assert registry.driven(api.reg) == []
    assert api.view(None, None)["name"] == "a"


def test_the_folder_browser_lists_folders_only_and_makes_a_new_one(api, tmp_path, monkeypatch):
    """The lead's guided run: typing a path is not acceptable. Temporary folders only: never the person's own."""
    root = tmp_path / "pick"
    (root / "work" / "shop").mkdir(parents=True)
    (root / ".hidden").mkdir()
    (root / "a-file.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(api, "places", lambda: [{"label": "Demo", "path": str(root)}])
    top = api.folders(None)
    assert top["path"] == str(root) and [f["name"] for f in top["folders"]] == [
        "work"
    ]  # no file, no hidden folder
    down = api.folders(str(root / "work"))
    assert down["parent"] == str(root) and [f["name"] for f in down["folders"]] == ["shop"]
    made = api.handle(None, "mkdir", {"in": str(root / "work"), "name": "new site"})
    assert pathlib.Path(made["path"]).is_dir()
    for bad in (
        {"in": str(root), "name": "a/b"},
        {"in": str(root), "name": ".."},
        {"in": "relative", "name": "x"},
    ):
        with pytest.raises(WriteRefused):
            api.handle(None, "mkdir", bad)
    with pytest.raises(WriteRefused) as e:
        api.handle(None, "mkdir", {"in": str(root / "work"), "name": "new site"})
    assert e.value.status == 409
    with pytest.raises(WriteRefused):
        api.folders("not/absolute")


def test_with_no_project_looked_at_the_switcher_names_the_workspace(tmp_path):
    """The single-project Home read "No project here · 1 to look at", an empty or broken state at a glance. The listing
    names what the pages show instead: this onloopd's own ledger by its folder's name, observed or driven."""
    reg = tmp_path / "p.json"
    watched = project_route.ProjectsAPI(
        tmp_path / "shop" / ".onloop" / "ledger.db", fixed=False, reg=reg, first_project=False
    )
    assert watched.listing()["own"] == {"name": "shop", "state": "observed"}
    plain = project_route.ProjectsAPI(
        tmp_path / "dogfood" / "ledger.db", fixed=True, reg=reg, own_driven=True
    )
    assert plain.listing()["own"] == {"name": "dogfood", "state": "driven"}
    named = project_route.ProjectsAPI(
        tmp_path / "t" / "ledger.db", fixed=False, reg=reg, own_name="demo", first_project=False
    )
    registry.add(
        reg, tmp_path / "other", "other"
    )  # a project to look at, not looked at: the workspace is still shown
    assert named.listing()["own"] == {"name": "demo", "state": "observed"}
    looked = project_route.ProjectsAPI(
        tmp_path / "t" / "ledger.db", fixed=False, reg=reg
    )  # first project looked at
    assert looked.listing()["own"] is None


def test_a_hubs_own_ledger_names_no_workspace(tmp_path):
    """The release check of 0.8.0: a fresh hub's switcher read "onloopd · observed", the name of its own state folder.
    A hub's own ledger is nobody's workspace: with no project yet, the listing names none, and the page says
    "No project yet"."""
    reg = tmp_path / "data" / "projects.json"
    hub = project_route.ProjectsAPI(registry.hub_ledger(reg), fixed=False, reg=reg)
    assert hub.listing()["own"] is None and hub.listing()["projects"] == []
