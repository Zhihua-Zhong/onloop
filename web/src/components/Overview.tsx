import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lookAt, projectsApi, type OverviewModel, type OverviewRow } from "@/lib/api";
import { useLookedAtId } from "@/lib/looking";
import { duration } from "@/lib/format";
import { href } from "@/lib/route";
import { cn } from "@/lib/utils";
import { heldText } from "@/components/Held";
import { ProgressBar } from "@/components/Project";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/basics";
import { RaiseCap, capReached } from "@/components/RaiseCap";

// Several driven projects in one place (0.8.0, decision 0022): "is each project moving, and what needs me?". One row
// per driven project, the one waiting longest on the person first: its progress (the same bar as its page), what holds
// it, and how many decisions wait on the person there, counted (they are listed once, on that project's pages). Then
// the plan: the global budget, and the person's own seven-day figure when the plan reported one. On a hub only, while
// at least one project is driven.

function Row({ r, looking, onOpen }: { r: OverviewRow; looking: boolean; onOpen: (id: string, to: string) => void }) {
  const prog = r.progress;
  const held = r.held ?? [];
  const driver = r.driver?.state;
  return (
    <li className="py-3" data-testid="overview-row" data-looking={looking ? "1" : "0"}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <a href={href("project", {}, [r.id])} className="font-medium hover:underline">
          {r.name}
        </a>
        <span className="text-sm text-muted num">{prog && prog.total > 0 ? `${prog.closed} of ${prog.total} milestones closed` : "no roadmap yet"}</span>
      </div>
      {r.goal && <p className="truncate text-sm text-muted">{r.goal}</p>}
      <ProgressBar states={r.states} className="mt-1.5 h-1.5" />
      <ul className="mt-1.5 space-y-0.5 text-sm">
        {r.waiting_on_you > 0 && looking && (
          <li>
            {/* this project's week follows on Home, its brief and its decisions with it: said there, not twice */}
            <button
              type="button"
              className="text-muted underline underline-offset-2 hover:text-fg"
              onClick={() => document.getElementById("week")?.scrollIntoView({ block: "start", behavior: "smooth" })}
              data-testid="overview-below"
            >
              {r.waiting_on_you} wait{r.waiting_on_you === 1 ? "s" : ""} on you · see below
            </button>
          </li>
        )}
        {r.waiting_on_you > 0 && !looking && (
          <li>
            <button type="button" className="font-medium text-state-human hover:underline" onClick={() => onOpen(r.id, href("decisions"))} data-testid="overview-waiting">
              {r.waiting_on_you === 1 ? "1 decision waits on you" : `${r.waiting_on_you} decisions wait on you`}
              {r.oldest_s != null ? `, the oldest for ${duration(r.oldest_s)}` : ""}
            </button>
          </li>
        )}
        {driver && driver !== "running" && (
          <li className={cn(driver === "given_up" ? "text-danger" : "text-muted")} data-testid="overview-driver">
            {driver === "starting" ? "its driver is starting" : driver === "restarting" ? "its driver stopped; onloop restarts it" : "its driver stopped 3 times; onloop stopped restarting it"}
          </li>
        )}
        {looking && held.length > 0 && (
          <li>
            {/* the looked-at project's held roles are said on Home below, each with its reason: counted here */}
            <button
              type="button"
              className="text-muted underline underline-offset-2 hover:text-fg"
              onClick={() => document.getElementById("week")?.scrollIntoView({ block: "start", behavior: "smooth" })}
              data-testid="overview-held-below"
            >
              {held.length === 1 ? "1 role waits" : `${held.length} roles wait`} · see below
            </button>
          </li>
        )}
        {!looking && held.slice(0, 2).map((h) => (
          <li key={h.role} className="text-muted" data-testid="overview-held">
            <span className="text-fg">{h.role} waits:</span> {heldText(h)}
          </li>
        ))}
        {r.waiting_on_you === 0 && !held.length && (!driver || driver === "running") && (
          <li className="text-muted">nothing waits on you here</li>
        )}
      </ul>
    </li>
  );
}

export function useOverview() {
  return useQuery({ queryKey: ["overview"], queryFn: projectsApi.overview, refetchInterval: 30_000 });
}

export function Overview() {
  const qc = useQueryClient();
  const q = useOverview();
  const chosen = useLookedAtId();
  const o: OverviewModel | undefined = q.data;
  if (!o || o.fixed || o.projects.length === 0) return null;
  const open = (id: string, to: string) => {
    lookAt(id);
    void qc.invalidateQueries();
    window.location.hash = to;
  };
  const b = o.budget;
  const looking = chosen ?? o.projects[0]?.id;
  return (
    <Card data-testid="overview">
      <CardHeader className="flex-col items-start gap-1">
        <CardTitle>Your projects</CardTitle>
        <p className="text-sm text-muted" data-testid="overview-budget">
          {o.projects.length} driven
          {b ? ` · ${b.this_hour} of ${b.allowed_per_hour} runs this hour across them` : ""}
          {b?.throttled_until ? " · halved while the plan's usage warning stands" : ""}
        </p>
        {b && capReached(b) && (
          <div className="flex flex-wrap items-center gap-2 text-sm" data-testid="cap-reached">
            <span>
              The run cap is reached: {b.cap_used} of {b.run_cap} runs. Nothing new starts until you raise it.
            </span>
            <RaiseCap b={b} planLine={o.plan_line} />
          </div>
        )}
        {o.plan_line && (
          <p className="text-sm font-medium" data-testid="plan-line">
            {o.plan_line}
          </p>
        )}
      </CardHeader>
      <CardContent>
        <ul className="divide-y divide-line">
          {o.projects.map((r) => (
            <Row key={r.id} r={r} looking={r.id === looking} onOpen={open} />
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
