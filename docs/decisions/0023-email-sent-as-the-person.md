# Decision 0023: email is sent as the person, signed in with OAuth, and only to a verified address

- **Status:** Accepted on 2026-11-30, by the onloop lead, relaying the project lead's answers to the email and secrets
  matrix (0.8.0 plan, §5.2)
- **Date:** 2026-11-30
- **Decided by:** the project lead: OAuth send-as-you, Gmail first and Microsoft Graph next, PKCE on a loopback
  redirect, no server of ours; the token in the OS secure store through keyring, with a visible fallback that is never
  plain text
- **Size:** medium (no schema change; one `email:` block in onloopd.yaml, six event kinds, a Notifications page)

## Context

onloop runs unattended. What automatic recovery cannot fix has to reach the person where they are, not only on Home.
The plan's first design sent mail through SMTP with a password in the credential store. Mainstream desktop mail
clients in 2026 sign in with OAuth instead, and a desktop app can do that with no secret of its own: PKCE (RFC 7636)
and a loopback redirect (RFC 8252). The project lead chose that path, and keyring for the token store (spike S6
showed the store is reachable from onloopd's documented run mode, and an S4U task is not, which the self-check says).

## Decision

1. **Send as the person.** The Gmail API's `users.messages.send` with the scope `gmail.send` only: onloop can send,
   never read the mailbox. Microsoft Graph's `/me/sendMail` comes next, on the same channel.
2. **Sign in on onloopd's own port.** The browser goes to the provider with a fresh `state` and a PKCE challenge
   (S256), and comes back to `/oauth/callback` on the port onloopd already serves. No second listener and no other
   port. The `state` is single-use and lasts 10 minutes; a callback without one changes nothing. The verifier never
   leaves onloopd.
3. **The client is the person's.** The Google OAuth client is created in the project lead's own account
   (`state/design/0.8.0-oauth-account-setup.md`) and named in onloopd.yaml:
   `email: {provider: gmail, client_id, client_secret}`. A desktop client's "secret" is not one, by Google's own
   account. Until it is there, the Notifications page says so and nothing else happens. Only a loopback URL may
   replace the provider's endpoints (`email.endpoints`), for the tests' fake provider.
4. **The refresh token lives in secure_store**, one entry per account: the OS store, or a DPAPI file over the
   Credential Manager's cap. Never in a file, the ledger, a log or a status. The access token lives in memory until
   it expires.
5. **Verified before anything is sent.** After the sign-in, onloop sends a six-digit code to the address. The channel
   is verified only when the person types it on the page (kept as a hash in memory, 15 minutes, 5 tries). A send to
   an unverified address is refused before any connection. The code's own message is the one exception.
6. **Sign out** deletes the token from the store and asks the provider to revoke it.
7. **No real email from the builder's machine** until the project lead says yes. The tests and the e2e demo use a
   fake provider on the loopback address (`tools/fake_oauth.py`), which checks PKCE as a real one does.

### The new event kinds (no schema change), with their OCEL 2.0 event types

| Kind | OCEL 2.0 event type |
|---|---|
| `notify.signed_in`, `notify.code_sent`, `notify.verified`, `notify.signed_out` | `email signed in`, `email code sent`, `email verified`, `email signed out` |
| `notify.sent`, `notify.failed` | `notification sent`, `notification failed` |

All six have subject `notify:email` and source `config`. Their payloads hold the address, the provider, a message's
subject and a failure's reason; never a token or a code.

## Consequences

- A Testing-status Google client's refresh token lasts 7 days: in the trial the person signs in again each week. The
  page shows when the sign-in was made. Verification for `gmail.send` lifts that, before other people use onloop.
- What is sent, and when, comes next: the watchdog's escalation, a run that failed repeatedly, a budget cap reached,
  and the optional morning digest, each through `Channel.send`, which refuses an unverified address.
- Slack and a phone push service come later, as more channels on the same page. A Windows notification is not offered.
