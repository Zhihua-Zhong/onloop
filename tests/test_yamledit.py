"""The surgical YAML writer (0.8.0; spike S4): only the changed lines change, no comment is lost, and an edit that would
not load as intended is refused."""

import difflib
import pathlib

import pytest
import yaml

from onloop import yamledit

ROOT = pathlib.Path(__file__).resolve().parent.parent

TEXT = """# a project file, edited by hand too
name: demo   # the project's name
goal: ship the list
roles:
  builder:
    description: builds the features
    # model: sonnet   (kept for later)
  reviewer: {description: reviews}
checks:
  - name: tests
    run: python -m unittest
"""


def changed(a, b):
    return [
        d
        for d in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0)
        if d[:1] in "+-" and d[:3] not in ("+++", "---")
    ]


def comments(text):
    return [line for line in text.splitlines() if "#" in line]


def test_a_scalar_changes_in_place_and_keeps_its_comment():
    out = yamledit.edit(TEXT, ["name"], "demo: to-do #1")
    assert yaml.safe_load(out)["name"] == "demo: to-do #1"
    assert changed(TEXT, out) == [
        "-name: demo   # the project's name",
        "+name: 'demo: to-do #1'   # the project's name",
    ]
    assert comments(out)[0] == comments(TEXT)[0]


def test_a_new_key_goes_under_its_parent_and_keeps_the_commented_line_with_its_role():
    out = yamledit.edit(TEXT, ["roles", "builder", "responsibility"], "builds and tests the features")
    assert yaml.safe_load(out)["roles"]["builder"]["responsibility"] == "builds and tests the features"
    assert len(changed(TEXT, out)) == 1 and len(comments(out)) == len(comments(TEXT))
    lines = out.splitlines()
    assert lines.index("    # model: sonnet   (kept for later)") < lines.index(
        "    responsibility: builds and tests the features"
    )


def test_a_list_value_is_written_as_its_own_block_and_the_rest_stays():
    roadmap = [
        {
            "id": "m1",
            "title": "tasks have due dates",
            "exit": [{"kind": "tests", "value": "python -m unittest"}],
            "depends_on": [],
        },
        {
            "id": "m2",
            "title": "the overdue list",
            "exit": [{"kind": "review", "value": "reviewer"}],
            "depends_on": ["m1"],
        },
    ]
    out = yamledit.edit(TEXT, ["roadmap"], roadmap)
    assert yaml.safe_load(out)["roadmap"] == roadmap
    assert all(line.startswith("+") for line in changed(TEXT, out))  # only added lines
    again = yamledit.edit(out, ["roadmap"], roadmap[:1])  # replaced in place, not appended twice
    assert yaml.safe_load(again)["roadmap"] == roadmap[:1] and again.count("roadmap:") == 1
    assert out.index("checks:") < out.index("roadmap:")


def test_removing_a_key_takes_its_lines_and_its_indented_comments():
    out = yamledit.edit(TEXT, ["roles", "builder"], yamledit.DELETE)
    assert "builder" not in yaml.safe_load(out)["roles"] and "model: sonnet" not in out
    assert out.startswith("# a project file") and "reviewer: {description: reviews}" in out


def test_inside_a_one_line_mapping_it_is_refused_and_nothing_changes():
    with pytest.raises(yamledit.Refused, match="one-line mapping"):
        yamledit.edit(TEXT, ["roles", "reviewer", "description"], "a\nb")
    out = yamledit.edit(TEXT, ["roles", "reviewer", "description"], "reviews every change")
    assert yaml.safe_load(out)["roles"]["reviewer"] == {"description": "reviews every change"}


def test_a_new_nested_key_and_an_empty_file():
    out = yamledit.edit(TEXT, ["budget", "per_milestone", "runs"], 20)
    assert yaml.safe_load(out)["budget"] == {"per_milestone": {"runs": 20}}
    assert yaml.safe_load(yamledit.edit("", ["name"], "demo")) == {"name": "demo"}
    assert yamledit.edit("# only a comment", ["name"], "demo") == "# only a comment\nname: demo\n"


def test_the_repos_own_template_keeps_every_comment_through_edits():
    tmpl = (ROOT / "src" / "onloop" / "templates" / "onloop.yaml").read_text(encoding="utf-8")
    tmpl = (
        tmpl.replace("__HUMAN__", "example-person")
        .replace("__REVIEWER__", "example-reviewer")
        .replace("__AGENTS__", "example-agents")
    )
    out = yamledit.edit(tmpl, ["goal"], "add due dates and an overdue list, with tests")
    out = yamledit.edit(out, ["name"], "demo to-do")
    assert len(comments(out)) >= len(comments(tmpl))
    assert len(changed(tmpl, out)) == 2


def test_the_digest_detects_a_hand_edit():
    assert yamledit.digest(TEXT) == yamledit.digest(TEXT)
    assert yamledit.digest(TEXT) != yamledit.digest(TEXT + "# a hand edit\n")
