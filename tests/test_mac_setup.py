"""
Mac Setup Test
Checks Nova's installer for a Mac, scripts/mac/setup.sh, by running it under bash in a home
folder of the test's, from a stand-in for the folder Nova's code is in, with the real
install.sh and stand-ins for macOS's tools (and for Python, pip and the network, none of which
is ever reached): what it installs and from where, what it writes, what it starts, and how
each way it can stop ends. Nothing here is a Mac, so the real proof is a new user on one.
"""

import os
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

from test_mac_scripts import STUBS as SIGNING_STUBS
from voice_assistant import mac_identity

ROOT = Path(__file__).parent.parent
MAC = ROOT / "scripts" / "mac"
SETUP = MAC / "setup.sh"

NEW_ID = mac_identity.NOVA_ID
COMMIT = "c" * 40
PASSWORD = "Not-a-real-password_0123456789"

# setup.sh installs with rsync, through install.sh, as every Mac can.
pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync")

# The Python the scripts look for, which no test machine has: python.org's 3.13.
PYTHON_ORG = "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13"

# Stand-ins for macOS's tools, each writing its command line to $STUB_LOG, on top of the ones
# install.sh's own tests sign and build with. launchd is a folder: an agent is loaded while
# $STUB_STATE/loaded/<label> is there, and something runs from it while running/<label> is.
# Nova runs while $STUB_STATE/nova is there: a kickstart of a loaded .start agent or an open
# makes it, pkill removes it, pgrep finds it.
STUBS = {
    **SIGNING_STUBS,
    "id": 'if [ "$1" = -u ]; then echo "${STUB_UID:-$(/usr/bin/id -u)}"; else /usr/bin/id "$@"; fi\n',
    "uname": 'case "$1" in -s) echo "${STUB_SYSTEM:-Darwin}" ;; -m) echo "${STUB_ARCH:-arm64}" ;; esac\n',
    "sysctl": 'echo "${STUB_ARM64:-1}"\n',
    "sw_vers": 'echo "${STUB_MACOS:-26.1}"\n',
    "xcode-select": 'if [ -n "${STUB_NO_TOOLS:-}" ]; then exit 2; fi\necho /Library/Developer/CommandLineTools\n',
    "launchctl": r'''
label="${2##*/}"
case "$1" in
    print)
        [ -e "$STUB_STATE/loaded/$label" ] || exit 113
        if [ -e "$STUB_STATE/running/$label" ]; then printf '\tstate = running\n'; else printf '\tstate = not running\n'; fi ;;
    bootstrap)
        label=$(basename "$3" .plist)
        if [ -n "${STUB_BOOTSTRAP_FAILS:-}" ]; then exit 5; fi
        : > "$STUB_STATE/loaded/$label" ;;
    bootout)
        [ -e "$STUB_STATE/loaded/$label" ] || exit 113
        rm -f "$STUB_STATE/loaded/$label" ;;
    kickstart)
        [ -e "$STUB_STATE/loaded/$label" ] || exit 113
        if [ -z "${STUB_NEVER_STARTS:-}" ]; then : > "$STUB_STATE/nova"; fi ;;
esac
''',
    "open": 'if [ -z "${STUB_NEVER_STARTS:-}" ]; then : > "$STUB_STATE/nova"; fi\n',
    "pgrep": 'if [ -e "$STUB_STATE/nova" ]; then exit 0; fi\nexit 1\n',
    "pkill": 'if [ -z "${STUB_NEVER_STOPS:-}" ]; then rm -f "$STUB_STATE/nova"; fi\n',
    "sleep": "/bin/sleep 0.01\n",
    "curl": "exit 7\n",
    "tccutil": 'if [ -n "${STUB_TCCUTIL_FAILS:-}" ]; then exit 1; fi\n',
    "defaults": "",
    "osascript": "",
    # python.org's Python, which only ever makes the environment: its python3 is VENV_PYTHON.
    "python3.13": r'''
if [ "$1" = -m ] && [ "$2" = venv ]; then
    mkdir -p "$3/bin" && cp "$STUB_VENV_PYTHON" "$3/bin/python3" && chmod 755 "$3/bin/python3"
fi
''',
}

