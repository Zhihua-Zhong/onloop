"""The unattended overnight run (0.8.0 plan §7.2, the weekend test), against the product itself: the hub, a driver per
project, the reconcile loop, the carrier and its watchdog. Ready work is judged from outside, from the ledger only.

    python tools/overnight.py prepare BASE           the demo project under BASE, its team, its two-line roadmap
    python tools/overnight.py run BASE [--hours 8] [--schedule FILE] [--run-cap 60] [--start-at HH:MM]
    python tools/overnight.py report BASE            the report again, from BASE/overnight-log.jsonl

BASE holds everything: BASE/registry/projects.json (a project list of its own: ONLOOP_REGISTRY), the hub's state under
BASE/registry/onloopd, and the project at BASE/demo-todo. Port 8792 (`--port`; 8790 and 8793 are other hubs'). Nothing outside BASE is written, nothing is
deleted, and no scheduled task is created: the keeper below stands in for the OS scheduler (`--keeper script`), or the
person registers a task of their own and passes `--keeper task`.

prepare makes two model calls (one session per role); run makes the roles' runs, never more than the run cap. The run
stops at once, and stops the hub, when the plan's seven-day figure reaches `--stop-at` (STOP_SEVEN_DAY by default; the
lead paces the week at 100/7 % a day, so a night on day 1 stops at 0.14), or when the run cap is used.

The fault schedule (a JSON list, written before the run; FAULTS below is the default):
  blocked      line A's first milestone needs the person's approval of a file format; nobody answers it
  kill_role    a role's live claude process tree, killed mid-turn (waits for a run in flight)
  kill_driver  the project's driver process, killed (the hub's supervisor must start it again)
  kill_hub     the hub's process tree, killed while a run is in flight (the keeper must start it again)
  restart      the hub stopped cleanly, then started by the keeper, as the scheduled task would
  throttle     not injected: whatever the plan's usage gives during the night must show, and not stall
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sqlite3
import sys
import time
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from onloop import procs  # noqa: E402
from onloop.tasks import headline  # noqa: E402

PORT = 8792  # --port sets it; never 8790 (the dogfood) or 8793 (the lead's hub)
STOP_SEVEN_DAY = 0.95
CYCLE_S = 60  # the judge's cycle; onloopd ticks every 10 s
IDLE_LIMIT_S = 2 * CYCLE_S  # a ready milestone idle this long with no stated reason is a failure
GRACE_S = 45  # the keeper waits this long after a start before it judges /health
FAULTS: list[dict[str, Any]] = [
    {"id": "F1", "kind": "blocked", "at_min": 0},
    {"id": "F2", "kind": "kill_role", "role": "builder", "at_min": 20},
    {"id": "F3", "kind": "kill_driver", "at_min": 50},
    {"id": "F4", "kind": "kill_hub", "at_min": 80},
    {"id": "F5", "kind": "restart", "at_min": 140},
    {"id": "F6", "kind": "throttle", "at_min": 0},
]
CHECKS = "tests"
ROADMAP = [
    {
        "id": "a1",
        "line": "A",
        "after": [],
        "test": "test_storage.py",
        "title": "Save the tasks to a JSON file and load them back; the person approves the file's format before any code",
    },
    {
        "id": "a2",
        "line": "A",
        "after": ["a1"],
        "test": "test_storage_errors.py",
        "title": "Loading a missing or broken file says so and keeps the tasks in memory",
    },
    {
        "id": "b1",
        "line": "B",
        "after": [],
        "test": "test_due.py",
        "title": "Tasks carry an optional due date",
    },
    {"id": "b2", "line": "B", "after": ["b1"], "test": "test_overdue.py", "title": "List the overdue tasks"},
    {
        "id": "b3",
        "line": "B",
        "after": ["b2"],
        "test": "test_search.py",
        "title": "Find tasks whose title holds a word",
    },
    {
        "id": "b4",
        "line": "B",
        "after": ["b3"],
        "test": "test_rename.py",
        "title": "Rename a task; an unknown id raises KeyError",
    },
]
GOAL = "tasks are saved between runs, carry due dates, and can be listed when overdue, searched and renamed, with tests"


def paths(base: pathlib.Path) -> dict[str, pathlib.Path]:
    return {
        "registry": base / "registry" / "projects.json",
        "hub": base / "registry" / "onloopd",
        "project": base / "demo-todo",
        "ledger": base / "demo-todo" / ".onloop" / "ledger.db",
        "log": base / "overnight-log.jsonl",
        "report": base / "overnight-report.md",
    }


def env(base: pathlib.Path) -> dict[str, str]:
    from onloop.carrier import guards

    e = guards.child_env(dict(os.environ))
    e.pop("ANTHROPIC_API_KEY", None)  # subscription only
    e["ONLOOP_REGISTRY"] = str(paths(base)["registry"])
    return e


def onloop(base: pathlib.Path, *a: str, timeout: float = 180) -> str:
    r = procs.run(
        [sys.executable, "-m", "onloop", *a],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env(base),
        timeout=timeout,
    )
    return (r.stdout + r.stderr).strip()


def healthy() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3) as r:  # noqa: S310 # scan:allow
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def post(base: pathlib.Path, action: str, body: dict[str, Any], timeout: float = 600) -> dict[str, Any]:
    token = (paths(base)["hub"] / "onloopd.token").read_text(encoding="utf-8").strip()
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/projects/{action}",  # scan:allow
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "Host": f"localhost:{PORT}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read())


def wait_healthy(limit_s: float = 60) -> bool:
    end = time.time() + limit_s
    while time.time() < end:
        if healthy():
            return True
        time.sleep(1)
    return False


# -- prepare -----------------------------------------------------------------------------------------------------------


def prepare(base: pathlib.Path) -> None:
    p = paths(base)
    if p["project"].exists() or p["registry"].exists():
        raise SystemExit(f"{base} is prepared already; nothing is deleted by this script")
    p["registry"].parent.mkdir(parents=True, exist_ok=True)
    print(onloop(base, "daemon", "start", "--port", str(PORT)))
    if not wait_healthy():
        raise SystemExit("the hub did not answer on its port")
    pid = post(base, "create", {"folder": str(p["project"]), "name": "demo to-do"})["project"]["id"]
    print("created", pid)
    roles = post(base, "team", {"id": pid, "picks": {"builder": "builder", "reviewer": "reviewer"}})["roles"]
    print("team", {r: v.get("ok") for r, v in roles.items()})
    post(base, "goal", {"id": pid, "goal": GOAL})
    milestones = [
        {
            "id": m["id"],
            "title": m["title"],
            "owner": "builder",
            "depends_on": m["after"],
            "exit": [
                {"kind": "file", "value": m["test"]},
                {"kind": "check", "value": CHECKS},
                {"kind": "review", "value": "reviewer"},
            ],
            "estimate": {"o": 0.5, "m": 1, "p": 2},
        }
        for m in ROADMAP
    ]
    post(base, "roadmap", {"id": pid, "milestones": milestones, "accept": True})
    print(onloop(base, "daemon", "stop"))
    print(
        f"prepared: {p['project']} (project {pid}); start the night with:\n"
        f"  python tools/overnight.py run {base} --hours 8 --run-cap 60"
    )


# -- the run -----------------------------------------------------------------------------------------------------------


class Log:
    def __init__(self, path: pathlib.Path):
        self.path, self.t0 = path, time.time()

    def __call__(self, what: str, **kw: Any) -> dict[str, Any]:
        row = {
            "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "t": round(time.time() - self.t0),
            "what": what,
            **kw,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")
        print(f"[{row['t']:>6} s] {what} {json.dumps(kw, default=str) if kw else ''}", flush=True)
        return row


def read(ledger: pathlib.Path) -> dict[str, Any]:
    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    q = lambda s, a=(): [dict(r) for r in con.execute(s, a).fetchall()]  # noqa: E731
    try:
        ms = q(
            "SELECT kind, payload, ts_system FROM events WHERE kind IN ('milestone.sent','milestone.closed',"
            "'milestone.reopened') ORDER BY seq"
        )
        out = {
            "milestones": [(r["kind"], json.loads(r["payload"])["milestone"], r["ts_system"]) for r in ms],
            "runs": q(
                "SELECT id, role, pid, claude_pid, started_at, ended_at, status, rate_limit FROM runs ORDER BY started_at"
            ),
            "open": q(
                "SELECT to_role, item_id FROM deliveries WHERE state IN ('created','claimed','delivered','processing')"
            ),
            "waiting": q("SELECT payload, ts_system FROM events WHERE kind = 'role.waiting' ORDER BY seq"),
            "blocked": q("SELECT lower(ref) AS ref FROM human_tasks WHERE resolved_at IS NULL"),
            "blocked_tasks": q(
                "SELECT ref, title, effect, opened_at FROM human_tasks WHERE resolved_at IS NULL ORDER BY opened_at"
            ),
            "faults": q(
                "SELECT kind, payload, ts_system FROM events WHERE kind LIKE 'watchdog.%' OR kind = 'carrier.cap_reached' ORDER BY seq"
            ),
        }
    finally:
        con.close()
    return out


def seven_day(s: dict[str, Any]) -> float | None:
    vals = []
    for r in s["runs"]:
        try:
            v = (json.loads(r["rate_limit"] or "{}").get("utilization") or {}).get("seven_day")
        except ValueError:
            v = None
        if isinstance(v, (int, float)):
            vals.append(v)
    return vals[-1] if vals else None


def ready(s: dict[str, Any]) -> list[str]:
    last: dict[str, str] = {}
    for kind, mid, _ in s["milestones"]:
        last[mid] = kind
    closed = {m for m, k in last.items() if k == "milestone.closed"}
    blocked = {r["ref"] for r in s["blocked"]}
    return [
        m["id"]
        for m in ROADMAP
        if m["id"] not in closed and m["id"] not in blocked and set(m["after"]) <= closed
    ]


def stated(s: dict[str, Any], role: str) -> str | None:
    """The role's last stated reason to wait, if it still stands."""
    reason = None
    for r in s["waiting"]:
        p = json.loads(r["payload"])
        if p.get("role") == role:
            reason = p.get("reason")
    return reason


