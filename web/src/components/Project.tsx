import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Circle, X } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { projectsApi, type ChecklistStep, type EvidenceCheck, type Milestone, type ProjectModel } from "@/lib/api";
import { href } from "@/lib/route";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/basics";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/tooltip";

// A project's Home (0.8.0, decision 0022): how far from the goal, and what is in the way. Outcome first: one line of
// progress, the few things in the way, then the milestones as the evidence. Colour only for meaning: done, waits on
// you, a check that fails. Everything here is read from what onloop observed; nothing on this card runs a check.

// One bar, one meaning, wherever a project's progress shows (its page, Home's overview): closed, in progress, not
// started. Why a milestone in progress is held (a decision, a failing check) is in its words, not in the bar's colour.
const SEG: Record<Milestone["state"], string> = {
  closed: "bg-done",
  in_flight: "bg-work",
  checking: "bg-work",
  waits_on_you: "bg-work",
  vacuous: "bg-line",
  ready: "bg-line",
  after: "bg-line",
  planned: "bg-line",
};

export function ProgressBar({ states, className }: { states: Milestone["state"][]; className?: string }) {
  if (!states.length) return null;
  return (
    <div className={cn("flex h-2 gap-0.5", className)} role="img" aria-label={`${states.filter((x) => x === "closed").length} of ${states.length} milestones closed`} data-testid="project-bar">
      {states.map((x, i) => (
        <span key={i} className={cn("h-full flex-1 rounded-sm", SEG[x])} data-state={x} />
      ))}
    </div>
  );
}

function stateWords(m: Milestone, driven: boolean | undefined): string {
  switch (m.state) {
    case "closed":
      return "closed on evidence";
    case "in_flight":
      return `with ${m.owner}`;
    case "checking":
      return m.false[0] ? `not yet: ${m.false[0].criterion}` : "being checked";
    case "waits_on_you":
      return "waits on your decision";
    case "vacuous":
      return "its checks pass already: edit them";
    case "ready":
      return driven === false ? "ready when this project is driven" : "next";
    case "after":
      return `after ${m.depends_on.join(", ")}`;
    default:
      return "not started";
  }
}

const STATUS: Record<EvidenceCheck["status"], { word: string; cls: string }> = {
  True: { word: "passes", cls: "text-done" },
  False: { word: "fails", cls: "text-danger" },
  Unknown: { word: "could not run", cls: "text-danger" },
};

/** What a closed milestone produced: its files changed from its send to its close, and the diff on demand (a pull
 * request's "Files changed"). The roles have no shell, so nothing is committed: this is the change itself. */
function Change({ pid, m }: { pid: string; m: Milestone }) {
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["change", pid, m.id], queryFn: () => projectsApi.change(pid, m.id), enabled: open, staleTime: Infinity });
  const files = m.change?.files ?? [];
  if (!m.change) return null;
  return (
    <div className="ml-5 mt-1 text-xs" data-testid="change">
      <span className="text-muted">
        {files.length === 0 ? "no file changed" : `${files.length} file${files.length === 1 ? "" : "s"} changed`}
      </span>
      {files.length > 0 && (
        <>
          {" · "}
          <button type="button" className="underline underline-offset-2 hover:text-fg" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="change-toggle">
            {open ? "Hide the change" : "Show the change"}
          </button>
        </>
      )}
      {open && (
        <div className="mt-2 rounded-md border border-line" data-testid="change-diff">
          <ul className="border-b border-line px-3 py-2">
            {files.map((f) => (
              <li key={f.path} className="font-mono">
                <span className={cn("inline-block w-16 font-sans", f.status === "added" ? "text-done" : f.status === "deleted" ? "text-danger" : "text-muted")}>{f.status}</span> {f.path}
              </li>
            ))}
          </ul>
          {q.isLoading ? (
            <p className="px-3 py-2 text-muted">Reading the change…</p>
          ) : q.data ? (
            <pre className="max-h-[480px] overflow-auto px-3 py-2 font-mono leading-5">
              {q.data.diff.split("\n").map((line, i) => (
                <span key={i} className={cn("block", line.startsWith("+") && !line.startsWith("+++") ? "text-done" : line.startsWith("-") && !line.startsWith("---") ? "text-danger" : line.startsWith("@@") ? "text-muted" : "")}>
                  {line || " "}
                </span>
              ))}
              {q.data.truncated && <span className="block text-muted">… the rest is in the folder</span>}
            </pre>
          ) : (
            <p className="px-3 py-2 text-danger">The change could not be read.</p>
          )}
        </div>
      )}
    </div>
  );
}

