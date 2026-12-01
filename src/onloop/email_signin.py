"""The email channel (0.8.0 §5.2, decision 0023): onloop sends as the person, signed in with OAuth, PKCE and a
loopback redirect. There is no server of ours and no password.

    Client.from_config(block) -> Client | None   the provider and its client from onloopd.yaml's `email:` (or none yet)
    pkce() -> (verifier, challenge)              RFC 7636, S256
    Channel(client, ledger, state_dir, port)     one onloopd's email channel:
      .status() -> dict                          what the Notifications page shows (no secret, ever)
      .begin(address) -> url                     the provider's sign-in page, with a fresh state and PKCE pair
      .callback(query) -> (ok, words)            the browser comes back to /oauth/callback: exchange, store, log
      .send_code() / .verify(code)               a six-digit code to the address; the channel is verified only then
      .send(subject, text)                       one message, refused before any connection while unverified
      .sign_out()                                the token deleted from the store; the provider asked to revoke it

- **Gmail first** (`users.messages.send`, scope `gmail.send` only). Microsoft Graph comes next, on the same Channel.
- **The redirect is onloopd's own port**, on the loopback address, path `/oauth/callback`. No second listener, no other port.
  The `state` is single-use and expires after 10 minutes; a callback without a pending state changes nothing.
- **The refresh token goes to secure_store** (the OS store, or a DPAPI file over the Credential Manager's cap), never
  to a file, the ledger or a log. The access token lives in memory only, until it expires.
- **Nothing is sent to an unverified address**, except the one code that verifies it. The code is kept as a hash, in
  memory, for 15 minutes and 5 tries.
- The provider's endpoints can be replaced only with loopback URLs (`endpoints:` in onloopd.yaml): the tests' fake
  token endpoint. A real provider's URLs are fixed here.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os as _os
import pathlib
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

from . import events as ev
from . import secure_store


def enabled() -> bool:
    """0.8.0 ships without the email channel: how onloop sends mail is not decided yet (our own sending service, or
    chat push), so the sign-in is off and the Notifications page says email is coming. ONLOOP_EMAIL=on turns it on,
    for development and its tests; the code stays as it is."""
    return _os.environ.get("ONLOOP_EMAIL") == "on"


CALLBACK = "/oauth/callback"
PENDING_S = 600  # a sign-in in flight expires after 10 minutes
CODE_S = 900  # the verification code lasts 15 minutes
CODE_TRIES = 5
TIMEOUT_S = 20
_ADDRESS = re.compile(r"^[^@\s<>,;\"]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")

PROVIDERS: dict[str, dict[str, Any]] = {
    "gmail": {
        "label": "Google",
        "scope": "https://www.googleapis.com/auth/gmail.send",
        "endpoints": {
            "auth": "https://accounts.google.com/o/oauth2/v2/auth",
            "token": "https://oauth2.googleapis.com/token",
            "send": "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            "revoke": "https://oauth2.googleapis.com/revoke",
        },
    },
}


class EmailError(Exception):
    """A step that did not happen, in a sentence the page can show."""


def _loopback(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "http" or not u.hostname:
        return False
    try:
        return ipaddress.ip_address(u.hostname).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Client:
    provider: str
    client_id: str
    client_secret: str | None  # Google's desktop "secret" is not one (an installed app cannot keep it)
    endpoints: dict[str, str]
    scope: str

    @classmethod
    def from_config(cls, block: dict[str, Any] | None) -> Client | None:
        """onloopd.yaml's `email:` block, checked by daemon.config; None until a client ID is there."""
        if not block or not block.get("client_id"):
            return None
        p = PROVIDERS[block.get("provider", "gmail")]
        endpoints = {**p["endpoints"], **(block.get("endpoints") or {})}
        return cls(
            block.get("provider", "gmail"),
            block["client_id"],
            block.get("client_secret"),
            endpoints,
            p["scope"],
        )


def problems(block: Any) -> list[str]:
    """daemon.config's check of `email:`: each problem as one sentence."""
    if block is None:
        return []
    if not isinstance(block, dict):
        return ["email: must be a mapping (provider, client_id, client_secret)"]
    out = []
    for k in block:
        if k not in ("provider", "client_id", "client_secret", "endpoints"):
            out.append(f"email: unknown key {k!r}")
    if block.get("provider", "gmail") not in PROVIDERS:
        out.append(f"email.provider: {block.get('provider')!r} is not one of {', '.join(PROVIDERS)}")
    for k in ("client_id", "client_secret"):
        if k in block and not isinstance(block[k], str):
            out.append(f"email.{k}: must be text")
    eps = block.get("endpoints") or {}
    if not isinstance(eps, dict):
        out.append("email.endpoints: must be a mapping")
        eps = {}
    for k, url in eps.items():
        if k not in ("auth", "token", "send", "revoke"):
            out.append(f"email.endpoints: unknown endpoint {k!r}")
        elif not isinstance(url, str) or not _loopback(url):
            out.append(
                f"email.endpoints.{k}: only a loopback http URL may replace the provider's (a test endpoint)"
            )
    return out


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]  # 43 to 128 characters of [A-Za-z0-9-._~]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    )
    return verifier, challenge