# The environment's python3: pip, which installs nothing (or fails, with STUB_PIP_FAILS), and
# the brain's address and password being tried, which answers with the next line of
# $STUB_STATE/pairing ("<status> <sentence>") or else that it worked, and notes where it was
# run from and with which settings folder.
VENV_PYTHON = r'''#!/bin/bash
printf 'python3' >> "$STUB_LOG"; printf ' %s' "$@" >> "$STUB_LOG"; echo >> "$STUB_LOG"
if [ "$1" = -m ] && [ "$2" = pip ]; then
    if [ -n "${STUB_PIP_FAILS:-}" ]; then echo "ERROR: No matching distribution found for numpy" >&2; exit 1; fi
    exit 0
fi
if [ "$1" = -m ] && [ "$2" = voice_assistant.pairing ]; then
    printf '%s|%s|%s\n' "$PWD" "${NOVA_CONFIG:-}" "$#" >> "$STUB_STATE/tried"
    if [ -s "$STUB_STATE/pairing" ]; then
        line=$(head -n 1 "$STUB_STATE/pairing")
        tail -n +2 "$STUB_STATE/pairing" > "$STUB_STATE/pairing.rest"; mv "$STUB_STATE/pairing.rest" "$STUB_STATE/pairing"
        echo "${line#* }"
        exit "${line%% *}"
    fi
    echo "The brain at nova:10400 knows the mac satellite and its password."
    exit 0
fi
'''


def info_plist(bundle_id: str) -> str:
    return (MAC / "Info.plist").read_text().replace(mac_identity.PLACEHOLDER, bundle_id)


class Mac:
    """A user's home on a Mac, the folder Nova's code was put in, and stand-ins for macOS's tools."""

    def __init__(self, tmp_path: Path, clone: bool = False):
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.repo = tmp_path / "nova"
        self.stubs = tmp_path / "stubs"
        self.state = tmp_path / "state"
        self.log = tmp_path / "calls.log"
        for folder in (self.home, self.stubs, self.state / "loaded", self.state / "running",
                       self.repo / "scripts" / "mac" / "icons" / "Nova.iconset", self.repo / "voice_assistant"):
            folder.mkdir(parents=True)
        self.base = self.home / "Library" / "Application Support" / "Nova"
        self.app = self.base / "app"
        self.config = self.base / "config"
        self.data = self.base / "data"
        self.bundle = self.home / "Applications" / "Nova.app"
        self.agents = self.home / "Library" / "LaunchAgents"
        for name, body in STUBS.items():
            stub = self.stubs / name
            stub.write_text('#!/bin/bash\nprintf "%s" "$(basename "$0")" >> "$STUB_LOG"\nprintf " %s" "$@" >> "$STUB_LOG"\n'
                            'echo >> "$STUB_LOG"\n' + body)
            stub.chmod(0o755)
        (self.tmp / "venv-python3").write_text(VENV_PYTHON)
        self.log.write_text("")
        # Nova's code: the tree's own Mac scripts, looking for Python and openssl among the
        # stand-ins, and just enough beside them for install.sh to have something to install.
        for name in os.listdir(MAC):
            path = MAC / name
            if path.is_file():
                text = path.read_text().replace(PYTHON_ORG, str(self.stubs / "python3.13"))
                text = text.replace("openssl=/usr/bin/openssl", f"openssl={self.stubs}/openssl")
                (self.repo / "scripts" / "mac" / name).write_text(text)
        (self.repo / "scripts" / "mac" / "icons" / "Nova.iconset" / "icon_16x16.png").write_text("png")
        (self.repo / "satellite.py").write_text("code\n")
        (self.repo / "requirements-mac.txt").write_text("numpy==1\n")
        (self.repo / "RELEASE_COMMIT").write_text("$Format:%H$\n")
        self.commit = COMMIT
        if clone:
            self.git("init", "-q", "-b", "main")
            self.git("add", "-A")
            self.git("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "one")
            self.commit = self.git("rev-parse", "HEAD")
        else:
            # A release's download: no clone, and its commit filled in as git made the zip.
            (self.repo / "RELEASE_COMMIT").write_text(COMMIT + "\n")

    def git(self, *args) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def has_password(self, password: str = PASSWORD):
        """The password file, as an install wrote it."""
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / ".env").write_text(f"NOVA_BACKEND_TOKEN={password}\n")

    def env(self, **extra) -> dict:
        return {"HOME": str(self.home), "PATH": f"{self.stubs}:{os.environ['PATH']}", "STUB_LOG": str(self.log),
                "STUB_STATE": str(self.state), "STUB_STDIN": str(self.tmp / "security-stdin"),
                "STUB_PASSWORD": "0123456789abcdef0123456789abcdef", "STUB_VENV_PYTHON": str(self.tmp / "venv-python3"),
                "TMPDIR": str(self.tmp), **extra}

    def run(self, script: str = "setup.sh", answers: str = "", **extra) -> subprocess.CompletedProcess:
        self.log.write_text("")
        return subprocess.run(["bash", str(self.repo / "scripts" / "mac" / script)], cwd=str(self.tmp), env=self.env(**extra),
                              input=answers, capture_output=True, text=True, timeout=120)

    def calls(self, name: str = "") -> list:
        return [line for line in self.log.read_text().splitlines() if not name or line.split(" ")[0] == name]

    def loaded(self) -> list:
        return sorted(os.listdir(self.state / "loaded"))

    def agent_files(self) -> list:
        return sorted(os.listdir(self.agents)) if self.agents.exists() else []

    def running(self) -> bool:
        return (self.state / "nova").exists()

    def app_id(self):
        return mac_identity.installed_id(str(self.bundle))


