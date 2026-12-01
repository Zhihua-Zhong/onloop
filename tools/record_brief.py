"""Record the smart layer's brief over the generic demo with a project-wide wait (the run cap), for
tests/fixtures/brief/brief-paused.json. It makes real `claude -p` calls on the subscription (never an API key): run it
only with the lead's yes, under the plan's weekly 95% stop. At most `--cap` calls (default 5); it stops at the first
answer that passes the checks.

    python tools/record_brief.py [--cap 5] [--dry]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from onloop import brief, derive  # noqa: E402
from onloop.overlay.ledger import Ledger  # noqa: E402

NOW = "2026-11-09T14:52:00.000Z"  # the tests' demo time (tests/test_brief.py)
OUT = ROOT / "tests" / "fixtures" / "brief" / "brief-paused.json"
CAP_WAIT = {
    "role": "builder",
    "kind": "global_budget",
    "reason": "global run cap: the cap of 12 runs across your projects is reached",
    "words": "work is paused: the run cap of 12 across your projects is reached; raise it to go on",
    "detail": None,
    "until": None,
    "since": NOW,
}


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--cap", type=int, default=5)
    a.add_argument("--dry", action="store_true", help="print the prompt; no call")
    args = a.parse_args()
    spec = importlib.util.spec_from_file_location("demo_ledger", ROOT / "tools" / "demo_ledger.py")
    demo = importlib.util.module_from_spec(spec)
    sys.modules["demo_ledger"] = demo
    spec.loader.exec_module(demo)
    path = pathlib.Path(tempfile.mkdtemp(prefix="onloop-record-")) / "ledger.db"
    demo.build(path, NOW)
    derive.waits = lambda ledger, end: [CAP_WAIT]  # the wait the tests add the same way
    with Ledger(path, clock=lambda: NOW) as led:
        f = brief.facts(led, NOW)
    if args.dry:
        print(brief.prompt("brief", f))
        return 0
    for i in range(1, args.cap + 1):
        try:
            got = brief.generate("brief", f, claude="claude.cmd" if sys.platform == "win32" else "claude")
        except brief.Failed as e:
            print(f"call {i}: failed: {e}")
            continue
        problems = brief.check("brief", got["output"], f)
        print(f"call {i}: usage {got['usage']}; {problems or 'passes'}")
        if not problems:
            rec = {"prompt_version": brief.PROMPT_VERSION, "model": got["model"], "output": got["output"]}
            OUT.write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"written: {OUT.relative_to(ROOT)}")
            return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