def _post(url: str, data: dict[str, str] | bytes, headers: dict[str, str] | None = None) -> dict[str, Any]:
    body = data if isinstance(data, bytes) else urllib.parse.urlencode(data).encode()
    h = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310 - https, or loopback in tests
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}")
        except ValueError:
            detail = {}
        err = detail.get("error")
        if isinstance(err, dict):
            err = err.get("status") or err.get("message")
        raise EmailError(f"the provider refused it ({e.code}{': ' + str(err) if err else ''})") from e
    except (urllib.error.URLError, OSError) as e:
        raise EmailError(f"the provider could not be reached ({type(e).__name__})") from e
    return json.loads(raw or b"{}")


@dataclass
class _Pending:
    verifier: str
    address: str
    at: float


@dataclass
class _Code:
    digest: str
    address: str
    until: float
    tries: int = 0


@dataclass
class Channel:
    client: Client | None
    ledger: Any
    state_dir: pathlib.Path
    port: int
    now: Any = time.time
    write_lock: Any = None  # the ledger's write lock, taken only to log
    last_words: str | None = None  # what the last sign-in came back with, for the page
    _pending: dict[str, _Pending] = field(default_factory=dict)
    _code: _Code | None = None
    _access: tuple[str, float] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}{CALLBACK}"  # scan:allow

    # -- what the page shows -----------------------------------------------------------------------------------------

    def _last(self) -> dict[str, Any] | None:
        rows = self.ledger.select(
            "SELECT kind, payload, at FROM events WHERE kind IN "
            "('notify.signed_in', 'notify.verified', 'notify.signed_out') ORDER BY seq DESC LIMIT 1"
        )
        if not rows:
            return None
        p = rows[0]["payload"]
        p = p if isinstance(p, dict) else json.loads(p)
        return {"kind": rows[0]["kind"], "at": rows[0]["at"], **p}

    def bound(self) -> dict[str, Any] | None:
        """The signed-in address, and whether it is verified; None when signed out."""
        last = self._last()
        if not last or last["kind"] == "notify.signed_out":
            return None
        return {
            "address": last["address"],
            "provider": last["provider"],
            "verified": last["kind"] == "notify.verified",
            "since": last["at"],
        }

    def status(self) -> dict[str, Any]:
        b = self.bound()
        if self.client is None:
            state = "no_client"
        elif b is None:
            state = "signed_out"
        else:
            state = "verified" if b["verified"] else "unverified"
        code = self._code
        return {
            "channel": "email",
            "state": state,
            "provider": self.client.provider if self.client else "gmail",
            "provider_label": PROVIDERS[self.client.provider if self.client else "gmail"]["label"],
            "address": b["address"] if b else None,
            "since": b["since"] if b else None,
            "code_sent": bool(code and code.until > self.now() and b and code.address == b["address"]),
            "redirect_uri": self.redirect_uri,
            "last_words": self.last_words,
        }

    # -- the sign-in --------------------------------------------------------------------------------------------------

    def begin(self, address: str) -> str:
        if self.client is None:
            raise EmailError("no Google client ID yet: it goes in onloopd.yaml under email.client_id")
        address = address.strip()
        if not _ADDRESS.match(address):
            raise EmailError("that is not an email address")
        verifier, challenge = pkce()
        state = secrets.token_urlsafe(24)
        with self._lock:
            now = self.now()
            self._pending = {s: p for s, p in self._pending.items() if now - p.at < PENDING_S}
            self._pending[state] = _Pending(verifier, address, now)
        q = {
            "client_id": self.client.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": self.client.scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",  # a refresh token, so onloop can send later
            "prompt": "consent",
            "login_hint": address,
        }
        return self.client.endpoints["auth"] + "?" + urllib.parse.urlencode(q)

    def callback(self, query: dict[str, str]) -> tuple[bool, str]:
        """The browser's return from the provider. Only a pending state is acted on, once."""
        ok, words = self._callback(query)
        self.last_words = words
        return ok, words

    def _callback(self, query: dict[str, str]) -> tuple[bool, str]:
        with self._lock:
            p = self._pending.pop(query.get("state") or "", None)
        if p is None or self.now() - p.at >= PENDING_S:
            return (
                False,
                "This sign-in is not one onloop started, or it is older than 10 minutes. Start it again.",
            )
        if query.get("error"):
            return False, f"The sign-in was not completed ({query['error'][:60]})."
        if not query.get("code") or self.client is None:
            return False, "The provider sent no code back. Start the sign-in again."
        data = {
            "grant_type": "authorization_code",
            "code": query["code"],
            "redirect_uri": self.redirect_uri,
            "client_id": self.client.client_id,
            "code_verifier": p.verifier,
        }
        if self.client.client_secret:
            data["client_secret"] = self.client.client_secret
        try:
            tok = _post(self.client.endpoints["token"], data)
        except EmailError as e:
            return False, f"The sign-in could not be finished: {e}."
        refresh = tok.get("refresh_token")
        if not refresh:
            return False, "The provider gave no lasting sign-in (no refresh token). Start it again."
        try:
            where = secure_store.put(self._account(p.address), refresh, self.state_dir)
        except secure_store.NoStore as e:
            return False, f"The sign-in could not be kept: {e}"
        if tok.get("access_token"):
            self._access = (tok["access_token"], self.now() + float(tok.get("expires_in", 3600)) - 60)
        self._log(
            "notify.signed_in", {"address": p.address, "provider": self.client.provider, "store": where}
        )
        return True, f"Signed in. onloop can send as {p.address} once you type the code it sends there."

    def _account(self, address: str) -> str:
        return f"{self.client.provider if self.client else 'gmail'}:{address.lower()}"

    def _token(self, address: str) -> str:
        if self._access and self._access[1] > self.now():
            return self._access[0]
        assert self.client is not None
        refresh = secure_store.get(self._account(address), self.state_dir)
        if not refresh:
            raise EmailError("the sign-in is not in the secure store any more: sign in again")
        data = {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": self.client.client_id}
        if self.client.client_secret:
            data["client_secret"] = self.client.client_secret
        tok = _post(self.client.endpoints["token"], data)
        self._access = (tok["access_token"], self.now() + float(tok.get("expires_in", 3600)) - 60)
        return self._access[0]

    # -- verifying the address, and sending ---------------------------------------------------------------------------

    def send_code(self) -> None:
        b = self.bound()
        if b is None:
            raise EmailError("sign in first")
        code = f"{secrets.randbelow(10**6):06d}"
        self._deliver(
            b["address"],
            "onloop: your code",
            f"Your onloop code is {code}. Type it on onloop's Notifications page within 15 minutes.\n\n"
            "If you did not ask for it, ignore this message: nothing is sent to this address until the code is typed.",
        )
        self._code = _Code(hashlib.sha256(code.encode()).hexdigest(), b["address"], self.now() + CODE_S)
        self._log("notify.code_sent", {"address": b["address"], "provider": b["provider"]})

    def verify(self, code: str) -> bool:
        b, c = self.bound(), self._code
        if b is None or c is None or c.address != b["address"] or c.until <= self.now():
            raise EmailError("no code is waiting: send a new one")
        c.tries += 1
        if c.tries > CODE_TRIES:
            self._code = None
            raise EmailError("too many wrong codes: send a new one")
        if not hmac.compare_digest(hashlib.sha256(code.strip().encode()).hexdigest(), c.digest):
            return False
        self._code = None
        self._log("notify.verified", {"address": b["address"], "provider": b["provider"]})
        return True

    def send(self, subject: str, text: str) -> None:
        """One notification. Refused before any connection unless the address is verified."""
        b = self.bound()
        if b is None or not b["verified"]:
            raise EmailError("the address is not verified: nothing is sent to it")
        try:
            self._deliver(b["address"], subject, text)
        except EmailError as e:
            self._log("notify.failed", {"channel": "email", "subject": subject[:120], "why": str(e)[:200]})
            raise
        self._log("notify.sent", {"channel": "email", "subject": subject[:120]})

    def _deliver(self, to: str, subject: str, text: str) -> None:
        if self.client is None:
            raise EmailError("no client configured")
        msg = EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(text)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode().rstrip("=")
        _post(
            self.client.endpoints["send"],
            json.dumps({"raw": raw}).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {self._token(to)}"},
        )

    def sign_out(self) -> None:
        b = self.bound()
        if b is None:
            return
        refresh = None
        try:
            refresh = secure_store.get(self._account(b["address"]), self.state_dir)
            secure_store.delete(self._account(b["address"]), self.state_dir)
        except secure_store.NoStore:
            pass
        if refresh and self.client is not None:
            try:  # best effort: the token is gone from this computer either way
                _post(self.client.endpoints["revoke"], {"token": refresh})
            except EmailError:
                pass
        self._access, self._code = None, None
        self._log("notify.signed_out", {"address": b["address"], "provider": b["provider"]})

    def _log(self, kind: str, payload: dict[str, Any]) -> None:
        with self.write_lock or contextlib.nullcontext():
            self._append(kind, payload)

    def _append(self, kind: str, payload: dict[str, Any]) -> None:
        self.ledger.append(
            {
                "id": f"{kind}:{secrets.token_hex(8)}",
                "source": "config",
                "kind": kind,
                "subject_ref": "notify:email",
                "actor": "person"
                if kind in ("notify.signed_in", "notify.verified", "notify.signed_out")
                else "onloopd",
                "at": ev.now_ts(),
                "payload": payload,
            }
        )