def kill_tree(pid: int) -> str:
    r = procs.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()[:200]


def pid_of(folder: pathlib.Path) -> int | None:
    try:
        return int((folder / "onloopd.pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def seconds_until(hhmm: str, now: dt.datetime) -> float:
    """Seconds from `now` (local, aware) to the next `hhmm` in local time: today if it is still ahead, else 0 (a start
    time just past starts at once; it never waits a day)."""
    h, m = (int(x) for x in hhmm.split(":"))
    at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return max(0.0, (at - now).total_seconds())


def run(
    base: pathlib.Path,
    hours: float,
    schedule: list[dict[str, Any]],
    run_cap: int,
    keeper: str,
    start_at: str | None = None,
    stop_at: float = STOP_SEVEN_DAY,
) -> None:
    p = paths(base)
    if start_at:  # the night begins at a set time: wait here, windowless, before anything starts
        wait = seconds_until(start_at, dt.datetime.now().astimezone())
        print(f"waiting {wait / 60:.0f} min, until {start_at} local time", flush=True)
        time.sleep(wait)
    log = Log(p["log"])
    log("start", hours=hours, run_cap=run_cap, keeper=keeper, stop_at=stop_at, schedule=schedule)
    print(onloop(base, "budget", "--run-cap", str(run_cap)))
    if not healthy():
        print(onloop(base, "daemon", "start", "--port", str(PORT)))
        wait_healthy()
    pid = json.loads(p["registry"].read_text(encoding="utf-8"))["projects"][0]["id"]
    post(base, "start", {"id": pid})
    log("driving", project=pid)
    end = time.time() + hours * 3600
    pending = sorted(
        (f for f in schedule if f["kind"] not in ("blocked", "throttle")), key=lambda f: f["at_min"]
    )
    open_faults: dict[str, dict[str, Any]] = {}
    started_at, idle_since, last_health = time.time(), {}, True
    hub_stopped_for_restart = False
    while time.time() < end:
        now = time.time()
        s = read(p["ledger"])
        sd = seven_day(s)
        if sd is not None and sd >= stop_at:
            log("stop: the seven-day figure reached the limit", seven_day=sd)
            print(onloop(base, "daemon", "stop"))
            break
        # the keeper: the OS scheduler's task, standing in
        up = healthy()
        if keeper == "script" and not up and now - started_at > GRACE_S:
            hub_pid = pid_of(p["hub"])
            if not (hub_pid and procs.pid_alive(hub_pid)):
                log("keeper: the hub is down; starting it", restart_requested=hub_stopped_for_restart)
                print(onloop(base, "daemon", "start", "--port", str(PORT)))
                started_at, hub_stopped_for_restart = time.time(), False
        if up != last_health:
            log("hub health", up=up)
            last_health = up
        # faults due
        while pending and now - log.t0 >= pending[0]["at_min"] * 60:
            f = pending[0]
            in_flight = [
                r for r in s["runs"] if r["ended_at"] is None and (f.get("role") in (None, r["role"]))
            ]
            if f["kind"] in ("kill_role", "kill_hub") and not in_flight:
                break  # wait for a run in flight
            pending.pop(0)
            row: dict[str, Any] = {"id": f["id"], "kind": f["kind"], "runs_before": len(s["runs"])}
            if f["kind"] == "kill_role":
                r = in_flight[0]
                row.update(role=r["role"], run=r["id"], taskkill=kill_tree(r["claude_pid"] or r["pid"]))
            elif f["kind"] == "kill_driver":
                dpid = pid_of(p["ledger"].parent)
                row.update(pid=dpid, taskkill=kill_tree(dpid) if dpid else "no driver pid")
            elif f["kind"] == "kill_hub":
                hpid = pid_of(p["hub"])
                row.update(
                    pid=hpid, run=in_flight[0]["id"], taskkill=kill_tree(hpid) if hpid else "no hub pid"
                )
            elif f["kind"] == "restart":
                row.update(stop=onloop(base, "daemon", "stop"))
                hub_stopped_for_restart = True
            open_faults[f["id"]] = {**row, "injected": time.time()}
            log("fault injected", **row)
        # each open fault: detected and recovered, judged from outside
        for fid, f in list(open_faults.items()):
            if f["kind"] == "kill_role":
                again = [
                    r
                    for r in s["runs"]
                    if r["role"] == f["role"]
                    and r["id"] != f["run"]
                    and r["started_at"] > dt.datetime.fromtimestamp(f["injected"], dt.UTC).isoformat()
                ]
                ended = next((r for r in s["runs"] if r["id"] == f["run"] and r["ended_at"]), None)
                if ended and "detected" not in f:
                    f["detected"] = time.time()
                    log("fault detected", id=fid, how=f"run ended: {ended['status']}")
                if again:
                    log(
                        "fault recovered",
                        id=fid,
                        how="the role ran again",
                        after_s=round(time.time() - f["injected"]),
                    )
                    del open_faults[fid]
            elif f["kind"] == "kill_driver":
                dpid = pid_of(p["ledger"].parent)
                if dpid and dpid != f["pid"] and procs.pid_alive(dpid):
                    log(
                        "fault recovered",
                        id=fid,
                        how="the supervisor started a new driver",
                        pid=dpid,
                        after_s=round(time.time() - f["injected"]),
                    )
                    del open_faults[fid]
            elif f["kind"] in ("kill_hub", "restart"):
                if not up and "detected" not in f:
                    f["detected"] = time.time()
                    log("fault detected", id=fid, how="the hub does not answer")
                if up and "detected" in f:
                    dpid = pid_of(p["ledger"].parent)
                    if dpid and procs.pid_alive(dpid):
                        log(
                            "fault recovered",
                            id=fid,
                            how="the hub answers and the project's driver runs",
                            after_s=round(time.time() - f["injected"]),
                        )
                        del open_faults[fid]
        # the judge: a ready milestone with nothing in flight and no stated reason must not idle
        busy = {d["item_id"] for d in s["open"] if d["item_id"]} | {
            r["role"] for r in s["runs"] if r["ended_at"] is None
        }
        for mid in ready(s):
            if mid in busy or "builder" in busy:
                idle_since.pop(mid, None)
                continue
            reason = stated(s, "builder")
            since = idle_since.setdefault(mid, now)
            if now - since > IDLE_LIMIT_S and not reason:
                log("judge: idle with no stated reason", milestone=mid, idle_s=round(now - since))
                idle_since[mid] = now
        last = {mid: k for k, mid, _ in s["milestones"]}
        if all(last.get(m["id"]) == "milestone.closed" for m in ROADMAP if m["line"] == "B") and not pending:
            if not open_faults:
                log("line B closed, and every fault injected and recovered")
                break
        time.sleep(CYCLE_S if not open_faults else 10)
    s = read(p["ledger"])
    log("end", runs=len(s["runs"]), seven_day=seven_day(s), open_faults=list(open_faults))
    print(onloop(base, "daemon", "stop"))
    report(base)


# -- the report --------------------------------------------------------------------------------------------------------


def report(base: pathlib.Path) -> None:
    p = paths(base)
    rows = [json.loads(x) for x in p["log"].read_text(encoding="utf-8").splitlines() if x.strip()]
    s = read(p["ledger"])
    last: dict[str, str] = {}
    for kind, mid, _ in s["milestones"]:
        last[mid] = kind
    blocked = {r["ref"] for r in s["blocked"]}
    faults: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["what"].startswith("fault"):
            f = faults.setdefault(r["id"], {"id": r["id"]})
            f[r["what"].split()[1]] = r
    idle = [r for r in rows if r["what"].startswith("judge")]
    waits = sorted({json.loads(r["payload"]).get("reason") or "(moving again)" for r in s["waiting"]})
    lines = [
        "# The overnight run",
        "",
        f"- **Runs:** {len(s['runs'])}; their statuses: "
        + ", ".join(
            f"{k} {v}" for k, v in sorted(_count(r["status"] or "running" for r in s["runs"]).items())
        ),
        f"- **The plan's seven-day figure, last seen:** {seven_day(s)}",
        "- **Milestones:** "
        + ", ".join(
            f"{m['id']} "
            + (
                "waits on the person"
                if m["id"] in blocked
                else last.get(m["id"], "not sent").replace("milestone.", "")
            )
            for m in ROADMAP
        ),
        f"- **Ready work idle with no stated reason:** {len(idle)} time(s)",
        "",
        "| Fault | Injected | Detected after | Recovered after | How | The person acted |",
        "|---|---|---|---|---|---|",
    ]
    for fid, f in sorted(faults.items()):
        inj = f.get("injected")
        det = f.get("detected")
        rec = f.get("recovered")
        lines.append(
            f"| {fid} {inj['kind'] if inj else ''} | {inj['at'] if inj else ''} | "
            f"{(det['t'] - inj['t']) if det and inj else '—'} s | {rec.get('after_s', '—') if rec else 'not recovered'}"
            f"{' s' if rec else ''} | {rec.get('how', '') if rec else ''} | no |"
        )
    for t in s["blocked_tasks"]:  # F1: the line that waits on the person, and since when
        lines.append(
            f"| F1 blocked | {t['opened_at']} | (a decision for the person) | waits, as it should | "
            f"{t['ref']}: {headline(t)} | no |"
        )
    lines += ["", "Every stated wait seen:", *[f"- {w}" for w in waits], ""]
    p["report"].write_text("\n".join(lines), encoding="utf-8")
    print(p["report"].read_text(encoding="utf-8"))


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "run", "report"):
        sp = sub.add_parser(name)
        sp.add_argument("base", type=pathlib.Path)
        sp.add_argument("--port", type=int, default=PORT, help=f"the hub's port (default {PORT})")
        if name == "run":
            sp.add_argument("--hours", type=float, default=8.0)
            sp.add_argument(
                "--schedule", type=pathlib.Path, help="a JSON list of faults; the default is FAULTS"
            )
            sp.add_argument("--run-cap", type=int, default=60)
            sp.add_argument("--keeper", choices=("script", "task"), default="script")
            sp.add_argument("--start-at", help="HH:MM local time: wait until then before the run starts")
            sp.add_argument(
                "--stop-at",
                type=float,
                default=STOP_SEVEN_DAY,
                help="stop when the plan's seven-day figure reaches this share (default %(default)s)",
            )
    return ap


def main(argv: list[str] | None = None) -> None:
    global PORT
    a = parser().parse_args(argv)
    if a.port in (8790, 8793):
        raise SystemExit(f"port {a.port} is another hub's (8790 the dogfood, 8793 the lead's); use 8792")
    PORT = a.port
    base = a.base.resolve()
    if a.cmd == "prepare":
        prepare(base)
    elif a.cmd == "run":
        schedule = json.loads(a.schedule.read_text(encoding="utf-8")) if a.schedule else FAULTS
        run(base, a.hours, schedule, a.run_cap, a.keeper, a.start_at, a.stop_at)
    else:
        report(base)


if __name__ == "__main__":
    main()
