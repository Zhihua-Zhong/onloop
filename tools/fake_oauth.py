"""A fake email provider on the loopback address, for the tests and the e2e demo (decision 0023). No real provider is
ever called by a test.

    FakeProvider().start() -> base URL      /auth, /token, /send, /revoke, and /sent (what was "sent", as JSON)

- /auth consents at once: it records the PKCE challenge and redirects to the redirect_uri with a code and the state.
- /token checks the code, the redirect_uri and the code_verifier against the challenge (S256), as a real provider
  does, and issues a refresh token and a short access token; a refresh_token grant issues a new access token.
- /send needs a live access token and keeps the message (Gmail's `{"raw": base64url}` body).
- /revoke forgets a refresh token.

    python tools/fake_oauth.py PORT      serve it alone (the e2e demo server starts it in-process instead)
"""

from __future__ import annotations

import base64
import email
import email.policy
import hashlib
import json
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeProvider:
    def __init__(self, port: int = 0):
        self.port = port
        self.codes: dict[str, dict[str, str]] = {}  # code -> {challenge, redirect_uri, client_id}
        self.refresh: set[str] = set()
        self.access: set[str] = set()
        self.sent: list[dict[str, str]] = []
        self.requests: list[str] = []  # every path asked, in order
        self.refuse_token = False  # a provider that refuses the exchange
        self.server: ThreadingHTTPServer | None = None

    @property
    def base(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}"  # scan:allow

    def endpoints(self) -> dict[str, str]:
        return {k: f"{self.base}/{k}" for k in ("auth", "token", "send", "revoke")}

    def start(self) -> str:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _json(self, code: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                u = urllib.parse.urlsplit(self.path)
                fake.requests.append(u.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                if u.path == "/auth":
                    if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
                        self._json(400, {"error": "invalid_request"})
                        return
                    code = secrets.token_urlsafe(12)
                    fake.codes[code] = {
                        "challenge": q["code_challenge"],
                        "redirect_uri": q["redirect_uri"],
                        "client_id": q["client_id"],
                    }
                    back = (
                        q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"]})
                    )
                    self.send_response(302)
                    self.send_header("Location", back)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if u.path == "/sent":
                    self._json(200, fake.sent)
                    return
                self._json(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                u = urllib.parse.urlsplit(self.path)
                fake.requests.append(u.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if u.path == "/token":
                    f = dict(urllib.parse.parse_qsl(raw.decode()))
                    if fake.refuse_token:
                        self._json(400, {"error": "invalid_grant"})
                        return
                    if f.get("grant_type") == "authorization_code":
                        c = fake.codes.pop(f.get("code", ""), None)
                        verifier = f.get("code_verifier", "")
                        challenge = (
                            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                            .rstrip(b"=")
                            .decode()
                        )
                        if (
                            c is None
                            or c["challenge"] != challenge
                            or c["redirect_uri"] != f.get("redirect_uri")
                        ):
                            self._json(400, {"error": "invalid_grant"})
                            return
                        r, a = "fake-refresh-" + secrets.token_hex(8), "fake-access-" + secrets.token_hex(8)
                        fake.refresh.add(r)
                        fake.access.add(a)
                        self._json(200, {"access_token": a, "refresh_token": r, "expires_in": 3599})
                        return
                    if f.get("grant_type") == "refresh_token" and f.get("refresh_token") in fake.refresh:
                        a = "fake-access-" + secrets.token_hex(8)
                        fake.access.add(a)
                        self._json(200, {"access_token": a, "expires_in": 3599})
                        return
                    self._json(400, {"error": "invalid_grant"})
                    return
                if u.path == "/send":
                    bearer = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                    if bearer not in fake.access:
                        self._json(401, {"error": {"status": "UNAUTHENTICATED"}})
                        return
                    b64 = json.loads(raw)["raw"]
                    msg = email.message_from_bytes(
                        base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)), policy=email.policy.default
                    )
                    body = msg.get_body(("plain",))
                    fake.sent.append(
                        {
                            "to": str(msg["To"]),
                            "subject": str(msg["Subject"]),
                            "text": body.get_content() if body else "",
                        }
                    )
                    self._json(200, {"id": secrets.token_hex(6)})
                    return
                if u.path == "/revoke":
                    f = dict(urllib.parse.parse_qsl(raw.decode()))
                    fake.refresh.discard(f.get("token", ""))
                    self._json(200, {})
                    return
                self._json(404, {"error": "not_found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)  # scan:allow
        threading.Thread(target=self.server.serve_forever, name="fake-oauth", daemon=True).start()
        return self.base

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


if __name__ == "__main__":
    p = FakeProvider(int(sys.argv[1]))
    print(p.start(), flush=True)
    threading.Event().wait()
