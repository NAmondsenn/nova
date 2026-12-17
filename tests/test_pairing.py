"""Tests for the pairing check: python -m voice_assistant.pairing, which the installers run."""

import logging
import os
import socket
import subprocess
import sys
import threading
import time

import pytest

from voice_assistant import pairing, paths, protocol
from voice_assistant.satellite_link import Stream

# Made up, as every value here is: the check is never pointed at a real brain.
PASSWORD = "Xq7-vR2kLm9_tW4zNp8BcJ"


class StandIn:
    """
    A brain on a spare local port, which answers each connection as it is told: "nova" shakes
    hands as the brain does, giving up on a satellite which doesn't prove its password within
    `patience` seconds, as the brain's own handshake does; "silent" says nothing; "closes"
    hangs up at once; "chatters" answers as something else entirely would.
    """

    def __init__(self, behaves="nova", passwords=None, patience=0.2):
        self.behaves = behaves
        self.passwords = {"kitchen": PASSWORD} if passwords is None else passwords
        self.patience = patience
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.address = f"127.0.0.1:{self.listener.getsockname()[1]}"
        # What admit gave or raised, for each connection, once it has ended.
        self.admitted = []
        self.done = threading.Event()
        self._held = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        if self.behaves == "silent":
            self._held.append(sock)
            return
        try:
            if self.behaves == "chatters":
                sock.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")
                time.sleep(0.5)
            elif self.behaves == "nova":
                sock.settimeout(self.patience)
                try:
                    self.admitted.append(protocol.admit(Stream(sock), self.passwords.get))
                except Exception as e:
                    self.admitted.append(e)
        finally:
            sock.close()
            self.done.set()

    def close(self):
        self.listener.close()
        for sock in self._held:
            sock.close()


@pytest.fixture
def stand_in():
    made = []

    def make(*args, **kwargs):
        made.append(StandIn(*args, **kwargs))
        return made[-1]

    yield make
    for each in made:
        each.close()


@pytest.fixture
def install(tmp_path, monkeypatch):
    """This install's two files, in a folder of the test's own, written as an installer would."""
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.yaml"))
    monkeypatch.setattr(paths, "SECRETS_FILE", str(tmp_path / ".env"))

    def write(address, name="kitchen", password=PASSWORD):
        lines = ["backend:"]
        if address is not None:
            lines.append(f'  address: "{address}"')
        if name is not None:
            lines.append(f'  satellite: "{name}"')
        (tmp_path / "config.yaml").write_text("\n".join(lines) + "\n")
        if password is not None:
            (tmp_path / ".env").write_text(f"NOVA_BACKEND_TOKEN={password}\n")

    write.folder = tmp_path
    return write


