"""
Mac Launcher Test
Checks the Mac's launcher (scripts/mac/launcher.py) with a satellite of the test's own, a small
Python script which exits with the codes it is given, run through a stand-in for Nova.app's
executable: that Quit ends the launcher with exit code 0, so launchd leaves it ended, and
Restart starts it again after the shortest wait; that the logon start does nothing while
"Start at login" is off; that only one launcher runs, and a second with --open asks the running
Nova to open its page; that SIGTERM (a logout, a deploy) gives the satellite its clean-up and
ends the launcher with 0; and that the satellite is run through Nova.app with Nova's folders set.
"""

import fcntl
import http.server
import importlib.machinery
import importlib.util
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import types

import pytest

import satellite

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(ROOT, "scripts", "mac", "launcher.py")

# The test's satellite: notes how it was run, then exits with the next of the codes in
# codes.json in its data folder. "wait" instead stays until SIGTERM, cleans up and exits 0;
# "ignore" stays and ignores SIGTERM.
FAKE_SATELLITE = r'''
import json, os, signal, sys, time
data = os.environ["NOVA_DATA"]
runs = os.path.join(data, "runs.jsonl")
with open(runs, "a") as file:
    file.write(json.dumps({"argv": sys.argv, "cwd": os.getcwd(), "config": os.environ.get("NOVA_CONFIG"),
                           "data": data, "through_app": os.environ.get("NOVA_THROUGH_APP"),
                           "pid": os.getpid()}) + "\n")
with open(runs) as file:
    number = len(file.readlines())
with open(os.path.join(data, "codes.json")) as file:
    codes = json.load(file)
code = codes[min(number, len(codes)) - 1]
if code in ("wait", "ignore"):
    def cleaned(signum, frame):
        open(os.path.join(data, "cleaned"), "w").close()
        sys.exit(0)
    signal.signal(signal.SIGTERM, cleaned if code == "wait" else signal.SIG_IGN)
    open(os.path.join(data, "ready"), "w").close()
    time.sleep(60)
sys.exit(code)
'''


