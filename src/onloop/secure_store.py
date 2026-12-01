"""Where onloop keeps the email sign-in's refresh token (0.8.0 §5.2): the OS secure store, with a visible fallback.

    check(state_dir) -> Status             the self-check: write, read back and delete a test entry, from this process
    put(account, token, state_dir) -> str  store a refresh token; returns where ("os_store" or "dpapi_file")
    get(account, state_dir) -> str | None
    delete(account, state_dir) -> None

- **The OS store, through keyring** (the optional extra `onloop[email]`): Windows Credential Manager, the macOS
  Keychain, or a Secret Service on Linux.
- **Never plain text.** A backend that would keep the token in plain text or nowhere (keyring's `fail` and `null`
  backends, any `keyrings.alt` file backend) counts as no store at all: the self-check says so in plain words and
  nothing is stored.
- **Over the Credential Manager's cap** (2,560 bytes; keyring writes UTF-16, so about 1,280 characters), the token goes
  to a DPAPI-protected file in onloop's state folder instead: encrypted to the person's Windows logon, only they can
  read it on this machine, and Status says where it is.
- **The self-check is the truth, not a guess.** Run from onloopd's own process, it shows whether this run mode can read
  the store. Spike S6: a task registered with the password stored (onloopd's documented mode) and a task that runs while
  the person is logged on both can; an S4U task ("do not store password") cannot.

Only the refresh token is stored, one entry per account. Nothing is ever written to onloopd.yaml, the ledger or a log.
"""

from __future__ import annotations

import hashlib
import pathlib
import secrets
import sys
from dataclasses import dataclass
from typing import Any

SERVICE = "onloop"
CRED_CAP_BYTES = 2560  # Windows Credential Manager's documented limit for one secret
SECRETS_DIR = "secrets"
_REFUSED = ("keyring.backends.fail", "keyring.backends.null", "keyrings.alt")


@dataclass
class Status:
    ok: bool
    backend: str | None
    words: str  # a plain sentence for the Notifications page
    detail: str | None = None  # the technical reason, for the tooltip


class NoStore(RuntimeError):
    """No secure store this process can use: nothing is stored."""


def _backend() -> Any:
    try:
        import keyring
    except ImportError as e:
        raise NoStore("keyring is not installed (pip install onloop[email])") from e
    kr = keyring.get_keyring()
    backends = getattr(
        kr, "backends", None
    )  # keyring's chainer: refuse it only if every backend it holds is refused
    chain = list(backends) if backends is not None else [kr]
    if not chain or all(type(b).__module__.startswith(_REFUSED) for b in chain):
        raise NoStore(f"no secure store: keyring's backend is {type(kr).__module__}.{type(kr).__name__}")
    for b in chain:
        if type(b).__module__.startswith(_REFUSED):
            raise NoStore(f"a plain-text or empty keyring backend is configured ({type(b).__module__})")
    return keyring


def _name(kr_mod: Any) -> str:
    kr = kr_mod.get_keyring()
    return f"{type(kr).__module__}.{type(kr).__name__}"


def check(state_dir: pathlib.Path | None = None) -> Status:
    """Write a random test entry, read it back and delete it, from this process."""
    try:
        kr = _backend()
    except NoStore as e:
        return Status(False, None, NO_STORE_WORDS, str(e))
    key, value = f"selfcheck:{secrets.token_hex(4)}", secrets.token_hex(16)
    try:
        kr.set_password(SERVICE, key, value)
        got = kr.get_password(SERVICE, key)
    except Exception as e:  # noqa: BLE001 - any failure here is the answer the page shows
        return Status(False, _name(kr), RUN_MODE_WORDS, f"{type(e).__name__}: {e}"[:300])
    finally:
        try:
            kr.delete_password(SERVICE, key)
        except Exception:  # noqa: BLE001,S110 - nothing to delete when the write failed
            pass
    if got != value:
        return Status(False, _name(kr), RUN_MODE_WORDS, "the test entry read back differs")
    return Status(True, _name(kr), "Sign-ins are kept in this computer's secure store.")


NO_STORE_WORDS = (
    "There is no secure store on this computer that onloop can use, so email can't be connected here. "
    "On Linux, install a keyring such as GNOME Keyring."
)
RUN_MODE_WORDS = (
    "onloop can't reach this computer's secure store in the way it runs now, so email can't be connected. "
    "Register onloopd's task with your password stored (docs/configuration.md), or run it while you are signed in."
)


def _too_big(token: str) -> bool:
    return sys.platform == "win32" and len(token.encode("utf-16-le")) > CRED_CAP_BYTES


def _file(state_dir: pathlib.Path, account: str) -> pathlib.Path:
    return state_dir / SECRETS_DIR / (hashlib.sha256(account.encode()).hexdigest()[:24] + ".bin")


def put(account: str, token: str, state_dir: pathlib.Path) -> str:
    """Store `account`'s refresh token; returns where. Raises NoStore when there is no secure place for it."""
    kr = _backend()
    path = _file(state_dir, account)
    if _too_big(token):
        from . import dpapi

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(dpapi.protect(token.encode("utf-8")))
        try:
            kr.delete_password(SERVICE, f"email:{account}")
        except Exception:  # noqa: BLE001,S110 - there was none
            pass
        return "dpapi_file"
    kr.set_password(SERVICE, f"email:{account}", token)
    path.unlink(missing_ok=True)
    return "os_store"


def get(account: str, state_dir: pathlib.Path) -> str | None:
    path = _file(state_dir, account)
    if path.exists():
        from . import dpapi

        return dpapi.unprotect(path.read_bytes()).decode("utf-8")
    return _backend().get_password(SERVICE, f"email:{account}")


def delete(account: str, state_dir: pathlib.Path) -> None:
    _file(state_dir, account).unlink(missing_ok=True)
    try:
        _backend().delete_password(SERVICE, f"email:{account}")
    except Exception:  # noqa: BLE001,S110 - nothing stored there
        pass
