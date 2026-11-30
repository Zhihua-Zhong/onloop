import { useQuery } from "@tanstack/react-query";
import { Hourglass } from "lucide-react";
import { projectsApi, type Held } from "@/lib/api";
import { RaiseCap, capReached } from "@/components/RaiseCap";
import { href } from "@/lib/route";
import { Tooltip } from "@/components/ui/tooltip";

// Why a role's due work is held back (0.8.0, decision 0021): the carrier's stated reason, in a few words, and when it
// lifts in the person's own time. A wait is never silent: without this, a budget wait looks exactly like a dead carrier.

const hhmm = (ts: string) => new Date(ts).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });

export function heldText(h: Held): string {
  return h.until ? `${h.words} until ${hhmm(h.until)}` : h.words;
}

function since(ts: string): string {
  return new Date(ts).toLocaleString(undefined, { hour12: false, weekday: "short", hour: "2-digit", minute: "2-digit" });
}

/** Home: one line per held role, shown only while something is held. */
export function HeldBack({ held, capAction = true }: { held: Held[]; capAction?: boolean }) {
  // the run cap's wait comes with its action, here where it is said (the overview says it once more, as a count)
  const ov = useQuery({ queryKey: ["overview"], queryFn: projectsApi.overview, refetchInterval: 30_000, enabled: held.length > 0 }).data;
  const capped = capAction && held.some((h) => h.detail.startsWith("global run cap")) && !!ov?.budget && capReached(ov.budget);
  if (!held.length) return null;
  return (
    <ul className="space-y-1.5 rounded-lg border border-line bg-surface px-4 py-3" data-testid="held">
      {held.map((h) => (
        <li key={h.role} className="flex items-start gap-2 text-sm" data-testid="held-item" data-kind={h.kind ?? ""}>
          <Hourglass className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
          <Tooltip content={`Held since ${since(h.since)}. The carrier's reason: ${h.detail}`}>
            <a href={href("team", {}, [h.role])} className="hover:underline">
              <span className="font-medium">{h.role} waits:</span> <span className="text-muted">{heldText(h)}</span>
            </a>
          </Tooltip>
        </li>
      ))}
      {capped && ov?.budget && (
        <li className="pl-6">
          <RaiseCap b={ov.budget} planLine={ov.plan_line} />
        </li>
      )}
    </ul>
  );
}

/** An agent's card and page: the same reason, wrapped at a phone's width rather than cut. */
export function HeldLine({ h }: { h: Held }) {
  return (
    <span className="flex min-w-0 items-start gap-1 text-xs text-muted" data-testid="agent-held" data-kind={h.kind ?? ""} title={`The carrier's reason: ${h.detail}`}>
      <Hourglass className="mt-px size-3 shrink-0" aria-hidden />
      <span>waits: {heldText(h)}</span>
    </span>
  );
}