/** What "closed on evidence" rests on: each check as onloop last ran it (a CI's checks tab per commit). */
function Evidence({ m }: { m: Milestone }) {
  const ev = m.evidence;
  if (!ev) {
    return (
      <p className="ml-5 mt-2 text-xs text-muted" data-testid="evidence">
        Not checked yet: onloop runs these checks itself once {m.owner ?? "its owner"} hands the milestone over.
        <span className="mt-1 block">{m.exit.map((e) => `${e.kind}: ${e.value}`).join(" · ")}</span>
      </p>
    );
  }
  const when = (ts: string) => new Date(ts).toLocaleString(undefined, { hour12: false, weekday: "short", hour: "2-digit", minute: "2-digit" });
  // a timestamp the server wrote into a message reads as local time words too, never raw ISO
  const local = (text: string) => text.replace(/\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z/g, (iso) => when(iso));
  return (
    <ul className="ml-5 mt-2 space-y-2 rounded-md border border-line p-3 text-xs" data-testid="evidence">
      {ev.as_closed && (
        <li className="text-muted" data-testid="evidence-as-closed">
          As it closed, {when(ev.at)}
          {ev.changed_since && <span data-testid="evidence-changed-since"> · the files have changed since, in later work</span>}
        </li>
      )}
      {ev.checks.map((c, i) => {
        const [kind, ...rest] = c.criterion.split(": ");
        const what = rest.join(": ");
        // a review not given yet is not a failure: it is still to come; a closed milestone's checks passed
        const st = c.reason === "NoApproval" ? { word: "not yet", cls: "text-muted" } : ev.as_closed && c.status === "True" ? { word: "passed", cls: "text-done" } : STATUS[c.status];
        return (
          <li key={i} data-testid="evidence-check" data-status={c.status}>
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className={cn("font-medium", st.cls)}>{st.word}</span>
              <span>{kind === "tests" || kind === "check" ? "runs" : kind === "file" ? "file" : "review by"}</span>
              <code className="font-mono">{what}</code>
              <span className="text-muted">· {when(c.at)}</span>
            </div>
            {kind === "review" ? (
              <div className="text-muted">
                {local(c.message)}
                {c.turn && (
                  <>
                    {" · "}
                    <a href={href("conversation", { role: what })} className="underline underline-offset-2 hover:text-fg">
                      {what}'s turns
                    </a>
                  </>
                )}
              </div>
            ) : (
              c.message && <pre className="mt-0.5 whitespace-pre-wrap break-words font-mono text-muted">{c.message.replace(/ \| /g, "\n")}</pre>
            )}
          </li>
        );
      })}
    </ul>
  );
}

const hours = (h: number) => (h < 1 / 60 ? "under a minute" : h < 1 ? `${Math.round(h * 60)} min` : `${Math.round(h * 10) / 10} h`);
const range = (lo: number, hi: number) => (lo >= 1 ? `${Math.round(lo * 10) / 10}–${hours(hi)}` : `${hours(lo)}–${hours(hi)}`);