def labels(bundle_id: str) -> list:
    return [bundle_id, bundle_id + ".start", bundle_id + ".update"]


def test_a_release_download_is_installed_started_and_noted_as_its_commit(tmp_path):
    # The only written way onto a Mac was a deploy from a third machine; install.sh by hand
    # noted no commit, so the Mac could never be updated, and started nothing.
    mac = Mac(tmp_path)
    mac.has_password()
    done = mac.run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert (mac.app / "COMMIT").read_text() == COMMIT + "\n"
    assert (mac.app / "satellite.py").read_text() == "code\n"
    # A new Mac gets the id new installs get, in Nova.app and in its three agents, and nothing else.
    assert mac.app_id() == NEW_ID
    assert mac.agent_files() == [label + ".plist" for label in labels(NEW_ID)]
    for label in labels(NEW_ID):
        assert plistlib.loads((mac.agents / f"{label}.plist").read_bytes())["Label"] == label
    assert mac.loaded() == [NEW_ID + ".start", NEW_ID + ".update"]
    # Started by the agent a deploy and an update start it with, once, after the install.
    assert mac.running()
    assert mac.calls("launchctl")[-1] == f"launchctl kickstart gui/{os.getuid()}/{NEW_ID}.start"
    said = done.stdout
    assert said.index("Installed\n") < said.index("== Starting Nova") < said.index("Nova is installed and running")
    # What macOS is about to ask, said before it asks.
    for words in ("whether Nova may use the microphone", '"Background Items Added"',
                  "System Settings, General, Login Items, Allow in the Background", "Accessibility", "Automation"):
        assert words in said
    assert done.stderr.count("Warning") == 1 and "no echo canceller" in done.stderr


def test_a_clone_installs_the_commit_itself_and_never_the_clones_git(tmp_path):
    # With .git in the code folder Nova takes the Mac for one it can't update.
    mac = Mac(tmp_path, clone=True)
    mac.has_password()
    (mac.repo / "satellite.py").write_text("changed and not committed\n")
    (mac.repo / "notes-of-my-own.txt").write_text("left lying in the folder\n")
    done = mac.run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert (mac.app / "COMMIT").read_text() == mac.commit + "\n" and len(mac.commit) == 40
    assert not (mac.app / ".git").exists()
    assert (mac.app / "satellite.py").read_text() == "code\n"
    assert not (mac.app / "notes-of-my-own.txt").exists()
    assert "This folder has changes of its own. What is installed is the commit as git has it, without them." in done.stdout
    # The copy it installed from is gone again.
    assert [path.name for path in mac.tmp.iterdir() if path.name.startswith("tmp.")] == []
    assert mac.running()


