"""0.8.0 §5.2: the email sign-in's refresh token in the OS secure store, never in plain text, with the self-check that
tells the page the truth about this run mode (spike S6)."""

import sys

import pytest

keyring = pytest.importorskip("keyring")  # the optional extra onloop[email]
from keyring.backend import KeyringBackend  # noqa: E402
from keyring.backends import fail  # noqa: E402

from onloop import secure_store  # noqa: E402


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


class Refuses(Memory):
    def set_password(self, service, username, password):
        raise PermissionError("Access is denied")  # as Credential Manager answers an S4U logon


class PlainFile(Memory):
    pass


PlainFile.__module__ = "keyrings.alt.file"  # keyrings.alt's plain-text file backend


@pytest.fixture
def use():
    before = keyring.get_keyring()

    def set_(backend):
        keyring.set_keyring(backend)
        return backend

    yield set_
    keyring.set_keyring(before)


def test_the_self_check_writes_reads_back_and_leaves_nothing(use):
    mem = use(Memory())
    st = secure_store.check()
    assert st.ok and st.backend.endswith("Memory") and "secure store" in st.words
    assert mem.items == {}


def test_no_store_and_plain_text_are_refused_in_plain_words(use):
    use(fail.Keyring())
    st = secure_store.check()
    assert not st.ok and st.words == secure_store.NO_STORE_WORDS and "fail" in st.detail
    use(PlainFile())
    st = secure_store.check()
    assert not st.ok and st.words == secure_store.NO_STORE_WORDS and "keyrings.alt" in st.detail
    with pytest.raises(secure_store.NoStore):
        secure_store.put("person@example.test", "t", None)


def test_a_store_this_run_mode_cannot_reach_is_said_so(use):
    use(Refuses())
    st = secure_store.check()
    assert not st.ok and st.words == secure_store.RUN_MODE_WORDS and "Access is denied" in st.detail


def test_a_token_goes_to_the_store_one_entry_per_account(use, tmp_path):
    mem = use(Memory())
    assert secure_store.put("person@example.test", "refresh-1", tmp_path) == "os_store"
    assert mem.items == {("onloop", "email:person@example.test"): "refresh-1"}
    assert secure_store.get("person@example.test", tmp_path) == "refresh-1"
    secure_store.delete("person@example.test", tmp_path)
    assert mem.items == {} and secure_store.get("person@example.test", tmp_path) is None


@pytest.mark.skipif(sys.platform != "win32", reason="the Credential Manager cap and DPAPI are Windows only")
def test_a_token_over_the_credential_managers_cap_goes_to_a_dpapi_file_never_plain_text(use, tmp_path):
    mem = use(Memory())
    big = "r" * 1281  # 2,562 bytes in UTF-16: one over the cap
    assert secure_store.put("person@example.test", big, tmp_path) == "dpapi_file"
    assert mem.items == {}
    files = list((tmp_path / secure_store.SECRETS_DIR).iterdir())
    assert len(files) == 1 and big.encode() not in files[0].read_bytes()  # encrypted, not the token
    assert "person" not in files[0].name  # the file name does not carry the account
    assert secure_store.get("person@example.test", tmp_path) == big
    assert (
        secure_store.put("person@example.test", "r" * 1280, tmp_path) == "os_store"
    )  # at the cap: the store
    assert not files[0].exists()
    secure_store.delete("person@example.test", tmp_path)
    assert mem.items == {}


def test_onloopd_serves_the_self_check_and_does_not_redo_it_on_every_page_load(use, monkeypatch):
    from onloop.daemon import server

    mem = use(Memory())
    calls = []
    real = secure_store.check

    def counted(*a):
        calls.append(1)
        return real(*a)

    monkeypatch.setattr(secure_store, "check", counted)
    monkeypatch.setattr(server, "_store_seen", [])
    first = server._secure_store(True)
    again = server._secure_store(True)
    assert (
        first["ok"] is True and first["words"] and first["checked_at"] and again == first and len(calls) == 1
    )
    assert mem.items == {}
    assert server._secure_store(False)["ok"] is None  # a read-only copy never checks
