"""`onloop daemon hook`: what a role's Claude Code hook runs. It posts the hook's payload to onloopd and never fails.

    onloop daemon hook --event stop|session-start|prompt-submit|notification --role ROLE [--ledger FILE] [--timeout 2]

It reads the hook's JSON from stdin, adds the role, and posts it to onloopd on the loopback address, using the port in
onloopd's heartbeat and the token in `onloopd.token`, both next to the ledger. Whatever happens (onloopd down, a
refusal, a payload it cannot read) it exits 0 within the timeout and appends one line to `hook-errors.log` there, so
a broken onloop can never stop or slow a session beyond that.

What onloopd answers as `hook_output` (0.7.0: the role's open decisions and the person's answers as context, or a
Stop sent back once) is printed to stdout as the hook's JSON output, for Claude Code to read; anything else prints
nothing.

A payload that is not valid JSON is still posted, as `{"unreadable": "<why>"}`: the Stop then records a turn without
a valid outcome (story 8), instead of nothing.

**The spool** (decision 0010, point 8). When onloopd cannot be reached (it is down, or being respawned, which takes
43-53 s), the post is appended to `hook-spool.jsonl` next to the ledger instead, one JSON line per hook. onloopd
ingests the spool at its start and on every tick, under each hook's own event id, so a hook that arrives twice is
logged once. A refusal from a running onloopd (an HTTP error) is not spooled: it would be refused again.
"""

from __future__ import annotations

import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
from typing import Any, BinaryIO

from .. import events as ev
from . import server as srv
from . import token as token_mod

ERROR_LOG = "hook-errors.log"
SPOOL = "hook-spool.jsonl"
SPOOL_MAX_BYTES = 8 * 1024 * 1024
ERROR_LOG_MAX_BYTES = 64 * 1024


def _payload(raw: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(raw.decode("utf-8", errors="strict"))
    except UnicodeDecodeError:
        return {"unreadable": "the hook's payload is not valid UTF-8"}
    except ValueError:
        return {"unreadable": "the hook's payload is not JSON"}
    return obj if isinstance(obj, dict) else {"unreadable": "the hook's payload is not a JSON object"}


def _log(state: pathlib.Path, line: str) -> None:
    try:
        path = state / ERROR_LOG
        if path.exists() and path.stat().st_size > ERROR_LOG_MAX_BYTES:
            path.replace(path.with_suffix(".log.1"))
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(f"{ev.now_ts()} {line}\n")
    except OSError:
        pass


def spool(state: pathlib.Path, event: str, body: dict[str, Any]) -> bool:
    """Append one hook post to the spool. False when it cannot (the spool is full or not writable)."""
    try:
        path = state / SPOOL
        if path.exists() and path.stat().st_size > SPOOL_MAX_BYTES:
            return False
        line = json.dumps(
            {"event": event, "body": body, "at": ev.now_ts()}, ensure_ascii=False, sort_keys=True
        )
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
        return True
    except OSError:
        return False


def post(
    event: str, role: str, state: pathlib.Path, stdin: BinaryIO, timeout: float = 2.0, stdout: Any = None
) -> int:
    """Post one hook event, and print what onloopd tells the agent, if anything. Always returns 0."""
    start = time.monotonic()
    obj: dict[str, Any] | None = None
    try:
        raw = stdin.read()
        obj = {"role": role, "payload": _payload(raw), "ledger": str(state / "ledger.db")}
        body = json.dumps(obj).encode("utf-8")
        beat = json.loads((state / "onloopd.heartbeat.json").read_text(encoding="utf-8"))
        secret = token_mod.read(state)
        if not secret:
            raise RuntimeError(f"no token in {state}; is onloopd running?")
        req = urllib.request.Request(
            f"http://{srv.HOST}:{int(beat['port'])}/hooks/{event}",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {secret}"},
        )
        left = max(0.1, timeout - (time.monotonic() - start))
        with urllib.request.urlopen(req, timeout=left) as r:  # noqa: S310 - the loopback address only
            answer = r.read()
        try:
            told = json.loads(answer.decode("utf-8")).get("hook_output")
        except (ValueError, AttributeError):
            told = None
        if isinstance(told, dict):
            (stdout or sys.stdout).write(json.dumps(told) + "\n")
    except urllib.error.HTTPError as e:
        _log(state, f"{event} {role}: onloopd answered {e.code}: {e.read()[:200]!r}")
    except Exception as e:  # noqa: BLE001 - a hook must never fail a session
        spooled = obj is not None and spool(state, event, obj)
        note = "; spooled for onloopd" if spooled else ""
        _log(state, f"{event} {role}: {type(e).__name__}: {e}{note}"[:300])
    return 0


def main(event: str, role: str, ledger: pathlib.Path, timeout: float) -> int:
    return post(event, role, ledger.resolve().parent, sys.stdin.buffer, timeout)