def test_a_folder_which_names_no_commit_installs_nothing(tmp_path):
    mac = Mac(tmp_path)
    (mac.repo / "RELEASE_COMMIT").write_text("$Format:%H$\n")
    done = mac.run()
    assert done.returncode == 1
    assert done.stderr.strip() == ("This folder doesn't say which version of Nova it holds: it is neither a git clone nor a "
                                   "release's download. Get Nova again from its page on GitHub and run this from there. "
                                   "Nothing was installed.")
    assert not mac.base.exists() and not mac.bundle.exists()
    assert {call.split(" ")[0] for call in mac.calls()} <= {"id", "uname", "xcode-select", "sw_vers"}


def test_run_again_it_is_a_repair_which_builds_nothing_and_asks_macos_nothing(tmp_path):
    mac = Mac(tmp_path)
    mac.has_password()
    assert mac.run().returncode == 0
    built = (mac.bundle / "Contents" / "MacOS" / "Nova").stat().st_mtime_ns
    (mac.app / "satellite.py").write_text("damaged\n")
    again = mac.run()
    assert again.returncode == 0, again.stdout + again.stderr
    # Nova was running, so it is stopped before anything is replaced, and started after.
    calls = mac.calls()
    stopped = next(index for index, call in enumerate(calls) if call.startswith("pkill"))
    installing = next(index for index, call in enumerate(calls) if call.startswith("security"))
    assert stopped < installing
    assert (mac.app / "satellite.py").read_text() == "code\n" and mac.running()
    # The same Nova.app, signed as it was: macOS keeps its permissions, and is told nothing new.
    assert (mac.bundle / "Contents" / "MacOS" / "Nova").stat().st_mtime_ns == built
    assert mac.calls("codesign") == [] and mac.calls("swiftc") == []
    assert not [call for call in mac.calls("launchctl") if " bootstrap " in call or " bootout " in call]
    assert "Nova is installed and running again. Its settings and its permissions are as they were." in again.stdout
    assert "What macOS does next" not in again.stdout
    assert mac.agent_files() == [label + ".plist" for label in labels(NEW_ID)]


def test_an_install_which_fails_starts_nova_again_and_says_so(tmp_path):
    mac = Mac(tmp_path)
    mac.has_password()
    assert mac.run().returncode == 0
    (mac.repo / "requirements-mac.txt").write_text("numpy==2.0\n")
    (mac.repo / "RELEASE_COMMIT").write_text("d" * 40 + "\n")
    failed = mac.run(STUB_PIP_FAILS="1")
    assert failed.returncode == 1
    assert "Nova was started again, as it was." in failed.stdout
    assert failed.stderr.strip().endswith("Nova couldn't be installed: the last lines above say why. Put that right and run this again.")
    assert "No matching distribution found for numpy" in failed.stderr
    assert mac.running()
    # No commit is noted for code which is only partly installed: the next run notes it.
    assert not (mac.app / "COMMIT").exists()


def test_with_no_password_yet_nova_is_installed_and_not_started(tmp_path):
    mac = Mac(tmp_path)
    done = mac.run()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Nova is installed, but it isn't started: this Mac has no password for the brain yet." in done.stdout
    assert not mac.running() and not [call for call in mac.calls("launchctl") if " kickstart " in call]
    assert (mac.app / "COMMIT").read_text() == COMMIT + "\n"


def test_a_nova_which_wont_start_says_where_to_look(tmp_path):
    mac = Mac(tmp_path)
    mac.has_password()
    failed = mac.run(STUB_NEVER_STARTS="1")
    assert failed.returncode == 1
    assert failed.stderr.strip().endswith("\n\nNova is installed, but it didn't start. Open Nova in your Applications folder; "
                                          f"if nothing happens, {mac.data}/logs/launcher.log says why.")


