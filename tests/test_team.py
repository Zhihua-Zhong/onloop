"""The team step (0.8.0, decision 0022): roles from templates, one session each, and the config onloopd reads."""

import pytest
import yaml

from onloop import team, wizard
from onloop.daemon import config as daemon_config
from onloop.overlay.ledger import Ledger


def sessions_ok(argv, stdin, env, cwd, timeout):
    sessions_ok.calls.append({"argv": argv, "stdin": stdin, "env": env, "cwd": cwd})
    return 0, "OK", ""


def test_the_team_gets_sessions_and_a_config_onloopd_accepts(tmp_path):
    folder = tmp_path / "demo"
    wizard.create(folder, "demo-todo", "demo to-do", reg=tmp_path / "r.json")
    sessions_ok.calls = []
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        out = team.create_sessions(
            folder, {"builder": "builder", "reviewer": "reviewer"}, led, run=sessions_ok
        )
        created = [
            r["payload"] for r in led.select("SELECT payload FROM events WHERE kind = 'role.session_created'")
        ]
    assert set(out) == {"builder", "reviewer"} and all(v["ok"] for v in out.values())
    assert len(created) == 2
    call = sessions_ok.calls[0]
    assert {"--tools", "", "--strict-mcp-config", "--session-id"} <= set(call["argv"])
    assert (
        "ANTHROPIC_API_KEY" not in call["env"]
        and "role `builder`" in call["stdin"]
        and "outcome:" in call["stdin"]
    )
    raw = yaml.safe_load((folder / "onloop.yaml").read_text(encoding="utf-8"))
    assert raw["roles"]["reviewer"] == {
        "responsibility": "reviews each change against its milestone",
        "template": "reviewer",
    }
    cfg = daemon_config.load(
        folder / ".onloop" / "onloopd.yaml"
    )  # onloopd's own parser accepts what was written
    roles = {r.name: r for r in cfg.carrier.roles}
    assert (
        roles["builder"].session_id == out["builder"]["session_id"] and roles["builder"].runs_per_hour == 30
    )
    assert "Edit" in roles["builder"].tools and "Edit" not in roles["reviewer"].tools
    assert not any(
        t.lower() in ("bash", "powershell") for r in roles.values() for t in r.tools
    )  # never a shell


def test_a_role_whose_session_failed_is_not_carried(tmp_path):
    folder = tmp_path / "demo"
    wizard.create(folder, "demo-todo", "demo", reg=tmp_path / "r.json")

    def half(argv, stdin, env, cwd, timeout):
        return (1, "", "not signed in") if "`reviewer`" in stdin else (0, "OK", "")

    with Ledger(folder / ".onloop" / "ledger.db") as led:
        out = team.create_sessions(folder, {"builder": "builder", "reviewer": "reviewer"}, led, run=half)
    assert out["reviewer"] == {
        "session_id": None,
        "ok": False,
        "s": out["reviewer"]["s"],
        "error": "not signed in",
    }
    cfg = daemon_config.load(folder / ".onloop" / "onloopd.yaml")
    assert [r.name for r in cfg.carrier.roles] == ["builder"]


def test_a_role_the_person_defines_is_kept_and_used_like_the_four(tmp_path, monkeypatch):
    """The lead's guided run: people define their own roles (name, responsibility, temperament, tools, working
    pattern), kept as a reusable template, as Claude Code's subagents are (.claude/agents/*.md)."""
    from onloop import team

    monkeypatch.setattr(team, "CUSTOM_DIR", tmp_path / "roles")
    t = team.save_template(
        "designer",
        "turns each milestone's pages into a plain, accessible layout",
        "calm; one change at a time",
        ["Read", "Grep", "Glob", "Edit", "Write"],
        "You are the designer. Before the builder starts a page, write its layout in docs/layout.md, then hand it on.",
    )
    assert t["custom"] is True and t["does"] == "writes files" and "Edit" in t["tools"]
    assert (
        (tmp_path / "roles" / "designer.md").read_text(encoding="utf-8").startswith("---\nname: designer\n")
    )
    all_ = team.templates()
    assert list(all_)[:4] == ["builder", "reviewer", "tester", "writer"] and "designer" in all_
    assert (
        all_["reviewer"]["does"] == "only reads: never edits a file"
    )  # each default says plainly what it does
    assert "You are the designer." in team.charter("designer", "designer", "demo")
    for bad in (
        ("Designer", "x", "", ["Read"], "p"),  # not a role's name
        ("builder", "x", "", ["Read"], "p"),  # one of the four
        ("ux", "x", "", ["Bash"], "p"),  # never a shell
        ("ux", "", "", ["Read"], "p"),  # no responsibility
        ("ux", "x", "", ["Read"], ""),  # no working pattern
    ):
        with pytest.raises(ValueError):
            team.save_template(*bad)
