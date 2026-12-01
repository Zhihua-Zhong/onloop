import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { projectPost, type OverviewModel } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/basics";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

// The run cap's wait comes with its action (a usage-limit banner's "Increase limit", as Vercel's and AWS budgets'):
// the person raises the cap here, after a confirm that shows the plan's weekly figure. The cap counts from the same
// start; the CLI's `onloop budget --run-cap` sets a new one from now.

type Budget = NonNullable<OverviewModel["budget"]>;

export function capReached(b: Budget | null | undefined): boolean {
  return !!b && b.run_cap != null && b.cap_used >= b.run_cap;
}

export function RaiseCap({ b, planLine, className }: { b: Budget; planLine: string | null; className?: string }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [by, setBy] = useState("10");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const n = Number(by);
  const ok = Number.isInteger(n) && n >= 1 && n <= 1000;
  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      await projectPost("budget", { raise_by: n });
      setOpen(false);
      void qc.invalidateQueries();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Button size="sm" variant="outline" className={className} onClick={() => setOpen(true)} data-testid="raise-cap">
        Raise the cap
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-[440px] p-5" data-testid="raise-cap-confirm">
          <DialogTitle className="pr-8 text-base font-semibold">Raise the run cap?</DialogTitle>
          <DialogDescription className="mt-2 text-sm text-muted">
            {b.cap_used} of {b.run_cap} runs are used across your projects. Each run uses part of your Claude plan.
          </DialogDescription>
          {planLine && (
            <p className="mt-2 text-sm font-medium" data-testid="raise-cap-plan">
              {planLine}
            </p>
          )}
          <label className="mt-4 block space-y-1 text-sm">
            <span className="block font-medium">More runs</span>
            <Input inputMode="numeric" value={by} onChange={(e) => setBy(e.target.value.replace(/\D/g, ""))} className="w-28" data-testid="raise-cap-by" />
          </label>
          {error && (
            <p className="mt-2 text-sm text-danger" role="alert">
              {error}
            </p>
          )}
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button onClick={go} disabled={busy || !ok} data-testid="raise-cap-go">
              {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {ok ? `Raise to ${(b.run_cap ?? 0) + n} runs` : "Raise"}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
