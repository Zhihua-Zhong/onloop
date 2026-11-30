# Decision 0022: a project, its goal and roadmap, and several projects driven at once

- **Status:** Accepted on 2026-11-30, by the onloop lead, with the 0.8.0 plan (the storyline) and the lead's
  conditions on the driven project
- **Date:** 2026-11-30
- **Decided by:**
  - the project lead's approval of the 0.8.0 plan: create or import, goal and roadmap, team, drive;
  - the onloop lead's rulings of 2026-11-30: the GitHub keys are needed only where GitHub is used; looking is never
    driving, and nothing stops driving silently;
  - the project lead's ruling of 2026-11-30: several projects are driven at once (one supervisor, a driver per project,
    one budget across them), replacing an earlier one-project draft
- **Size:** large: new keys in onloop.yaml, a per-user registry, a supervisor and a driver per project, a shared
  budget, new event kinds; no ledger schema change

## Context

onloop watched a team; 0.8.0 drives one toward a goal. Spikes S1–S4 showed the pieces work on this workstation:
- a roadmap generated from one sentence and checked with no model (S1);
- the carrier driving roles to a milestone (S2);
- a milestone closed only on evidence, red first (S3);
- onloop.yaml edited without losing a comment (S4).

What was missing is where a project's goal and roadmap live, how onloopd knows which project to drive, and what a
local project with no GitHub must hold.

## Decision

### 1. A project is a folder

- `onloop.yaml` in the folder holds the project. `.onloop/` holds its ledger and `onloopd.yaml`.
- The new keys in onloop.yaml, each validated before it is read (`project.validate`):

  | Key | What it is |
  |---|---|
  | `name` | the project's name, one line |
  | `goal` | the goal in one sentence |
  | `roadmap` | the milestones: `id`, `title`, `exit` (1 to 4 criteria, `tests`, `check`, `review` or `file`), `depends_on`, `estimate` {o, m, p} in hours, `owner` (a role) |
  | `roles.<role>.responsibility` | what the role is responsible for, one line |
  | `roles.<role>.template` | the team template it came from: `builder`, `reviewer`, `tester` or `writer` |
  | `checks` (existing) | `{name, run}`, the project commands a `check` criterion names |

- A milestone needs a criterion other than `file`. A criterion's command is one program with no shell. A criterion
  already true when the milestone is sent proves nothing (red first, spike S3), and the loop does not send a milestone
  whose criteria are all already true.

### 2. The GitHub keys are needed only where GitHub is used

- `human`, `reviewer`, `agents` and the merge gate's `paths` stay required by the merge gate, the audit and the GitHub
  ingest, with exactly today's messages: they read onloop.yaml through the policy loader, which is unchanged.
- A local project with no GitHub reads its project keys through the project loader, which does not require them.
- The wizard never writes a placeholder identity.

### 3. Several projects driven at once (the registry, the supervisor, one budget)

The model is **several projects driven concurrently**. Mainstream products drive several projects at once, and that is
how agents let one person do many things (the project lead, 2026-11-30). An earlier draft of this decision (1A: one
driven project, and a switch that restarted onloopd on another) is withdrawn; its conditions carry over below.

- **The registry** is a per-user file: `%LOCALAPPDATA%\onloop\projects.json` (`~/.local/share/onloop/projects.json`
  elsewhere). Each project has its folder, its ledger (`<folder>/.onloop/ledger.db`) and whether it is archived. Its
  `driven` list names the projects being driven, **at most 3 in 0.8.0**. Adding a project never drives it.
- **The hub.** `onloop daemon run` with no `--ledger` and no `$ONLOOP_LEDGER`, when a registry exists, is the hub:
  - its own ledger is next to the registry (`onloopd/ledger.db`), never a project's;
  - it serves the UI and the API on its one port and answers every project's hooks;
  - it runs the supervisor.
  An explicit `--ledger` or `$ONLOOP_LEDGER` works exactly as before, and so does a machine with no registry: the
  dogfood's onloopd keeps its own ledger, drives no other project, and refuses start and stop.
