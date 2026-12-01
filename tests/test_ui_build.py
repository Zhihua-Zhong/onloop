"""The UI build is tied to its sources (the lead's hub, restarted on new code, served the old UI): stamp.mjs writes
the sources' hash into the build, onloopd compares it with the sources beside it, and says so when they moved on."""

import json
import pathlib
import re

from onloop.daemon import ui

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_the_python_hash_reads_the_same_files_as_stamp_mjs():
    mjs = (ROOT / "web" / "scripts" / "stamp.mjs").read_text(encoding="utf-8")
    listed = re.search(r"export const SOURCES = \[(.*?)\];", mjs).group(1)
    assert tuple(re.findall(r'"([^"]+)"', listed)) == ui.SOURCES


def test_a_build_older_than_its_sources_is_said(tmp_path):
    web = tmp_path / "web"
    (web / "src").mkdir(parents=True)
    (web / "src" / "App.tsx").write_text("one", encoding="utf-8")
    (web / "index.html").write_text("<html>", encoding="utf-8")
    root = tmp_path / "ui"
    root.mkdir()
    assert ui.build_state(root, web)["fresh"] is None  # no stamp: a build from before stamps
    (root / "build.json").write_text(
        json.dumps({"sources": ui.sources_hash(web), "built_at": "t"}), encoding="utf-8"
    )
    assert ui.build_state(root, web) == {"built_at": "t", "fresh": True}
    (web / "src" / "App.tsx").write_text("two", encoding="utf-8")  # a source changed after the build
    assert ui.build_state(root, web)["fresh"] is False
    assert (
        ui.build_state(root, tmp_path / "no-web")["fresh"] is None
    )  # an installed wheel: nothing to compare
