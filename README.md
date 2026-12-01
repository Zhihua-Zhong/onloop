# onloop

**Visual orchestration for teams of AI coding agents. A project that drives itself, with you on the loop.**

[![Release](https://img.shields.io/github/v/release/Zhihua-Zhong/onloop?include_prereleases&sort=semver)](https://github.com/Zhihua-Zhong/onloop/releases)
[![Licence](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)
[![CI](https://github.com/Zhihua-Zhong/onloop/actions/workflows/ci.yml/badge.svg)](https://github.com/Zhihua-Zhong/onloop/actions/workflows/ci.yml)

![How onloop works: you set the goal and decide once; onloop's control plane plans, hands out work, verifies it and watches; the agents (Claude Code) work under rules on every turn; one event ledger records it all](docs/img/architecture.png)

<sub>How onloop works. Everything in this picture ships in 0.8.0. What does not, such as email notifications, is
listed under [Not in 0.8.0](#not-in-080).</sub>

## The problem

An AI coding agent can't supervise itself. Leave a few of them running over a weekend and you come back to one
waiting on a question nobody saw, one that stopped without saying why, and one that "finished" work nothing checked.
Watching every step yourself defeats the point; not watching at all is how the weekend is lost.

onloop sits between you and the agents. It keeps the work moving, checks what comes back, and brings you only what
needs a person, once, with the facts to decide it.

## How it works

1. **Goal.** You say what you want, in one sentence, in your own language.
2. **Plan.** onloop proposes a roadmap of milestones, each with a finish line it can check. You edit it, then accept.
3. **Dispatch.** onloop hands each milestone to the agent that owns it, as soon as what it needs is done.
4. **Report.** Each agent ends every turn by saying what happened: done, blocked, handed off, or waiting on you.
5. **Verify.** A milestone closes only on evidence: tests and checks onloop runs itself, and a reviewer's sign-off.
6. **Ask once.** A question for you arrives once per topic, says what it unblocks, and carries a suggested answer.
7. **Watch.** onloop notices an agent that stopped or went quiet, starts it again, and says why whenever work waits.

You see the outcome first: is it going well, what needs you, what came out.

![onloop's Home over generic demo data: your projects and how far each is from its goal, then the looked-at project's week: a brief, the decisions waiting on you, and every agent's state](docs/img/home.png)

## What you get in 0.8.0

- **Projects that drive themselves**: a wizard to start one (from the demo template or a folder of your own), a team
  of roles (builder, reviewer, tester, writer, or roles you write yourself), a goal, and a roadmap you accept. Then
  Start driving.
- **Evidence, not claims**: a milestone closes only when the checks onloop runs itself pass. Each change is kept as a
  snapshot, and a later change that breaks a closed milestone reopens it.
- **A page per project**: how far from the goal, what the agent is doing now, a time left learned from how long
  milestones really took, and what each milestone produced.
- **Several projects at once**, each isolated from the others, with one budget they share: runs an hour and a day, a
  run cap, and a slower pace near your Claude plan's limit.
- **Decisions, once**: every question your agents put to you, one per subject, with the answers they offered. You
  answer in one click and can undo it; the agent gets the answer at its next prompt.
- **A written brief** of the week, by Claude on your own subscription, with every number checked against the computed
  figures. You can turn it off.
- **It keeps itself running**: onloop starts itself again after a crash, restarts a stopped agent runner a few times
  before it tells you, and opens no window, ever.
- **Replay and the Timeline**: who did what, how long it took and what it cost, from Claude Code's own telemetry.
- **For GitHub pull requests**: a merge gate bound to the exact head commit, an audit of every merge, and agents
  acting as GitHub Apps, never as you ([docs/governance.md](docs/governance.md)).

![A project's page over generic demo data: three milestones toward the goal, the first closed on evidence with its change, the second with the builder now, and a time left from how long the first took](docs/img/project.png)

## Not in 0.8.0

- **Email, chat or phone notifications.** What needs you shows on Home and under the bell. Email is built but off,
  until how onloop sends mail is decided.
- **A release on PyPI.** Install the wheel from the release page, as below.
- **Agents other than Claude Code.**

## Get started

You need Python 3.11 or later, and [Claude Code](https://github.com/anthropics/claude-code) signed in to your own
subscription; onloop never uses an API key.

Install the release's wheel, which carries the page:

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install "onloop @ https://github.com/Zhihua-Zhong/onloop/releases/download/v0.8.0/onloop-0.8.0-py3-none-any.whl"
onloop --version              # onloop 0.8.0
```

Start onloop, and open the page:

```bash
onloop daemon start           # runs in the background, on http://localhost:8790, loopback only; no window opens
```

Open <http://localhost:8790>. Home says **Start your first project**:

1. Click **New project**, choose **Start from the demo template**, type a new folder, and click **Create the project**.
2. Keep **builder** and **reviewer**, and click **Create the team**. Each role gets a Claude Code session of its own:
   this is where your subscription is first used.
3. Type the goal, and click **Propose a roadmap**: one more run. Check the milestones, then **Accept the roadmap**.
4. On the project's page, click **Start driving**. The first milestone usually closes within minutes.

[The guided run](docs/guided-run.md) walks the same steps in more detail, with what you should see at each one.
To cap how many runs it may spend, run `onloop budget --run-cap 12` first. `onloop daemon stop` stops onloop.

## Status and roadmap

onloop is alpha. 0.8.0 is the latest release ([CHANGELOG.md](CHANGELOG.md)).

- **0.3 to 0.6** built the base: the policy, gate and audit; onloopd and its ledger; the session carrier; the person's
  decisions; the Map and Replay.
- **0.7** made the page answer a person's questions first: Home, Decisions, Agents, Timeline and the written brief.
- **0.8** lets a project drive itself to a goal, verified on evidence, several at a time.
- **Next:** notifications outside the page, a budget that paces your plan across the week, and a release on PyPI.

## Documentation

- [docs/guided-run.md](docs/guided-run.md): a first project, start to finish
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