export function ProjectCard({ p, named = true }: { p: ProjectModel; named?: boolean }) {
  const ms = p.milestones ?? [];
  const prog = p.progress;
  const way = p.in_the_way ?? [];
  const [openChecks, setOpenChecks] = useState<string | null>(null);
  return (
    <Card data-testid="project-card" data-driven={p.driven ? "1" : "0"}>
      <CardHeader className="flex-col items-start gap-1">
        <div className="flex w-full flex-wrap items-baseline justify-between gap-2">
          {named ? <CardTitle data-testid="project-name">{p.name}</CardTitle> : <CardTitle>Toward its goal</CardTitle>}
          {prog && prog.total > 0 && (
            <span className="text-sm text-muted num" data-testid="project-progress">
              {prog.closed} of {prog.total} milestones closed
              {prog.left_h && prog.closed < prog.total && (
                <span data-testid="project-left">
                  {prog.left_h.basis === "actuals" ? (
                    // learned from what has closed: one figure, and where it comes from
                    <> · about {hours(prog.left_h.expected)} left, from how long {prog.left_h.from.map((a) => `${a.id} took (${hours(a.took_h)})`).join(", ")}</>
                  ) : (
                    <Tooltip content={`The plan's estimate along the longest chain left (${prog.critical.join(" → ")}); it is replaced by what milestones really take once the first closes.`}>
                      <span> · about {range(prog.left_h.low, prog.left_h.high)} left, by the plan</span>
                    </Tooltip>
                  )}
                </span>
              )}
            </span>
          )}
        </div>
        {p.goal ? (
          <p className="text-sm text-muted" data-testid="project-goal">
            Goal: {p.goal}
          </p>
        ) : (
          <p className="text-sm text-muted">No goal yet.</p>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        {p.driven && p.driver && p.driver.state !== "running" && (
          <p className={cn("text-sm", p.driver.state === "given_up" ? "text-danger" : "text-muted")} data-testid="driver-state">
            {p.driver.state === "starting"
              ? "Its driver is starting."
              : p.driver.state === "restarting"
                ? `Its driver stopped; onloop restarts it (${p.driver.restarts} of 3 in 10 minutes).`
                : "Its driver stopped 3 times in 10 minutes and onloop stopped restarting it: stop and start driving it once you have looked at driver.log."}
          </p>
        )}
        {p.problem && <p className="text-sm text-danger" data-testid="project-problem">{p.problem}</p>}
        {p.accepted === false && !p.problem && (
          <a href={href("new", { id: p.id, step: (p.roles ?? []).length ? "goal" : "team" })} className="inline-flex text-sm font-medium underline underline-offset-2" data-testid="continue-setup">
            Continue the setup: {(p.roles ?? []).length ? "the goal and roadmap" : "the team"}
          </a>
        )}
        <ProgressBar states={ms.map((m) => m.state)} />
        {way.length > 0 && (
          <div data-testid="in-the-way">
            <p className="mb-1 text-xs font-medium text-muted">In the way</p>
            <ul className="space-y-1">
              {way.slice(0, 3).map((w, i) => (
                <li key={i} className="text-sm" data-testid="in-the-way-item" data-kind={w.kind}>
                  {w.kind === "decision" ? (
                    <a href={href("decisions")} className="hover:underline">
                      <span className="font-medium">{w.milestone} waits on you:</span> <span className="text-muted">{w.title ?? "a decision"}</span>
                    </a>
                  ) : (
                    <span className={cn(w.kind === "vacuous" && "text-danger")}>{w.title}</span>
                  )}
                </li>
              ))}
            </ul>
            {way.length > 3 && <p className="mt-1 text-xs text-muted">and {way.length - 3} more</p>}
          </div>
        )}
        {ms.length > 0 ? (
          <ol className="divide-y divide-line" data-testid="milestones">
            {ms.map((m) => (
              <li key={m.id} className="py-2" data-testid="milestone" data-state={m.state}>
                <div className="flex items-start gap-3">
                  <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", SEG[m.state])} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm">
                      <span className="text-muted num">{m.id}</span> {m.title}
                    </span>
                    <span className={cn("block text-xs", m.state === "waits_on_you" ? "font-medium text-state-human" : m.state === "vacuous" ? "text-danger" : "text-muted")}>
                      {stateWords(m, p.driven)}
                      {m.owner && m.state !== "in_flight" && m.state !== "closed" ? ` · ${m.owner}` : ""}
                    </span>
                    {m.now && (
                      // what its owner is doing on it right now (CI's live step line), to the role's own page
                      <a href={href("team", {}, [m.now.role])} className="block text-xs text-work hover:underline" data-testid="milestone-now">
                        {m.now.words} · {m.now.age_s < 60 ? "just now" : `${Math.round(m.now.age_s / 60)} min ago`}
                      </a>
                    )}
                  </span>
                  {/* it looks like a link, so it is one: it opens the evidence (each check as onloop last ran it) */}
                  <button
                    type="button"
                    className="shrink-0 text-xs text-muted underline decoration-dotted underline-offset-2 hover:text-fg"
                    aria-expanded={openChecks === m.id}
                    onClick={() => setOpenChecks(openChecks === m.id ? null : m.id)}
                    data-testid="checks-toggle"
                  >
                    {m.exit.length} check{m.exit.length === 1 ? "" : "s"}
                  </button>
                </div>
                {m.state === "closed" && <Change pid={p.id} m={m} />}
                {openChecks === m.id && <Evidence m={m} />}
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-sm text-muted">No roadmap yet.</p>
        )}
      </CardContent>
    </Card>
  );
}

const HIDE = (id: string) => `onloop.checklist.hidden.${id}`;

function hidden(id: string): boolean {
  try {
    return localStorage.getItem(HIDE(id)) === "1";
  } catch {
    return false;
  }
}

/** The first-project checklist: five steps, each done only by a real event in the ledger, never a tick box. */
export function Checklist({ id, steps }: { id: string; steps: ChecklistStep[] }) {
  const [gone, setGone] = useState(() => hidden(id));
  const [open, setOpen] = useState<string | null>(null);
  const done = steps.filter((s) => s.done_at).length;
  if (gone || done === steps.length) return null;
  const hide = () => {
    try {
      localStorage.setItem(HIDE(id), "1");
    } catch {
      /* a convenience: without storage it hides for this visit */
    }
    setGone(true);
  };
  return (
    <Card data-testid="checklist">
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle>
          Your first project <span className="ml-1 text-sm font-normal text-muted num">{done} of {steps.length}</span>
        </CardTitle>
        <Button variant="ghost" size="icon" onClick={hide} aria-label="Hide the checklist for this project" data-testid="checklist-hide">
          <X className="size-4" aria-hidden />
        </Button>
      </CardHeader>
      <CardContent>
        <ol className="space-y-1">
          {steps.map((s) => {
            const expanded = open ? open === s.key : s.next;
            return (
              <li key={s.key} data-testid="checklist-step" data-done={s.done_at ? "1" : "0"} data-next={s.next ? "1" : "0"}>
                <button type="button" onClick={() => setOpen(expanded ? "" : s.key)} className="flex w-full items-center gap-2 rounded-md px-1 py-1 text-left text-sm hover:bg-hover" aria-expanded={expanded}>
                  {s.done_at ? <Check className="size-4 shrink-0 text-done" aria-label="done" /> : <Circle className="size-4 shrink-0 text-muted" aria-label="not yet" />}
                  <span className={cn("flex-1", s.done_at ? "text-muted" : s.next && "font-medium")}>{s.title}</span>
                  {expanded ? <ChevronDown className="size-3.5 text-muted" aria-hidden /> : <ChevronRight className="size-3.5 text-muted" aria-hidden />}
                </button>
                {expanded && (
                  <dl className="ml-7 mt-1 space-y-1 pb-2 text-sm" data-testid="checklist-detail">
                    <div>
                      <dt className="inline font-medium">Do: </dt>
                      <dd className="inline text-muted">{s.do}</dd>
                    </div>
                    <div>
                      <dt className="inline font-medium">You will see: </dt>
                      <dd className="inline text-muted">{s.see}</dd>
                    </div>
                    <div>
                      <dt className="inline font-medium">Alone: </dt>
                      <dd className="inline text-muted">{s.alone}</dd>
                    </div>
                  </dl>
                )}
              </li>
            );
          })}
        </ol>
      </CardContent>
    </Card>
  );
}
