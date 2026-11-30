import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lookAt, lookedAt, projectPost, projectsApi, type ProjectModel } from "@/lib/api";
import { href } from "@/lib/route";
import { cn } from "@/lib/utils";
import { Problem } from "@/components/kit";
import { Checklist, ProjectCard } from "@/components/Project";
import { HeldBack } from "@/components/Held";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/basics";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

// A project's page by its id (decision 0022): `#/project/<id>`. Looking is read-only. Starting or stopping driving it
// is one confirm away, and nothing else changes what is driven. Several projects are driven at once, each by its own
// driver under the hub onloopd, so starting one never stops another; the limit is the registry's (3 in 0.8.0).

export function useDriving() {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const act = async (id: string, start: boolean) => {
    setError(null);
    try {
      await projectPost(start ? "start" : "stop", { id });
      await qc.invalidateQueries();
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^Not taken: /, "") : String(e));
    }
  };
  return { error, act };
}

export function DriveConfirm({ open, setOpen, name, start, onConfirm }: { open: boolean; setOpen: (o: boolean) => void; name: string; start: boolean; onConfirm: () => void }) {
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-w-[420px] p-5" data-testid="drive-confirm">
        <DialogTitle className="pr-8 text-base font-semibold">{start ? `Start driving ${name}?` : `Stop driving ${name}?`}</DialogTitle>
        <DialogDescription className="mt-2 text-sm text-muted">
          {start
            ? `onloop sends ${name}'s ready milestones to its roles, within one budget shared by every project you drive.`
            : `${name} stops being driven; its work waits until you drive it again.`}
        </DialogDescription>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            onClick={() => {
              setOpen(false);
              onConfirm();
            }}
            data-testid="drive-confirm-go"
          >
            {start ? "Start driving" : "Stop driving"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Where the product is: its folder, opened in the file manager on the person's click, and how to run it where onloop
 * can tell (onloop.yaml's `run`, else what the folder shows). No guess is shown. */
function WhatItMakes({ p }: { p: ProjectModel }) {
  const [error, setError] = useState<string | null>(null);
  if (!p.folder) return null;
  const open = async () => {
    setError(null);
    try {
      await projectPost("open_folder", { id: p.id });
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^Not taken: /, "") : String(e));
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" data-testid="what-it-makes">
      <Button size="sm" variant="outline" onClick={open} data-testid="open-folder">
        Open the folder
      </Button>
      <span className="min-w-0 break-all font-mono text-xs text-muted">{p.folder}</span>
      {p.run_hint && (
        <span className="w-full text-xs" data-testid="run-hint">
          <span className="font-medium">Run it:</span> <code className="font-mono">{p.run_hint}</code>
        </span>
      )}
      {error && <span className="w-full text-xs text-danger">{error}</span>}
    </div>
  );
}

export function ProjectView({ id }: { id: string }) {
  const qc = useQueryClient();
  // opening a project's page is looking at it: the switcher, Home, Decisions and Agents follow (one project, one name)
  useEffect(() => {
    if (lookedAt() !== id) {
      lookAt(id);
      void qc.invalidateQueries();
    }
  }, [id, qc]);
  const q = useQuery({ queryKey: ["project", id], queryFn: () => projectsApi.project(id), refetchInterval: 15_000 });
  const list = useQuery({ queryKey: ["projects"], queryFn: projectsApi.list, refetchInterval: 15_000 });
  const [confirm, setConfirm] = useState<null | "start" | "stop">(null);
  const drive = useDriving();
  const p: ProjectModel | undefined = q.data;
  const hub = !!list.data && !list.data.fixed;
  const full = !!list.data && list.data.driven.length >= list.data.max_driven;
  return (
    <div className="mx-auto w-full max-w-[980px] space-y-5 px-4 py-6 md:px-8" data-testid="view-project">
      {!p && q.error ? (
        <Problem error={q.error} />
      ) : !p ? (
        <Skeleton className="h-64" />
      ) : (
        <>
          <div className="space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h1 className="text-xl font-semibold tracking-tight" data-testid="project-state">
                {p.name}
                <span className={cn("ml-2 text-base font-normal", p.driven ? "text-done" : "text-muted")}>· {p.driven ? "driven" : "not driven"}</span>
              </h1>
              {hub &&
                (p.driven ? (
                  <Button size="sm" variant="outline" onClick={() => setConfirm("stop")} data-testid="stop-driving">
                    Stop driving
                  </Button>
                ) : p.to_drive ? (
                  <a href={href("new", { id: p.id, step: p.to_drive.step })} className="text-sm font-medium underline underline-offset-2" data-testid="to-drive">
                    {p.to_drive.words}
                  </a>
                ) : full ? (
                  <span className="text-sm text-muted" data-testid="drive-full">
                    {list.data?.max_driven} projects are driven already: stop one to start this one
                  </span>
                ) : (
                  <Button size="sm" onClick={() => setConfirm("start")} data-testid="start-driving">
                    Start driving
                  </Button>
                ))}
            </div>
            <p className="text-xs text-muted" data-testid="looking">
              {list.data?.fixed
                ? "This onloopd runs one ledger it was given: it shows this project, and drives no other."
                : "Home, Decisions and Agents now show this project; an answer you give there goes to it."}
            </p>
          </div>
          {drive.error && <p className="text-sm text-danger" data-testid="drive-error">{drive.error}</p>}
          <WhatItMakes p={p} />
          <ProjectCard p={p} named={false} />
          {/* a role's wait, except "not driven": the line above says that once */}
          {p.held && p.held.some((h) => h.kind !== "not_driven") && <HeldBack held={p.held.filter((h) => h.kind !== "not_driven")} />}
          {p.checklist && <Checklist id={p.id} steps={p.checklist} />}
          <DriveConfirm open={confirm !== null} setOpen={(o) => !o && setConfirm(null)} name={p.name} start={confirm === "start"} onConfirm={() => drive.act(p.id, confirm === "start")} />
        </>
      )}
    </div>
  );
}
