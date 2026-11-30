# Decision 0021: a wait is never silent

- **Status:** Accepted on 2026-11-30, by the onloop lead, with the 0.8.0 plan (§5.1, the weekend test's six items)
- **Date:** 2026-11-30
- **Decided by:** the project lead's approval of the 0.8.0 plan: the overnight run's cost cap is a fixed run count, as a
  setting that stops cleanly and reports; the six weekend-test items are built first
- **Size:** medium (no schema change; six new event kinds, one lock file, a watchdog in onloopd, a line on Home and on
  each agent's card)

## Context

Spikes S2b to S2d drove two lines of work through the carrier overnight-style, with faults injected, and judged
liveness from outside. They found that a carrier waiting on its budget looked exactly like a dead one:

- After every completed run the subscription reported a usage warning, so the carrier halved each role's runs per
  hour. The builder's next run then waited for the hour, and nothing said so. The reason was held only in an in-memory
  tick report.
- An outside check that could not tell a wait from a stall restarted a healthy onloopd in a loop.
- A second onloopd started during the first one's startup (~15–18 s under load) got past the pid check, because the
  pid file is written only once onloopd is listening, and its startup recovery released the first one's live run.
- One wait of 74 s had no explanation at all.

## Decision

1. **Every wait has a stated reason, logged.** When a role's due work is held back, the carrier logs `role.waiting`
   with the reason, its kind (`usage_throttle`, `run_cap`, `budget`, `held_elsewhere`, `listing`, `lease`,
   `kill_switch`, `carrier_off`, `carrier_paused`, `not_logged_in`, `not_opted_in`, `role_paused`, `other`) and, when
   known, until when; once per change, and a reason of null when
   the role moves again. The last one is read back at startup, so a restart logs nothing twice.
2. **The pages say it.** `derive.waits` gives each role whose last reason stands while a delivery to it is still due.
   Home shows one line per held role, only while something is held: a plain sentence that says what the hold means to
   the person and what they can do, if anything ("builder waits: your Claude plan is near its limit, 2 runs an hour
   until 02:30", in the person's own time; "you paused it; `onloop role resume builder` lets it go on"). Each agent's
   card shows the same line. The carrier's own words are in the tooltip.
3. **A driving budget.** `carrier.budget: drive` sets each role's default to 30 runs an hour and 300 a day (the
   default stays 4 and 24); a role's own `runs_per_hour` or `runs_per_day` still wins. The per-milestone budget comes
   with the roadmap.
4. **The run cap.** `carrier.run_cap: <n>` starts no new run once `n` runs have started since the carrier was last
   started. The role waits with kind `run_cap`; `carrier.cap_reached` is logged once with the runs by role and by
   status, and an alert tells the person that `onloop carrier start` resumes. A run in flight is never cut.
5. **One onloopd per ledger, from the first moment.** onloopd takes an exclusive lock on `onloopd.lock` in the state
   directory before it opens the ledger, and holds it until it exits; the OS drops it with the process, however that
   ends. A second onloopd refuses with exit 2 and names the holder's pid, and `onloop daemon start` leaves a starting
   one alone.
6. **An honest watchdog in onloopd.** Each tick it looks at its own carrier:
   - nothing in the 120 s after onloopd starts, or after a restart;
   - a role with a stated reason is waiting, not stalled, and every role behind a run in flight waits on that run;
   - stalled means the carrier thread ended, or it showed no sign of life (a pass, or a run renewing its lease every
     30 s) for 300 s;
   - an ended thread is restarted after 30 s, then 60, then 120, at most 3 times in 10 minutes; then it escalates to the
     person with an alert and restarts nothing more. A thread alive but stuck is escalated at once, never doubled;
   - a delivery due past the grace period with no run and no stated reason is logged as an unexplained wait, once per
     delivery, with an alert.

### The new event kinds (no schema change), with their OCEL 2.0 event types

| Kind | OCEL 2.0 event type |
|---|---|
| `role.waiting`, `carrier.cap_reached` | `role waiting`, `run cap reached` |
| `watchdog.stalled`, `watchdog.restarted`, `watchdog.escalated`, `watchdog.unexplained_wait` | `carrier stalled`, `carrier restarted`, `watchdog escalated`, `unexplained wait` |

All six have source `carrier`; the watchdog's have actor `watchdog`.

## Consequences

- A person, or the overnight acceptance run's outside judge, can always tell a wait from a stall by reading the ledger.
- The watchdog never restarts onloopd itself. A process that is gone is the scheduled task's to start again, and the
  lock keeps that from doubling up.
- A usage-warning wait still halves the budget for an hour. That is the subscription's signal on a machine shared with
  the person's own sessions, and 0.8.0 shows it rather than overriding it.
