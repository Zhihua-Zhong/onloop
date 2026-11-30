import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lookAt, projectsApi, type OverviewModel, type OverviewRow } from "@/lib/api";
import { duration } from "@/lib/format";
import { href } from "@/lib/route";
import { cn } from "@/lib/utils";
import { heldText } from "@/components/Held";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/basics";

// Several driven projects in one place (0.8.0, decision 0022): "how is each moving, and what needs me?". One row per
// driven project (its progress toward its goal, what holds it), then the decisions from every project in one order,
// then the plan: the global budget, and the person's own seven-day figure when the plan reported one. Shown on a hub
// only, and only while at least one project is driven; the looked-at project's own Home follows below it.

function Row({ r, onOpen }: { r: OverviewRow; onOpen: (id: string) => void }) {
  const prog = r.progress;
  const held = r.held ?? [];
  const driver = r.driver?.state;
  return (
    <li className="py-3" data-testid="overview-row">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <a href={href("project", {}, [r.id])} className="font-medium hover:underline">
          {r.name}
        </a>
        <span className="text-sm text-muted num">
          {prog && prog.total > 0 ? `${prog.closed} of ${prog.total} milestones closed` : r.accepted === false ? "being set up" : "no roadmap yet"}
        </span>
      </div>
      {r.goal && <p className="truncate text-sm text-muted">{r.goal}</p>}
      {prog && prog.total > 0 && (
        <div className="mt-1.5 flex h-1.5 gap-0.5" aria-hidden>
          {Array.from({ length: prog.total }, (_, i) => (
            <span key={i} className={cn("h-full flex-1 rounded-sm", i < prog.closed ? "bg-done" : "bg-line")} />
          ))}
        </div>
      )}
      <ul className="mt-1.5 space-y-0.5 text-sm">
        {driver && driver !== "running" && (
          <li className={cn(driver === "given_up" ? "text-danger" : "text-muted")} data-testid="overview-driver">
            {driver === "starting" ? "its driver is starting" : driver === "restarting" ? "its driver stopped; onloop restarts it" : "its driver stopped 3 times; onloop stopped restarting it"}
          </li>
        )}
        {held.slice(0, 2).map((h) => (
          <li key={h.role} className="text-muted" data-testid="overview-held">
            <span className="text-fg">{h.role} waits:</span> {heldText(h)}
          </li>
        ))}
        {(r.in_the_way ?? []).slice(0, 1).map((w, i) => (
          <li key={i} className={cn(w.kind === "decision" ? "font-medium text-state-human" : "text-muted")}>
            {w.kind === "decision" ? `${w.milestone} waits on you: ${w.title ?? "a decision"}` : w.title}
          </li>
        ))}
      </ul>
      <button type="button" className="mt-1 text-xs text-muted underline underline-offset-2 hover:text-fg" onClick={() => onOpen(r.id)} data-testid="overview-open">
        Open its pages
      </button>
    </li>
  );
}

export function Overview() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["overview"], queryFn: projectsApi.overview, refetchInterval: 30_000 });
  const o: OverviewModel | undefined = q.data;
  if (!o || o.fixed || o.projects.length === 0) return null;
  const open = (id: string) => {
    lookAt(id);
    void qc.invalidateQueries();
  };
  const b = o.budget;
  return (
    <Card data-testid="overview">
      <CardHeader className="flex-col items-start gap-1">
        <CardTitle>Your projects</CardTitle>
        <p className="text-sm text-muted" data-testid="overview-budget">
          {o.projects.length} driven
          {b ? ` · ${b.this_hour} of ${b.allowed_per_hour} runs this hour across them` : ""}
          {b?.throttled_until ? " · halved while the plan's usage warning stands" : ""}
        </p>
        {o.plan_line && (
          <p className="text-sm font-medium" data-testid="plan-line">
            {o.plan_line}
          </p>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        <ul className="divide-y divide-line">{o.projects.map((r) => <Row key={r.id} r={r} onOpen={open} />)}</ul>
        {o.decisions.length > 0 && (
          <div data-testid="overview-decisions">
            <p className="mb-1 text-xs font-medium text-muted">
              Waiting on you, across your projects ({o.decisions_total})
            </p>
            <ol className="space-y-1">
              {o.decisions.slice(0, 5).map((d) => (
                <li key={`${d.project}:${d.id}`} className="flex items-baseline justify-between gap-3 text-sm" data-testid="overview-decision">
                  <button
                    type="button"
                    className="min-w-0 truncate text-left hover:underline"
                    onClick={() => {
                      lookAt(d.project);
                      void qc.invalidateQueries();
                      window.location.hash = href("decisions");
                    }}
                  >
                    <span className="text-muted">{d.project_name}:</span> {d.title ?? "a decision"}
                  </button>
                  {d.age_s != null && <span className="shrink-0 text-xs text-muted num">{duration(d.age_s)}</span>}
                </li>
              ))}
            </ol>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
