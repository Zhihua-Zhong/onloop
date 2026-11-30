# Decision 0022: a project, its goal and roadmap, and the one driven project

- **Status:** Accepted on 2026-11-30, by the onloop lead, with the 0.8.0 plan (the storyline) and the lead's
  conditions on the driven project
- **Date:** 2026-11-30
- **Decided by:**
  - the project lead's approval of the 0.8.0 plan: create or import, goal and roadmap, team, drive;
  - the onloop lead's rulings of 2026-11-30: one onloopd drives one project at a time, and switching what you look at
    never silently stops driving; the GitHub keys are needed only where GitHub is used
- **Size:** large: new keys in onloop.yaml, a per-user project registry, new event kinds; no ledger schema change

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

### 3. One onloopd drives one project (the registry)

- **The registry** is a per-user file: `%LOCALAPPDATA%\onloop\projects.json` (`~/.local/share/onloop/projects.json`
  elsewhere). Each project has its folder, its ledger (`<folder>/.onloop/ledger.db`) and whether it is archived. One
  of them is **the driven project**.
- `onloop daemon run` (and `start`, `stop`, `status`) with no `--ledger` and no `$ONLOOP_LEDGER` runs the driven
  project's ledger; with no driven project, `.onloop/ledger.db` as before. An explicit `--ledger` or `$ONLOOP_LEDGER`
  works exactly as before (the dogfood's onloopd keeps its own), and the registry is then not read.
- **Looking is not driving.**
  - Opening another project in the switcher is read-only. It reads that project's ledger, and the driven project keeps
    going.
  - Only "Drive this project instead" changes the driven project, after a one-line confirm: "<A> stops being driven;
    its work waits until you drive it again."
  - Switching asks onloopd to stop and start on the new project. The page shows "switching…" until the heartbeat is
    back. If it is not back within 90 s, the page says so plainly and stops waiting.
- **A project that is not driven says so everywhere:** in the switcher, on its Home ("not driven: another project is
  active"), and as a waiting reason of its own kind, `not_driven` (decision 0021: a wait is never silent).
- **Later: several projects driven at once.** The mainstream pattern is one supervisor managing many workloads, as
  Docker's daemon manages containers or systemd manages units: each project's carrier, loop and watchdog as a managed
  unit with its own state, started, stopped and restarted by one onloopd. 0.8.0 builds none of it.

### 4. The reconcile loop

- Each cycle, for the driven project, onloopd:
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
