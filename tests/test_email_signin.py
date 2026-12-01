"""The email channel (0.8.0 §5.2, decision 0023): the Gmail sign-in with PKCE on onloopd's loopback redirect, the
refresh token in secure_store, the six-digit code, and nothing sent to an unverified address. Against a fake provider
on the loopback address (tools/fake_oauth.py); no real provider is called."""

import base64
import hashlib
import http.client
import importlib.util
import json
import pathlib
import re
import threading
import urllib.parse

import pytest

keyring = pytest.importorskip("keyring")  # the optional extra onloop[email]
from keyring.backend import KeyringBackend  # noqa: E402

from onloop import email_signin  # noqa: E402
from onloop.daemon import config as dconfig  # noqa: E402
from onloop.daemon import notify_route  # noqa: E402
from onloop.daemon import server as srv  # noqa: E402
from onloop.daemon.routes import Routes  # noqa: E402
from onloop.overlay.ledger import Ledger  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("fake_oauth", ROOT / "tools" / "fake_oauth.py")
fake_oauth = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_oauth)

ADDRESS = "person@example.test"  # scan:allow - a reserved test domain (RFC 2606); no such mailbox exists


class Memory(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.items = {}

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def get_password(self, service, username):
        return self.items.get((service, username))

    def delete_password(self, service, username):
        self.items.pop((service, username), None)


@pytest.fixture
def store():
    before = keyring.get_keyring()
    mem = Memory()
    keyring.set_keyring(mem)
    yield mem
    keyring.set_keyring(before)


@pytest.fixture
def fake():
    f = fake_oauth.FakeProvider()
    f.start()
    yield f
    f.stop()


@pytest.fixture
def channel(tmp_path, fake, store):
    led = Ledger(tmp_path / "ledger.db")
    client = email_signin.Client.from_config(
        {"provider": "gmail", "client_id": "test-client.apps.example", "endpoints": fake.endpoints()}
    )
    ch = email_signin.Channel(client, led, tmp_path, 8793, write_lock=threading.Lock())
    yield ch
    led.close()


def consent(url):
    """The person signs in and consents: the fake's /auth answers with the redirect a provider sends the browser."""
    c = http.client.HTTPConnection("127.0.0.1", urllib.parse.urlsplit(url).port, timeout=10)  # scan:allow
    u = urllib.parse.urlsplit(url)
    c.request("GET", f"{u.path}?{u.query}")
    r = c.getresponse()
    r.read()
    assert r.status == 302
    back = urllib.parse.urlsplit(r.getheader("Location"))
    return back, dict(urllib.parse.parse_qsl(back.query))


def kinds(led):
    return [r["kind"] for r in led.select("SELECT kind FROM events WHERE kind LIKE 'notify.%' ORDER BY seq")]


def test_pkce_is_s256_of_a_long_random_verifier():
    v, c = email_signin.pkce()
    assert 43 <= len(v) <= 128 and re.fullmatch(r"[A-Za-z0-9_-]+", v)
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    assert email_signin.pkce()[0] != v


def test_no_client_id_yet_says_where_it_goes(tmp_path, store):
    with Ledger(tmp_path / "l.db") as led:
        ch = email_signin.Channel(email_signin.Client.from_config(None), led, tmp_path, 8793)
        assert ch.status()["state"] == "no_client"
        with pytest.raises(email_signin.EmailError, match="client ID"):
            ch.begin(ADDRESS)


def test_the_sign_in_asks_for_send_only_with_pkce_and_comes_back_to_onloopds_own_port(channel):
    url = channel.begin(ADDRESS)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert q["scope"] == "https://www.googleapis.com/auth/gmail.send"  # send only: no reading the mailbox
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) == 43
    assert q["redirect_uri"] == "http://127.0.0.1:8793/oauth/callback"  # scan:allow - no second listener
    assert q["response_type"] == "code" and q["access_type"] == "offline" and q["login_hint"] == ADDRESS
    assert "code_verifier" not in url  # the verifier never leaves onloopd


