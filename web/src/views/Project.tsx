import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { projectPost, projectsApi, type ProjectModel } from "@/lib/api";
import { href } from "@/lib/route";
import { Problem } from "@/components/kit";
import { Checklist, ProjectCard } from "@/components/Project";
import { HeldBack } from "@/components/Held";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/basics";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

// A project's Home by its id (decision 0022): `#/project/<id>`. Looking is read-only: another project's ledger is read
// and nothing changes. Only "Drive this project instead" changes the driven project, after a one-line confirm, and the
// page then waits for onloopd to come back on the new project, at most 90 s.

const SWITCH_LIMIT_MS = 90_000;

export function useSwitch() {
  const [switching, setSwitching] = useState<{ to: string; name: string; since: number } | null>(null);
  const [late, setLate] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const qc = useQueryClient();
  useEffect(() => {
    if (!switching) return;
    let stop = false;
    const poll = async () => {
      while (!stop) {
        if (Date.now() - switching.since > SWITCH_LIMIT_MS) {
          setLate(true);
          return;
        }
        try {
          const l = await projectsApi.list();
          if (l.here === switching.to) {
            window.location.hash = href("now");
            window.location.reload(); // a new onloopd: a new page session
            return;
          }
        } catch {
          /* onloopd is between processes: keep waiting */
        }
        await new Promise((r) => setTimeout(r, 1500));
      }
    };
    void poll();
    return () => {
      stop = true;
    };
  }, [switching]);
  const drive = async (id: string, name: string) => {
    setError(null);
    try {
      const out = await projectPost<{ switching: boolean }>("drive", { id });
      void qc.invalidateQueries({ queryKey: ["projects"] }); // the switcher and this page say which is driven now
      if (out.switching) setSwitching({ to: id, name, since: Date.now() });
      else window.location.hash = href("now");
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^Not taken: /, "") : String(e));
    }
  };
  return { switching, late, error, drive };
}

export function DriveConfirm({ open, setOpen, target, current, onDrive }: { open: boolean; setOpen: (o: boolean) => void; target: string; current: string | null; onDrive: () => void }) {
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-w-[420px] p-5" data-testid="drive-confirm">
        <DialogTitle className="pr-8 text-base font-semibold">Drive {target} instead?</DialogTitle>
        <DialogDescription className="mt-2 text-sm text-muted">
          {current ? `${current} stops being driven; its work waits until you drive it again.` : `onloop starts driving ${target}.`}
        </DialogDescription>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            onClick={() => {
              setOpen(false);
              onDrive();
            }}
            data-testid="drive-confirm-go"
          >
            Drive {target}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function Switching({ name, late }: { name: string; late: boolean }) {
  return (
    <div role="status" className="rounded-md border border-line px-3 py-2 text-sm" data-testid="switching">
      {late ? (
        <span>
          onloopd has not come back on {name} within 90 s. Check its log (onloopd.log next to the ledger), or start it with <code>onloop daemon start</code>.
        </span>
      ) : (
        <span className="inline-flex items-center gap-2">
          <Loader2 className="size-4 animate-spin" aria-hidden /> Switching to {name}…
        </span>
      )}
    </div>
  );
}

export function ProjectView({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["project", id], queryFn: () => projectsApi.project(id), refetchInterval: 15_000 });
  const list = useQuery({ queryKey: ["projects"], queryFn: projectsApi.list });
  const [confirm, setConfirm] = useState(false);
  const sw = useSwitch();
  const p: ProjectModel | undefined = q.data;
  const driven = list.data?.projects.find((x) => x.driven);
  const canDrive = list.data && !list.data.fixed && p && p.driven === false;
  return (
    <div className="mx-auto w-full max-w-[980px] space-y-5 px-4 py-6 md:px-8" data-testid="view-project">
      {!p && q.error ? (
        <Problem error={q.error} />
      ) : !p ? (
        <Skeleton className="h-64" />
      ) : (
        <>
          {!p.here && (
            <p className="text-sm text-muted" data-testid="looking">
              Looking at {p.name}, read-only.{driven ? ` ${driven.name} is the driven project.` : ""}
              {list.data?.fixed ? " This onloopd runs a fixed ledger, so it does not switch projects." : ""}
            </p>
          )}
          {sw.switching && <Switching name={sw.switching.name} late={sw.late} />}
          {sw.error && <p className="text-sm text-danger">{sw.error}</p>}
          <ProjectCard p={p} onDrive={canDrive ? () => setConfirm(true) : undefined} />
          {p.held && p.held.length > 0 && <HeldBack held={p.held} />}
          {p.checklist && <Checklist id={p.id} steps={p.checklist} />}
          <DriveConfirm open={confirm} setOpen={setConfirm} target={p.name} current={driven?.name ?? null} onDrive={() => sw.drive(p.id, p.name)} />
        </>
      )}
    </div>
  );
}
