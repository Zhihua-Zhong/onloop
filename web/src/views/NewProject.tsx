import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Plus, Trash2 } from "lucide-react";
import { FolderPicker } from "@/components/FolderPicker";
import { lookAt, projectPost, projectsApi, type Criterion, type CriterionKind, type Found, type MilestoneSpec } from "@/lib/api";
import { href, setParams } from "@/lib/route";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardHeader, CardTitle, Input } from "@/components/ui/basics";
import { Button } from "@/components/ui/button";

// The New-project wizard (0.8.0, decision 0022): Connect, Team, Goal and roadmap. Nothing is written until the person
// presses the step's button; each step's result is read back from onloopd. The step lives in the address
// (`#/new?id=<project>&step=team`), so a reload resumes where the person was. The team comes before the roadmap: a
// milestone's owner is one of its roles.

const STEPS = [
  { key: "connect", label: "Connect" },
  { key: "team", label: "Team" },
  { key: "goal", label: "Goal and roadmap" },
] as const;
type Step = (typeof STEPS)[number]["key"];

function errorText(e: unknown): string {
  return e instanceof Error ? e.message.replace(/^Not taken: /, "") : String(e);
}

function Steps({ step }: { step: Step }) {
  const at = STEPS.findIndex((s) => s.key === step);
  return (
    <ol className="flex flex-wrap items-center gap-2 text-sm" data-testid="wizard-steps">
      {STEPS.map((s, i) => (
        <li key={s.key} className="flex items-center gap-2" aria-current={i === at ? "step" : undefined}>
          <span className={cn("inline-flex size-6 items-center justify-center rounded-full border text-xs font-semibold", i < at ? "border-done bg-done text-bg" : i === at ? "border-fg" : "border-line text-muted")}>
            {i < at ? <Check className="size-3.5" aria-hidden /> : i + 1}
          </span>
          <span className={cn(i === at ? "font-medium" : "text-muted")}>{s.label}</span>
          {i < STEPS.length - 1 && <span className="mx-1 h-px w-6 bg-line" aria-hidden />}
        </li>
      ))}
    </ol>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="block text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted">{hint}</span>}
    </label>
  );
}

function FoundFacts({ f }: { f: Found }) {
  if (!f.exists) return <p className="text-sm text-muted" data-testid="found">The folder does not exist yet: Create makes it.</p>;
  const facts = [
    f.language ? `${f.language}` : "no language detected",
    f.test_command ? `tests: ${f.test_command}` : "no test command found",
    f.ci.length ? `CI: ${f.ci.join(", ")}` : "no CI workflow",
    f.git.repo ? `git: ${f.git.branch ?? "?"}${f.git.clean ? ", clean" : ", uncommitted changes"}` : "not a git repository",
  ];
  return (
    <div className="rounded-md border border-line px-3 py-2 text-sm" data-testid="found">
      <p className="font-medium">What onloop found</p>
      <p className="text-muted">{facts.join(" · ")}</p>
      {f.has_onloop_yaml && <p className="text-muted">It has an onloop.yaml already: Import adds the project keys and leaves the rest as it is.</p>}
      {f.notes.map((n) => (
        <p key={n} className="text-muted">{n}</p>
      ))}
    </div>
  );
}

