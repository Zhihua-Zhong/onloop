# onloop

**Visual orchestration for teams of AI coding agents. A project that drives itself, with you on the loop.**

[![Release](https://img.shields.io/github/v/release/Zhihua-Zhong/onloop?include_prereleases&sort=semver)](https://github.com/Zhihua-Zhong/onloop/releases)
[![Licence](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)
[![CI](https://github.com/Zhihua-Zhong/onloop/actions/workflows/ci.yml/badge.svg)](https://github.com/Zhihua-Zhong/onloop/actions/workflows/ci.yml)

English · [简体中文](README.zh-CN.md) <!-- scan:allow: the link to the Simplified-Chinese README -->

![How onloop works: you set the goal and decide once; onloop's control plane plans, hands out work, verifies it and watches; the agents (Claude Code) work under rules on every turn; one event ledger records it all](docs/img/architecture.png)

<sub>The whole design. The roadmap, the evidence gate, the shared budget, several projects at once and the watchdog's
restarts are in 0.8, in testing. Everything else in the picture ships in 0.7.1; the list [below](#what-you-get-today-v071) says which is
which.</sub>

## The problem

An AI coding agent can't supervise itself. Leave a few of them running over a weekend and you come back to one
waiting on a question nobody saw, one that stopped without saying why, and one that "finished" work nothing checked.
Watching every step yourself defeats the point; not watching at all is how the weekend is lost.

onloop sits between you and the agents. It keeps the work moving, checks what comes back, and brings you only what
needs a person, once, with the facts to decide it.

## How it works

1. **Goal.** You say what you want, in one sentence.
2. **Plan.** It becomes a roadmap of milestones, each with a finish line onloop can check. You edit it, then accept.
3. **Dispatch.** onloop hands each task to the agent that owns it, when what it needs is done.
4. **Report.** Each agent ends every turn by saying what happened: done, blocked, handed off, or waiting on you.
5. **Verify.** "Done" counts only on evidence: tests and checks onloop runs itself, and a reviewer's sign-off.
6. **Ask once.** A question for you arrives once per topic, says what it unblocks, and carries a suggested answer.
7. **Watch.** onloop notices an agent that stopped, went quiet, or left a turn unreported.

Steps 1 and 2, and verifying a milestone on evidence, are in 0.8 (in testing); the rest ships in 0.7.1. Either way you
see the outcome first: is it going well, what needs you, what came out.

![onloop's Home over generic demo data: a brief of the week, three numbers against the week before, the decisions waiting on you with one-click answers, what is unusual, and every agent's state](docs/img/home.png)

## What you get today (v0.7.1)

- **Home, Decisions, Agents and Timeline**: the page above, served by onloopd on your own machine. History, Replay,
  the Map, Audit and the rest are one click down, under Details ([docs/ui.md](docs/ui.md)).
- **Ask once** (step 6): every question your agents put to you, one decision per subject however often it was asked,
  with the answers the agent offered. You answer in one click and can undo it; the agent gets the answer at its next
  prompt.
- **A written brief**: a short summary of the week written by Claude on your own subscription. Every number in it is
  checked against the computed figures, and a text that fails the check is not shown. You can turn it off.
- **Report and watch** (steps 4 and 7): onloopd records every turn, hand-off and scheduled job, and flags a turn
  without an outcome line, a wait nobody will end, and a job that failed or did not run.
- **Dispatch, when you switch it on** (step 3): the session carrier delivers messages into the agents' Claude Code
  sessions, each with only the tools you give it, and has a kill switch. It is off by default
  ([docs/carrier.md](docs/carrier.md)).
- **Replay**: who did what, how long it took and what it cost, from Claude Code's own telemetry
  ([docs/replay.md](docs/replay.md)).
- **Verify on GitHub** (step 5, for pull requests): a merge gate bound to the exact head commit, an audit of every
  merge, CODEOWNERS generated from a policy, and agents acting as GitHub Apps, never as you
  ([docs/governance.md](docs/governance.md)).
- **One event ledger**: every turn, hand-off, wait and decision in one record on your disk.

## Coming in 0.8 (in testing)

- **Goal and Plan** (steps 1 and 2): a goal in one sentence becomes a proposed roadmap you edit and accept, with a
  team of roles, including roles you define.
- **A project that drives itself**: onloop picks the next ready milestone and hands it to its owner.
- **The evidence gate** (step 5 for milestones): a milestone closes only on checks onloop runs itself, with each
  change kept as a snapshot; a later change that breaks it reopens it.
- **Several projects at once**, each isolated from the others, with one shared budget that slows down near your plan's
  limit.
- **A watchdog that restarts** a stopped agent runner, waiting longer each time, and tells you after a few tries;
  every wait says why.

0.8 is in testing. It is not released, and what it ships may differ from this list.

## Quickstart (v0.7.1)

You need Python 3.11 or later. To run agents, you also need [Claude Code](https://github.com/anthropics/claude-code)
signed in to your own subscription; onloop never uses an API key.

Install the release's wheel, which carries the UI (there is no PyPI release yet):

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install "onloop @ https://github.com/Zhihua-Zhong/onloop/releases/download/v0.7.1/onloop-0.7.1-py3-none-any.whl"
onloop --version              # onloop 0.7.1
```

Start onloopd in a folder for your team, and open the page:

```bash
mkdir my-team && cd my-team
onloop daemon run             # serves http://localhost:8790 on the loopback address only; Ctrl+C stops it
```

Open <http://localhost:8790>. Home is empty and says how to fill it. From a second terminal in the same folder, ask
yourself a question the way an agent would:

```bash
onloop ask --from builder --title "Pick the cache store" --effect "choose the cache store, so the import can start" --goal none
```

It appears on Home and under Decisions at once. Then open a Claude Code session for a role, which onloopd records:

```bash
onloop open builder           # add --dry-run to see the command and its settings first
```

Next steps: let onloop deliver messages into the sessions ([docs/carrier.md](docs/carrier.md)), and put a GitHub
repository under the gate and the audit ([docs/governance.md](docs/governance.md)). The written brief runs
`claude -p` on your subscription; `ONLOOP_SMART=off` shows the figures only.

## Status and roadmap

onloop is alpha. 0.7.1 is the latest release ([CHANGELOG.md](CHANGELOG.md)); 0.8 is in testing.

- **0.3 to 0.6** built the base: the policy, gate and audit; onloopd and its ledger; the session carrier; the person's
  decisions; the Map and Replay.
- **0.7** made the page answer a person's questions first: Home, Decisions, Agents, Timeline and the written brief.
- **0.8, in testing:** a project driven to a goal, verified on evidence, several at a time.
- **Later:** a batching merge queue, and a release on PyPI.

## Documentation

- [docs/index.md](docs/index.md): table of contents
- [docs/ui.md](docs/ui.md): the page onloopd serves, view by view
- [docs/carrier.md](docs/carrier.md): how onloop delivers work into the agents' sessions
- [docs/governance.md](docs/governance.md): the gate, the audit, CODEOWNERS and agent identity on GitHub
- [docs/concepts.md](docs/concepts.md): how the pieces fit
- [docs/configuration.md](docs/configuration.md): every file and command
- [docs/security-model.md](docs/security-model.md): what is trusted, and what is not protected
- [docs/faq.md](docs/faq.md)
- [docs/decisions/](docs/decisions/): the decision records

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Security reports: [SECURITY.md](SECURITY.md).
Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