def test_a_sign_in_keeps_the_token_in_the_secure_store_and_nothing_secret_anywhere_else(
    channel, fake, store, tmp_path
):
    back, q = consent(channel.begin(ADDRESS))
    assert back.path == "/oauth/callback"
    ok, words = channel.callback(q)
    assert ok and ADDRESS in words
    stored = store.items[("onloop", f"email:gmail:{ADDRESS}")]
    assert stored.startswith("fake-refresh-")
    st = channel.status()
    assert (
        st["state"] == "unverified"
        and st["address"] == ADDRESS
        and kinds(channel.ledger) == ["notify.signed_in"]
    )
    # no token in the ledger, the state folder or the status
    channel.ledger.conn.execute("PRAGMA wal_checkpoint(FULL)")
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert stored.encode() not in f.read_bytes(), f
    assert stored not in json.dumps(st)


def test_a_callback_onloop_did_not_start_or_a_replayed_one_changes_nothing(channel, fake, store):
    ok, words = channel.callback({"state": "forged", "code": "x"})
    assert not ok and "not one onloop started" in words
    back, q = consent(channel.begin(ADDRESS))
    assert channel.callback(q)[0]
    assert not channel.callback(q)[0]  # the state is single-use
    assert kinds(channel.ledger) == ["notify.signed_in"]


def test_a_wrong_verifier_or_a_refusal_stores_nothing(channel, fake, store):
    back, q = consent(channel.begin(ADDRESS))
    channel._pending[
        q["state"]
    ].verifier = "not-the-one"  # as an intercepted code, replayed without the verifier
    ok, words = channel.callback(q)
    assert not ok and "refused" in words and store.items == {}
    fake.refuse_token = True
    back, q = consent(channel.begin(ADDRESS))
    assert not channel.callback(q)[0] and store.items == {} and kinds(channel.ledger) == []
    back, q = consent(channel.begin(ADDRESS))
    assert not channel.callback({**q, "error": "access_denied"})[0]


def test_nothing_reaches_an_unverified_address_but_the_code_and_the_code_verifies_it(channel, fake, store):
    back, q = consent(channel.begin(ADDRESS))
    channel.callback(q)
    channel._access = None  # the next send refreshes its access token from the stored refresh token
    with pytest.raises(email_signin.EmailError, match="not verified"):
        channel.send("onloop: a fault", "text")
    assert "/send" not in fake.requests  # refused before any connection
    channel.send_code()
    assert [m["to"] for m in fake.sent] == [ADDRESS] and fake.requests.count(
        "/token"
    ) == 2  # exchange, refresh
    code = re.search(r"\b(\d{6})\b", fake.sent[0]["text"]).group(1)
    assert channel.status()["code_sent"] is True
    wrong = "000000" if code != "000000" else "111111"
    assert channel.verify(wrong) is False and channel.status()["state"] == "unverified"
    assert channel.verify(code) is True and channel.status()["state"] == "verified"
    with pytest.raises(email_signin.EmailError):
        channel.verify(code)  # used once
    channel.send("onloop: demo to-do: the builder stopped", "It was restarted 3 times. Open onloop to look.")
    assert fake.sent[-1]["subject"].startswith("onloop: demo to-do") and kinds(channel.ledger) == [
        "notify.signed_in",
        "notify.code_sent",
        "notify.verified",
        "notify.sent",
    ]


def test_five_wrong_codes_end_the_code(channel, fake, store):
    back, q = consent(channel.begin(ADDRESS))
    channel.callback(q)
    channel.send_code()
    code = re.search(r"\b(\d{6})\b", fake.sent[0]["text"]).group(1)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(email_signin.CODE_TRIES):
        assert channel.verify(wrong) is False
    with pytest.raises(email_signin.EmailError, match="too many"):
        channel.verify(code)


def test_sign_out_removes_the_token_and_asks_the_provider_to_revoke_it(channel, fake, store):
    back, q = consent(channel.begin(ADDRESS))
    channel.callback(q)
    refresh = next(iter(fake.refresh))
    channel.sign_out()
    assert store.items == {} and refresh not in fake.refresh and channel.status()["state"] == "signed_out"
    with pytest.raises(email_signin.EmailError):
        channel.send("x", "y")


def test_only_a_loopback_url_may_replace_the_providers_endpoints():
    loopback = "http://127.0.0.1:9/token"  # scan:allow - the loopback address, as a test endpoint
    assert email_signin.problems({"client_id": "x", "endpoints": {"token": loopback}}) == []
    bad = email_signin.problems(
        {
            "client_id": "x",
            "provider": "smtp",
            "endpoints": {"token": "https://elsewhere.example/token"},
            "pw": 1,
        }
    )
    assert (
        any("provider" in p for p in bad)
        and any("loopback" in p for p in bad)
        and any("'pw'" in p for p in bad)
    )
    with pytest.raises(dconfig.ConfigError):
        dconfig.parse({"email": {"client_id": "x", "endpoints": {"send": "https://elsewhere.example/send"}}})
    assert dconfig.parse({"email": {"client_id": "x"}}).email == {"client_id": "x"}


