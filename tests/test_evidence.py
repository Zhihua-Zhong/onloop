"""A milestone closes only on evidence onloop observes itself (0.8.0, decision 0022; spike S3)."""

import os
import sys
import time

from onloop import evidence

TEST = (
    "import unittest\n"
    "from todo import add\n"
    "class T(unittest.TestCase):\n"
    "    def test_add(self):\n"
    "        self.assertEqual(add([], 'x'), ['x'])\n"
)


class Turns:
    """A stand-in for the ledger's turns table."""

    def __init__(self, rows):
        self.rows = rows

    def select(self, _sql, args):
        role, ref = args
        return [
            {"ended_at": at}
            for r, o, f, at in self.rows
            if r == role and o == "done" and f.lower() == ref.lower()
        ]


def project(tmp_path):
    (tmp_path / "test_todo.py").write_text(TEST, encoding="utf-8")
    (tmp_path / "todo.py").write_text("def add(items, x):\n    raise NotImplementedError\n", encoding="utf-8")
    return tmp_path


M1 = {
    "id": "m1",
    "exit": [
        {"kind": "tests", "value": f'"{sys.executable}" -m unittest -q test_todo'},
        {"kind": "file", "value": "README.md"},
        {"kind": "review", "value": "reviewer"},
    ],
}


def iso(t):
    import datetime as dt

    return dt.datetime.fromtimestamp(t, dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def test_red_first_then_closed_on_evidence_then_stale_after_an_edit(tmp_path):
    root = project(tmp_path)
    start = evidence.observe(root, Turns([]), M1)
    assert not start.closed and evidence.vacuous(start) == []  # every criterion is red at the start
    assert [c["reason"] for c in start.conditions] == ["CommandFailed", "Missing", "NoApproval"]

    (root / "todo.py").write_text("def add(items, x):\n    return [*items, x]\n", encoding="utf-8")
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    gen, newest = evidence.generation(root)
    approved = Turns([("reviewer", "done", "M1", iso(newest + 2))])
    done = evidence.observe(root, approved, M1)
    assert done.closed and done.generation == gen
    assert all(c["observed_generation"] == gen for c in done.conditions)

    time.sleep(1.1)
    later = time.time() + 5
    (root / "todo.py").write_text("def add(items, x):\n    return [*items, x]  # edited\n", encoding="utf-8")
    os.utime(root / "todo.py", (later, later))
    stale = evidence.observe(root, approved, M1)
    assert not stale.closed and stale.generation != gen
    assert [c["reason"] for c in stale.false()] == ["ApprovalStale"]


def test_a_criterion_true_at_the_start_is_vacuous(tmp_path):
    root = project(tmp_path)
    (root / "README.md").write_text("# already here\n", encoding="utf-8")
    assert evidence.vacuous(evidence.observe(root, Turns([]), M1)) == ["file: README.md"]


def test_a_command_is_one_program_with_no_shell(tmp_path):
    assert evidence.command("python -m unittest") == ["python", "-m", "unittest"]
    assert "no shell" in evidence.command("python -m unittest | tee out.txt")
    assert "no shell" in evidence.command("rm -rf x; echo y")
    st = evidence.observe(tmp_path, None, {"id": "m", "exit": [{"kind": "tests", "value": "echo hi > f"}]})
    assert st.conditions[0]["status"] == "Unknown" and st.conditions[0]["reason"] == "Refused"
    gone = evidence.observe(
        tmp_path, None, {"id": "m", "exit": [{"kind": "tests", "value": "no-such-program-x"}]}
    )
    assert gone.conditions[0]["reason"] == "NotFound" and not gone.closed  # broken is shown as broken


def test_a_check_runs_as_onloop_yaml_names_it(tmp_path):
    root = project(tmp_path)
    m = {"id": "m", "exit": [{"kind": "check", "value": "tests"}]}
    assert evidence.observe(root, None, m).conditions[0]["reason"] == "NotConfigured"
    st = evidence.observe(root, None, m, {"tests": f'"{sys.executable}" -c "raise SystemExit(0)"'})
    assert st.closed and st.conditions[0]["type"] == "ChecksPassing"


def test_the_check_has_no_claude_or_anthropic_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "x")
    lines = ["import os, sys", "sys.exit(any(k.startswith(('ANTHROPIC', 'CLAUDE')) for k in os.environ))", ""]
    (tmp_path / "probe.py").write_text("\n".join(lines), encoding="utf-8")
    probe = f'"{sys.executable}" probe.py'
    st = evidence.observe(tmp_path, None, {"id": "m", "exit": [{"kind": "tests", "value": probe}]})
    assert st.closed, st.conditions


def test_a_check_never_runs_stale_bytecode(tmp_path, monkeypatch):
    """CI on the 0.8.0 candidate: a test file changed to the same size within the same second ran from its old
    bytecode (Python checks a .pyc by the source's size and its mtime in whole seconds), so a check that had to fail
    passed and a broken milestone stayed closed. Each check gets a fresh bytecode folder: the sources as they are."""
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)  # as on CI: bytecode is written
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    test = tmp_path / "test_it.py"
    good = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual('a', 'a')\n"
    test.write_text(good, encoding="utf-8")
    argv = f"{sys.executable.replace(chr(92), '/')} -m unittest -q test_it"  # no backslash: a POSIX split
    assert evidence._run(argv, tmp_path)[0] == "True"
    st = test.stat()
    test.write_text(good.replace("'a', 'a'", "'a', 'b'"), encoding="utf-8")  # same size: one letter
    os.utime(test, ns=(st.st_atime_ns, st.st_mtime_ns))  # and the same mtime, as on a fast machine
    assert test.stat().st_size == st.st_size
    assert evidence._run(argv, tmp_path)[0] == "False"
    assert not (tmp_path / "__pycache__").exists()  # nothing written into the project either
