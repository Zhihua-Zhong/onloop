"""A stand-in for the `claude` CLI, for the demo server's wizard (0.8.0): no model, no account, nothing created.

    fake_claude.py -p --session-id <id> ...   a role's session told its charter: answers OK
    fake_claude.py -p --output-format json ...  a roadmap proposal: a fixed, generic roadmap for the demo goal

The demo server passes it as the projects API's `claude`, so a browser test or a person trying the wizard on the demo
never creates a real Claude Code session or calls the model.
"""

import json
import sys

ROADMAP = {
    "milestones": [
        {
            "id": "m1",
            "title": "tasks carry a due date",
            "exit": [
                {"kind": "tests", "value": "python -m unittest test_due"},
                {"kind": "review", "value": "reviewer"},
            ],
            "depends_on": [],
            "owner": "builder",
            "estimate": {"o": 0.5, "m": 1, "p": 2},
        },
        {
            "id": "m2",
            "title": "the overdue tasks are listed",
            "exit": [
                {"kind": "tests", "value": "python -m unittest test_overdue"},
                {"kind": "review", "value": "reviewer"},
            ],
            "depends_on": ["m1"],
            "owner": "builder",
            "estimate": {"o": 0.5, "m": 1.5, "p": 3},
        },
        {
            "id": "m3",
            "title": "the list exports to JSON",
            "exit": [
                {"kind": "tests", "value": "python -m unittest test_export"},
                {"kind": "review", "value": "reviewer"},
            ],
            "depends_on": ["m2"],
            "owner": "builder",
            "estimate": {"o": 1, "m": 1.5, "p": 3},
        },
    ]
}

sys.stdin.read()
if "--session-id" in sys.argv:
    print("OK")
else:
    print(json.dumps({"result": json.dumps(ROADMAP), "usage": {"output_tokens": 0}}))
