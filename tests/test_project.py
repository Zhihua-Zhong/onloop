"""A project's own keys (decision 0022): a local project needs no GitHub identity, while the merge gate and the audit
still refuse a policy without them, with exactly the messages they gave before; and the per-user registry of projects,
one of them driven."""

import argparse

import pytest

from onloop import cli, gate, project, registry
from onloop import policy as pol

LOCAL = """name: demo to-do
goal: add tasks with due dates, list the overdue ones, and export the list to JSON, with tests
roles:
  builder: {responsibility: builds the features, template: builder}
  reviewer: {responsibility: reviews each change, template: reviewer}
checks:
  - {name: tests, run: python -m unittest}
roadmap:
  - id: m1
    title: tasks have due dates
    exit: [{kind: tests, value: python -m unittest}, {kind: review, value: reviewer}]
    depends_on: []
    owner: builder
    estimate: {o: 1, m: 2, p: 4}
"""

IDENTITY = [
    "`human` must name a GitHub login",
    "`reviewer` must name a GitHub login",
    "`agents` must name a GitHub login",
]


def test_a_local_project_loads_without_any_github_identity(tmp_path):
    (tmp_path / "onloop.yaml").write_text(LOCAL, encoding="utf-8")
    p = project.load(tmp_path)
    assert (
        p.name == "demo to-do" and p.goal.startswith("add tasks") and [m["id"] for m in p.roadmap] == ["m1"]
    )
    assert p.checks == {"tests": "python -m unittest"} and p.roles["builder"]["template"] == "builder"


def test_the_project_keys_are_checked_in_plain_sentences(tmp_path):
    bad = LOCAL.replace("template: builder", "template: Not A Role").replace("owner: builder", "owner: ghost")
    (tmp_path / "onloop.yaml").write_text(bad, encoding="utf-8")
    with pytest.raises(project.ProjectError) as e:
        project.load(tmp_path)
    assert (
        "role `builder`: `template` names a role template (builder, reviewer, tester, writer, or your own)"
        in str(e.value)
    )
    assert "milestone m1: `owner` must name a role of the project" in str(e.value)
    assert project.validate({"goal": "two\nlines"}) == [
        "`goal` must be one sentence of at most 300 characters"
    ]


def test_the_gate_still_refuses_a_policy_without_the_identities_with_the_same_messages():
    with pytest.raises(pol.PolicyError) as e:
        pol.loads(LOCAL)
    for message in IDENTITY:
        assert message in str(e.value)

    class Git:
        def show(self, _rev, _path):
            return LOCAL

    policy, problem = gate.plan_policy_change(Git(), [pol.POLICY_FILE], "head")
    assert policy is None and all(m in problem for m in IDENTITY)


def test_the_audit_still_refuses_a_policy_without_the_identities_with_the_same_messages(tmp_path):
    (tmp_path / "onloop.yaml").write_text(LOCAL, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        cli._policy(argparse.Namespace(policy=str(tmp_path / "onloop.yaml")))
    assert str(e.value).startswith("onloop: ") and all(m in str(e.value) for m in IDENTITY)


def test_the_registry_drives_several_projects_each_started_and_stopped_by_the_person(tmp_path):
    file = tmp_path / "reg" / "projects.json"
    assert registry.driven(file) == []
    a = registry.add(file, tmp_path / "a", "project a")
    b = registry.add(file, tmp_path / "b", "project b")
    c = registry.add(file, tmp_path / "c", "project c")
    d = registry.add(file, tmp_path / "d", "project d")
    assert registry.driven(file) == []  # adding a project never drives it
    assert registry.add(file, tmp_path / "a", "renamed a")["id"] == a["id"]  # idempotent
    for x in (a, b, c):
        registry.start(file, x["id"])
    assert [e["id"] for e in registry.driven(file)] == [a["id"], b["id"], c["id"]]
    with pytest.raises(ValueError, match="3 projects are driven already"):
        registry.start(file, d["id"])
    registry.stop(file, b["id"])
    registry.start(file, d["id"])
    assert [e["name"] for e in registry.driven(file)] == ["renamed a", "project c", "project d"]
    assert registry.ledger_of(b) == (tmp_path / "b").resolve() / ".onloop" / "ledger.db"
    with pytest.raises(KeyError):
        registry.start(file, "nope")


def test_an_early_registry_with_one_driven_project_still_reads(tmp_path):
    import json

    file = tmp_path / "projects.json"
    a = registry.add(file, tmp_path / "a", "a")
    raw = json.loads(file.read_text(encoding="utf-8"))
    raw["driven"] = a["id"]
    file.write_text(json.dumps(raw), encoding="utf-8")
    assert [e["id"] for e in registry.driven(file)] == [a["id"]]


def test_the_registry_lives_per_user(monkeypatch, tmp_path):
    monkeypatch.delenv(registry.ENV, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert registry.path() == tmp_path / "onloop" / "projects.json"
    monkeypatch.setenv(registry.ENV, str(tmp_path / "other.json"))
    assert registry.path() == tmp_path / "other.json"


def test_onloopd_with_an_explicit_ledger_never_reads_the_registry(tmp_path, monkeypatch):
    """The dogfood's onloopd runs with --ledger: that stays exactly as it was (decision 0022). Without one, a registry
    makes onloopd the hub, on its own ledger next to the registry, never on a project's."""
    file = tmp_path / "projects.json"
    monkeypatch.setenv(registry.ENV, str(file))
    monkeypatch.delenv("ONLOOP_LEDGER", raising=False)
    own = tmp_path / "dogfood" / "ledger.db"
    monkeypatch.chdir(tmp_path)
    # a first start: no registry and no .onloop/ledger.db here: the hub, so a first project can be created and driven
    assert not cli._fixed_ledger(argparse.Namespace(ledger=None))
    assert cli._daemon_ledger(argparse.Namespace(ledger=None)) == registry.hub_ledger(file)
    # an install from before 0.8.0: its .onloop/ledger.db in this folder, no registry: as before
    (tmp_path / ".onloop").mkdir()
    (tmp_path / ".onloop" / "ledger.db").write_text("", encoding="utf-8")
    assert cli._fixed_ledger(argparse.Namespace(ledger=None))
    assert cli._daemon_ledger(argparse.Namespace(ledger=None)) == cli._ledger_path(
        argparse.Namespace(ledger=None)
    )
    registry.start(file, registry.add(file, tmp_path / "driven", "driven")["id"])
    assert cli._daemon_ledger(argparse.Namespace(ledger=str(own))) == own
    assert cli._fixed_ledger(argparse.Namespace(ledger=str(own)))
    monkeypatch.setenv("ONLOOP_LEDGER", str(own))
    assert cli._daemon_ledger(argparse.Namespace(ledger=None)) == own
    monkeypatch.delenv("ONLOOP_LEDGER")
    assert cli._daemon_ledger(argparse.Namespace(ledger=None)) == registry.hub_ledger(file)
    assert not cli._fixed_ledger(argparse.Namespace(ledger=None))
