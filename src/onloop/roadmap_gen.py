"""A roadmap from one sentence (0.8.0, decision 0022; spike S1): the wizard's Goal step.

    propose(ledger, goal, found, roles, run=None, claude="claude") -> {"milestones": [...], "ms": int}
        raises brief.Off when the smart layer is off, the denylist matches, or no checked roadmap came back

One headless `claude -p` call on the subscription, through the smart layer's own path (brief.py): no tools, an empty
folder, no API key, the denylist guard on the prompt, `smart: off` honoured. The prompt is grounded in what the
Connect step found (language, test command, CI), so the model does not invent a stack (spike S1, finding 1).

The answer is checked with no model before anyone sees it: 3 to 6 milestones, the roadmap rules (roadmap.validate),
owners among the project's roles, and every command a single program (evidence.command). A roadmap that fails is
logged as `text.rejected` and not shown; the person then writes the milestones themselves (the facts-only fallback).
Every accepted proposal is logged as `text.generated` with kind `roadmap`.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from collections.abc import Sequence
from typing import Any

from . import brief, evidence
from . import roadmap as rm

PROMPT_VERSION = 3  # 2: a reviewer's review on every milestone (the guided run's dry run); 3: titles in the goal's language
TIMEOUT_S = 180

PROMPT = """You plan software work for onloop, a tool that runs a small team of AI coding agents while a person decides.
Turn the goal below into a roadmap of 3 to 6 milestones for this project.

What onloop found in the project folder:
{found}

The team's roles (each milestone has one owner among them): {roles}

Rules:
- Each milestone is a result someone can check, not an activity. Its exit criteria (1 to 4) are evidence onloop checks
  itself: kind "tests" (one command, no pipes or redirects, that must exit 0, such as the project's test command),
  "check" (a check named in the project's settings: {checks}), "review" (a role that must approve, such as "reviewer"),
  or "file" (a path that must exist). Each milestone needs at least one criterion that is not "file".
- Prefer criteria that fail before the work and pass after it (a new test file the milestone adds, then the test command).
- If the team has a role named "reviewer", every milestone's last criterion is {{"kind": "review", "value": "reviewer"}}:
  the builder hands each change to the reviewer, and the milestone closes only on its approval.
- Dependencies are milestone ids that must close first. No cycles.
- Estimates are hours of agent work: optimistic o, most likely m, pessimistic p, with o <= m <= p.
- Use only the technology the project already uses. Do not invent a stack.
- Write each milestone's title in the language the goal is written in (a goal in Chinese gets Chinese titles); ids,
  owners, criterion kinds and commands stay as they are.
Answer with one JSON object and nothing else:
{{"milestones": [{{"id": "m1", "title": "...", "exit": [{{"kind": "tests", "value": "..."}}], "depends_on": [],
"owner": "builder", "estimate": {{"o": 1, "m": 2, "p": 4}}}}]}}

Goal: {goal}"""


def prompt(goal: str, found: dict[str, Any], roles: Sequence[str], checks: Sequence[str]) -> str:
    lines = [
        f"- language: {found.get('language') or 'not detected'}",
        f"- test command: {found.get('test_command') or 'none found'}",
        f"- CI workflows: {', '.join(found.get('ci') or []) or 'none'}",
        f"- files: {found.get('files', 0)}",
    ]
    return PROMPT.format(
        found="\n".join(lines),
        roles=", ".join(roles) or "builder, reviewer",
        checks=", ".join(checks) or "none",
        goal=goal,
    )


def check(output: Any, roles: Sequence[str]) -> list[str]:
    if not isinstance(output, dict) or not isinstance(output.get("milestones"), list):
        return ["expected {milestones: [...]}"]
    ms = output["milestones"]
    problems = [] if 3 <= len(ms) <= 6 else [f"{len(ms)} milestones, not 3 to 6"]
    problems += rm.validate(ms, set(roles))
    for m in ms:
        if not isinstance(m, dict):
            continue
        if m.get("owner") is None:
            problems.append(f"milestone {m.get('id')}: no owner")
        for e in m.get("exit") or []:
            if isinstance(e, dict) and e.get("kind") == "tests" and isinstance(e.get("value"), str):
                argv = evidence.command(e["value"])
                if isinstance(argv, str):
                    problems.append(f"milestone {m.get('id')}: {argv}")
    return problems


def propose(
    ledger: Any,
    goal: str,
    found: dict[str, Any],
    roles: Sequence[str],
    checks: Sequence[str] = (),
    run: brief.Runner | None = None,
    claude: str | Sequence[str] = "claude",
) -> dict[str, Any]:
    if not brief.enabled():
        raise brief.Off("onloop's smart layer is off (smart: off): write the milestones yourself")
    text = prompt(goal, found, roles, checks)
    base = {"kind": "roadmap", "prompt_version": PROMPT_VERSION, "goal": goal}
    hits = brief.denylist_hits(text)
    if hits:
        ledger.append(
            brief._event("roadmap", "text.rejected", {**base, "reasons": ["denylist"], "hits": max(hits, 0)})
        )
        raise brief.Off(
            "onloop does not send this goal to the model (the denylist): write the milestones yourself"
        )
    prefix = [claude] if isinstance(claude, str) else list(claude)
    prefix[0] = shutil.which(prefix[0]) or prefix[0]
    argv = [*prefix, "-p", "--output-format", "json", "--tools", "", "--model", "sonnet"]
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="onloop-roadmap-") as empty:
            code, out, err = (run or brief._run)(argv, text, brief._env(), empty, TIMEOUT_S)
        if code != 0:
            raise brief.Failed(f"claude exited {code}: {(err or out)[:200]}")
        wrapper = json.loads(out)
        m = re.search(r"\{.*\}", wrapper.get("result") or "", re.S)
        output = json.loads(m.group(0) if m else wrapper.get("result") or "")
    except Exception as e:  # noqa: BLE001 - no roadmap: logged, and the person writes the milestones
        ledger.append(
            brief._event("roadmap", "text.failed", {**base, "reason": f"{type(e).__name__}: {e}"[:300]})
        )
        raise brief.Off("onloop could not propose a roadmap just now: write the milestones yourself") from e
    ms = int((time.monotonic() - started) * 1000)
    problems = check(output, roles)
    if problems:
        ledger.append(brief._event("roadmap", "text.rejected", {**base, "reasons": problems[:5], "ms": ms}))
        raise brief.Off(
            "onloop's roadmap did not pass its checks: write the milestones yourself, or try again"
        )
    ledger.append(
        brief._event("roadmap", "text.generated", {**base, "output": output, "model": "sonnet", "ms": ms})
    )
    return {"milestones": output["milestones"], "ms": ms}