- **One driver per driven project:** `onloop daemon drive --ledger <project>`, a windowless child process (procs) with
  no server and no port. It runs the project's tick, carrier, reconcile loop and watchdog, and holds the ledger's lock
  (decision 0021).
  - **Its hooks:** its heartbeat names the hub's port and its token file holds the hub's token. A role's hook names
    its ledger, and the hub writes it there and answers it (the role's decisions as context, the Stop send-back).
  - **While the hub is down,** hooks spool, as before.
- **The supervisor** (in the hub):
  - it starts a driver for each driven project, and stops it (its stop file, then its process tree) when the person
    stops driving it;
  - it judges each driver from outside, by its process and its heartbeat, after a 120 s grace period;
  - it restarts one that is down after 30 s, then 60, then 120, at most 3 times in 10 minutes; then it writes an alert
    into that project's ledger and stops trying, until the person stops and starts the project again;
  - it adopts a driver still running from an earlier hub, and never doubles it.
  One project's driver crashing, hanging or looping never stops another: spike S7 killed one mid-run, and the other
  project ran and closed a milestone meanwhile.
- **One budget across projects** (`budget.db`, next to the registry): one Claude plan serves every driven project,
  and it is the person's own.
  - **The claim:** a run's slot is claimed right before its lease, after the role's own budget, the login and the
    listing checks, in one transaction. It checks the global runs per hour and per day, the global run cap, and the
    project's share. Shares are equal weights, and a project may go past its share only while no other project waits.
  - **A refused claim** is the role's stated wait, kind `global_budget`, and is recorded once per change of reason.
  - **A usage warning** seen by any driver halves every project's rate (kind `usage_throttle`).
  - **The plan's own seven-day figure,** when the warning carries it, is shown on the overview: "Your Claude plan: 87%
    of this week's limit used". onloop must never be the reason a person hits their limit unawares.
  - **Defaults:** 30 runs an hour and 300 a day across projects; `onloop budget` shows and sets them, and the run cap.
- **Looking is not driving.**
  - The switcher chooses which project's pages a browser looks at (a cookie the hub reads); it changes nothing.
  - Only "Start driving" and "Stop driving" on a project's page change what is driven, each after a one-line confirm.
    The stop confirm reads: "<A> stops being driven; its work waits until you drive it again." Nothing ever stops
    driving silently.
- **A project that is not driven says so everywhere:**
  - in the switcher;
  - on its page ("Not driven: its work waits until you start driving it");
  - as a waiting reason of its own kind, `not_driven` (decision 0021: a wait is never silent).
- **The overview** (Home's top, on a hub): one row per driven project, with:
  - its progress toward its goal and its holds;
  - its driver's state when it is not running;
  - the decisions from every project in one order, each with its project;
  - the global budget, and the plan line.
- **Later:** more than 3 projects, priorities beyond equal weights, a remote driver.

### 4. The reconcile loop

- Each cycle, in each driven project's driver:
  1. reads the roadmap and observes each open milestone's criteria at the current generation of the files;
  2. sends each ready milestone to its owner (dependencies closed, not waiting on the person, its owner free) as a
     `message` delivery that carries the goal and the milestone;
  3. closes a milestone when every condition is True at the current generation, and reopens it when a later change
     makes one False.
- It never sends a milestone twice for one generation. A milestone sent 3 times without closing (its owner ended
  turns that did not meet the criteria) is not sent again: an alert asks the person to look at it (a retry cap, then
  the person). Ready work is computed outside the agents, and liveness is
  judged from outside (the weekend test's principles).

### The new event kinds (no schema change), with their OCEL 2.0 event types

| Kind | OCEL 2.0 event type |
|---|---|
| `project.created`, `roadmap.accepted`, `role.session_created` | `project created`, `roadmap accepted`, `role session created` |
| `milestone.sent`, `milestone.observed`, `milestone.closed`, `milestone.reopened` | `milestone sent`, `milestone observed`, `milestone closed`, `milestone reopened` |

`project.created` and `roadmap.accepted` are the person's own actions in the wizard: source `ui` (`cli` when typed).
`role.session_created` and the milestone events are onloop's: source `carrier`. `not_driven` is a `role.waiting` kind (decision 0021).

## Consequences

- The first-project checklist completes each step from these events, never from a tick box:
  - `project.created`;
  - every role's `role.session_created` (the team comes before the roadmap: a milestone's owner is a role);
  - `roadmap.accepted`;
  - the first hand-off turn;
  - the first `milestone.closed`.
- Home for a project answers "how far from the goal" (milestones closed, the critical path's remaining range) and "what
  is in the way" (the decisions and false conditions holding the next milestone).
- Settings pages over these keys (0.8.2) write through the surgical writer (`yamledit`) with the hand-edit hash guard.
