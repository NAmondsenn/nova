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
    # Notes which id the Nova.app in place carried as it was called; with STUB_LOCKS_APPLICATIONS
    # it then closes ~/Applications, so the new Nova.app can't be moved into place.
    "tccutil": r'''
grep -A 1 CFBundleIdentifier "$HOME/Applications/Nova.app/Contents/Info.plist" 2> /dev/null | tail -n 1 >> "$STUB_STATE/tccutil-saw"
if [ -n "${STUB_LOCKS_APPLICATIONS:-}" ]; then chmod 555 "$HOME/Applications"; fi
if [ -n "${STUB_TCCUTIL_FAILS:-}" ]; then exit 1; fi
''',
    "defaults": "",
    # Asked to quit as macOS asks an app to, Nova turns a microphone it muted back on as it
    # goes, and takes away the two files which say it had: with STUB_QUIT_WORKS, so does this.
    "osascript": r'''
if [ -n "${STUB_QUIT_WORKS:-}" ]; then
    rm -f "$STUB_STATE/nova" "$HOME/Library/Application Support/Nova/data/mic_muted_until.json" \
        "$HOME/Library/Application Support/Nova/data/mic_level_before_mute.json"
fi
''',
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
    env >> "$STUB_STATE/environment"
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

    def __init__(self, tmp_path: Path, clone: bool = False, nova_id: str = NEW_ID):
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
        self.code_gives(nova_id)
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

    def code_gives(self, nova_id: str):
        """Has the code in the folder give a new install this id: code from before the id changed, or after."""
        stop = self.repo / "scripts" / "mac" / "stop_nova.sh"
        text = (MAC / "stop_nova.sh").read_text()
        assert text.count(f'nova_id="{NEW_ID}"') == 1
        stop.write_text(text.replace(f'nova_id="{NEW_ID}"', f'nova_id="{nova_id}"'))

    def git(self, *args) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def has_password(self, password: str = PASSWORD):
        """The password file, as an install wrote it."""
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / ".env").write_text(f"NOVA_BACKEND_TOKEN={password}\n")

    def settings(self) -> dict:
        """What Nova makes of the settings file the installer wrote, as the satellite reads it."""
        from voice_assistant.config import Config

        section = Config(path=str(self.config / "config.yaml")).section
        return {"address": section("backend")["address"], "satellite": section("backend")["satellite"],
                "trigger": section("satellite")["trigger"]}

    def brain_says(self, *answers):
        """What the brain's address and password being tried answers, in turn, as "<status> <sentence>"."""
        (self.state / "pairing").write_text("".join(answer + "\n" for answer in answers))

    def tried(self) -> list:
        path = self.state / "tried"
        return path.read_text().splitlines() if path.exists() else []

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


NO_PYTHON = ("Nova needs Python 3.13 from python.org, and this Mac doesn't have it. Download the macOS installer for Python "
             "3.13 (3.13 itself, not a newer one) from https://www.python.org/downloads/macos/ and run it, then run this "
             "again. Nothing was installed.")
