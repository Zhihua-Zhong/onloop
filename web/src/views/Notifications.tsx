import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Mail } from "lucide-react";
import { notifyApi, type NotifyModel } from "@/lib/api";
import { Problem } from "@/components/kit";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, Input, Skeleton } from "@/components/ui/basics";

// Where onloop reaches you (0.8.0 §5.2, decision 0023). The page answers one question first: does anything reach me
// outside onloop? Email is the channel built now: signed in with the person's own Google account (PKCE, onloopd's
// loopback redirect), the sign-in kept in the OS secure store, and verified with a six-digit code before anything
// else is sent. No token ever reaches this page; GET /api/notify holds the state only.

export function NotificationsView({ params }: { params: URLSearchParams }) {
  const st = useQuery({ queryKey: ["notify"], queryFn: notifyApi.status });
  const s = st.data;
  // the secure store matters only once email can be set up (not in 0.8.0, where the channel is coming)
  const store = useQuery({ queryKey: ["secure-store"], queryFn: notifyApi.store, staleTime: 600_000, enabled: !!s && s.state !== "coming" });
  const back = params.get("signin");
  return (
    <div className="mx-auto w-full max-w-[760px] px-4 py-6 md:px-8" data-testid="view-notifications">
      <div className="mb-5">
        <h1 className="text-xl font-semibold tracking-tight">Notifications</h1>
        <p className="mt-0.5 text-sm text-muted" data-testid="notify-answer">
          {s?.state === "verified" ? `Email is set up for ${s.address}. Nothing is sent to it yet: onloop reaches you here only.` : "onloop reaches you here only: on Home and under the bell."}
        </p>
      </div>
      {st.error ? (
        <Problem error={st.error} />
      ) : !s ? (
        <Skeleton className="h-48" />
      ) : (
        <div className="space-y-4">
          {back === "failed" && s.last_words && s.state === "signed_out" && (
            <p className="text-sm text-danger" role="alert" data-testid="signin-words">
              {s.last_words}
            </p>
          )}
          {s.state === "coming" ? (
            // 0.8.0: how onloop sends mail is not decided yet, so there is nothing to set up: no button, one plain line
            <Card data-testid="email-coming">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Mail className="size-4 text-muted" aria-hidden /> Email: coming
                </CardTitle>
              </CardHeader>
              <CardContent className="text-sm text-muted">Email, chat and phone notifications come in a later version. Until then, what needs you shows on Home and under the bell.</CardContent>
            </Card>
          ) : (
            <>
              <EmailCard s={s} storeOk={store.data?.ok ?? null} storeWords={store.data?.words ?? null} />
              <p className="text-xs text-muted">Slack and a phone push service come later, as more channels here.</p>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function EmailCard({ s, storeOk, storeWords }: { s: NotifyModel; storeOk: boolean | null; storeWords: string | null }) {
  const qc = useQueryClient();
  const [address, setAddress] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<string | null>(null);
  const label = s.provider_label ?? "Google";
  const act = async (name: "send-code" | "verify" | "sign-out", body: Record<string, unknown> = {}) => {
    setBusy(name);
    setError(null);
    try {
      qc.setQueryData(["notify"], await notifyApi.post(name, body));
      if (name === "verify") setCode("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };
  const begin = async () => {
    setBusy("begin");
    setError(null);
    try {
      const out = await notifyApi.post<{ url: string }>("begin", { address });
      window.location.assign(out.url); // the provider's sign-in, in this tab; it comes back to Notifications
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy("");
    }
  };
  const badge =
    s.state === "verified" ? (
      <Badge tone="done" data-testid="email-badge">Verified</Badge>
    ) : s.state === "unverified" ? (
      <Badge tone="wait" data-testid="email-badge">Not verified</Badge>
    ) : (
      <Badge tone="outline" data-testid="email-badge">Off</Badge>
    );
  return (
    <Card data-testid="email-card">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Mail className="size-4 text-muted" aria-hidden /> Email
        </CardTitle>
        {badge}
      </CardHeader>
      <CardContent className="space-y-3 text-sm" data-testid={`email-${s.state}`}>
        {s.state === "read_only" && <p className="text-muted">This is a read-only copy: email is set up on the onloop you run.</p>}
        {s.state === "no_client" && (
          <>
            <p>Email needs your own Google sign-in client first. It is made once, in your Google account.</p>
            <p className="text-muted">
              Put its client ID and secret in onloopd.yaml under <code className="font-mono text-xs">email:</code> (
              <code className="font-mono text-xs">client_id</code>, <code className="font-mono text-xs">client_secret</code>), then restart onloop. The steps are in
              docs/configuration.md, under Email.
            </p>
          </>
        )}
        {s.state === "signed_out" &&
          (storeOk === false ? (
            <p className="text-danger" data-testid="store-words">{storeWords}</p>
          ) : (
            <>
              <p>onloop sends as you, from your own mailbox, with permission to send only: it never reads your mail.</p>
              <label className="block space-y-1">
                <span className="block font-medium">Your address</span>
                <Input type="email" autoComplete="email" value={address} onChange={(e) => setAddress(e.target.value)} className="max-w-sm" data-testid="email-address" />
              </label>
              <Button onClick={begin} disabled={!!busy || !address.trim()} data-testid="email-begin">
                {busy === "begin" && <Loader2 className="size-4 animate-spin" aria-hidden />}
                Sign in with {label}
              </Button>
            </>
          ))}
        {s.state === "unverified" && (
          <>
            <p>
              Signed in as <span className="font-medium">{s.address}</span>. onloop sends nothing to it until you type the code it sends there.
            </p>
            {s.code_sent ? (
              <div className="space-y-1">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="block space-y-1">
                    <span className="block font-medium">The six-digit code</span>
                    <Input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} className="w-32 font-mono tracking-widest" data-testid="email-code" />
                  </label>
                  <Button onClick={() => act("verify", { code })} disabled={!!busy || code.length !== 6} data-testid="email-verify">
                    {busy === "verify" && <Loader2 className="size-4 animate-spin" aria-hidden />}
                    Verify
                  </Button>
                  <Button variant="ghost" onClick={() => act("send-code")} disabled={!!busy} data-testid="email-resend">
                    Send a new code
                  </Button>
                </div>
                <p className="text-xs text-muted">It lasts 15 minutes.</p>
              </div>
            ) : (
              <Button onClick={() => act("send-code")} disabled={!!busy} data-testid="email-send-code">
                {busy === "send-code" && <Loader2 className="size-4 animate-spin" aria-hidden />}
                Send the code
              </Button>
            )}
          </>
        )}
        {s.state === "verified" && (
          <p>Signed in and verified. What onloop sends here, and when, comes in the next step.</p>
        )}
        {error && (
          <p className="text-danger" role="alert" data-testid="email-error">
            {error}
          </p>
        )}
        {(s.state === "unverified" || s.state === "verified") && (
          <div className="border-t border-line pt-3">
            <Button variant="outline" size="sm" onClick={() => act("sign-out")} disabled={!!busy} data-testid="email-sign-out">
              Sign out
            </Button>
            <span className="ml-2 text-xs text-muted">The sign-in leaves this computer's secure store.</span>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