def closed_port():
    """A local address nothing listens on."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"127.0.0.1:{port}"


def check(capfd, caplog):
    """Runs the check as the installers do, giving its status and what it printed."""
    with caplog.at_level(logging.DEBUG):
        status = pairing.main()
    out, err = capfd.readouterr()
    return status, out, err


def test_a_brain_which_knows_the_satellite_and_its_password_says_so(install, stand_in, capfd, caplog):
    brain = stand_in()
    install(brain.address)

    status, out, err = check(capfd, caplog)

    assert status == pairing.WORKED == 0
    assert out == f"The brain at {brain.address} knows the kitchen satellite and its password.\n"
    assert err == ""


def test_the_check_is_never_let_in_and_waits_for_the_brain_to_let_go(install, stand_in, capfd, caplog):
    # Let in, it would be a satellite connected: a session made, and one of that name already
    # there pushed out. And hanging up on the brain's proof is what a wrong password looks
    # like to the brain, which would log it as one.
    brain = stand_in()
    install(brain.address)

    check(capfd, caplog)

    assert brain.done.wait(5)
    assert len(brain.admitted) == 1
    assert isinstance(brain.admitted[0], TimeoutError)


def test_the_brain_is_left_to_let_go_even_past_the_limit(install, stand_in, monkeypatch, capfd, caplog):
    # The answer is in by then: only the brain's log is at stake.
    monkeypatch.setattr(pairing, "LIMIT", 0.3)
    brain = stand_in(patience=1.0)
    install(brain.address)

    status, _, _ = check(capfd, caplog)

    assert status == pairing.WORKED
    assert brain.done.wait(5)
    assert isinstance(brain.admitted[0], TimeoutError)


def test_nothing_listening_at_the_address_says_so_and_points_at_tailscale(install, capfd, caplog):
    address = closed_port()
    install(address)

    status, out, _ = check(capfd, caplog)

    assert status == pairing.NO_ANSWER
    assert out == (f"Nothing answers at {address}. Check the address, and that Tailscale is on and signed in "
                   f"on this computer.\n")


def test_a_brain_whose_name_isnt_found_says_so_and_points_at_tailscale(install, monkeypatch, capfd, caplog):
    # Never looked up for real: the tests reach no network.
    def no_such_name(address, timeout=None):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(pairing.socket, "create_connection", no_such_name)
    install("nova:10400")

    status, out, _ = check(capfd, caplog)

    assert status == pairing.NO_ANSWER
    assert out == ("No computer called nova was found. Check the address, nova:10400, and that Tailscale is on "
                   "and signed in on this computer.\n")


@pytest.mark.parametrize("address", ["nova", "nova:", "nova:port", ":10400", "nova:0"])
def test_an_address_which_cant_be_one_says_how_one_is_written(install, capfd, caplog, address):
    install(address)

    status, out, _ = check(capfd, caplog)

    assert status == pairing.NO_ANSWER
    assert out == f"{address} isn't an address for the brain. It's the brain's name and port, like nova:10400.\n"


@pytest.mark.parametrize("behaves", ["closes", "chatters", "silent"])
def test_something_which_isnt_novas_brain_says_so(install, stand_in, monkeypatch, capfd, caplog, behaves):
    monkeypatch.setattr(pairing, "LIMIT", 0.5)
    brain = stand_in(behaves)
    install(brain.address)

    began = time.monotonic()
    status, out, _ = check(capfd, caplog)

    assert time.monotonic() - began < 3
    assert status == pairing.NOT_NOVA
    assert out == (f"Something at {brain.address} answered, but not as Nova's brain does. Check the address, and "
                   f"that Nova is running on the brain.\n")


def test_a_name_the_brain_doesnt_know_says_where_to_add_it(install, stand_in, capfd, caplog):
    brain = stand_in(passwords={"bedroom": PASSWORD})
    install(brain.address)

    status, out, _ = check(capfd, caplog)

    assert status == pairing.UNKNOWN_NAME
    assert out == ("The brain doesn't know a satellite called kitchen. Add it on the settings page, under "
                   "Satellites, or give the name it was added as.\n")


def test_a_wrong_password_says_how_to_get_another(install, stand_in, capfd, caplog):
    brain = stand_in()
    install(brain.address, password="Hd3_yT6wQe1-sK5uVa0GmZ")

    status, out, _ = check(capfd, caplog)

    assert status == pairing.WRONG_PASSWORD
    assert out == ("This satellite's password isn't the one the brain has for it. Press New password beside "
                   "kitchen on the settings page, under Satellites, and give the one it shows.\n")
    # Hung up on as soon as the brain's proof didn't match, which the brain logs as a wrong password.
    assert brain.done.wait(5)
    assert isinstance(brain.admitted[0], ConnectionError)


def test_with_no_name_set_the_satellite_is_named_as_its_computer_is(install, stand_in, capfd, caplog):
    brain = stand_in(passwords={socket.gethostname(): PASSWORD})
    install(brain.address, name=None)

    status, _, _ = check(capfd, caplog)

    assert status == pairing.WORKED


def test_settings_which_cant_be_read_name_their_file(install, capfd, caplog):
    install("nova:10400")
    (install.folder / "config.yaml").write_text("backend: [nova\n")

    status, out, _ = check(capfd, caplog)

    assert status == pairing.CANT_READ
    assert out.startswith(f"Nova's settings can't be used: {install.folder / 'config.yaml'} isn't valid YAML")
    assert out.endswith(". Run the set-up again.\n")


def test_a_password_file_which_cant_be_read_is_named(install, capfd, caplog):
    install("nova:10400", password=None)

    status, out, _ = check(capfd, caplog)

    assert status == pairing.CANT_READ
    assert out == (f"Couldn't read the password file, {install.folder / '.env'} (No such file or directory). "
                   f"Run the set-up again.\n")


def test_a_password_file_with_no_password_in_it_is_named(install, capfd, caplog):
    install("nova:10400")
    (install.folder / ".env").write_text("SOMETHING_ELSE=1\n")

    status, out, _ = check(capfd, caplog)

    assert status == pairing.CANT_READ
    assert out == f"There's no password in {install.folder / '.env'}. Run the set-up again.\n"


def test_settings_with_no_address_for_the_brain_are_named(install, capfd, caplog):
    install(None)

    status, out, _ = check(capfd, caplog)

    assert status == pairing.CANT_READ
    assert out == f"There's no address for the brain in {install.folder / 'config.yaml'}. Run the set-up again.\n"


def test_run_twice_it_says_the_same_and_leaves_nothing(install, stand_in, capfd, caplog):
    brain = stand_in()
    install(brain.address)
    before = sorted(os.listdir(install.folder))

    first = check(capfd, caplog)
    second = check(capfd, caplog)

    assert first == second
    assert first[0] == pairing.WORKED
    assert sorted(os.listdir(install.folder)) == before


@pytest.mark.parametrize("outcome", ["worked", "wrong", "unknown", "no_answer", "not_nova", "cant_read"])
def test_the_password_is_never_printed_or_logged(install, stand_in, monkeypatch, capfd, caplog, outcome):
    monkeypatch.setattr(pairing, "LIMIT", 0.5)
    password = PASSWORD
    if outcome == "no_answer":
        address = closed_port()
    else:
        brain = stand_in("silent" if outcome == "not_nova" else "nova",
                         passwords={} if outcome == "unknown" else {"kitchen": PASSWORD})
        address = brain.address
    if outcome == "wrong":
        password = "Hd3_yT6wQe1-sK5uVa0GmZ"
    install(address, password=password)
    if outcome == "cant_read":
        (install.folder / "config.yaml").write_text("backend: [nova\n")

    status, out, err = check(capfd, caplog)

    assert status != 1
    said = out + err + "\n".join(record.getMessage() for record in caplog.records)
    # Not the whole of it, nor any piece of it long enough to mean anything.
    pieces = {password[start:start + 6] for start in range(len(password) - 5)}
    assert [piece for piece in pieces if piece in said] == []


def test_the_check_starts_with_no_sound_screen_or_platform_packages(install, capfd, caplog):
    # A PC or a Mac runs it as soon as the packages are in, and a Pi may have no sound card: so
    # nothing it imports may need a microphone, a speaker, a screen or the platform's own packages.
    address = closed_port()
    install(address)
    blocked = ["sounddevice", "soundfile", "soxr", "numpy", "scipy", "openwakeword", "onnxruntime", "objc", "AppKit",
               "Foundation", "Quartz", "AVFoundation", "CoreAudio", "CoreMedia", "CoreText", "MediaPlayer",
               "LocalAuthentication", "ApplicationServices", "Security", "comtypes", "winrt", "websocket",
               "zstandard", "pystray", "PIL", "anthropic", "requests"]
    script = (
        "import runpy, sys\n"
        f"sys.path.insert(0, {paths.PROJECT_DIRECTORY!r})\n"
        f"blocked = set({blocked!r})\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in blocked:\n"
        "            raise ImportError(f'{name} is not to be imported here')\n"
        "sys.meta_path.insert(0, Block())\n"
        "runpy.run_module('voice_assistant.pairing', run_name='__main__')\n")
    environment = dict(os.environ, NOVA_CONFIG=str(install.folder))

    ran = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60,
                         env=environment, cwd=str(install.folder))

    assert ran.stderr == ""
    assert ran.returncode == pairing.NO_ANSWER
    assert ran.stdout.startswith(f"Nothing answers at {address}.")