# -- through onloopd: the page's writes, the status, and the browser's return -----------------------------------------


@pytest.fixture
def served(tmp_path, fake, store):
    led = Ledger(tmp_path / "ledger.db")
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<!doctype html><title>onloop</title>", encoding="utf-8")
    lock = threading.Lock()
    client = email_signin.Client.from_config({"client_id": "test-client", "endpoints": fake.endpoints()})
    ch = email_signin.Channel(client, led, tmp_path, 0, write_lock=lock)
    routes = Routes(led, lock)
    routes.add("/notify/", notify_route.make(ch), locked=False)
    server = srv.make_server(led, port=0, writer=routes, token="t" * 43, ui_dir=ui)
    ch.port = server.server_address[1]
    server.notify = ch
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], ch
    server.shutdown()
    server.server_close()
    led.close()


def call(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection(srv.HOST, port, timeout=10)
    h = {"Host": f"localhost:{port}", **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    out = json.loads(raw) if raw and r.getheader("Content-Type", "").startswith("application/json") else raw
    c.close()
    return r.status, out, r


def page(port):
    jar = call(port, "GET", "/")[2].getheader("Set-Cookie").split(";", 1)[0]
    csrf = call(port, "GET", "/api/ui/csrf", headers={"Cookie": jar})[1]["csrf"]
    return {"Cookie": jar, "X-CSRF-Token": csrf, "Origin": f"http://localhost:{port}"}


def test_the_page_signs_in_through_onloopd_and_the_browser_comes_back_to_notifications(served, fake):
    port, ch = served
    h = page(port)
    assert call(port, "GET", "/api/notify")[1]["state"] == "signed_out"
    assert call(port, "POST", "/ui/notify/begin", {"address": ADDRESS})[0] == 403  # only from the page
    code, out, _ = call(port, "POST", "/ui/notify/begin", {"address": ADDRESS}, h)
    assert code == 200
    back, q = consent(out["url"])
    assert back.port == port and back.path == "/oauth/callback"
    code, _, r = call(port, "GET", f"/oauth/callback?{back.query}")
    assert code == 303 and r.getheader("Location") == "/#/notifications?signin=ok"
    st = call(port, "GET", "/api/notify")[1]
    assert st["state"] == "unverified" and st["address"] == ADDRESS and "Signed in" in st["last_words"]
    assert (
        call(port, "GET", f"/oauth/callback?{back.query}")[2].getheader("Location").endswith("signin=failed")
    )
    code, err, _ = call(port, "POST", "/ui/notify/verify", {"code": "123456"}, h)
    assert code == 422 and "no code" in err["error"]
    assert call(port, "POST", "/ui/notify/send-code", {}, h)[0] == 200
    sent = re.search(r"\b(\d{6})\b", fake.sent[0]["text"]).group(1)
    assert call(port, "POST", "/ui/notify/verify", {"code": sent}, h)[1]["state"] == "verified"
    assert call(port, "POST", "/ui/notify/sign-out", {}, h)[1]["state"] == "signed_out"


def test_0_8_0_ships_with_email_off_and_says_it_is_coming(tmp_path, monkeypatch):
    """The sign-in is built but not shipped: how onloop sends mail is not decided yet. Off by default, onloopd wires no
    channel; the page reads "coming", and no sign-in route answers behind it. ONLOOP_EMAIL=on turns it on."""
    monkeypatch.delenv("ONLOOP_EMAIL", raising=False)
    assert email_signin.enabled() is False
    monkeypatch.setenv("ONLOOP_EMAIL", "on")
    assert email_signin.enabled() is True
    led = Ledger(tmp_path / "ledger.db")
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<!doctype html><title>onloop</title>", encoding="utf-8")
    routes = Routes(led, threading.Lock())
    server = srv.make_server(led, port=0, writer=routes, token="t" * 43, ui_dir=ui)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        assert call(port, "GET", "/api/notify")[1] == {"channel": "email", "state": "coming"}
        assert call(port, "POST", "/ui/notify/begin", {"address": ADDRESS}, page(port))[0] == 404
        assert call(port, "GET", "/oauth/callback?state=x&code=y")[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        led.close()