def load_launcher():
    """Imports scripts/mac/launcher.py afresh, by its path."""
    loader = importlib.machinery.SourceFileLoader("mac_launcher", LAUNCHER)
    spec = importlib.util.spec_from_loader("mac_launcher", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Stop(Exception):
    """Ends the launcher's loop, which otherwise never does."""


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """
    A home folder of the test's own, laid out as install.sh lays out the Mac's: Nova.app's
    executable (a shell script which notes it was used and runs this Python), the app folder
    with the test's satellite, and the config and data folders. Returns a namespace with the
    folders, `codes(...)` to set the satellite's exit codes, `runs()` for how each run went, and
    `launch(argv, stop_after)` to run the launcher's main() here, with its waits noted in
    `waits` and the launcher stopped once it has started the satellite `stop_after` times.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    base = tmp_path / "Library" / "Application Support" / "Nova"
    app, config, data = base / "app", base / "config", base / "data"
    for folder in (app, config, data):
        folder.mkdir(parents=True)
    (app / "satellite.py").write_text(FAKE_SATELLITE)
    nova = tmp_path / "Applications" / "Nova.app" / "Contents" / "MacOS" / "Nova"
    nova.parent.mkdir(parents=True)
    nova.write_text(f'#!/bin/sh\nNOVA_THROUGH_APP="$0" exec "{sys.executable}" "$@"\n')
    nova.chmod(0o755)
    launcher = load_launcher()
    waits = []

    def runs():
        path = data / "runs.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def sleep(seconds):
        waits.append(seconds)
        if len(runs()) >= mac.stop_after:
            raise Stop

    monkeypatch.setattr(launcher, "time", types.SimpleNamespace(monotonic=time.monotonic, sleep=sleep))

    def codes(*values):
        (data / "codes.json").write_text(json.dumps(list(values)))

    def launch(argv=(), stop_after=2):
        mac.stop_after = stop_after
        try:
            return launcher.main(list(argv))
        except Stop:
            return "stopped"

    mac = types.SimpleNamespace(home=tmp_path, base=base, app=app, config=config, data=data, nova=nova,
                                launcher=launcher, waits=waits, runs=runs, codes=codes, launch=launch,
                                stop_after=2)
    codes(1)
    previous = signal.getsignal(signal.SIGTERM)
    yield mac
    signal.signal(signal.SIGTERM, previous)
    if launcher._lock is not None:
        launcher._lock.close()
    for name in ("launcher", "satellite-stderr"):
        for handler in list(logging.getLogger(name).handlers):
            logging.getLogger(name).removeHandler(handler)
            handler.close()


def run_launcher(mac, *argv):
    """Starts the launcher as launchd would, in a process of its own, with the test's home folder."""
    return subprocess.Popen([sys.executable, LAUNCHER, *argv], env=dict(os.environ, HOME=str(mac.home)),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def wait_for(path, seconds=20):
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} never came"
        time.sleep(0.05)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie which nobody has reaped yet counts as gone.
    try:
        with open(f"/proc/{pid}/stat") as file:
            return file.read().split(") ")[-1].split()[0] != "Z"
    except FileNotFoundError:
        return True


def test_quit_ends_the_launcher_with_zero(mac):
    # 0 is what launchd's KeepAlive {SuccessfulExit: false} leaves ended.
    mac.codes(satellite.QUIT_CODE)
    process = run_launcher(mac)
    _, stderr = process.communicate(timeout=30)
    assert process.returncode == 0, stderr
    assert len(mac.runs()) == 1
    assert "The satellite was quit, so the launcher ends" in (mac.data / "logs" / "launcher.log").read_text()
    launcher = mac.launcher
    assert launcher.QUIT_CODE == satellite.QUIT_CODE == 10
    assert launcher.RESTART_CODE == satellite.RESTART_CODE == 11
    assert launcher.NO_LOGON_MARK == os.path.basename(satellite.NO_LOGON_MARK) == "no_logon_start"


def test_restart_starts_it_again_after_the_shortest_wait(mac):
    # Two quick failures, so the next wait would be 8, then Restart, then a quick failure, which
    # starts the climb again from the bottom.
    mac.codes(1, 1, satellite.RESTART_CODE, 1)
    assert mac.launch(stop_after=4) == "stopped"
    assert mac.waits == [2, 4, 2, 2]


def test_logon_with_the_mark_does_nothing(mac):
    (mac.data / "logs").mkdir()
    (mac.data / "no_logon_start").write_text("")
    (mac.data / "running").write_text("{}")
    assert mac.launch(["--logon"]) == 0
    assert mac.runs() == []
    # Before anything: no lock taken, the running satellite's mark left alone.
    assert not (mac.data / "launcher.lock").exists()
    assert (mac.data / "running").exists()
    log = (mac.data / "logs" / "launcher.log").read_text()
    assert "Start at login" in log
    assert len(log.splitlines()) == 1
    # Without --logon (a deploy's start, or Nova.app opened by hand) the mark is his wish to run Nova.
    assert mac.launch([]) == "stopped"
    assert len(mac.runs()) == 2


class PressServer:
    """A local server answering the satellite's POST /open, noting what it was sent."""

    def __init__(self):
        self.requests = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                outer.requests.append({"line": self.requestline, "headers": dict(self.headers.items())})
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def test_only_one_launcher_and_open_asks_the_running_one(mac):
    server = PressServer()
    try:
        (mac.data / "logs").mkdir()
        (mac.data / "running").write_text(json.dumps({"press_port": server.port}))
        # The running launcher's lock, held as it holds it, by another open file.
        with open(mac.data / "launcher.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for argv in (["--logon"], []):
                assert mac.launch(argv) == 0
            assert server.requests == []
            assert mac.launch(["--open"]) == 0
            assert mac.runs() == []
            assert [request["line"] for request in server.requests] == ["POST /open HTTP/1.1"]
            assert server.requests[0]["headers"]["X-Nova-Press"] == "1"
        # The running satellite's mark isn't a second launcher's to take away.
        assert (mac.data / "running").exists()
        assert "already running" in (mac.data / "logs" / "launcher.log").read_text()
        # Once it's let go, the next launcher runs the satellite.
        assert mac.launch(["--open"]) == "stopped"
        assert len(mac.runs()) == 2
        assert len(server.requests) == 1
    finally:
        server.close()


def test_sigterm_ends_the_satellite_and_exits_zero(mac):
    # A logout or a deploy: the satellite is given SIGTERM and its clean-up (which puts the
    # microphone's level back on disk), and the launcher ends with 0, so launchd leaves it.
    mac.codes("wait")
    process = run_launcher(mac, "--logon")
    try:
        wait_for(mac.data / "ready")
        pid = mac.runs()[0]["pid"]
        process.send_signal(signal.SIGTERM)
        _, stderr = process.communicate(timeout=15)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == 0, stderr
    assert (mac.data / "cleaned").exists()
    assert not alive(pid)
    assert len(mac.runs()) == 1


def test_a_satellite_which_ignores_sigterm_is_ended_after_the_wait(mac, monkeypatch):
    monkeypatch.setattr(mac.launcher, "STOP_WAIT", 0.5)
    mac.codes("ignore")
    # SIGTERM to this process's main thread, which the launcher's main() runs in, once the
    # satellite is up.
    main = threading.main_thread().ident
    sender = threading.Thread(target=lambda: (wait_for(mac.data / "ready"), signal.pthread_kill(main, signal.SIGTERM)),
                              daemon=True)
    sender.start()
    started = time.monotonic()
    assert mac.launch(stop_after=5) == 0
    sender.join(5)
    assert time.monotonic() - started < 20
    assert not alive(mac.runs()[0]["pid"])
    assert len(mac.runs()) == 1
    assert mac.waits == []


def test_sigterm_between_runs_ends_the_launcher(mac):
    mac.codes(1)

    def sleep(seconds):
        mac.waits.append(seconds)
        signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)
        # Python runs the handler here, which ends the wait.
        for _ in range(100):
            time.sleep(0.01)
        raise Stop

    mac.launcher.time = types.SimpleNamespace(monotonic=time.monotonic, sleep=sleep)
    assert mac.launch() == 0
    assert mac.waits == [2]
    assert len(mac.runs()) == 1


def test_the_satellite_is_run_through_nova_app_with_the_folders_set(mac):
    assert mac.launch() == "stopped"
    runs = mac.runs()
    assert len(runs) == 2
    for run in runs:
        assert run["through_app"] == str(mac.nova)
        assert run["argv"] == [str(mac.app / "satellite.py")]
        assert run["cwd"] == str(mac.app)
        assert run["config"] == str(mac.config)
        assert run["data"] == str(mac.data)
    # What it put on stderr went to its own log.
    assert (mac.data / "logs" / "satellite-stderr.log").exists()


def test_without_nova_app_the_venvs_python_runs_it(mac):
    mac.nova.unlink()
    assert mac.launcher.program(str(mac.app)) == str(mac.app / "venv" / "bin" / "python3")


def test_sigterm_while_starting_up_ends_the_launcher(mac, monkeypatch):
    # The handler is the launcher's from the start: a SIGTERM before the first satellite (here,
    # while the lock is taken) never reaches the handler before it, and no satellite starts.
    before = []
    signal.signal(signal.SIGTERM, lambda signum, frame: before.append(signum))
    taken = mac.launcher.only_launcher

    def only_launcher(data):
        signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)
        return taken(data)

    monkeypatch.setattr(mac.launcher, "only_launcher", only_launcher)
    assert mac.launch() == 0
    assert before == []
    assert mac.runs() == []


def test_helper_threads_never_take_sigterm(mac, monkeypatch):
    masks = []
    copy = mac.launcher.copy_lines

    def copy_lines(stream, log):
        masks.append(signal.pthread_sigmask(signal.SIG_BLOCK, []))
        copy(stream, log)

    monkeypatch.setattr(mac.launcher, "copy_lines", copy_lines)
    assert mac.launch() == "stopped"
    assert len(masks) == 2
    assert all(signal.SIGTERM in mask for mask in masks)
    # And the main thread takes it again once they're started.
    assert signal.SIGTERM not in signal.pthread_sigmask(signal.SIG_BLOCK, [])
