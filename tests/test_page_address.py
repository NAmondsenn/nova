"""
Page Address Test
Checks the address Nova's own settings page is reached at: its own setting first, then where it
was kept before, then the origin of the newest passkey, then where the page was last opened at
over Tailscale - and that only a name on a tailnet, over https, is ever learnt from a request.
"""

import json
import logging

import pytest

from voice_assistant import page_address
from voice_assistant.passkeys import Passkey, PasskeyStore


def _passkey(origin, added):
    return Passkey(id=f"id-{added}", name="Phone", public_key="key", algorithm=-7, counter=0, origin=origin,
                   added=added)


@pytest.fixture
def seen(tmp_path):
    return page_address.SeenAt(str(tmp_path / "page_address.json"))


@pytest.fixture
def passkeys(tmp_path):
    return PasskeyStore(str(tmp_path / "passkeys.json"))


def test_the_pages_own_setting_comes_before_the_one_it_was_kept_in_before(make_config):
    config = make_config(settings_page={"address": " https://nova.example "}, wrapped={"link": "https://old.example"})
    assert page_address.address(config) == "https://nova.example"
    # Empty, the old one is still read, so an install which set it keeps its address.
    config.apply({("settings_page", "address"): ""})
    assert page_address.address(config) == "https://old.example"
    config.apply({("wrapped", "link"): ""})
    assert page_address.address(config) == ""


def test_with_neither_set_the_newest_passkeys_origin_is_used_then_where_the_page_was_opened(
        make_config, passkeys, seen):
    config = make_config(settings_page={"address": ""}, wrapped={"link": ""})
    seen.note("nova.tail1234.ts.net", "https")
    assert page_address.address(config, passkeys, seen) == "https://nova.tail1234.ts.net"
    passkeys.add(_passkey("https://older.tail1234.ts.net", 1.0))
    passkeys.add(_passkey("https://newer.tail1234.ts.net", 2.0))
    assert page_address.address(config, passkeys, seen) == "https://newer.tail1234.ts.net"
    # A setting still comes first.
    config.apply({("wrapped", "link"): "https://old.example"})
    assert page_address.address(config, passkeys, seen) == "https://old.example"


@pytest.mark.parametrize("host, expected", [
    ("nova.tail1234.ts.net", "https://nova.tail1234.ts.net"),
    # Browsers send it in lower case, but a name is the same in any case.
    ("Nova.Tail1234.TS.net", "https://nova.tail1234.ts.net"),
    # Anything which isn't a machine's name on a tailnet, as Tailscale's https certificates only are.
    ("nova.tail1234.ts.net:8443", None),
    ("nova.tail1234.ts.net:443", None),
    ("127.0.0.1:8765", None),
    ("100.64.0.1", None),
    ("nova.example.com", None),
    ("ts.net", None),
    ("nova.ts.net.example.com", None),
    ("nova.tail1234.ts.net.", None),
    ("nova..ts.net", None),
    ("-nova.tail1234.ts.net", None),
    ("nova tail.ts.net", None),
    ("nova.tail1234.ts.net/evil", None),
    ("user@nova.tail1234.ts.net", None),
    ("", None),
    (None, None),
])
def test_only_a_machines_name_on_a_tailnet_is_taken_as_the_pages_address(host, expected):
    assert page_address.tailnet_address(host, "https") == expected


@pytest.mark.parametrize("proto", ["http", "", None, "https, http"])
def test_a_request_which_didnt_come_over_https_teaches_nothing(proto):
    assert page_address.tailnet_address("nova.tail1234.ts.net", proto) is None


def test_where_the_page_was_opened_is_kept_through_a_restart_and_told_once_when_it_changes(tmp_path, caplog):
    path = tmp_path / "page_address.json"
    changes = []
    seen = page_address.SeenAt(str(path), changed=lambda: changes.append(1))
    assert seen.address() == ""
    with caplog.at_level(logging.INFO):
        seen.note("nova.tail1234.ts.net", "https")
        seen.note("nova.tail1234.ts.net", "https")
    assert seen.address() == "https://nova.tail1234.ts.net" and changes == [1]
    assert caplog.text.count("https://nova.tail1234.ts.net") == 1
    assert page_address.SeenAt(str(path)).address() == "https://nova.tail1234.ts.net"
    # Nothing it won't take replaces it.
    seen.note("evil.example", "https")
    assert seen.address() == "https://nova.tail1234.ts.net" and changes == [1]
    seen.note("other.tail1234.ts.net", "https")
    assert seen.address() == "https://other.tail1234.ts.net" and changes == [1, 1]


def test_a_passkeys_page_can_approve_on_the_tailnet_and_elsewhere_only_while_the_password_address_does_everything():
    class Settings:
        def __init__(self, everything):
            self.everything = everything

        def section(self, name):
            assert name == "settings_page"
            return {} if self.everything is None else {"proxy_everything": self.everything}

    for everything, elsewhere in ((True, True), (False, False), (None, False), ("yes", False)):
        settings = Settings(everything)
        assert page_address.approves("https://nova.tail1234.ts.net", settings) is True
        assert page_address.approves("https://nova.example.com", settings) is elsewhere, everything
    assert page_address.approves("http://nova.tail1234.ts.net", Settings(False)) is False


@pytest.mark.parametrize("written", ["not json", json.dumps(["x"]), json.dumps({"address": "https://evil.example"}),
                                     json.dumps({"address": 5})])
def test_a_kept_address_which_isnt_one_it_would_have_learnt_is_read_as_none(tmp_path, written):
    path = tmp_path / "page_address.json"
    path.write_text(written)
    assert page_address.SeenAt(str(path)).address() == ""


def test_a_kept_address_which_cant_be_saved_is_still_used_until_a_restart(tmp_path, caplog):
    # A data folder which is a file can't be written in.
    (tmp_path / "data").write_text("")
    seen = page_address.SeenAt(str(tmp_path / "data" / "page_address.json"))
    with caplog.at_level(logging.WARNING):
        seen.note("nova.tail1234.ts.net", "https")
    assert seen.address() == "https://nova.tail1234.ts.net"
    assert "Couldn't keep" in caplog.text