def test_it_waits_for_an_update_which_is_being_installed(tmp_path):
    # The update's own agent runs install.sh too: two at once would each replace the other's files.
    mac = Mac(tmp_path)
    mac.has_password()
    assert mac.run().returncode == 0
    (mac.state / "running" / f"{NEW_ID}.update").write_text("")
    (mac.app / "satellite.py").write_text("the update's\n")
    waited = mac.run()
    assert waited.returncode == 1
    assert waited.stderr.strip() == ("Nova is installing an update on this Mac right now. Give it a few minutes, then run "
                                     "this again. Nothing was changed.")
    assert (mac.app / "satellite.py").read_text() == "the update's\n" and mac.calls("pkill") == []


NO_PYTHON = ("Nova needs Python 3.13 from python.org, and this Mac hasn't got it. Download the macOS installer for Python "
             "3.13 (3.13 itself, not a newer one) from https://www.python.org/downloads/macos/ and run it, then run this "
             "again. Nothing was installed.")
NO_TOOLS = ("Nova needs Apple's Command Line Tools, and this Mac hasn't got them. Nothing was installed. Run this line, "
            "wait for its window to finish, then run this installer again: xcode-select --install")


@pytest.mark.parametrize("wrong, sentence", [
    ({"STUB_ARCH": "x86_64", "STUB_ARM64": "0"},
     "Nova's Mac app needs a Mac with Apple silicon (an M1 or later), and this one has an Intel processor. Nothing was "
     "installed."),
    ({"STUB_ARCH": "x86_64", "STUB_ARM64": "1"},
     "Terminal is running as an Intel program (under Rosetta), and Nova has to be installed without it. Quit Terminal, "
     "select it in Finder, choose Get Info, untick Open using Rosetta, then run this again. Nothing was installed."),
    ({"STUB_SYSTEM": "Linux"}, "This is the installer for a Mac, and this isn't one. Nothing was installed."),
    ({"STUB_UID": "0"},
     "Run this as yourself, without sudo: Nova is installed for the user who runs it. Nothing was installed."),
    ({"STUB_NO_TOOLS": "1"}, NO_TOOLS),
    ("no python", NO_PYTHON)])
def test_what_the_mac_lacks_is_said_before_anything_is_written(tmp_path, wrong, sentence):
    # An Intel Mac got as far as an echo canceller it can't load; a Mac without the Command
    # Line Tools got a Nova.app which macOS calls Python; neither was told.
    mac = Mac(tmp_path)
    mac.has_password()
    if wrong == "no python":
        (mac.stubs / "python3.13").unlink()
        wrong = {}
    before = sorted(str(path) for path in mac.home.rglob("*"))
    refused = mac.run(**wrong)
    assert refused.returncode == 1
    assert refused.stderr.strip() == sentence and refused.stdout == ""
    assert sorted(str(path) for path in mac.home.rglob("*")) == before
    # Nothing was run but the looks themselves.
    assert {call.split(" ")[0] for call in mac.calls()} <= {"id", "uname", "sysctl", "xcode-select"}
    assert "python3" not in mac.log.read_text() and "git" not in mac.log.read_text()


@pytest.mark.parametrize("macos, warned", [("15.6.1", True), ("13.0", True), ("26.0", False), ("27.1", False)])
def test_an_older_macos_is_warned_as_untried_and_installed_all_the_same(tmp_path, macos, warned):
    mac = Mac(tmp_path)
    mac.has_password()
    done = mac.run(STUB_MACOS=macos)
    assert done.returncode == 0, done.stdout + done.stderr
    warning = f"Nova's Mac app has only been tried on macOS 26. This Mac has macOS {macos}, so some of it may not work here."
    assert (warning in done.stdout) is warned
    assert mac.running()


def test_the_checks_come_before_the_code_is_looked_at_or_anything_is_stopped():
    script = SETUP.read_text()
    run = script[script.index("\ncheck_mac\n"):]
    assert run.index("\ncheck_mac\n") < run.index("\nfind_code\n") < run.index("stop_nova") < run.index("install.sh")
    # python.org's 3.13 by its own path, as install.sh has it: never whichever python3 is first on the PATH.
    assert f"python={PYTHON_ORG}\n" in script and f"python={PYTHON_ORG}\n" in (MAC / "install.sh").read_text()
