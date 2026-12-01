import { useSyncExternalStore } from "react";
import { LOOK_EVENT, lookedAt } from "@/lib/api";

// The project these pages look at (decision 0022), as React state: `lookAt()` writes the cookie the hub reads and
// announces it, and every component that names the looked-at project (the switcher, "Agents now", Home) re-renders at
// once. Without this, a refetch that returns the same list leaves them reading the old cookie.

function subscribe(on: () => void): () => void {
  window.addEventListener(LOOK_EVENT, on);
  return () => window.removeEventListener(LOOK_EVENT, on);
}

export function useLookedAtId(): string | null {
  return useSyncExternalStore(subscribe, lookedAt, () => null);
}
