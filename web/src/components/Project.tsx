import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Circle, X } from "lucide-react";
import type { ChecklistStep, Milestone, ProjectModel } from "@/lib/api";
import { href } from "@/lib/route";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/basics";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/tooltip";

// A project's Home (0.8.0, decision 0022): how far from the goal, and what is in the way. Outcome first: one line of
// progress, the few things in the way, then the milestones as the evidence. Colour only for meaning: done, waits on
// you, a check that fails. Everything here is read from what onloop observed; nothing on this card runs a check.

const SEG: Record<Milestone["state"], string> = {
  closed: "bg-done",
  in_flight: "bg-work",
  checking: "bg-work/50",
  waits_on_you: "bg-wait",
  vacuous: "bg-danger/70",
  ready: "bg-line",
  after: "bg-line",
  planned: "bg-line",
};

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

const hours = (h: number) => (h < 1 ? `${Math.round(h * 60)} min` : `${Math.round(h * 10) / 10} h`);
const range = (lo: number, hi: number) => (lo >= 1 ? `${Math.round(lo * 10) / 10}–${hours(hi)}` : `${hours(lo)}–${hours(hi)}`);

export function ProjectCard({ p, onStart, full }: { p: ProjectModel; onStart?: () => void; full?: boolean }) {
  const ms = p.milestones ?? [];
  const prog = p.progress;
  const way = p.in_the_way ?? [];
  return (
    <Card data-testid="project-card" data-driven={p.driven ? "1" : "0"}>
      <CardHeader className="flex-col items-start gap-1">
        <div className="flex w-full flex-wrap items-baseline justify-between gap-2">
          <CardTitle data-testid="project-name">{p.name}</CardTitle>
          {prog && prog.total > 0 && (
            <span className="text-sm text-muted num" data-testid="project-progress">
              {prog.closed} of {prog.total} milestones closed
              {prog.left_h && prog.closed < prog.total && (
                <Tooltip content={`Expected ${hours(prog.left_h.expected)} of agent work along the longest chain left (${prog.critical.join(" → ")}); the range is two standard deviations either way.`}>
                  <span> · about {range(prog.left_h.low, prog.left_h.high)} left</span>
                </Tooltip>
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
        {p.driven === false && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-hover/40 px-3 py-2 text-sm" data-testid="not-driven">
            <span>Not driven: its work waits until you start driving it.</span>
            {onStart && !full && (
              <Button size="sm" variant="outline" onClick={onStart} data-testid="start-driving">
                Start driving
              </Button>
            )}
            {onStart && full && <span className="text-muted">3 projects are driven already: stop one first.</span>}
          </div>
        )}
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
        {ms.length > 0 && (
          <div className="flex h-2 gap-0.5" aria-hidden data-testid="project-bar">
            {ms.map((m) => (
              <span key={m.id} className={cn("h-full flex-1 rounded-sm", SEG[m.state])} />
            ))}
          </div>
        )}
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
              <li key={m.id} className="flex items-start gap-3 py-2" data-testid="milestone" data-state={m.state}>
                <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", SEG[m.state])} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block text-sm">
                    <span className="text-muted num">{m.id}</span> {m.title}
                  </span>
                  <span className={cn("block text-xs", m.state === "waits_on_you" ? "font-medium text-state-human" : m.state === "vacuous" ? "text-danger" : "text-muted")}>
                    {stateWords(m, p.driven)}
                    {m.owner && m.state !== "in_flight" && m.state !== "closed" ? ` · ${m.owner}` : ""}
                  </span>
                </span>
                <Tooltip content={m.exit.map((e) => `${e.kind}: ${e.value}`).join("\n")}>
                  <span className="shrink-0 text-xs text-muted underline decoration-dotted underline-offset-2">{m.exit.length} check{m.exit.length === 1 ? "" : "s"}</span>
                </Tooltip>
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
