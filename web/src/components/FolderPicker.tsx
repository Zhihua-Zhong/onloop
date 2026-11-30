import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, Folder, FolderPlus, Loader2 } from "lucide-react";
import { projectPost, projectsApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/basics";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

// The New-project wizard's folder browser (the lead's guided run: typing a path is not acceptable). In the page, as
// local web apps do it (Jupyter's file browser, VS Code for the Web's Open Folder): onloopd lists folders, never a
// file's name, from home, Desktop, Documents, recent projects and the drives; New folder makes one inside the folder
// shown. A native dialog was the other way: from a background onloopd with no window it can open behind the browser.

export function FolderPicker({ onPick, allowNew }: { onPick: (path: string) => void; allowNew: boolean }) {
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState<string | undefined>(undefined);
  const [name, setName] = useState("");
  const [making, setMaking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["folders", path ?? ""], queryFn: () => projectsApi.folders(path), enabled: open });
  const d = q.data;
  const make = async () => {
    if (!d) return;
    setError(null);
    try {
      const out = await projectPost<{ path: string }>("mkdir", { in: d.path, name });
      setName("");
      setMaking(false);
      setPath(out.path);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^Not taken: /, "") : String(e));
    }
  };
  return (
    <>
      <Button type="button" variant="outline" onClick={() => setOpen(true)} data-testid="browse">
        Browse…
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[85vh] w-[720px] max-w-[calc(100vw-24px)] flex-col p-0" data-testid="folder-picker">
          <div className="border-b border-line px-5 pb-3 pt-4">
            <DialogTitle className="pr-8 text-base font-semibold">Choose a folder</DialogTitle>
            <DialogDescription className="mt-1 break-all font-mono text-xs text-muted" data-testid="picker-path">
              {d?.path ?? "…"}
            </DialogDescription>
          </div>
          <div className="flex min-h-0 flex-1 flex-col sm:flex-row">
            <ul className="flex shrink-0 gap-1 overflow-x-auto border-b border-line p-2 sm:w-44 sm:flex-col sm:border-b-0 sm:border-r" data-testid="picker-places">
              {(d?.places ?? []).map((p) => (
                <li key={p.path}>
                  <button type="button" onClick={() => setPath(p.path)} className={cn("w-full truncate whitespace-nowrap rounded px-2 py-1 text-left text-sm hover:bg-hover", d?.path === p.path && "bg-hover font-medium")}>
                    {p.label}
                  </button>
                </li>
              ))}
            </ul>
            <div className="min-h-[240px] flex-1 overflow-y-auto p-2" data-testid="picker-folders">
              {q.isLoading ? (
                <p className="p-2 text-sm text-muted">
                  <Loader2 className="mr-1 inline size-4 animate-spin" aria-hidden /> Reading the folder…
                </p>
              ) : q.error ? (
                <p className="p-2 text-sm text-danger">{q.error instanceof Error ? q.error.message : "This folder cannot be read."}</p>
              ) : d ? (
                <ul>
                  {d.parent && (
                    <li>
                      <button type="button" onClick={() => setPath(d.parent!)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm text-muted hover:bg-hover" data-testid="picker-up">
                        <ChevronLeft className="size-4" aria-hidden /> up one folder
                      </button>
                    </li>
                  )}
                  {d.folders.map((f) => (
                    <li key={f.path}>
                      <button type="button" onClick={() => setPath(f.path)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-hover" data-testid="picker-folder">
                        <Folder className="size-4 shrink-0 text-muted" aria-hidden /> <span className="truncate">{f.name}</span>
                      </button>
                    </li>
                  ))}
                  {d.folders.length === 0 && <li className="px-2 py-1 text-sm text-muted">No folders in here.</li>}
                  {d.more && <li className="px-2 py-1 text-xs text-muted">Only the first 500 are listed.</li>}
                </ul>
              ) : null}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-line px-5 py-3">
            {allowNew &&
              (making ? (
                <>
                  <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="the new folder's name" className="h-8 w-52" data-testid="picker-new-name" onKeyDown={(e) => e.key === "Enter" && name.trim() && make()} />
                  <Button size="sm" onClick={make} disabled={!name.trim()} data-testid="picker-new-go">
                    Make it
                  </Button>
                </>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => setMaking(true)} disabled={!d} data-testid="picker-new">
                  <FolderPlus className="size-4" aria-hidden /> New folder
                </Button>
              ))}
            {error && <span className="text-xs text-danger">{error}</span>}
            <div className="ml-auto flex gap-2">
              <Button variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button
                onClick={() => {
                  if (d) onPick(d.path);
                  setOpen(false);
                }}
                disabled={!d}
                data-testid="picker-use"
              >
                Use this folder
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
