"""onloopd's write routes: what a POST to `/hooks/...` or `/sources/...` appends to the ledger.

    Routes(ledger, lock)          the server's Writer: dispatches a path to its handler, under the one writer lock
    Routes.add(prefix, handler)   handler(ledger, rest_of_path, body) -> dict, appending events through the ledger

Every event a route appends gets the ledger's own `ts_system`; a time the sender claims is kept in the payload as
`claimed_at` and never used as the event's time (story 6). A route raises WriteRefused for a body it will not take.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from ..overlay.ledger import Ledger
from .server import WRITE_PREFIXES, WriteRefused

Handler = Callable[[Ledger, str, dict[str, Any]], dict[str, Any]]


class Routes:
    def __init__(self, ledger: Ledger, lock: threading.Lock):
        self._ledger = ledger
        self._lock = lock
        self._routes: list[tuple[str, Handler, bool]] = []

    def add(self, prefix: str, handler: Handler, *, locked: bool = True) -> None:
        """`locked=False` only for a route that never writes this ledger under its lock (the projects API)."""
        if not prefix.startswith(WRITE_PREFIXES) or not prefix.endswith("/"):
            raise ValueError(
                f"a write route is under {', '.join(WRITE_PREFIXES)} and ends with '/': {prefix!r}"
            )
        self._routes.append((prefix, handler, locked))

    def post(self, path: str, body: dict[str, Any], target: Any = None) -> dict[str, Any]:
        """`target` (ledger, lock): another project's ledger on a hub (decision 0022); None: this onloopd's own."""
        ledger, lock = target if target is not None else (self._ledger, self._lock)
        for prefix, handler, locked in sorted(self._routes, key=lambda r: -len(r[0])):
            if path.startswith(prefix):
                if not locked:
                    return handler(ledger, path[len(prefix) :], body)
                with lock:
                    return handler(ledger, path[len(prefix) :], body)
        if path.startswith("/messages/"):
            raise WriteRefused(
                404, "messages are off: no carrier configured (a carrier: block in onloopd.yaml)"
            )
        raise WriteRefused(404, f"no write route for {path}")