function Connect() {
  const qc = useQueryClient();
  const [mode, setMode] = useState<"template" | "import">("template");
  const [folder, setFolder] = useState("");
  const [name, setName] = useState("demo to-do");
  const [found, setFound] = useState<Found | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const look = async () => {
    setError(null);
    try {
      setFound(await projectPost<Found>("detect", { folder }));
    } catch (e) {
      setError(errorText(e));
    }
  };
  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      const out = await projectPost<{ project: { id: string } }>(mode === "template" ? "create" : "import", mode === "template" ? { folder, template: "demo-todo", name } : { folder, name });
      await qc.invalidateQueries({ queryKey: ["projects"] });
      lookAt(out.project.id); // the project being set up is the one the switcher names (the guided run's dry run)
      setParams("new", { id: out.project.id, step: "team" });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle>Where is the project?</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Start from">
          {(
            [
              ["template", "Start from the demo template", "A tiny Python to-do list with tests, in a new folder, with one git commit."],
              ["import", "Import a folder you have", "onloop reads it first and adds its keys to onloop.yaml; nothing else in the folder changes."],
            ] as const
          ).map(([k, title, text]) => (
            <button
              key={k}
              type="button"
              role="radio"
              aria-checked={mode === k}
              onClick={() => {
                setMode(k);
                setFound(null);
              }}
              data-testid={`connect-${k}`}
              className={cn("rounded-lg border p-3 text-left transition-colors", mode === k ? "border-fg bg-hover/40" : "border-line hover:bg-hover/40")}
            >
              <span className="block text-sm font-medium">{title}</span>
              <span className="mt-0.5 block text-xs text-muted">{text}</span>
            </button>
          ))}
        </div>
        <Field label="Folder" hint={mode === "template" ? "A new or empty folder on this computer." : "The folder that holds the project."}>
          <div className="flex gap-2">
            <Input value={folder} onChange={(e) => setFolder(e.target.value)} placeholder={mode === "template" ? "choose an empty folder, or make one" : "choose the project's folder"} className="min-w-0 flex-1" data-testid="folder" />
            <FolderPicker
              allowNew={mode === "template"}
              onPick={(p) => {
                setFolder(p);
                setFound(null);
              }}
            />
          </div>
        </Field>
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} data-testid="name" />
        </Field>
        {found && <FoundFacts f={found} />}
        {found && mode === "template" && found.exists && !found.empty && (
          <p className="text-sm" data-testid="has-files">
            This folder has files in it: the template needs a new or empty folder.{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={() => setMode("import")}>
              Import it instead
            </button>
          </p>
        )}
        {error && <p className="text-sm text-danger" data-testid="wizard-error">{error}</p>}
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={look} disabled={!folder.trim()} data-testid="look">
            Look at the folder
          </Button>
          <Button onClick={go} disabled={busy || !folder.trim() || !name.trim() || (mode === "template" && !!found?.exists && !found.empty)} data-testid="connect-go">
            {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {mode === "template" ? "Create the project" : "Import the project"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

const TOOL_WORDS: Record<string, string> = { Read: "read files", Grep: "search", Glob: "find files", Edit: "edit files", Write: "write new files" };

/** Add a role of your own, kept as a template for this project and the next (as Claude Code's subagents are). */
function AddRole({ onAdded }: { onAdded: (name: string) => void }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ name: "", responsibility: "", temperament: "", pattern: "" });
  const [tools, setTools] = useState<string[]>(["Read", "Grep", "Glob"]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await projectPost("role_template", { ...f, tools });
      await qc.invalidateQueries({ queryKey: ["projects"] });
      onAdded(f.name.trim());
      setOpen(false);
      setF({ name: "", responsibility: "", temperament: "", pattern: "" });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  if (!open)
    return (
      <button type="button" className="flex items-center gap-1 text-sm text-muted hover:text-fg" onClick={() => setOpen(true)} data-testid="add-role">
        <Plus className="size-4" aria-hidden /> Add a role of your own
      </button>
    );
  return (
    <div className="space-y-3 rounded-lg border border-line p-3" data-testid="add-role-form">
      <p className="text-sm font-medium">A role of your own</p>
      <Field label="Name" hint="lowercase, like designer or data-checker">
        <Input value={f.name} onChange={set("name")} className="max-w-xs" data-testid="role-name" />
      </Field>
      <Field label="What it is responsible for, in one line">
        <Input value={f.responsibility} onChange={set("responsibility")} data-testid="role-responsibility" />
      </Field>
      <Field label="Its temperament" hint="how it works: careful, brief, sceptical…">
        <Input value={f.temperament} onChange={set("temperament")} data-testid="role-temperament" />
      </Field>
      <div className="space-y-1">
        <span className="text-sm font-medium">What it may do</span>
        <div className="flex flex-wrap gap-3 text-sm">
          {Object.entries(TOOL_WORDS).map(([t, words]) => (
            <label key={t} className="flex items-center gap-1.5">
              <input type="checkbox" checked={tools.includes(t)} onChange={(e) => setTools(e.target.checked ? [...tools, t] : tools.filter((x) => x !== t))} data-testid={`role-tool-${t}`} />
              {words}
            </label>
          ))}
        </div>
        <span className="block text-xs text-muted">Never a shell: onloop runs the checks itself.</span>
      </div>
      <Field label="How it works with a milestone" hint="what it does, and to whom it hands the milestone when it is done">
        <textarea value={f.pattern} onChange={set("pattern")} rows={3} className="w-full rounded-md border border-line bg-surface px-3 py-2 text-sm" data-testid="role-pattern" />
      </Field>
      {error && <p className="text-sm text-danger" data-testid="role-error">{error}</p>}
      <div className="flex gap-2">
        <Button onClick={save} disabled={busy || !f.name.trim() || !f.responsibility.trim() || !f.pattern.trim()} data-testid="role-save">
          {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
          Keep this role
        </Button>
        <Button variant="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function Team({ id }: { id: string }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["projects"], queryFn: projectsApi.list });
  const [picked, setPicked] = useState<Record<string, boolean>>({ builder: true, reviewer: true, tester: false, writer: false });
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Record<string, { ok: boolean; s: number; error: string | null }> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const templates = list.data?.templates ?? {};
  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      const picks = Object.fromEntries(Object.entries(picked).filter(([, v]) => v).map(([k]) => [k, k]));
      const out = await projectPost<{ roles: Record<string, { ok: boolean; s: number; error: string | null }> }>("team", { id, picks });
      setResult(out.roles);
      await qc.invalidateQueries({ queryKey: ["project"] });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const allOk = result && Object.values(result).every((r) => r.ok);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Who works on it?</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted">Each role is a Claude Code session of its own, on your subscription. No role gets a shell: onloop runs the checks itself.</p>
        <ul className="grid gap-2 sm:grid-cols-2">
          {Object.entries(templates).map(([name, t]) => (
            <li key={name}>
              <label className={cn("flex h-full cursor-pointer gap-3 rounded-lg border p-3", picked[name] ? "border-fg bg-hover/40" : "border-line")} data-testid={`role-${name}`}>
                <input type="checkbox" className="mt-1" checked={!!picked[name]} onChange={(e) => setPicked((p) => ({ ...p, [name]: e.target.checked }))} disabled={!!result} />
                <span>
                  <span className="block text-sm font-medium">
                    {name}
                    {t.does && <span className="ml-2 font-normal text-muted" data-testid="role-does">· {t.does}</span>}
                  </span>
                  <span className="block text-sm">{t.responsibility}</span>
                  {t.pick && !t.custom && <span className="mt-0.5 block text-xs" data-testid="role-pick">Pick it: {t.pick}</span>}
                  <span className="mt-0.5 block text-xs text-muted">{t.temperament}</span>
                  <span className="mt-0.5 block text-xs text-muted">tools: {t.tools.join(", ")}</span>
                </span>
              </label>
            </li>
          ))}
        </ul>
        {!result && <AddRole onAdded={(n) => setPicked((p) => ({ ...p, [n]: true }))} />}
        {result && (
          <ul className="space-y-1 text-sm" data-testid="team-result">
            {Object.entries(result).map(([role, r]) => (
              <li key={role} className={cn(r.ok ? "text-fg" : "text-danger")}>
                {role}: {r.ok ? `session ready (${r.s} s)` : `not created: ${r.error}`}
              </li>
            ))}
          </ul>
        )}
        {error && <p className="text-sm text-danger" data-testid="wizard-error">{error}</p>}
        <div className="flex flex-wrap gap-2">
          {!allOk && (
            <Button onClick={go} disabled={busy || !Object.values(picked).some(Boolean)} data-testid="team-go">
              {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {busy ? "Creating the sessions…" : result ? "Try again" : "Create the team"}
            </Button>
          )}
          {allOk && (
            <Button onClick={() => setParams("new", { id, step: "goal" })} data-testid="team-next">
              Next: the goal
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

const KINDS: CriterionKind[] = ["tests", "check", "review", "file"];

function emptyMilestone(n: number, owner: string | undefined): MilestoneSpec {
  return { id: `m${n}`, title: "", exit: [{ kind: "tests", value: "" }], depends_on: n > 1 ? [`m${n - 1}`] : [], owner: owner ?? null };
}

function Goal({ id }: { id: string }) {
  const qc = useQueryClient();
  const p = useQuery({ queryKey: ["project", id], queryFn: () => projectsApi.project(id) });
  const roles = (p.data?.roles ?? []).map((r) => r.name);
  const [goal, setGoal] = useState<string | null>(null);
  const [ms, setMs] = useState<MilestoneSpec[] | null>(null);
  const [busy, setBusy] = useState<"" | "propose" | "accept">("");
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const text = goal ?? p.data?.goal ?? "";
  const rows = ms ?? (p.data?.milestones?.length ? p.data.milestones.map(({ id: i, title, exit, depends_on, owner, estimate }) => ({ id: i, title, exit, depends_on, owner, estimate })) : []);
  const propose = async () => {
    setBusy("propose");
    setError(null);
    setNote(null);
    try {
      await projectPost("goal", { id, goal: text });
      const out = await projectPost<{ milestones: MilestoneSpec[]; off?: string }>("propose", { id });
      if (out.off) {
        setNote(out.off);
        setMs(rows.length ? rows : [emptyMilestone(1, roles[0])]);
      } else setMs(out.milestones);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  };
  const accept = async () => {
    setBusy("accept");
    setError(null);
    try {
      await projectPost("goal", { id, goal: text });
      await projectPost("roadmap", { id, milestones: rows, accept: true });
      await qc.invalidateQueries();
      window.location.hash = href("project", {}, [id]);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  };
  const edit = (i: number, patch: Partial<MilestoneSpec>) => setMs(rows.map((m, j) => (j === i ? { ...m, ...patch } : m)));
  const editCrit = (i: number, k: number, patch: Partial<Criterion>) => edit(i, { exit: rows[i].exit.map((c, j) => (j === k ? { ...c, ...patch } : c)) });
  return (
    <Card>
      <CardHeader>
        <CardTitle>What is the goal?</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <Field label="The goal, in one sentence" hint="onloop proposes milestones from it, each with checks it runs itself. You edit them before anything starts.">
          <textarea value={text} onChange={(e) => setGoal(e.target.value)} rows={2} maxLength={300} className="w-full rounded-md border border-line bg-surface px-3 py-2 text-sm" data-testid="goal" />
        </Field>
        <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={propose} disabled={!!busy || !text.trim()} data-testid="propose">
          {busy === "propose" && <Loader2 className="size-4 animate-spin" aria-hidden />}
          {busy === "propose" ? "Proposing…" : rows.length ? "Propose again" : "Propose a roadmap"}
        </Button>
        {rows.length === 0 && (
          <Button variant="ghost" onClick={() => setMs([emptyMilestone(1, roles[0])])} data-testid="write-own">
            Write the milestones yourself
          </Button>
        )}
        </div>
        {note && <p className="text-sm text-muted" data-testid="propose-off">{note}</p>}
        {rows.length > 0 && (
          <ol className="space-y-3" data-testid="roadmap-editor">
            {rows.map((m, i) => (
              <li key={i} className="space-y-2 rounded-lg border border-line p-3" data-testid="milestone-edit">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="w-8 text-sm text-muted num">{m.id}</span>
                  <Input value={m.title} onChange={(e) => edit(i, { title: e.target.value })} placeholder="A result someone can check" className="min-w-0 flex-1" aria-label={`${m.id} title`} />
                  <select value={m.owner ?? ""} onChange={(e) => edit(i, { owner: e.target.value || null })} className="h-9 rounded-md border border-line bg-surface px-2 text-sm" aria-label={`${m.id} owner`}>
                    <option value="">owner…</option>
                    {roles.map((r) => (
                      <option key={r} value={r}>
                        {r}
                      </option>
                    ))}
                  </select>
                  <Button variant="ghost" size="icon" onClick={() => setMs(rows.filter((_, j) => j !== i))} aria-label={`Remove ${m.id}`}>
                    <Trash2 className="size-4" aria-hidden />
                  </Button>
                </div>
                {m.exit.map((c, k) => (
                  <div key={k} className="flex flex-wrap items-center gap-2 pl-10">
                    <select value={c.kind} onChange={(e) => editCrit(i, k, { kind: e.target.value as CriterionKind })} className="h-8 rounded-md border border-line bg-surface px-2 text-xs" aria-label={`${m.id} check ${k + 1} kind`}>
                      {KINDS.map((x) => (
                        <option key={x}>{x}</option>
                      ))}
                    </select>
                    <Input value={c.value} onChange={(e) => editCrit(i, k, { value: e.target.value })} className="h-8 min-w-0 flex-1 text-xs" aria-label={`${m.id} check ${k + 1}`} placeholder={c.kind === "tests" ? "python -m unittest" : c.kind === "review" ? "reviewer" : c.kind === "file" ? "a path" : "a check's name"} />
                    {m.exit.length > 1 && (
                      <Button variant="ghost" size="icon" className="size-8" onClick={() => edit(i, { exit: m.exit.filter((_, j) => j !== k) })} aria-label={`Remove ${m.id}'s check ${k + 1}`}>
                        <Trash2 className="size-3.5" aria-hidden />
                      </Button>
                    )}
                  </div>
                ))}
                <div className="flex flex-wrap items-center gap-3 pl-10 text-xs text-muted">
                  {m.exit.length < 4 && (
                    <button type="button" className="hover:text-fg" onClick={() => edit(i, { exit: [...m.exit, { kind: "review", value: roles.includes("reviewer") ? "reviewer" : "" }] })}>
                      + a check
                    </button>
                  )}
                  <label className="flex items-center gap-1">
                    after
                    <Input value={m.depends_on.join(", ")} onChange={(e) => edit(i, { depends_on: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} className="h-7 w-24 text-xs" aria-label={`${m.id} depends on`} />
                  </label>
                </div>
              </li>
            ))}
          </ol>
        )}
        {rows.length > 0 && rows.length < 12 && (
          <button type="button" className="flex items-center gap-1 text-sm text-muted hover:text-fg" onClick={() => setMs([...rows, emptyMilestone(rows.length + 1, roles[0])])} data-testid="add-milestone">
            <Plus className="size-4" aria-hidden /> Add a milestone
          </button>
        )}
        {error && <p className="text-sm text-danger" data-testid="wizard-error">{error}</p>}
        {rows.length > 0 && (
          <Button onClick={accept} disabled={!!busy || !text.trim()} data-testid="accept">
            {busy === "accept" && <Loader2 className="size-4 animate-spin" aria-hidden />}
            Accept the roadmap
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

export function NewProjectView({ params }: { params: URLSearchParams }) {
  const id = params.get("id");
  const step: Step = id ? ((params.get("step") as Step) ?? "team") : "connect";
  return (
    <div className="mx-auto w-full max-w-[760px] space-y-5 px-4 py-6 md:px-8" data-testid="view-new">
      <div className="space-y-3">
        <h1 className="text-xl font-semibold tracking-tight">New project</h1>
        <Steps step={step} />
      </div>
      {step === "connect" && <Connect />}
      {step === "team" && id && <Team id={id} />}
      {step === "goal" && id && <Goal id={id} />}
    </div>
  );
}
