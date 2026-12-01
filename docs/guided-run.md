# The guided run

A first run of onloop on a small demo project, on this computer, start to finish. Plan on about 20 minutes and
8 to 10 Claude runs on your subscription. What counts as done: Home's checklist reads **5 of 5**, so the first
milestone closed on evidence onloop checked itself.

## 1. Install and start onloop

You need Python 3.11 or later, and Claude Code signed in to your own subscription. Open a terminal (PowerShell on
Windows) and install onloop from the release's wheel, in a virtual environment of its own:

```powershell
python -m venv onloop-venv
onloop-venv\Scripts\activate          # macOS or Linux: . onloop-venv/bin/activate
pip install "onloop @ https://github.com/Zhihua-Zhong/onloop/releases/download/v0.8.0/onloop-0.8.0-py3-none-any.whl"
```

Put a cap on the runs, so the run cannot spend more than you mean it to:

```powershell
onloop budget --run-cap 12
```

Start onloop:

```powershell
onloop daemon start
```

It answers `onloopd started as pid …` and the path of its log. No window opens.

If onloop stops unexpectedly, it starts itself again after 30 seconds (then 60, then 120). After 4 stops in 10
minutes it stays stopped and says why at the end of that log; start it again with the same command. It does not start
by itself when you sign in.

To keep this run apart from another onloop on the same computer, set `ONLOOP_REGISTRY` to a project list of its own
(for example `$env:ONLOOP_REGISTRY = "$HOME\onloop-guided\projects.json"`) and pass `--port` with a free port; use
that port in the address below.

## 2. Make the project

1. Open **http://localhost:8790** in your browser. Home shows **Start your first project**.
2. Click **New project**.
3. **Where is the project?** Click **Start from the demo template**. In **Folder**, type a folder that does not
   exist yet, for example `onloop-guided\demo-todo` in your home folder. Leave **Name** as *demo to-do*. Click **Create the project**.
4. **Who works on it?** Keep **builder** and **reviewer** ticked. Click **Create the team**. Wait until both
   lines say *session ready* (about a minute), then click **Next: the goal**.
5. **What is the goal?** Type the demo's goal in the box: *add tasks with due dates, list the overdue ones, and
   export the list to JSON, with tests*. Click **Propose a roadmap**. Claude proposes three to five milestones.
   This takes one run.
6. Look at each milestone's checks. The last one should be **review**, with **reviewer** beside it. If a
   milestone has none, click **+ a check** under it: that adds this one. Remove a check you don't want with its
   bin icon.
7. Click **Accept the roadmap**. The project's page opens.

## 3. Start it

1. On the project's page, click **Start driving**. Then click **Start driving** again in the box that asks.
2. The page now says the project is driven. Click **Home**.

Nothing more is asked of you from here.

## 4. Watch it

On Home, **Your first project** ticks off as it goes:

| You see | What happened |
| --- | --- |
| **Agents now**: *builder · working* | onloop sent milestone m1 to the builder (within a minute) |
| **See the first hand-off** ticked | the builder finished and handed its change to the reviewer |
| **The first milestone closes on evidence** ticked | the tests passed when onloop ran them itself, and the reviewer approved |

The first milestone usually closes 2 to 5 minutes after Start driving. The others follow the same way, as far as
the run cap allows.

**Your projects** shows the runs used this hour and, after the first run, *Your Claude plan: N% of this week's
limit used*. Once that figure is high, Claude flags it, and onloop halves its runs an hour for every project.
Work then goes on more slowly. Nothing is wrong.

## 5. If something looks wrong

- **Nothing starts after two minutes.** Open the project's page. The line under its name says what it waits on,
  in a sentence (for example *the carrier is not started*, or *the plan's budget is used for this hour*).
- **A milestone keeps going back to the builder.** After three sends that don't close it, onloop stops sending it
  and waits for you. The project's page lists the checks that still fail.
- **You want it to stop now.** Click **Stop driving** on the project's page. onloop sends nothing more, and the
  page shows the project as not driven.
- **The page does not answer.** onloop stopped: the last lines of its log say why. Start it again with the
  command in step 1.

## 6. Finish

Click **Stop driving** on the project's page, then stop onloop:

```powershell
onloop daemon stop
```

The demo folder and its `.onloop` ledger stay where you made them. Each change the roles made is in the folder's
git history.