NO_TOOLS = ("Nova needs Apple's Command Line Tools, and this Mac doesn't have them. Nothing was installed. Run this line, "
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


NEW_MAC = f"brain.example.ts.net:10400\nstudy-mac\n{PASSWORD}\n"


def mode(path) -> int:
    return path.stat().st_mode & 0o777


def test_a_new_mac_is_asked_where_the_brain_is_what_to_call_itself_and_its_password(tmp_path):
    # install.sh wrote "nova:10400" and "mac" unasked, and never the password: a brain of
    # another name, or a second Mac, meant editing two files by hand.
    mac = Mac(tmp_path)
    done = mac.run(answers=NEW_MAC)
    assert done.returncode == 0, done.stdout + done.stderr
    assert mac.settings() == {"address": "brain.example.ts.net:10400", "satellite": "study-mac", "trigger": "push_to_talk"}
    assert (mac.config / ".env").read_text() == f"NOVA_BACKEND_TOKEN={PASSWORD}\n"
    # His alone, as install.sh closes them: the folders 700, the two files 600.
    assert [mode(mac.base), mode(mac.config)] == [0o700, 0o700]
    assert [mode(mac.config / ".env"), mode(mac.config / "config.yaml")] == [0o600, 0o600]
    # The address and the password are tried once, by the one command for it, as its report
    # says to call it: from the code folder, with the settings folder named, and no arguments.
    assert mac.tried() == [f"{mac.app}|{mac.config}|2"]
    assert mac.calls("python3")[-1] == "python3 -m voice_assistant.pairing"
    said = done.stdout
    assert said.index("Installed\n") < said.index("The brain at nova:10400 knows the mac satellite and its password.") < said.index(
        "Nova is installed and running")
    # Said before the questions: what has to be true of the brain and of this Mac first.
    assert said.index("press Update Nova on the settings page first") < said.index("The brain's address")
    assert "Tailscale must be on and signed in on this Mac." in said
    assert mac.running()


def test_the_password_is_never_shown_handed_to_a_program_or_left_anywhere_but_its_file(tmp_path):
    mac = Mac(tmp_path)
    mac.brain_says("7 This satellite's password isn't the one the brain has for it. Press New password beside mac.")
    other = "Another-password_9876543210"
    done = mac.run(answers=f"\n\n{PASSWORD}\n{other}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (mac.config / ".env").read_text() == f"NOVA_BACKEND_TOKEN={other}\n"
    for password in (PASSWORD, other):
        assert password not in done.stdout and password not in done.stderr
        # Every stand-in notes its whole command line, and the check its whole environment.
        assert password not in mac.log.read_text()
        assert password not in (mac.state / "environment").read_text()
    # Nothing under the home folder or beside the code holds it but the one file.
    holding = [str(path) for folder in (mac.home, mac.repo, mac.state) for path in folder.rglob("*")
               if path.is_file() and (PASSWORD.encode() in path.read_bytes() or other.encode() in path.read_bytes())]
    assert holding == [str(mac.config / ".env")]
    assert sorted(path.name for path in mac.config.iterdir()) == [".env", "config.yaml", "signing-password"]
    # In the script itself the password is only ever in a variable of the shell's own: read
    # by read -s, weighed by case and test, and written by printf, none of which is a program.
    script = "\n".join(line for line in SETUP.read_text().splitlines() if not line.lstrip().startswith("#"))
    used = [line.strip() for line in script.splitlines() if "$password" in line or "${password" in line or "${#password" in line]
    assert used and all(line.startswith(("printf 'NOVA_BACKEND_TOKEN=%s\\n' \"$password\"", 'line="NOVA_BACKEND_TOKEN=$password"',
                                         'case "$password" in', 'if [ -z "$password" ]', "if [ ${#password} -ge 16 ]",
                                         "password=${password"))
                        for line in used), used
    assert "read -rs password" in script and "umask 077" in script
    for never in ("set -x", "export ", "tee ", "history"):
        assert never not in script


def test_a_password_which_isnt_whole_is_asked_again_and_return_alone_leaves_it_for_later(tmp_path):
    mac = Mac(tmp_path)
    done = mac.run(answers="\n\nshort\n\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("That isn't the whole password: it's at least 16 letters, digits, '-' and '_', as the "
                             "settings page shows it.") == 1
    # The defaults, said in the questions, are what Return alone takes.
    assert mac.settings() == {"address": "nova:10400", "satellite": "mac", "trigger": "push_to_talk"}
    assert not (mac.config / ".env").exists()
    assert "Nova is installed, but it isn't started: this Mac has no password for the brain yet." in done.stdout
    assert mac.tried() == [] and not mac.running()


def test_an_address_or_a_name_which_couldnt_be_one_is_asked_again(tmp_path):
    # Each is written between quotes into the settings file, so nothing which could end the
    # quotes is ever written.
    mac = Mac(tmp_path)
    done = mac.run(answers=f'nova" :10400\nnova:10400\nMy Mac\n-mac\nmac-2\n{PASSWORD}\n')
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("An address is the brain's name and port, like nova:10400.") == 1
    assert done.stdout.count("A name is lower-case letters, digits and hyphens, like mac or study-mac.") == 2
    assert mac.settings() == {"address": "nova:10400", "satellite": "mac-2", "trigger": "push_to_talk"}


OWN_SETTINGS = """# Settings of this Mac's own.
backend:
    # Where the brain is.
    address: "nova:10400"
    satellite: mac
computer:
    home_network: "192.0.2.0/24"
satellite:
    trigger: "push_to_talk"
"""


def test_settings_and_a_password_already_there_are_kept_at_return(tmp_path):
    mac = Mac(tmp_path)
    mac.config.mkdir(parents=True)
    (mac.config / "config.yaml").write_text(OWN_SETTINGS)
    (mac.config / ".env").write_text(f"FEISHIN_REMOTE_PASSWORD=another-secret\nNOVA_BACKEND_TOKEN={PASSWORD}\n")
    done = mac.run(answers="\n\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "This Mac is set to reach the brain at nova:10400, as mac. Keep that? [Y/n]" in done.stdout
    assert "This Mac already has a password for the brain. Keep it? [Y/n]" in done.stdout
    assert (mac.config / "config.yaml").read_text() == OWN_SETTINGS
    assert (mac.config / ".env").read_text() == f"FEISHIN_REMOTE_PASSWORD=another-secret\nNOVA_BACKEND_TOKEN={PASSWORD}\n"
    assert "The brain's address" not in done.stdout and "not shown" not in done.stdout
    # Tried all the same, so a repair says whether the brain still knows this Mac.
    assert len(mac.tried()) == 1 and mac.running()


def test_new_ones_asked_for_change_only_their_own_lines(tmp_path):
    mac = Mac(tmp_path)
    mac.config.mkdir(parents=True)
    (mac.config / "config.yaml").write_text(OWN_SETTINGS)
    (mac.config / ".env").write_text("FEISHIN_REMOTE_PASSWORD=another-secret\nNOVA_BACKEND_TOKEN=the-old-one-0123456789\n")
    other = "Another-password_9876543210"
    done = mac.run(answers=f"n\nbrain:10400\n\nn\n{other}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    # The address is new, the name kept at Return, and every other line as it was, laid out as it was.
    assert (mac.config / "config.yaml").read_text() == OWN_SETTINGS.replace(
        '    address: "nova:10400"\n    satellite: mac\n', '    address: "brain:10400"\n    satellite: "mac"\n')
    assert mac.settings() == {"address": "brain:10400", "satellite": "mac", "trigger": "push_to_talk"}
    assert (mac.config / ".env").read_text() == f"FEISHIN_REMOTE_PASSWORD=another-secret\nNOVA_BACKEND_TOKEN={other}\n"
    assert mode(mac.config / ".env") == 0o600 and mode(mac.config / "config.yaml") == 0o600
    assert sorted(path.name for path in mac.config.iterdir()) == [".env", "config.yaml", "signing-password"]


@pytest.mark.parametrize("before, after", [
    ('computer:\n  home_network: "192.0.2.0/24"\n',
     'computer:\n  home_network: "192.0.2.0/24"\nbackend:\n  address: "brain:10400"\n  satellite: "study-mac"\n'),
    ('backend:\n   address: nova:10400\n   port: 10400\n',
     'backend:\n   satellite: "study-mac"\n   address: "brain:10400"\n   port: 10400\n'),
    ("backend:\n", 'backend:\n  address: "brain:10400"\n  satellite: "study-mac"\n')])
def test_settings_which_lack_the_address_or_the_name_are_given_them_where_they_belong(tmp_path, before, after):
    mac = Mac(tmp_path)
    mac.config.mkdir(parents=True)
    (mac.config / "config.yaml").write_text(before)
    done = mac.run(answers=f"brain:10400\nstudy-mac\n{PASSWORD}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    # Nothing whole to keep, so nothing is offered to be kept.
    assert "Keep that?" not in done.stdout
    assert (mac.config / "config.yaml").read_text() == after
    assert mac.settings()["address"] == "brain:10400" and mac.settings()["satellite"] == "study-mac"


def test_settings_the_shell_cant_rewrite_are_left_alone_and_said(tmp_path):
    mac = Mac(tmp_path)
    mac.config.mkdir(parents=True)
    one_line = 'backend: {address: "nova:10400", satellite: "mac"}\n'
    (mac.config / "config.yaml").write_text(one_line)
    done = mac.run(answers=f"brain:10400\nmac\n{PASSWORD}\n")
    assert done.returncode == 1
    assert (mac.config / "config.yaml").read_text() == one_line
    assert done.stderr.strip() == (f"{mac.config}/config.yaml isn't laid out as Nova writes it, so the brain's address and this "
                                   "Mac's name weren't written. Put them there by hand, under backend, as address and "
                                   "satellite, then run this again. Nothing was installed.")
    assert not mac.app.exists()


NO_ANSWER = "4 Nothing answers at nvoa:10400. Check the address, and that Tailscale is on and signed in on this computer."
UNKNOWN = ("6 The brain doesn't know a satellite called mac. Add it on the settings page, under Satellites, or give the "
           "name it was added as.")
WRONG = ("7 This satellite's password isn't the one the brain has for it. Press New password beside study-mac on the "
         "settings page, under Satellites, and give the one it shows.")


def test_what_the_brain_makes_of_each_answer_is_shown_and_that_question_asked_again(tmp_path):
    # Nothing tried the address or the password: a typing slip was found out only by Nova
    # sitting grey in the menu bar.
    mac = Mac(tmp_path)
    mac.brain_says(NO_ANSWER, UNKNOWN, WRONG)
    other = "Another-password_9876543210"
    done = mac.run(answers=f"nvoa:10400\n\n{PASSWORD}\nnova:10400\nstudy-mac\n{other}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    said = done.stdout
    places = [said.index(words) for words in (
        NO_ANSWER[2:], "The brain's address (Return alone leaves it as it is)", UNKNOWN[2:],
        "This Mac's name for the brain (Return alone leaves it as it is)", WRONG[2:],
        "The password (not shown as it's typed; Return alone leaves it as it is)",
        "The brain at nova:10400 knows the mac satellite and its password.", "Nova is installed and running")]
    assert places == sorted(places)
    assert len(mac.tried()) == 4
    assert mac.settings() == {"address": "nova:10400", "satellite": "study-mac", "trigger": "push_to_talk"}
    assert (mac.config / ".env").read_text() == f"NOVA_BACKEND_TOKEN={other}\n"
    # Started once, after the last try.
    assert [call for call in mac.calls("launchctl") if " kickstart " in call] == [
        f"launchctl kickstart gui/{os.getuid()}/{NEW_ID}.start"]
    assert mac.calls().index("python3 -m voice_assistant.pairing") < mac.calls().index(
        f"launchctl kickstart gui/{os.getuid()}/{NEW_ID}.start")


def test_return_alone_at_a_question_asked_again_leaves_it_and_nova_is_started(tmp_path):
    # The brain may only be switched off: Nova keeps trying it, and says so on its icon.
    mac = Mac(tmp_path)
    mac.brain_says(NO_ANSWER)
    done = mac.run(answers=NEW_MAC + "\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Left as it is. Nova keeps trying the brain, and its icon says so while it can't reach it." in done.stdout
    assert len(mac.tried()) == 1 and mac.running()
    assert mac.settings()["address"] == "brain.example.ts.net:10400"


@pytest.mark.parametrize("answer", ["1 Couldn't try the brain's address and password (ImportError).", "1 ", "99 something new"])
def test_a_try_which_couldnt_be_made_never_stops_an_install(tmp_path, answer):
    # Code from before the check was written has no such command: Python then exits 1.
    mac = Mac(tmp_path)
    mac.brain_says(answer)
    done = mac.run(answers=NEW_MAC)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Couldn't try the brain's address and the password, so they are left as they were given." in done.stdout
    assert len(mac.tried()) == 1 and mac.running()


def test_settings_the_check_cant_read_are_said_and_nova_isnt_started(tmp_path):
    mac = Mac(tmp_path)
    mac.brain_says("3 Nova's settings can't be used: backend should be a section. Run the set-up again.")
    done = mac.run(answers=NEW_MAC)
    assert done.returncode == 1
    assert "Nova's settings can't be used: backend should be a section. Run the set-up again." in done.stdout
    assert not mac.running()


# An id which isn't the one new installs get: what a Mac installed by earlier code goes by.
OTHER_ID = "org.example.nova"

MOVE_SAID = (f"Nova on this Mac was installed under an earlier id, {OTHER_ID}. This installer moves it to the id every "
             f"install now has, {NEW_ID}.")


def installed_before(tmp_path) -> Mac:
    """A Mac whose Nova was installed, and is running, under another id, by code which gave that one - and
    the code in the folder now, which gives the new."""
    mac = Mac(tmp_path, nova_id=OTHER_ID)
    done = mac.run(answers=f"\n\n{PASSWORD}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert mac.app_id() == OTHER_ID and mac.agent_files() == [label + ".plist" for label in labels(OTHER_ID)]
    assert mac.loaded() == [OTHER_ID + ".start", OTHER_ID + ".update"] and mac.running()
    mac.code_gives(NEW_ID)
    (mac.repo / "RELEASE_COMMIT").write_text("d" * 40 + "\n")
    return mac


def snapshot(mac) -> dict:
    """Every file of Nova.app and of the LaunchAgents, by its bytes and the time it was written."""
    return {str(path): (path.read_bytes(), path.stat().st_mtime_ns)
            for folder in (mac.bundle, mac.agents) for path in sorted(folder.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("told", [["--from-update"], ["--from-update", "--move-id"], ["--move-id", "--from-update"]])
def test_an_update_into_this_code_moves_nothing_on_a_mac_under_an_earlier_id(tmp_path, told):
    # The heart of it: the update which brings the new id in the code is run by the old
    # helper, unattended. It must find the Mac's own id and leave everything of it alone:
    # the same Nova.app, unsigned again by nobody, the same three agents, nothing loaded or removed.
    mac = installed_before(tmp_path)
    before = snapshot(mac)
    mac.log.write_text("")
    update = subprocess.run(["bash", str(mac.repo / "scripts" / "mac" / "install.sh"), "--source", str(mac.repo), *told],
                            env=mac.env(), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    assert update.returncode == 0, update.stdout + update.stderr
    assert update.stdout.splitlines()[-1] == "Installed"
    assert snapshot(mac) == before
    assert mac.app_id() == OTHER_ID and mac.loaded() == [OTHER_ID + ".start", OTHER_ID + ".update"]
    for never in ("codesign", "swiftc", "tccutil", "defaults"):
        assert mac.calls(never) == []
    assert not [call for call in mac.calls("launchctl") if " bootstrap " in call or " bootout " in call]
    assert NEW_ID not in update.stdout + update.stderr + mac.log.read_text()
    assert "Nova.app is as nova_launcher.swift, Info.plist, its icons and its signing say" in update.stdout


def test_a_mac_under_an_earlier_id_is_told_what_moving_costs_and_nothing_moves_without_a_yes(tmp_path):
    mac = installed_before(tmp_path)
    before = snapshot(mac)
    for answers in ("", "\n", "n\n", "maybe\n"):
        refused = mac.run(answers=answers)
        assert refused.returncode == 1
        said = refused.stdout
        assert MOVE_SAID in said
        assert ("Nova will be asked for its three permissions once more: the microphone as it starts, Accessibility when "
                "you next ask it to close a window, and Automation when you next ask it to shut down or restart the "
                "Mac.") in said
        assert refused.stderr.strip() == ("Nothing was changed. Nova goes on working and updating as it is; run this again "
                                          "when you want to move it.")
        # Not so much as stopped.
        assert snapshot(mac) == before and mac.running()
        assert mac.calls("pkill") == [] and mac.calls("tccutil") == [] and mac.calls("rsync") == []
        assert "The brain's address" not in said and "Keep" not in said


def test_at_a_yes_the_mac_is_moved_to_the_new_id_with_its_certificate_settings_and_password_kept(tmp_path):
    mac = installed_before(tmp_path)
    keychain = mac.data / "signing" / "nova-signing.keychain-db"
    kept = {path: path.read_bytes() for path in (mac.config / "config.yaml", mac.config / ".env",
                                                 mac.config / "signing-password")}
    made = keychain.stat().st_mtime_ns
    (mac.data / "update" / "previous" / "Nova.app").mkdir(parents=True)
    moved = mac.run(answers="y\n\n\n")
    assert moved.returncode == 0, moved.stdout + moved.stderr
    assert mac.app_id() == NEW_ID
    # One launcher: the new id's three agents and no other; launchd holds the new two and none of the old.
    assert mac.agent_files() == [label + ".plist" for label in labels(NEW_ID)]
    assert mac.loaded() == [NEW_ID + ".start", NEW_ID + ".update"]
    # Signed with the Mac's own certificate, which was not made again.
    assert any(f"--keychain {keychain} --sign Nova Code Signing" in call for call in mac.calls("codesign"))
    assert not any(call.startswith("openssl req") for call in mac.calls()) and keychain.stat().st_mtime_ns == made
    for path, was in kept.items():
        assert path.read_bytes() == was
    # What macOS kept under the old id is cleared while the old Nova.app is still the one in place.
    assert f"tccutil reset All {OTHER_ID}" in mac.calls("tccutil") and f"defaults delete {OTHER_ID}" in mac.calls("defaults")
    assert OTHER_ID in (mac.state / "tccutil-saw").read_text().splitlines()[0]
    assert NEW_ID not in (mac.state / "tccutil-saw").read_text()
    assert not (mac.data / "update" / "previous").exists()
    # In order: Nova stopped, the new app signed, the old id forgotten, the new agents loaded,
    # the old taken out of launchd, and Nova started by the new one.
    calls = mac.calls()
    uid = os.getuid()
    order = [next(index for index, call in enumerate(calls) if call.startswith(start)) for start in (
        "pkill", "codesign --force --keychain", f"tccutil reset All {OTHER_ID}",
        f"launchctl bootstrap gui/{uid} {mac.agents}/{NEW_ID}.start.plist", f"launchctl bootout gui/{uid}/{OTHER_ID}",
        f"launchctl kickstart gui/{uid}/{NEW_ID}.start")]
    assert order == sorted(order)
    assert sorted(call for call in calls if " bootout " in call) == sorted(
        f"launchctl bootout gui/{uid}/{label}" for label in labels(OTHER_ID))
    assert mac.running() and (mac.app / "COMMIT").read_text() == "d" * 40 + "\n"
    said = moved.stdout
    assert "Nova is running under its new id, which macOS takes for an app it hasn't met." in said
    assert "It asks whether Nova may use the microphone." in said
    # Run again, it is a repair like any other: nothing to move, nothing asked of macOS.
    again = mac.run(answers="\n\n")
    assert again.returncode == 0, again.stdout + again.stderr
    assert "earlier id" not in again.stdout and mac.calls("codesign") == [] and mac.calls("tccutil") == []
    assert "Its settings and its permissions are as they were." in again.stdout


def test_a_move_whose_new_app_cant_be_built_leaves_the_mac_whole_under_the_id_it_had(tmp_path):
    mac = installed_before(tmp_path)
    before = snapshot(mac)
    (mac.stubs / "swiftc").write_text("#!/bin/bash\necho 'error: no such module' >&2\nexit 1\n")
    failed = mac.run(answers="y\n\n\n")
    assert failed.returncode == 1
    assert (f"Nova.app couldn't be built under its new id, so Nova is as it was, under {OTHER_ID} with its LaunchAgents "
            "and its permissions: nothing was moved.") in failed.stderr
    assert snapshot(mac) == before and mac.app_id() == OTHER_ID
    assert mac.loaded() == [OTHER_ID + ".start", OTHER_ID + ".update"]
    assert mac.calls("tccutil") == [] and mac.calls("defaults") == []
    # Started again by the agent it has, and told so.
    assert mac.running() and "Nova was started again, as it was." in failed.stdout
    assert mac.calls("launchctl")[-1] == f"launchctl kickstart gui/{os.getuid()}/{OTHER_ID}.start"


def test_a_move_whose_new_app_cant_be_put_in_place_keeps_the_old_one_and_its_agents(tmp_path):
    mac = installed_before(tmp_path)
    before = snapshot(mac)
    try:
        failed = mac.run(answers="y\n\n\n", STUB_LOCKS_APPLICATIONS="1")
    finally:
        (mac.home / "Applications").chmod(0o755)
    assert failed.returncode == 1
    assert (f"Nova.app couldn't be put in place under its new id, so Nova is still under {OTHER_ID} with its LaunchAgents, "
            "and nothing else was moved. macOS had already been told to forget its permissions, so it asks for them "
            "again.") in failed.stderr
    assert snapshot(mac) == before and mac.app_id() == OTHER_ID
    assert mac.loaded() == [OTHER_ID + ".start", OTHER_ID + ".update"] and mac.running()


def test_agents_left_by_another_id_are_cleared_by_the_next_run_of_the_installer(tmp_path):
    # However they came to be there (a move cut short; code from before the id changed put
    # on the Mac by a deploy), a Mac with two sets is mended by running the installer again.
    mac = Mac(tmp_path)
    assert mac.run(answers=f"\n\n{PASSWORD}\n").returncode == 0
    nova = mac.bundle / "Contents" / "MacOS" / "Nova"
    for label in labels(OTHER_ID):
        (mac.agents / f"{label}.plist").write_text(f"<plist><string>{label}</string><string>{nova}</string></plist>\n")
        (mac.state / "loaded" / label).write_text("")
    mended = mac.run(answers="\n\n")
    assert mended.returncode == 0, mended.stdout + mended.stderr
    assert mac.agent_files() == [label + ".plist" for label in labels(NEW_ID)]
    assert mac.loaded() == [NEW_ID + ".start", NEW_ID + ".update"]
    assert mac.app_id() == NEW_ID and mac.calls("codesign") == []


def test_a_repair_which_had_to_rebuild_nova_app_says_whether_its_permissions_survived(tmp_path):
    # "Its permissions are as they were" is only true of the same Nova.app, or of one signed
    # with the same certificate. Signed ad hoc, macOS takes the new one for a stranger, and
    # the Accessibility entry from before stays switched on while no longer honoured.
    mac = Mac(tmp_path)
    assert mac.run(answers=f"\n\n{PASSWORD}\n").returncode == 0
    swift = mac.repo / "scripts" / "mac" / "nova_launcher.swift"
    swift.write_text(swift.read_text() + "// changed\n")
    again = mac.run(answers="\n\n")
    assert again.returncode == 0, again.stdout + again.stderr
    assert ("Nova is installed and running again. Nova.app was rebuilt and signed with this Mac's own certificate, so "
            "its settings and its permissions are as they were.") in again.stdout
    swift.write_text(swift.read_text() + "// and again\n")
    adhoc = mac.run(answers="\n\n", CODESIGN_FAILS="1")
    assert adhoc.returncode == 0, adhoc.stdout + adhoc.stderr
    assert "as they were" not in adhoc.stdout
    assert ("Nova is installed and running again, but Nova.app was rebuilt and couldn't be signed with this Mac's own "
            "certificate, so macOS takes it for an app it hasn't met. Allow the microphone when it asks. Under System "
            "Settings, Privacy and Security, Accessibility, remove Nova with the minus button and add it again with +, "
            f"or run this: tccutil reset Accessibility {NEW_ID}") in adhoc.stdout


REMOVE_SAID = "The brain still lets this Mac in: press Remove beside {} on the settings page, under Satellites."
STAYS = "Python 3.13 and Apple's Command Line Tools, which Nova needed and didn't install, are left as they are."


def installed(tmp_path, **made) -> Mac:
    """A Mac with Nova installed by the installer and running, called study-mac by its brain."""
    mac = Mac(tmp_path, **made)
    done = mac.run(answers=f"\nstudy-mac\n{PASSWORD}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert mac.running()
    (mac.data / "logs").mkdir(parents=True, exist_ok=True)
    (mac.data / "logs" / "satellite.log").write_text("a log\n")
    (mac.data / "satellite_state.json").write_text("{}")
    return mac


def novas_files(mac) -> list:
    """Everything of Nova's under the home folder."""
    return sorted(str(path.relative_to(mac.home)) for path in mac.home.rglob("*")
                  if "Nova" in str(path.relative_to(mac.home)) or path.parent == mac.agents)


def test_with_no_nova_there_is_nothing_to_remove(tmp_path):
    mac = Mac(tmp_path)
    done = mac.run("uninstall.sh", answers="y\ny\n")
    assert done.returncode == 0
    assert done.stdout.strip() == "Nova isn't installed for this user, so there is nothing to remove."
    assert {call.split(" ")[0] for call in mac.calls()} <= {"id"}


@pytest.mark.parametrize("answers", ["", "\n", "n\n", "no\ny\n"])
def test_nothing_is_removed_or_stopped_unless_yes_is_typed(tmp_path, answers):
    mac = installed(tmp_path)
    before = novas_files(mac)
    done = mac.run("uninstall.sh", answers=answers)
    assert done.returncode == 0
    assert done.stdout.strip().endswith("Nothing was removed.")
    assert novas_files(mac) == before and mac.running()
    assert mac.calls("pkill") == [] and mac.calls("tccutil") == []
    assert mac.loaded() == [NEW_ID + ".start", NEW_ID + ".update"]


def test_nova_is_removed_and_its_settings_password_certificate_and_logs_kept_unless_asked_for(tmp_path):
    # The README's removal by hand left macOS's own records of Nova behind: its permissions,
    # which a later install would inherit, granted or refused, and its preferences.
    mac = installed(tmp_path)
    kept = {path: path.read_bytes() for path in (mac.config / "config.yaml", mac.config / ".env",
                                                 mac.config / "signing-password",
                                                 mac.data / "signing" / "nova-signing.keychain-db",
                                                 mac.data / "logs" / "satellite.log")}
    done = mac.run("uninstall.sh", answers="y\n\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert not mac.running() and mac.loaded() == [] and mac.agent_files() == []
    assert not mac.bundle.exists() and not mac.app.exists()
    for path, was in kept.items():
        assert path.read_bytes() == was
    # Nothing else of Nova's is left: not what it saved, nor the update folder, nor the library it fetched.
    assert sorted(path.name for path in mac.data.iterdir()) == ["logs", "signing"]
    assert sorted(path.name for path in mac.base.iterdir()) == ["config", "data"]
    # macOS is told to forget Nova's permissions and preferences, while Nova.app is still there to be found.
    assert mac.calls("tccutil") == [f"tccutil reset All {NEW_ID}"] and mac.calls("defaults") == [f"defaults delete {NEW_ID}"]
    assert NEW_ID in (mac.state / "tccutil-saw").read_text()
    uid = os.getuid()
    calls = mac.calls()
    order = [next(index for index, call in enumerate(calls) if call.startswith(start)) for start in (
        "pkill", f"launchctl bootout gui/{uid}/{NEW_ID}", f"tccutil reset All {NEW_ID}")]
    assert order == sorted(order)
    assert sorted(call for call in calls if " bootout " in call) == sorted(
        f"launchctl bootout gui/{uid}/{label}" for label in labels(NEW_ID))
    said = done.stdout.splitlines()
    assert said[-3:] == ["Nova is removed from this Mac.", STAYS, REMOVE_SAID.format("study-mac")]
    assert mac.calls("security") == [] and mac.calls("osascript") == []


def test_asked_for_everything_goes_and_nothing_of_nova_is_left_under_the_home_folder(tmp_path):
    mac = installed(tmp_path)
    keychain = mac.data / "signing" / "nova-signing.keychain-db"
    done = mac.run("uninstall.sh", answers="yes\nYES\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert novas_files(mac) == []
    assert not mac.base.exists() and not mac.bundle.exists()
    assert mac.calls("security") == [f"security delete-keychain {keychain}"]
    assert done.stdout.splitlines()[-3:] == ["Nova is removed from this Mac.", STAYS, REMOVE_SAID.format("study-mac")]
    # Somebody else's folders are where they were.
    assert (mac.home / "Applications").is_dir() and mac.agents.is_dir()


def test_run_from_the_copy_an_install_keeps_it_removes_itself_and_finishes(tmp_path):
    mac = installed(tmp_path)
    copy = mac.app / "scripts" / "mac" / "uninstall.sh"
    assert copy.exists()
    done = subprocess.run(["bash", str(copy)], cwd=str(mac.tmp), env=mac.env(), input="y\ny\n", capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert novas_files(mac) == [] and done.stdout.splitlines()[-1] == REMOVE_SAID.format("study-mac")


MUTE_SAID = ("Nova had this Mac's microphone muted and couldn't turn it back on as it went: open System Settings, Sound, "
             "Input, and move Input volume up.")


def test_a_microphone_nova_muted_is_turned_back_on_by_asking_nova_to_quit_as_macos_does(tmp_path):
    # Stopped as an update stops it, Nova keeps the mute for the next Nova, and there is none:
    # the Mac's input volume stayed at 0 for every app, with the level it had been at removed.
    mac = installed(tmp_path)
    (mac.data / "mic_muted_until.json").write_text("{}")
    (mac.data / "mic_level_before_mute.json").write_text("{}")
    done = mac.run("uninstall.sh", answers="y\n\n", STUB_QUIT_WORKS="1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert mac.calls("osascript") == [f'osascript -e tell application id "{NEW_ID}" to quit']
    # Before anything else stops it, and with nothing left for the plain stop to do.
    assert mac.calls("pkill") == []
    assert MUTE_SAID not in done.stdout
    assert "If macOS asks whether Terminal may control Nova, allow it." in done.stdout


def test_a_microphone_still_muted_at_the_end_is_said_with_where_to_turn_it_up(tmp_path):
    mac = installed(tmp_path)
    (mac.data / "mic_muted_until.json").write_text("{}")
    # Nova didn't quit when asked (macOS wasn't allowed to pass it on): it is stopped the plain way.
    done = mac.run("uninstall.sh", answers="y\n\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(mac.calls("osascript")) == 1 and len(mac.calls("pkill")) >= 1 and not mac.running()
    assert MUTE_SAID in done.stdout.splitlines()
    # And one which wasn't running to be asked.
    other = installed(tmp_path / "stopped")
    (other.state / "nova").unlink()
    (other.data / "mic_level_before_mute.json").write_text("{}")
    done = other.run("uninstall.sh", answers="y\n\n")
    assert done.returncode == 0 and other.calls("osascript") == []
    assert MUTE_SAID in done.stdout.splitlines()


def test_a_mac_under_an_earlier_id_is_removed_by_the_id_it_has(tmp_path):
    mac = installed(tmp_path, nova_id=OTHER_ID)
    mac.code_gives(NEW_ID)
    done = mac.run("uninstall.sh", answers="y\ny\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert novas_files(mac) == [] and mac.loaded() == []
    assert mac.calls("tccutil") == [f"tccutil reset All {OTHER_ID}"]
    assert NEW_ID not in mac.log.read_text()


def test_agents_of_another_id_which_run_nova_go_too_and_nobody_elses_does(tmp_path):
    mac = installed(tmp_path)
    nova = mac.bundle / "Contents" / "MacOS" / "Nova"
    for label in labels(OTHER_ID):
        (mac.agents / f"{label}.plist").write_text(f"<plist><string>{label}</string><string>{nova}</string></plist>\n")
    (mac.agents / "com.example.other.plist").write_text("<plist><string>/usr/bin/true</string></plist>\n")
    done = mac.run("uninstall.sh", answers="y\n\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert mac.agent_files() == ["com.example.other.plist"]
    # macOS is told to forget both ids it could know this Nova by.
    assert sorted(mac.calls("tccutil")) == sorted([f"tccutil reset All {NEW_ID}", f"tccutil reset All {OTHER_ID}"])


def test_nothing_is_removed_while_an_update_is_being_installed_or_nova_wont_stop(tmp_path):
    mac = installed(tmp_path)
    before = novas_files(mac)
    (mac.state / "running" / f"{NEW_ID}.update").write_text("")
    busy = mac.run("uninstall.sh", answers="y\ny\n")
    assert busy.returncode == 1
    assert busy.stderr.strip() == ("Nova is installing an update on this Mac right now. Give it a few minutes, then run "
                                   "this again. Nothing was removed.")
    (mac.state / "running" / f"{NEW_ID}.update").unlink()
    stuck = mac.run("uninstall.sh", answers="y\ny\n", STUB_NEVER_STOPS="1")
    assert stuck.returncode == 1
    assert stuck.stderr.strip() == ("Nova is still running and wouldn't stop. Choose Quit from its menu-bar icon, then "
                                    "run this again. Nothing was removed.")
    assert novas_files(mac) == before and mac.loaded() == [NEW_ID + ".start", NEW_ID + ".update"]
    assert mac.calls("tccutil") == []


def test_both_scripts_name_the_menus_own_line_for_quitting():
    from voice_assistant import app_menu
    assert 'Item("quit", "Quit")' in Path(app_menu.__file__).read_text(encoding="utf-8")
    for name in ("setup.sh", "uninstall.sh"):
        assert "Choose Quit from its menu-bar icon" in (MAC / name).read_text(encoding="utf-8")


def test_the_uninstaller_removes_only_what_it_names():
    script = "\n".join(line for line in (MAC / "uninstall.sh").read_text().splitlines() if not line.lstrip().startswith("#"))
    # Every removal goes through one function, or is one of the two loops over Nova's own folders.
    removals = [line.strip() for line in script.splitlines() if "rm -" in line]
    assert removals == ['if rm -rf "$path"; then', 'if ! rm -rf "$entry"; then']
    named = [line.strip().split('" ', 1)[1] for line in script.splitlines() if line.strip().startswith('remove "')]
    assert named == ['"$file"', '"$bundle"', '"$bundle.old"', '"$app"', '"$entry"', '"$base"', "/tmp/nova-deploy",
                     "/tmp/nova-deploy.tar"]
    # Nothing is run as another user, and nothing of Python's or Apple's is touched.
    for never in ("sudo ", "/Library/Frameworks", "CommandLineTools", "xcode-select", "pip "):
        assert never not in script


@pytest.mark.parametrize("script", ["setup.sh", "uninstall.sh"])
@pytest.mark.parametrize("given", [["--password", PASSWORD], [PASSWORD], ["--yes"]])
def test_neither_takes_an_argument_so_a_password_can_never_be_given_on_a_command_line(tmp_path, script, given):
    # Anything typed after the command stays in the shell's history and shows in ps while it runs.
    mac = Mac(tmp_path)
    mac.has_password("the-one-it-has-0123456789")
    before = sorted(str(path) for path in mac.home.rglob("*"))
    refused = subprocess.run(["bash", str(mac.repo / "scripts" / "mac" / script), *given], cwd=str(mac.tmp), env=mac.env(),
                             input=f"y\ny\n{PASSWORD}\n", capture_output=True, text=True, timeout=120)
    assert refused.returncode == 1 and refused.stdout == ""
    assert refused.stderr.strip() == (f"This takes no arguments: run it as bash scripts/mac/{script}, and it asks for what it "
                                      "needs. Nothing was changed.")
    assert sorted(str(path) for path in mac.home.rglob("*")) == before
    assert {call.split(" ")[0] for call in mac.calls()} <= {"id"}
    assert (mac.config / ".env").read_text() == "NOVA_BACKEND_TOKEN=the-one-it-has-0123456789\n"
    # install.sh, which the installer runs, takes a folder and two words, and neither asks for
    # the password nor writes it.
    install = (MAC / "install.sh").read_text()
    assert "NOVA_BACKEND_TOKEN=$" not in install
    # The one thing it reads line by line is what macOS says of the search list, never what is typed.
    assert [line.strip() for line in install.splitlines() if "read -" in line] == ["while IFS= read -r line; do"]
    assert "done < <(limit 120 security list-keychains" in install


def test_stopped_part_way_it_says_so_and_leaves_no_copy_of_the_code_behind(tmp_path):
    import signal
    import time

    mac = Mac(tmp_path, clone=True)
    # Waiting at its first question, with the commit already copied out of the clone.
    process = subprocess.Popen(["bash", str(mac.repo / "scripts" / "mac" / "setup.sh")], cwd=str(mac.tmp), env=mac.env(),
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not [path for path in mac.tmp.iterdir() if path.name.startswith("tmp.")]:
            time.sleep(0.05)
        assert [path for path in mac.tmp.iterdir() if path.name.startswith("tmp.")]
        time.sleep(0.5)
        process.send_signal(signal.SIGTERM)
        # bash acts on it once the read it is waiting in ends.
        _, said = process.communicate(input="\n", timeout=30)
    finally:
        process.kill()
    assert process.returncode == 1
    assert said.strip().endswith("Stopped part way: run this again to finish.")
    assert [path.name for path in mac.tmp.iterdir() if path.name.startswith("tmp.")] == []
    assert not mac.app.exists()


def git_folder(folder: Path):
    """A .git in the folder, as a clone has one."""
    (folder / ".git" / "objects").mkdir(parents=True)
    (folder / ".git" / "HEAD").write_text("ref: refs/heads/main\n")


def test_a_git_folder_beside_the_code_never_reaches_the_macs_code_folder(tmp_path):
    # With a .git in its code folder Nova takes the Mac for a clone, which a Mac can't be
    # updated as: the settings page then offers it no update, for good. A release's folder
    # which also holds a .git, and install.sh run by hand on a clone, both copied it there.
    from voice_assistant import code_version

    mac = Mac(tmp_path)
    git_folder(mac.repo)
    done = mac.run(answers=f"\n\n{PASSWORD}\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert not (mac.app / ".git").exists() and (mac.app / "COMMIT").read_text() == COMMIT + "\n"
    assert code_version.COMMIT.fullmatch(code_version.running_version(str(mac.app)))
    # By hand, on a clone, as an update and a deploy run it.
    clone = Mac(tmp_path / "clone", clone=True)
    by_hand = subprocess.run(["bash", str(clone.repo / "scripts" / "mac" / "install.sh"), "--source", str(clone.repo)],
                             env=clone.env(), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    assert by_hand.returncode == 0, by_hand.stdout + by_hand.stderr
    assert (clone.repo / ".git").is_dir() and not (clone.app / ".git").exists()
    assert (clone.app / "satellite.py").read_text() == "code\n"


@pytest.mark.parametrize("told", [[], ["--from-update"]])
def test_a_git_folder_an_earlier_install_left_in_the_code_folder_is_taken_away_by_the_next(tmp_path, told):
    # Left out of the copy, it is left out of what the copy deletes too: so it is removed by
    # name, or a Mac which already has one would stay one Nova can't update.
    mac = Mac(tmp_path)
    assert mac.run(answers=f"\n\n{PASSWORD}\n").returncode == 0
    git_folder(mac.app)
    (mac.app / "venv" / "kept").write_text("the environment is not touched\n")
    again = subprocess.run(["bash", str(mac.repo / "scripts" / "mac" / "install.sh"), "--source", str(mac.repo), *told],
                           env=mac.env(), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    assert again.returncode == 0, again.stdout + again.stderr
    assert not (mac.app / ".git").exists()
    assert (mac.app / "venv" / "kept").exists() and (mac.app / "venv" / "bin" / "python3").exists()
    # The clone the code came from is never touched.
    script = (MAC / "install.sh").read_text()
    assert 'rsync -a --delete --exclude venv --exclude .git "$source_folder/" "$app/"' in script
    assert script.count('rm -rf "$app/.git"') == 1 and "Removing the .git an earlier install copied" in again.stdout


def test_an_agent_launchd_wont_load_is_a_warning_which_asks_the_one_reading_it(tmp_path):
    mac = Mac(tmp_path)
    done = mac.run(answers=f"\n\n{PASSWORD}\n", STUB_BOOTSTRAP_FAILS="1")
    for label in (NEW_ID + ".start", NEW_ID + ".update"):
        assert f"Warning: couldn't load {label} (are you logged in at the Mac?); it loads at the next login" in done.stderr
    assert "is he" not in done.stdout + done.stderr
