"""The Notifications page's writes (0.8.0 §5.2, decision 0023): POST /ui/notify/<action>, from the page only.

    begin      {address}  -> {url}      the provider's sign-in page, to open in this browser
    send-code  {}         -> status     a six-digit code to the signed-in address
    verify     {code}     -> status     the channel is verified only with the right code
    sign-out   {}         -> status     the token leaves the secure store

The route is registered unlocked: a step can wait on the provider for seconds, and the channel takes the ledger's
write lock only to log its event.
"""

from __future__ import annotations

from typing import Any

from .. import email_signin
from .server import WriteRefused


def make(channel: email_signin.Channel) -> Any:
    def handle(_ledger: Any, rest: str, body: dict[str, Any]) -> dict[str, Any]:
        action = rest.strip("/")
        try:
            if action == "begin":
                return {"url": channel.begin(str(body.get("address") or ""))}
            if action == "send-code":
                channel.send_code()
                return channel.status()
            if action == "verify":
                if not channel.verify(str(body.get("code") or "")):
                    raise WriteRefused(422, "that code is not the one onloop sent")
                return channel.status()
            if action == "sign-out":
                channel.sign_out()
                return channel.status()
        except email_signin.EmailError as e:
            raise WriteRefused(422, str(e)) from e
        raise WriteRefused(404, f"no notifications action {action!r}")

    return handle
