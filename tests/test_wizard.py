"""The wizard's Connect step (0.8.0, decision 0022): detect reads only; Create makes a project from a template with one
commit; Import adds the project keys to an existing onloop.yaml without touching the rest."""

import subprocess

import pytest
import yaml

from onloop import procs, registry, wizard
from onloop.overlay.ledger import Ledger


def git(folder, *args):
    return procs.run(
        ["git", *args], cwd=folder, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def kinds(folder):
    with Ledger(folder / ".onloop" / "ledger.db") as led:
        return [r["kind"] for r in led.select("SELECT kind FROM events ORDER BY seq")]


def test_detect_reads_and_writes_nothing(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("on: push\n", encoding="utf-8")
    before = sorted(p.name for p in tmp_path.rglob("*"))
    f = wizard.detect(tmp_path)
    assert (f.language, f.test_command, f.ci, f.git) == (
        "Python",
        "python -m pytest",
        ["ci.yml"],
        {"repo": False},
    )
    assert sorted(p.name for p in tmp_path.rglob("*")) == before
    assert wizard.detect(tmp_path / "new").exists is False


def test_create_from_the_demo_template(tmp_path):
    reg = tmp_path / "projects.json"
    folder = tmp_path / "demo"
    out = wizard.create(folder, "demo-todo", "demo to-do", reg=reg)
    assert {p.name for p in folder.iterdir()} >= {
        "todo.py",
        "test_todo.py",
        "README.md",
        ".gitignore",
        "onloop.yaml",
        ".onloop",
    }
    assert git(folder, "rev-list", "--count", "HEAD") == "1" and git(folder, "status", "--porcelain") == ""
    raw = yaml.safe_load((folder / "onloop.yaml").read_text(encoding="utf-8"))
    assert raw == {"name": "demo to-do", "checks": [{"name": "tests", "run": "python -m unittest"}]}
    assert (folder / "onloop.yaml").read_text(encoding="utf-8").startswith("# onloop.yaml: this project")
    assert kinds(folder) == ["project.created"]
    assert (
        registry.driven(reg) == [] and registry.read(reg).projects[0]["id"] == out["project"]["id"]
    )  # not driven yet
    assert out["found"]["language"] == "Python" and out["found"]["git"]["clean"] is True
    r = subprocess.run(["python", "-m", "unittest", "-q"], cwd=folder, capture_output=True, text=True)  # noqa: S603,S607
    assert r.returncode == 0, r.stderr


def test_create_refuses_a_folder_with_files_in_it(tmp_path):
    (tmp_path / "x.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(wizard.WizardError, match="not empty: Import it instead"):
        wizard.create(tmp_path, "demo-todo", "demo", reg=tmp_path / "r.json")
    assert [p.name for p in tmp_path.iterdir()] == ["x.txt"]
    with pytest.raises(wizard.WizardError, match="no template"):
        wizard.create(tmp_path / "new", "nope", "demo", reg=tmp_path / "r.json")


def test_import_keeps_the_existing_file_and_its_comments(tmp_path):
    text = "# my team's settings\nhuman: example-person  # the person\nroles:\n  builder: {}\n"
    (tmp_path / "onloop.yaml").write_text(text, encoding="utf-8")
    (tmp_path / "test_x.py").write_text("", encoding="utf-8")
    wizard.import_folder(tmp_path, "imported", reg=tmp_path / "r.json")
    after = (tmp_path / "onloop.yaml").read_text(encoding="utf-8")
    assert after.startswith(text) and "# the person" in after
    raw = yaml.safe_load(after)
    assert raw["name"] == "imported" and raw["checks"] == [{"name": "tests", "run": "python -m unittest"}]
    assert kinds(tmp_path) == ["project.created"]
