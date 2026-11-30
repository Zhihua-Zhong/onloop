import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lookAt, projectPost, projectsApi, type ProjectModel } from "@/lib/api";
import { href } from "@/lib/route";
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

export function ProjectView({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["project", id], queryFn: () => projectsApi.project(id), refetchInterval: 15_000 });
  const list = useQuery({ queryKey: ["projects"], queryFn: projectsApi.list, refetchInterval: 15_000 });
  const [confirm, setConfirm] = useState<null | "start" | "stop">(null);
  const drive = useDriving();
  const p: ProjectModel | undefined = q.data;
  const hub = list.data && !list.data.fixed;
  const full = !!list.data && list.data.driven.length >= list.data.max_driven;
  return (
    <div className="mx-auto w-full max-w-[980px] space-y-5 px-4 py-6 md:px-8" data-testid="view-project">
      {!p && q.error ? (
        <Problem error={q.error} />
      ) : !p ? (
        <Skeleton className="h-64" />
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm text-muted" data-testid="looking">
              Looking at {p.name}, read-only.
              {list.data?.fixed ? " This onloopd runs one ledger it was given, so it drives no other project." : ""}
            </p>
            {hub && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  className="text-sm underline underline-offset-2"
                  onClick={() => {
                    lookAt(p.id);
                    window.location.hash = href("now");
                  }}
                  data-testid="open-pages"
                >
                  Open its pages
                </button>
                {p.driven && (
                  <Button size="sm" variant="outline" onClick={() => setConfirm("stop")} data-testid="stop-driving">
                    Stop driving
                  </Button>
                )}
              </div>
            )}
          </div>
          {drive.error && <p className="text-sm text-danger" data-testid="drive-error">{drive.error}</p>}
          <ProjectCard p={p} onStart={hub && !p.driven ? () => setConfirm("start") : undefined} full={full} />
          {p.held && p.held.length > 0 && <HeldBack held={p.held} />}
          {p.checklist && <Checklist id={p.id} steps={p.checklist} />}
          <DriveConfirm open={confirm !== null} setOpen={(o) => !o && setConfirm(null)} name={p.name} start={confirm === "start"} onConfirm={() => drive.act(p.id, confirm === "start")} />
        </>
      )}
    </div>
  );
}
