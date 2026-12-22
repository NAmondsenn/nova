"""
Mac Scripts Test
Checks, by reading them as text (nothing here can run macOS's tools), that install.sh needs
python.org's Python 3.13, builds Nova.app only when what it's built from or how it's signed
changed, signs it with Nova's own certificate (made only by a deploy, its password never on a
command line) or else ad hoc, never ad hoc in an update, writes the three LaunchAgents with
--logon in the first alone, and never touches the password or the logon choice (its signing
and agents run under bash with stubs for macOS's tools); that deploy_mac.sh stops when the Mac can't be reached, sends
only the brain's commit and starts Nova again only if it was running; that check_app.sh only
looks; that Nova.app's Info.plist names Nova and asks for the microphone; that the Mac's
packages are pinned; that install.sh is written for the Mac's bash 3.2; and that Nova.app's
own launcher, when Python can't be run at all, says so in one alert and the launcher's log
unless the launcher is there to. The real proof is the first deploy on the Mac.
"""

import hashlib
import importlib.machinery
import importlib.util
import os
import plistlib
import re
import signal
import subprocess
import sys

import pytest

from voice_assistant import mac_identity

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = os.path.join(ROOT, "scripts", "mac")
INSTALL = os.path.join(MAC, "install.sh")
CHECK_APP = os.path.join(MAC, "check_app.sh")
DEPLOY = os.path.join(ROOT, "scripts", "deploy_mac.sh")
UPDATE = os.path.join(MAC, "update_mac.sh")
STOP = os.path.join(MAC, "stop_nova.sh")
SETUP = os.path.join(MAC, "setup.sh")
UNINSTALL = os.path.join(MAC, "uninstall.sh")
REQUIREMENTS = os.path.join(ROOT, "requirements-mac.txt")

# The id a new install's Nova.app is given, and one which isn't it: a Mac installed under another.
NEW_ID = mac_identity.NOVA_ID
OTHER_ID = "org.example.nova"


def load_launcher():
    """Imports scripts/mac/launcher.py by its path."""
    loader = importlib.machinery.SourceFileLoader("mac_launcher", os.path.join(MAC, "launcher.py"))
    spec = importlib.util.spec_from_loader("mac_launcher", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def read(path: str) -> str:
    with open(path, encoding="ascii") as file:
        return file.read()


def code(path: str) -> str:
    """A shell script's text with its comment lines left out."""
    return "\n".join(line for line in read(path).splitlines() if not line.lstrip().startswith("#"))


def function(script: str, name: str) -> str:
    """The body of a shell function in a script."""
    return re.search(r"^" + name + r"\(\) \{\n(.*?)\n\}$", script, re.MULTILINE | re.DOTALL).group(1)


def deploy_remote() -> str:
    """The script deploy_mac.sh runs on the Mac, as written between its MAC marks."""
    return re.search(r"<<'MAC'\n(.*?)\nMAC\n", read(DEPLOY), re.DOTALL).group(1)


def agent(label: str) -> str:
    """The LaunchAgent plist install.sh writes for this label, as the script spells it, between its marks."""
    found = re.findall(r"<<PLIST\n(.*?)\nPLIST\n", read(INSTALL), re.DOTALL)
    found = [text for text in found if f"<string>{label}</string>" in text]
    assert len(found) == 1
    return found[0]


def test_install_needs_python_3_13_from_python_org():
    script = code(INSTALL)
    assert "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" in script
    refusal = script.index("Python 3.13")
    assert refusal < script.index("rsync")
    assert "-m venv" in script
    # Apple's own Python is never used.
    assert "/usr/bin/python3" not in script


def test_install_rebuilds_nova_app_only_when_its_sources_change():
    script = code(INSTALL)
    for name in ("nova_launcher.swift", "Info.plist", "icons/Nova.iconset"):
        assert name in script
        assert os.path.exists(os.path.join(MAC, *name.split("/")))
    assert '"$venv/nova-app.sha256"' in script
    # The mark is compared before anything is built, and written only once the new app is in
    # place, which happens only once it's built and signed.
    assert re.search(r'^if \[ "\$app_hash" = "\$\(cat "\$app_mark".*\] && \[ -x "\$nova" \]; then\n'
                     r'\s*echo "Nova.app is as', script, re.MULTILINE)
    assert re.search(r"if make_bundle compile_nova && place_bundle; then\n\s*app_hash=\$\(app_hash_for \"\$signed\"\)\n"
                     r"\s*printf '%s\\n' \"\$app_hash\" > \"\$app_mark\"", script)
    assert script.count('> "$app_mark"') == 1
    assert "swiftc -O" in function(script, "compile_nova")
    # Built in Swift 5's language mode, as Task 0's draft was proven, whatever swiftc's default.
    assert "-swift-version 5" in function(script, "compile_nova")
    placed = function(script, "place_bundle")
    assert placed.index('mv "$bundle" "$bundle.old"') < placed.index('mv "$build/Nova.app" "$bundle"')
    assert "iconutil -c icns" in script
    # Without the Command Line Tools: an earlier Nova is kept, else a shell-script Nova.
    assert "xcode-select -p" in script
    assert 'exec "$venv/bin/python3"' in read(INSTALL)


def test_a_failed_swift_build_on_a_first_install_leaves_the_script_nova():
    script = code(INSTALL)
    failed = re.search(r'if make_bundle compile_nova && place_bundle; then\n.*?\n    elif \[ "\$sign_failed" != yes \]; then\n'
                       r"(.*?)\n    fi\n", script, re.DOTALL).group(1)
    assert 'if [ ! -x "$nova" ]' in failed
    assert failed.index('build=$(mktemp -d') < failed.index("make_bundle script_nova && place_bundle")
    # No mark, so the next install tries Swift again.
    assert "app_mark" not in failed


def test_a_bundle_which_cant_be_moved_into_place_puts_the_old_one_back():
    placed = function(code(INSTALL), "place_bundle")
    back = re.search(r'if ! mv "\$build/Nova.app" "\$bundle"; then\n(.*?)\n    fi', placed, re.DOTALL).group(1)
    assert 'mv "$bundle.old" "$bundle"' in back and "return 1" in back


def test_the_swift_launcher_keeps_to_task_0s_draft():
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    # No mutable top-level state read from a function, and no stderr global.
    assert not re.search(r"^var arguments", swift, re.MULTILINE)
    assert "func fallback(_ arguments: [String], _ why: String)" in swift
    assert "stderr" not in swift and "fputs" not in swift
    assert 'perror("execv")' in swift


def test_the_swift_fallback_says_why_before_it_runs_python3():
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    body = swift[swift.index("func fallback("):]
    body = body[:body.index("\n}\n")]
    # One line on stderr, unbuffered, so it reaches satellite-stderr.log even though execv
    # replaces the process (print's buffer would be lost with it).
    assert body.index("FileHandle.standardError.write") < body.index("execv(")
    # Every way to the fallback says which step failed.
    calls = re.findall(r"fallback\(arguments(.*?)\)\s*}", swift)
    assert len(calls) == 4 and all(call.startswith(", ") for call in calls), calls


def test_the_swift_launcher_tells_the_user_when_python_cant_be_run_at_all():
    # With the Python it was installed from gone, opening Nova.app did nothing at all: the
    # reason went to a standard error nobody reads, and launchd started it again every ten seconds.
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    body = swift[swift.index("func fallback("):]
    body = body[:body.index("\n}\n")]
    after = body[body.index('perror("execv")'):]
    # Started by the launcher, which reads what it writes and tells the user itself, it only
    # exits as before - or every restart would raise an alert.
    assert after.index("if launcherIsReading()") < after.index("exit(127)") < after.index("addToLaunchersLog(")
    assert after.index("addToLaunchersLog(") < after.index("alertTheUser(")
    # Once told, it ends as a success, so launchd doesn't start it again to say it again.
    assert "exit(alertTheUser(" in after and "? 0 : 127)" in after
    assert '"The Python it was installed with has gone. Install Nova again."' in swift
    # The launcher's pipe is how it knows the launcher started it.
    reading = swift[swift.index("func launcherIsReading()"):]
    reading = reading[:reading.index("\n}\n")]
    assert "fstat(FileHandle.standardError.fileDescriptor, &info)" in reading and "S_IFIFO" in reading
    # Each of the three numbers is made an Int32 before they meet, so the line compiles
    # whichever integer types the toolchain gives st_mode and the two constants.
    assert "(Int32(info.st_mode) & Int32(S_IFMT)) == Int32(S_IFIFO)" in reading
    assert "info.st_mode & S_IFMT" not in reading
    # macOS's own alert, headed as the launcher's: never a notification, which would be shown as a script's.
    alert = swift[swift.index("func alertTheUser("):]
    alert = alert[:alert.index("\n}\n")]
    assert "let caution: CFOptionFlags = 2" in alert and "CFUserNotificationDisplayAlert(0, caution, nil, nil, nil," in alert
    assert '"Nova can\'t start" as CFString' in alert
    assert "osascript" not in swift and "display notification" not in swift
    # And the launcher's own log has the line, in the launcher's form.
    added = swift[swift.index("func addToLaunchersLog("):]
    added = added[:added.index("\n}\n")]
    assert 'let launcherLog = NSHomeDirectory() + "/Library/Application Support/Nova/data/logs/launcher.log"' in swift
    assert "FileHandle(forWritingAtPath: launcherLog)" in added and "log.seekToEndOfFile()" in added
    assert '"yyyy-MM-dd HH:mm:ss,SSS"' in added and '" ERROR "' in added
    # The same number for a caution as the launcher's own alert has.
    assert "CAUTION = 2" in read(os.path.join(MAC, "launcher.py"))
    # Nothing here can compile it, so at least every bracket it opens it closes.
    plain = "\n".join(line for line in swift.splitlines() if not line.lstrip().startswith("//"))
    assert plain.count("{") == plain.count("}") and plain.count("(") == plain.count(")")


def test_no_grep_q_under_pipefail():
    # grep -q ends at its first match, which can kill what writes to it with SIGPIPE.
    for path in (INSTALL, DEPLOY, CHECK_APP, UPDATE, STOP, SETUP, UNINSTALL):
        assert "grep -q" not in code(path)


def test_the_agents_are_written_without_heredocs_in_command_substitution():
    # bash 3.2 misparses some heredocs inside $(...).
    script = read(INSTALL)
    assert "$(cat <<" not in script
    for name in ("write_logon_plist", "write_start_plist", "write_update_plist"):
        assert 'cat > "$1" <<PLIST' in function(code(INSTALL), name)


PASSWORD = "0123456789abcdef0123456789abcdef"

# Stand-ins for macOS's tools, each writing its command line to $STUB_LOG; security -i writes
# what it reads to $STUB_STDIN, and makes the keychain file create-keychain names.
STUBS = {
    "security": r'''
if [ "$1" = find-certificate ]; then
    printf 'SHA-256 hash: %s\nSHA-1 hash: %s\nkeychain: "%s"\n' "$(printf '%064d' 0)" "${STUB_CERT_SHA1:-1111111111111111111111111111111111111111}" "$5"
    exit 0
fi
if [ "$1" = list-keychains ]; then
    list="$(dirname "$STUB_LOG")/keychains"
    [ -f "$list" ] || printf '%s\n' "$HOME/Library/Keychains/login.keychain-db" "$HOME/Library/Keychains/his own.keychain-db" > "$list"
    if [ "${4:-}" = -s ]; then shift 4; printf '%s\n' "$@" > "$list"; exit 0; fi
    if [ -z "${LIST_FAILS:-}" ]; then sed 's/.*/    "&"/' "$list"; fi
    exit 0
fi
if [ "$1" = -i ]; then
    while IFS= read -r line; do
        printf '%s\n' "$line" >> "$STUB_STDIN"
        case "$line" in
            create-keychain*) : > "$(printf '%s' "$line" | sed -n 's/.*"\([^"]*\)"$/\1/p')" ;;
            unlock-keychain*) if [ -n "${UNLOCK_FAILS:-}" ]; then exit 1; fi ;;
        esac
    done
fi
''',
    "codesign": r'''
for arg in "$@"; do
    if [ "$arg" = --keychain ] && [ -n "${CODESIGN_FAILS:-}" ]; then exit 1; fi
    if [ "$arg" = --keychain ] && [ -n "${NEEDS_LISTED:-}" ] \
        && ! grep -qF nova-signing.keychain-db "$(dirname "$STUB_LOG")/keychains" 2> /dev/null; then
        echo "Nova Code Signing: no identity found" >&2; exit 1
    fi
done
''',
    "openssl": r'''
if [ "$1" = rand ]; then echo "$STUB_PASSWORD"; exit 0; fi
if [ "$1" = req ] && [ -n "${OPENSSL_REQ_FAILS:-}" ]; then exit 1; fi
next=""
for arg in "$@"; do
    if [ -n "$next" ]; then : > "$arg"; next=""; fi
    case "$arg" in -out | -keyout) next=yes ;; esac
done
''',
    "swiftc": r'''
while [ $# -gt 0 ]; do
    if [ "$1" = -o ]; then echo new > "$2"; chmod 755 "$2"; fi
    shift
done
''',
    "iconutil": r'''
while [ $# -gt 0 ]; do
    if [ "$1" = -o ]; then : > "$2"; fi
    shift
done
''',
    "xcode-select": "",
    # Not loaded, unless the test says what state launchd has every agent in.
    "launchctl": r'''
if [ "$1" = print ]; then
    if [ -n "${LAUNCHCTL_STATE:-}" ]; then printf '\tstate = %s\n' "$LAUNCHCTL_STATE"; exit 0; fi
    exit 1
fi
''',
}

PRELUDE = r'''set -euo pipefail
base="$HOME/Library/Application Support/Nova"
app="$base/app"
config="$base/config"
data="$base/data"
venv="$app/venv"
mac="$app/scripts/mac"
bundle="$HOME/Applications/Nova.app"
nova="$bundle/Contents/MacOS/Nova"
launcher="$mac/launcher.py"
agents="$HOME/Library/LaunchAgents"
uid=501
mkdir -p "$mac/icons/Nova.iconset" "$config" "$data/update" "$venv" "$HOME/Applications" "$agents"
echo swift > "$mac/nova_launcher.swift"
echo plist > "$mac/Info.plist"
echo png > "$mac/icons/Nova.iconset/icon_16x16.png"
'''


def install_part(start: str, end: str) -> str:
    """The part of install.sh from the comment starting with start up to the line starting with end."""
    text = read(INSTALL)
    return text[text.index("\n" + start) + 1:text.index("\n" + end) + 1]


class Mac:
    """A home folder with install.sh's layout and stand-ins for macOS's tools, to run its parts in."""

    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.home.mkdir(parents=True)
        self.stubs = tmp_path / "stubs"
        self.stubs.mkdir()
        for name, body in STUBS.items():
            stub = self.stubs / name
            stub.write_text('#!/bin/bash\nprintf "%s" "$(basename "$0")" >> "$STUB_LOG"\nprintf " %s" "$@" >> "$STUB_LOG"\n'
                            'echo >> "$STUB_LOG"\n' + body)
            stub.chmod(0o755)
        self.log = tmp_path / "log"
        self.stdin = tmp_path / "stdin"
        self.log.write_text("")
        self.stdin.write_text("")
        base = self.home / "Library" / "Application Support" / "Nova"
        self.keychain = base / "data" / "signing" / "nova-signing.keychain-db"
        self.password = base / "config" / "signing-password"
        self.adhoc = base / "data" / "signing" / "adhoc"
        self.nova = self.home / "Applications" / "Nova.app" / "Contents" / "MacOS" / "Nova"
        self.data = base / "data"
        self.agents = self.home / "Library" / "LaunchAgents"
        # The id install.sh found this Mac's Nova to go by, for the parts which come after that.
        self.bundle_id = NEW_ID
        # Whether install.sh was told to move this Mac to the id new installs get.
        self.move_id = "no"

    def has_signing(self):
        """A keychain and its password, as a deploy made them."""
        self.keychain.parent.mkdir(parents=True, exist_ok=True)
        self.keychain.write_text("")
        self.password.parent.mkdir(parents=True, exist_ok=True)
        self.password.write_text(PASSWORD)

    def has_nova(self, bundle_id=None):
        """An earlier Nova.app, which says it goes by this id if one is given."""
        self.nova.parent.mkdir(parents=True, exist_ok=True)
        self.nova.write_text("old")
        self.nova.chmod(0o755)
        if bundle_id is not None:
            (self.nova.parent.parent / "Info.plist").write_text(info_plist(bundle_id))

    def has_agents(self, bundle_id):
        """The three LaunchAgents of this id, as an install wrote them."""
        self.agents.mkdir(parents=True, exist_ok=True)
        launcher = self.data.parent / "app" / "scripts" / "mac" / "launcher.py"
        for label, arguments in ((bundle_id, f"<string>{launcher}</string>\n<string>--logon</string>"),
                                 (bundle_id + ".start", f"<string>{launcher}</string>"),
                                 (bundle_id + ".update", "<string>-c</string>")):
            (self.agents / f"{label}.plist").write_text(
                f"<plist><string>{label}</string>\n<string>{self.nova}</string>\n{arguments}\n</plist>\n")

    def run(self, part: str, from_update: str = "no", **env) -> subprocess.CompletedProcess:
        script = PRELUDE + f"from_update={from_update}\nmove_id={self.move_id}\nbundle_id={self.bundle_id}\nold_id=\n"
        script += f"hash_of() {{\n{function(read(INSTALL), 'hash_of')}\n}}\n"
        script += part.replace("openssl=/usr/bin/openssl", f"openssl={self.stubs}/openssl")
        self.log.write_text("")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env={"HOME": str(self.home), "PATH": f"{self.stubs}:{os.environ['PATH']}",
                                   "STUB_LOG": str(self.log), "STUB_STDIN": str(self.stdin),
                                   "STUB_PASSWORD": PASSWORD, **env})

    def sign(self, from_update: str = "no", **env) -> subprocess.CompletedProcess:
        """Runs install.sh's signing and Nova.app parts."""
        return self.run(install_part("# Nova's signing certificate", "# The three LaunchAgents"), from_update, **env)

    def calls(self) -> list:
        return self.log.read_text().splitlines()


def info_plist(bundle_id: str) -> str:
    """The tree's Info.plist as install.sh fills it in for a Mac whose Nova goes by this id."""
    filled = subprocess.run(["bash", "-c", f'mac="$1"; bundle_id="$2"\n{function(read(INSTALL), "filled_plist")}', "bash",
                             MAC, bundle_id], capture_output=True, text=True, check=True).stdout
    assert plistlib.loads(filled.encode())["CFBundleIdentifier"] == bundle_id
    return filled


def found_id(mac, from_update: str = "no") -> subprocess.CompletedProcess:
    """Runs install.sh's choice of the id this Mac's Nova goes by, and says the id it chose."""
    part = install_part("# The id this Mac's Nova goes by", 'mkdir -p "$app" "$config"')
    return mac.run(f'. "{STOP}"\n{part}echo "id=$bundle_id"\n', from_update)


@pytest.mark.parametrize("from_update", ["no", "yes"])
def test_an_install_keeps_the_id_the_nova_app_on_the_mac_goes_by(tmp_path, from_update):
    # The id was written into the code, so the code's id changing would have had the next
    # update build an app macOS had never seen, with nobody there to give it its permissions,
    # under agents the running code no longer started. Whatever the Nova.app here says is kept,
    # by an update and by an install alike.
    mac = Mac(tmp_path)
    mac.has_nova(OTHER_ID)
    mac.has_agents(OTHER_ID)
    chose = found_id(mac, from_update)
    assert chose.returncode == 0, chose.stderr
    assert chose.stdout.splitlines() == [f"id={OTHER_ID}"]
    # And the agents it then writes are that id's own, as they were: none of the code's.
    mac.bundle_id = OTHER_ID
    wrote = mac.run(install_part("# The three LaunchAgents", 'if [ ! -f "$config/.env" ]'), from_update,
                    LAUNCHCTL_STATE="not running")
    assert wrote.returncode == 0, wrote.stderr
    assert sorted(os.listdir(mac.agents)) == [f"{OTHER_ID}.plist", f"{OTHER_ID}.start.plist", f"{OTHER_ID}.update.plist"]
    for label in (OTHER_ID, OTHER_ID + ".start", OTHER_ID + ".update"):
        assert plistlib.loads((mac.agents / f"{label}.plist").read_bytes())["Label"] == label
    assert NEW_ID not in mac.log.read_text()


def test_a_mac_whose_nova_app_has_gone_keeps_the_id_of_the_logon_agent_left_there(tmp_path):
    mac = Mac(tmp_path)
    mac.has_agents(OTHER_ID)
    for from_update in ("no", "yes"):
        assert found_id(mac, from_update).stdout.splitlines() == [f"id={OTHER_ID}"]
    # A Nova.app which gives no id is as good as none.
    mac.has_nova("not an id")
    assert found_id(mac).stdout.splitlines() == [f"id={OTHER_ID}"]


def test_only_a_mac_with_no_nova_at_all_is_given_the_id_new_installs_get(tmp_path):
    mac = Mac(tmp_path)
    # Somebody else's agent, which runs nothing of Nova's, says nothing of Nova's id.
    mac.agents.mkdir(parents=True)
    (mac.agents / "com.example.other.plist").write_text("<plist><string>/usr/bin/true</string><string>--logon</string></plist>")
    chose = found_id(mac)
    assert chose.returncode == 0, chose.stderr
    assert chose.stdout.splitlines() == [f"id={NEW_ID}"]
    # An update never chooses one: with nothing to say which, it installs nothing.
    refused = found_id(mac, from_update="yes")
    assert refused.returncode == 1 and refused.stdout == ""
    assert refused.stderr.strip().endswith("so nothing was installed: run Nova's installer again on that Mac.")


def test_an_update_never_moves_a_mac_to_another_id_whatever_it_is_told(tmp_path):
    # Only Nova's installer moves a Mac, with the user there to give Nova its permissions again.
    mac = Mac(tmp_path)
    mac.has_nova(OTHER_ID)
    mac.has_agents(OTHER_ID)
    mac.move_id = "yes"
    assert found_id(mac, from_update="yes").stdout.splitlines() == [f"id={OTHER_ID}"]
    assert found_id(mac).stdout.splitlines() == [f"Moving Nova on this Mac from the id {OTHER_ID} to {NEW_ID}", f"id={NEW_ID}"]
    # Told nothing, an install which isn't an update keeps the id too, as a deploy does.
    mac.move_id = "no"
    assert found_id(mac).stdout.splitlines() == [f"id={OTHER_ID}"]
    script = code(INSTALL)
    assert "--move-id) move_id=yes; shift ;;" in script
    assert script.count("move_id") == 3 and script.count('bundle_id="$nova_id"') == 1
    assert ('if [ "$move_id" = yes ] && [ "$from_update" != yes ] && [ -n "$found_id" ] && [ "$found_id" != "$nova_id" ]; then\n'
            '    old_id="$found_id"\n    bundle_id="$nova_id"\n') in script


def test_agents_nova_no_longer_goes_by_are_removed_by_an_install_and_never_by_an_update(tmp_path):
    # Left there, a second logon agent starts a second launcher at every login.
    mac = Mac(tmp_path)
    mac.has_agents(OTHER_ID)
    # One from before the update agent ran through Nova.app, which names only the helper.
    (mac.agents / "org.example.older.update.plist").write_text(
        f"<plist><string>/bin/bash</string>\n<string>{mac.data}/update/update_mac.sh</string></plist>\n")
    (mac.agents / "com.example.other.plist").write_text("<plist><string>/usr/bin/true</string></plist>\n")
    left = [f"{OTHER_ID}.plist", f"{OTHER_ID}.start.plist", f"{OTHER_ID}.update.plist", "org.example.older.update.plist"]
    part = install_part("# The three LaunchAgents", 'if [ ! -f "$config/.env" ]')
    update = mac.run(part, "yes", LAUNCHCTL_STATE="not running")
    assert update.returncode == 0, update.stderr
    assert set(left) <= set(os.listdir(mac.agents))
    assert not [call for call in mac.calls() if "bootout" in call and NEW_ID not in call]

    install = mac.run(part, "no", LAUNCHCTL_STATE="not running")
    assert install.returncode == 0, install.stderr
    assert sorted(os.listdir(mac.agents)) == sorted(["com.example.other.plist"] + [f"{NEW_ID}{end}.plist"
                                                                                for end in ("", ".start", ".update")])
    gone = [f"launchctl bootout gui/501/{name[:-len('.plist')]}" for name in left]
    assert sorted(call for call in mac.calls() if "bootout" in call) == sorted(gone)
    for name in left:
        assert f"Removing the LaunchAgent {name[:-len('.plist')]}, which Nova no longer goes by" in install.stdout
    # Only once the new id's own three are in place, so there is never none to start Nova at login.
    script = code(INSTALL)
    assert script.index('load_agent "$label" "$(write_agent "$label" write_update_plist)"') < script.index(
        'if [ "$from_update" != yes ]; then retire_other_agents; fi')


def test_a_mac_installed_before_the_id_was_filled_in_builds_nothing_again(tmp_path):
    # Nova.app is built again whenever what it is built from changes, and Info.plist is part
    # of that: filled in with the id every install before 1.0.0 was given, it has to be, byte
    # for byte, the file those were built from, or each would be rebuilt by its next update.
    before = "uk.amondsen.nova"
    as_it_was = "7c29d255e85619afa063f6d0251348e59df7d02da68e2580f407a5621789e726"
    assert hashlib.sha256(info_plist(before).encode()).hexdigest() == as_it_was
    # The mark is taken over the file as filled in, so it differs between two ids and not
    # between two builds for one.
    script = code(INSTALL)
    assert "filled_plist | shasum -a 256" in script and 'hash_of "$mac/Info.plist"' not in script
    assert 'filled_plist > "$build/Nova.app/Contents/Info.plist"' in function(script, "make_bundle")
    mac = Mac(tmp_path)
    mac.has_signing()

    def sign(bundle_id):
        mac.bundle_id = bundle_id
        # After the prelude's own stand-in for the file.
        part = f'cat "{os.path.join(MAC, "Info.plist")}" > "$mac/Info.plist"\n'
        return mac.run(part + install_part("# Nova's signing certificate", "# The three LaunchAgents")).stdout

    assert "Nova.app rebuilt, signed: certificate" in sign(OTHER_ID)
    assert plistlib.loads((mac.nova.parent.parent / "Info.plist").read_bytes())["CFBundleIdentifier"] == OTHER_ID
    assert "is as" in sign(OTHER_ID)
    assert "Nova.app rebuilt, signed: certificate" in sign(NEW_ID)
    assert plistlib.loads((mac.nova.parent.parent / "Info.plist").read_bytes())["CFBundleIdentifier"] == NEW_ID


def test_the_certificate_is_made_only_without_from_update(tmp_path):
    chosen = function(code(INSTALL), "choose_identity")
    assert chosen.count("make_signing") == 1
    assert chosen.index('elif [ "$from_update" != yes ]; then') < chosen.index("make_signing")
    assert code(INSTALL).count("make_signing") == 2

    mac = Mac(tmp_path)
    made = mac.sign(from_update="yes")
    assert made.returncode == 0, made.stderr
    assert not any(call.startswith("openssl") for call in mac.calls())
    assert not mac.keychain.exists() and not mac.password.exists()
    assert "Nova.app rebuilt, signed: adhoc" in made.stdout.splitlines()

    made = mac.sign()
    assert made.returncode == 0, made.stderr
    assert any(call.startswith("openssl req -x509 -newkey rsa:2048") for call in mac.calls())
    assert mac.keychain.exists() and mac.password.read_text() == PASSWORD
    assert "Nova.app rebuilt, signed: certificate" in made.stdout.splitlines()
    assert any(f'--keychain {mac.keychain} --sign Nova Code Signing' in call for call in mac.calls())
    # The ad hoc mark from the update's build is gone.
    assert not mac.adhoc.exists()


def test_the_keychain_password_never_reaches_a_command_line(tmp_path):
    script = code(INSTALL)
    for line in script.splitlines():
        if "security" in line or "openssl" in line:
            assert not re.search(r'-[pPk] "?\$password', line), line
    assert "pass:" not in script
    assert '-passout "file:$temp/password"' in script
    assert 'password=$(cat "$signing_password"' in function(script, "keychain_password")
    assert "password=$(keychain_password)" in function(script, "unlock_keychain")

    # Made by a deploy, then used: the password reaches security only on its stdin.
    mac = Mac(tmp_path)
    assert mac.sign().returncode == 0
    assert any(call.startswith("openssl pkcs12") for call in mac.calls())
    assert any(call.startswith("codesign --force --keychain") for call in mac.calls())
    assert PASSWORD not in mac.log.read_text()
    said = mac.stdin.read_text()
    for command in ("create-keychain", "import", "set-key-partition-list", "unlock-keychain"):
        assert re.search(rf'^{command} .*"{PASSWORD}"', said, re.MULTILINE), command


def test_the_password_file_is_made_600(tmp_path):
    mac = Mac(tmp_path)
    assert mac.sign().returncode == 0
    assert mac.password.stat().st_mode & 0o777 == 0o600
    assert "umask 077" in function(code(INSTALL), "make_signing")


def test_from_update_never_falls_back_to_ad_hoc(tmp_path):
    mac = Mac(tmp_path)
    mac.has_signing()
    mac.has_nova()
    failed = mac.sign(from_update="yes", CODESIGN_FAILS="1")
    assert failed.returncode == 3, failed.stderr
    assert not any(call.startswith("codesign --force --sign -") for call in mac.calls())
    # The Nova.app before is left in place, and nothing says it was rebuilt.
    assert mac.nova.read_text() == "old"
    assert "rebuilt" not in failed.stdout
    assert "Nova.app couldn't be signed with Nova's certificate" in failed.stderr
    assert not mac.adhoc.exists()
    # The same with a keychain that won't unlock.
    failed = mac.sign(from_update="yes", UNLOCK_FAILS="1")
    assert failed.returncode == 3
    assert not any(call.startswith("codesign") for call in mac.calls())
    assert mac.nova.read_text() == "old"


def test_every_codesign_that_signs_has_a_time_limit():
    # So no dialog can stall an install for ever, ad hoc or with the certificate.
    signing = [line for line in code(INSTALL).splitlines() if "codesign --force" in line]
    assert len(signing) == 3
    for line in signing:
        assert "limit 120 codesign --force" in line, line


def _listed(mac):
    """The keychains in the stand-in Mac's search list."""
    return (mac.log.parent / "keychains").read_text().splitlines()


@pytest.mark.parametrize("from_update", ["yes", "no"])
def test_a_mac_which_signs_only_from_the_search_list_is_given_it_for_the_signing_alone(tmp_path, from_update):
    # macOS 26.7 on GitHub's clean Mac: --keychain names Nova's, and codesign says "no identity
    # found" until it is in the search list too. Every repair then rebuilt Nova.app, signed ad hoc.
    mac = Mac(tmp_path)
    mac.has_signing()
    signed = mac.sign(from_update=from_update, NEEDS_LISTED="1")
    assert signed.returncode == 0, signed.stderr
    assert "Nova.app rebuilt, signed: certificate" in signed.stdout.splitlines()
    assert "Warning" not in signed.stderr and not mac.adhoc.exists()
    his = [str(mac.home / "Library/Keychains" / name) for name in ("login.keychain-db", "his own.keychain-db")]
    assert f"security list-keychains -d user -s {' '.join(his)} {mac.keychain}" in mac.calls()
    # His list is as it was, in its order, with a space in a name kept.
    assert _listed(mac) == his


def test_the_search_list_is_put_back_when_the_signing_fails_and_left_alone_when_it_cant_be_read(tmp_path):
    mac = Mac(tmp_path / "fails")
    mac.has_signing()
    assert mac.sign(from_update="yes", CODESIGN_FAILS="1").returncode == 3
    assert [os.path.basename(line) for line in _listed(mac)] == ["login.keychain-db", "his own.keychain-db"]
    # Read as empty, putting it back would leave him with no keychain at all.
    mac = Mac(tmp_path / "unread")
    mac.has_signing()
    assert mac.sign(from_update="yes", CODESIGN_FAILS="1", LIST_FAILS="1").returncode == 3
    assert not any(call.startswith("security list-keychains -d user -s") for call in mac.calls())


def test_a_mac_which_signs_without_it_never_has_its_search_list_changed(tmp_path):
    mac = Mac(tmp_path)
    assert mac.sign().returncode == 0
    assert not any(call.startswith("security list-keychains") for call in mac.calls())


def test_a_deploy_falls_back_to_ad_hoc_and_marks_it(tmp_path):
    mac = Mac(tmp_path)
    mac.has_signing()
    mac.has_nova()
    signed = mac.sign(CODESIGN_FAILS="1")
    assert signed.returncode == 0, signed.stderr
    assert any(call.startswith("codesign --force --sign -") for call in mac.calls())
    assert mac.adhoc.exists()
    assert "Nova.app rebuilt, signed: adhoc" in signed.stdout.splitlines()
    assert "the next run of Nova's installer tries the certificate again" in signed.stderr
    # The next deploy, with the certificate working, rebuilds with it and clears the mark.
    signed = mac.sign()
    assert signed.returncode == 0, signed.stderr
    assert "Nova.app rebuilt, signed: certificate" in signed.stdout.splitlines()
    assert not mac.adhoc.exists()


def test_a_deploy_never_replaces_a_keychain_it_cant_unlock(tmp_path):
    mac = Mac(tmp_path)
    mac.has_signing()
    signed = mac.sign(UNLOCK_FAILS="1")
    assert signed.returncode == 0, signed.stderr
    assert "Nova.app rebuilt, signed: adhoc" in signed.stdout.splitlines()
    assert "remove" in signed.stderr and "run Nova's installer again" in signed.stderr
    # Nothing install.sh says sends anyone to a deploy, which only its author's own machines can run.
    assert "deploy" not in "".join(line for line in code(INSTALL).splitlines() if "echo" in line)
    assert mac.keychain.exists() and mac.password.read_text() == PASSWORD
    assert not any(call.startswith("openssl") for call in mac.calls())
    assert "create-keychain" not in mac.stdin.read_text()
    # Nor makes one when only one of the two is there.
    mac.password.unlink()
    signed = mac.sign()
    assert signed.returncode == 0, signed.stderr
    assert "is as" in signed.stdout
    assert "only one of" in signed.stderr
    assert not mac.password.exists()


def test_an_update_keeps_a_mac_marked_ad_hoc_ad_hoc(tmp_path):
    # Only a deploy, with him there, moves a Mac from ad hoc to the certificate.
    mac = Mac(tmp_path)
    mac.has_signing()
    mac.adhoc.write_text("")
    signed = mac.sign(from_update="yes")
    assert signed.returncode == 0, signed.stderr
    assert "Nova.app rebuilt, signed: adhoc" in signed.stdout.splitlines()
    assert not any("--keychain" in call for call in mac.calls())


def test_an_update_never_re_signs_a_mac_that_lost_half_its_keychain(tmp_path):
    # It had the certificate (no ad hoc mark), so a rebuild must not flip it to ad hoc.
    for lost in ("keychain", "password"):
        mac = Mac(tmp_path / lost)
        mac.has_signing()
        mac.has_nova()
        getattr(mac, lost).unlink()
        failed = mac.sign(from_update="yes")
        assert failed.returncode == 3, failed.stderr
        assert not any(call.startswith("codesign") for call in mac.calls())
        assert mac.nova.read_text() == "old"
        assert "rebuilt" not in failed.stdout
        assert "only one of" in failed.stderr
        assert not mac.adhoc.exists()


def test_a_failed_make_signing_leaves_nothing_and_signs_ad_hoc(tmp_path):
    mac = Mac(tmp_path)
    temp = tmp_path / "temp"
    temp.mkdir()
    signed = mac.sign(OPENSSL_REQ_FAILS="1", TMPDIR=str(temp))
    assert signed.returncode == 0, signed.stderr
    assert any(call.startswith("openssl req") for call in mac.calls())
    assert not mac.keychain.exists() and not mac.password.exists()
    assert not mac.password.with_name("signing-password.new").exists()
    assert list(temp.iterdir()) == []
    assert "Warning: couldn't make Nova's signing certificate" in signed.stderr
    assert any(call.startswith("codesign --force --sign -") for call in mac.calls())
    assert not any("--keychain" in call for call in mac.calls())
    assert mac.adhoc.exists()
    assert "Nova.app rebuilt, signed: adhoc" in signed.stdout.splitlines()


def test_the_app_mark_covers_the_signing_identity(tmp_path):
    script = code(INSTALL)
    # The identity is chosen before the mark is compared.
    assert script.index("\nchoose_identity\n") < script.index('app_hash=$(app_hash_for "$identity")') < script.index(
        'if [ "$app_hash" = "$(cat "$app_mark"')
    hashes = subprocess.run(["bash", "-c", "sources_hash=abc\n" + "app_hash_for() {\n" + function(script, "app_hash_for")
                             + "\n}\napp_hash_for adhoc\napp_hash_for certificate\n"],
                            capture_output=True, text=True, check=True).stdout.split()
    assert len(hashes) == 2 and hashes[0] != hashes[1]
    # Moving from ad hoc to the certificate rebuilds once, and then not again.
    mac = Mac(tmp_path)
    mac.has_nova()
    assert "signed: adhoc" in mac.sign(from_update="yes").stdout
    assert "is as" in mac.sign(from_update="yes").stdout
    assert "signed: certificate" in mac.sign().stdout
    assert "is as" in mac.sign().stdout


def test_a_new_certificate_rebuilds_nova_app(tmp_path):
    # The mark says which certificate signed it, so a deploy which made a new one rebuilds
    # Nova.app there and then, not in a later update with nobody at the Mac.
    mac = Mac(tmp_path)
    mac.has_signing()
    mac.has_nova()
    assert "Nova.app rebuilt, signed: certificate" in mac.sign().stdout.splitlines()
    assert "is as" in mac.sign().stdout
    new = "2222222222222222222222222222222222222222"
    signed = mac.sign(STUB_CERT_SHA1=new)
    assert "Nova.app rebuilt, signed: certificate" in signed.stdout.splitlines()
    assert "is as" in mac.sign(STUB_CERT_SHA1=new).stdout
    # Read from Nova's own keychain, with no password.
    looked = [call for call in mac.calls() if call.startswith("security find-certificate")]
    assert looked == [f"security find-certificate -c Nova Code Signing -Z {mac.keychain}"]


def test_a_rebuild_says_how_it_was_signed(tmp_path):
    mac = Mac(tmp_path)
    mac.has_signing()
    first = mac.sign()
    assert "Nova.app rebuilt, signed: certificate" in first.stdout.splitlines()
    assert "rebuilt" not in first.stderr
    again = mac.sign()
    assert again.returncode == 0
    assert "rebuilt" not in again.stdout
    # Every bundle placed says so, the shell-script one too.
    script = code(INSTALL)
    assert script.count("place_bundle; then say_rebuilt") == 2
    assert 'echo "Nova.app rebuilt, signed: $signed"' in function(script, "say_rebuilt")


def test_install_closes_the_folders_and_the_password_file_to_other_accounts(tmp_path):
    # mkdir left them open to every account on the Mac, with the satellite's password, written
    # by hand as the script says, readable by all of them.
    mac = Mac(tmp_path)
    base = mac.data.parent
    closing = install_part("# This install's own folders are his alone", "# The SHA-256 of a file")
    # One installed before this: open folders, and a password file as an editor leaves it.
    for folder in (base, base / "config", base / "data"):
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o755)
    secrets = base / "config" / ".env"
    secrets.write_text("NOVA_BACKEND_TOKEN=not-a-real-password\n")
    secrets.chmod(0o644)
    closed = mac.run(closing)
    assert closed.returncode == 0, closed.stderr
    assert [folder.stat().st_mode & 0o777 for folder in (base, base / "config", base / "data")] == [0o700] * 3
    assert secrets.stat().st_mode & 0o777 == 0o600
    assert secrets.read_text() == "NOVA_BACKEND_TOKEN=not-a-real-password\n"
    # A new install has no password file yet, which is no failure - and none is made.
    new = Mac(tmp_path / "new")
    closed = new.run(closing)
    assert closed.returncode == 0, closed.stderr
    assert (new.data.parent / "config").stat().st_mode & 0o777 == 0o700
    assert not (new.data.parent / "config" / ".env").exists()

    script = code(INSTALL)
    # Before anything is copied or written into them, and the settings file as it is written.
    assert script.index('chmod 700 "$base" "$config" "$data"') < script.index("rsync")
    assert script.index('settings="$config/config.yaml"') < script.index('chmod 600 "$settings"') < script.index(
        "signing=")


def test_the_update_agent_is_written_and_loaded(tmp_path):
    update = plistlib.loads(agent("$bundle_id.update").replace("$data", "D").replace("$nova", "N")
                            .replace("$update_program", "P").encode())
    assert update["Label"] == "$bundle_id.update"
    assert update["ProgramArguments"] == ["N", "-P", "-c", "P", "D/update/update_mac.sh"]
    assert update["AbandonProcessGroup"] is True
    assert "RunAtLoad" not in update and "KeepAlive" not in update
    assert update["StandardOutPath"] == update["StandardErrorPath"] == "D/update/update_mac.log"
    assert update["LimitLoadToSessionType"] == "Aqua"
    assert update["ProcessType"] == "Interactive"
    assert 'mkdir -p "$app" "$config" "$data" "$data/update"' in code(INSTALL)

    mac = Mac(tmp_path)
    agents = install_part("# The three LaunchAgents", 'if [ ! -f "$config/.env" ]')
    loaded = mac.run(agents)
    assert loaded.returncode == 0, loaded.stderr
    written = plistlib.loads((mac.agents / f"{NEW_ID}.update.plist").read_bytes())
    assert written["Label"] == f"{NEW_ID}.update"
    assert written["ProgramArguments"][0] == str(mac.nova)
    assert written["ProgramArguments"][-1] == f"{mac.data}/update/update_mac.sh"
    for label in (f"{NEW_ID}.start", f"{NEW_ID}.update"):
        assert f"launchctl bootstrap gui/501 {mac.agents}/{label}.plist" in mac.calls()
    # The logon agent is left for the next login.
    assert not any(f"{NEW_ID}.plist" in call for call in mac.calls())


def written_agents(tmp_path, **env):
    """Runs install.sh's LaunchAgents part in a home of the test's, and gives the Mac and what it said."""
    mac = Mac(tmp_path)
    said = mac.run(install_part("# The three LaunchAgents", 'if [ ! -f "$config/.env" ]'), **env)
    assert said.returncode == 0, said.stderr
    return mac, said


def test_the_update_agent_runs_through_nova_apps_own_program_and_hands_over_to_the_helper(tmp_path):
    # macOS names a LaunchAgent in Login Items by its program: beside two lines called Nova
    # the update agent was "bash", from an unidentified developer, which a stranger switches off.
    mac, _ = written_agents(tmp_path)
    program = plistlib.loads((mac.agents / f"{NEW_ID}.update.plist").read_bytes())["ProgramArguments"]
    start = plistlib.loads((mac.agents / f"{NEW_ID}.start.plist").read_bytes())["ProgramArguments"]
    assert program[0] == start[0] == str(mac.nova)
    # Nothing of the installed code is named, which an update taken back would put back as it
    # was before this: only Nova.app's program, a line of Python for it, and the helper.
    assert program[1:3] == ["-P", "-c"] and len(program) == 5
    assert str(mac.data.parent / "app") not in " ".join(program[1:])

    # Run as launchd runs it, from /, with Python standing in for Nova.app's program (which is
    # Python in a process of another name) and a helper which says how it was run.
    helper = mac.data / "update" / "update_mac.sh"
    out = tmp_path / "out"
    helper.write_text(r'''#!/bin/bash
printf '%s\n' "$0" "$#" "${PYTHONEXECUTABLE:-unset}" "${__PYVENV_LAUNCHER__:-unset}" "$KEPT" > "$OUT"
yes | head -n 1 > /dev/null
printf '%s\n' "${PIPESTATUS[0]}" >> "$OUT"
if [ -r "/proc/$$/cmdline" ]; then tr '\0' ' ' < "/proc/$$/cmdline" >> "$OUT"; fi
exit 7
''')
    # launchd starts an agent with no signal held back, which whatever runs these tests may not.
    ran = subprocess.run([sys.executable] + program[1:], cwd="/", capture_output=True, text=True, timeout=60,
                         preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, []),
                         env={"PATH": os.environ["PATH"], "HOME": str(mac.home), "OUT": str(out), "KEPT": "kept",
                              "PYTHONEXECUTABLE": sys.executable, "__PYVENV_LAUNCHER__": sys.executable})
    # The helper's own exit is the agent's, as launchd and the satellite read it.
    assert ran.returncode == 7, ran.stderr
    said = out.read_text().splitlines()
    # Run by bash, by its own path, with no arguments, as it always was; without what Nova.app's
    # program adds to the environment for Python, and with the rest of it.
    assert said[:5] == [str(helper), "0", "unset", "unset", "kept"]
    # A pipe closing still ends what writes to it, as under a bash launchd started itself:
    # Python sets that signal to be ignored, and what it runs would inherit it.
    assert said[5] == "141"
    if len(said) > 6:
        # Its command line is bash's, so stopping everything of Nova's never stops the update.
        assert said[6].strip() == f"/bin/bash {helper}"


@pytest.mark.parametrize("state, said, reloaded", [
    ("running", f"Something runs from {NEW_ID}.update, so its new file is loaded at the next login", False),
    ("not running", f"Reloading {NEW_ID}.update", True)])
def test_a_changed_agent_is_loaded_again_only_while_nothing_runs_from_it(tmp_path, state, said, reloaded):
    # An update is run by the update agent itself: taking it away from under itself would end the update.
    mac = Mac(tmp_path)
    mac.agents.mkdir(parents=True)
    old = mac.agents / f"{NEW_ID}.update.plist"
    old.write_text("the agent as an earlier install wrote it, run by /bin/bash")
    wrote = mac.run(install_part("# The three LaunchAgents", 'if [ ! -f "$config/.env" ]'), LAUNCHCTL_STATE=state)
    assert wrote.returncode == 0, wrote.stderr
    # The new file is written either way.
    assert plistlib.loads(old.read_bytes())["ProgramArguments"][0] == str(mac.nova)
    assert said in wrote.stdout.splitlines()
    out = [call for call in mac.calls() if call == f"launchctl bootout gui/501/{NEW_ID}.update"]
    back = [call for call in mac.calls() if call == f"launchctl bootstrap gui/501 {old}"]
    assert (len(out), len(back)) == ((1, 1) if reloaded else (0, 0))


def test_both_agents_and_logon_only_on_the_first():
    logon = plistlib.loads(agent("$bundle_id").replace("$launcher", "L").replace("$nova", "N").encode())
    start = plistlib.loads(agent("$bundle_id.start").replace("$launcher", "L").replace("$nova", "N").encode())
    assert logon["Label"] == "$bundle_id"
    assert start["Label"] == "$bundle_id.start"
    assert logon["ProgramArguments"] == ["N", "L", "--logon"]
    assert start["ProgramArguments"] == ["N", "L"]
    assert logon["RunAtLoad"] is True
    assert logon["KeepAlive"] == {"SuccessfulExit": False}
    # SuccessfulExit implies RunAtLoad, which would start the deploy's agent at every login
    # beside the logon one, whatever "Start at login" says - so it has neither.
    assert "RunAtLoad" not in start and "KeepAlive" not in start
    for plist in (logon, start):
        assert plist["LimitLoadToSessionType"] == "Aqua"
        assert plist["ProcessType"] == "Interactive"
    script = code(INSTALL)
    # Written only when it differs, and loaded only when launchd hasn't it.
    assert "cmp -s" in script
    assert 'launchctl print "gui/$uid/$label"' in script
    assert 'launchctl bootstrap "gui/$uid"' in script


def test_install_never_touches_env_or_the_logon_mark():
    script = code(INSTALL)
    assert "no_logon_start" not in script
    # It says where the password goes, and never writes it.
    assert not re.search(r">\s*\"?\$config/\.env", script)
    assert '"$config/.env"' in script
    for starting in ("kickstart", "pkill", "kill "):
        assert starting not in script
    # The settings are written only if there are none.
    assert re.search(r'if \[ ! -f "\$settings" \]', script)


def test_the_settings_install_writes_are_ones_nova_accepts(tmp_path):
    from voice_assistant.config import Config

    written = re.search(r"<<'YAML'\n(.*?)\nYAML\n", read(INSTALL), re.DOTALL).group(1)
    (tmp_path / "config.yaml").write_text(written + "\n")
    section = Config(path=str(tmp_path / "config.yaml")).section
    assert section("backend")["address"] == "nova:10400"
    assert section("backend")["satellite"] == "mac"
    assert section("satellite")["trigger"] == "push_to_talk"


def test_install_pins_the_echo_cancellers_library():
    script = code(INSTALL)
    assert "https://conda.anaconda.org/conda-forge/osx-arm64/speexdsp-1.2.1-" in script
    assert re.search(r'speex_package_hash="[0-9a-f]{64}"', script)
    assert re.search(r'speex_hash="[0-9a-f]{64}"', script)
    assert "unpack_library.py" in script
    assert "lib/libspeexdsp.1.dylib" in script


def test_the_libraries_download_has_a_time_limit():
    # An update runs it with nobody there, so a stalled download mustn't hold it for ever.
    fetch = function(code(INSTALL), "fetch_speexdsp")
    assert re.search(r"curl .*--connect-timeout 20 --max-time 300 ", fetch)


def test_deploy_stops_when_the_mac_cant_be_reached():
    script = code(DEPLOY)
    reached = script.index("ssh -o BatchMode=yes -o ConnectTimeout=5 mac true")
    said = script.index("The Mac can't be reached (asleep, or off Tailscale), so nothing was deployed.")
    assert reached < said < script.index("git -C \"$repo\" archive")
    assert "exit 1" in script[said:said + 200]


def test_deploy_starts_only_what_was_running():
    script = deploy_remote()
    noted = max(script.index("if nova_running; then was_running=yes; fi"), script.index("first_install="))
    assert script.index('. "$src/scripts/mac/stop_nova.sh"') < noted < script.index("if ! stop_nova;")
    assert noted < script.index('bash "$src/scripts/mac/install.sh"')
    assert "pgrep -f" in function(read(STOP), "nova_running")
    started = script.index('start_nova_checked "$HOME/Applications/Nova.app"')
    env_check = script.index('-f "$base/config/.env"')
    assert script.index('"$was_running" = yes') < env_check < started
    assert script.count("kickstart") == 0 and script.count("start_nova_checked") == 1
    # The start is the shared, checked one: a kickstart which fails opens Nova.app instead.
    assert "kickstart" in function(read(STOP), "start_nova_checked")
    assert "open \"$bundle\"" in function(read(STOP), "start_nova_checked")
    assert "open Nova.app by hand" in script[started:]
    assert "Nova wasn't running, so it is left stopped" in script
    # Up to 15 seconds for the launchers to end, then, for anything left, more than the
    # launcher's own wait for its satellite; if anything is left even then, nothing is installed.
    stop = function(read(STOP), "stop_nova")
    assert re.search(r"-lt 30", stop) and "sleep 0.5" in stop
    second = int(re.findall(r'-lt (\d+) \]; do sleep 0\.5', stop)[1])
    assert second * 0.5 > load_launcher().STOP_WAIT
    stopped = re.search(r"if ! stop_nova; then\n(.*?)\n\s*fi", script, re.DOTALL).group(1)
    assert 'echo "Nova is still running, so nothing was installed" >&2' in stopped and "exit 1" in stopped


def test_an_install_which_fails_says_nova_was_stopped():
    script = deploy_remote()
    failed = re.search(r'if ! bash "\$src/scripts/mac/install.sh" --source "\$src"; then\n(.*?)\n\s*exit 1\n\s*fi',
                       script, re.DOTALL)
    assert failed and "stopped" in failed.group(1)


def test_deploy_refuses_a_commit_without_the_shared_stop():
    script = deploy_remote()
    refused = script.index('if [ ! -f "$src/scripts/mac/stop_nova.sh" ]; then')
    said = script.index("The brain's commit is too old for this deploy_mac.sh (it has no scripts/mac/stop_nova.sh), "
                        "so nothing was deployed.\" >&2")
    assert script.index("tar -xf") < refused < said < script.index('. "$src/scripts/mac/stop_nova.sh"')
    assert "exit 1" in script[said:said + 200]


def deploy_patterns(home: str) -> tuple:
    """The deploy's patterns for all of Nova's processes and for its launchers, as bash makes
    them from stop_nova.sh, which the deploy sources, for this home folder."""
    assert '. "$src/scripts/mac/stop_nova.sh"' in deploy_remote()
    made = subprocess.run(["bash", "-c", '. "$1"; printf "%s\\n" "$pattern" "$launchers"', "bash", STOP],
                          env={"HOME": home, "PATH": os.environ["PATH"]},
                          capture_output=True, text=True, check=True).stdout.splitlines()
    return made[0], made[1]


def test_the_deploy_stops_a_nova_opened_by_hand():
    # Opened from Finder, Nova.app's executable runs with no arguments (or an older macOS's
    # -psn_ one) and is the launcher itself.
    nova = "/Users/u/Applications/Nova.app/Contents/MacOS/Nova"
    app = "/Users/u/Library/Application Support/Nova/app"
    everything, launchers = deploy_patterns("/Users/u")
    for line in (nova, nova + " -psn_0_12345", f"{nova} {app}/scripts/mac/launcher.py --logon",
                 f"{nova} {app}/scripts/mac/launcher.py"):
        assert re.search(launchers, line), line
        assert re.search(everything, line), line
    for line in (f"{nova} {app}/satellite.py",
                 f"/Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python {app}/satellite.py"):
        assert not re.search(launchers, line), line
        assert re.search(everything, line), line
    for line in ("bash -s -- 0123", f"{nova}-other", "/usr/bin/vim notes.txt"):
        assert not re.search(everything, line), line


def test_deploy_sends_only_the_brains_commit():
    script = code(DEPLOY)
    assert "ssh nova 'sudo -n -u nova git -C /home/nova/Home-Assistant rev-parse HEAD'" in script
    assert 'cat-file -e "${commit}^{commit}"' in script
    assert 'archive --format=tar -o "$work/nova.tar" "$commit"' in script
    assert "mac:/tmp/nova-deploy.tar" in script
    assert 'install.sh" --source' in deploy_remote()
    assert '> "$app/COMMIT"' in deploy_remote()


def test_check_app_only_looks():
    script = code(CHECK_APP)
    for name in ("pgrep", "launchctl print", "codesign -dv", "no_logon_start", "COMMIT", "--version"):
        assert name in script
    for changing in ("rm ", "mv ", "cp ", "kill", "bootstrap", "bootout", "kickstart", "pip install", "tee", "mkdir",
                     "touch", "codesign --sign", "defaults write"):
        assert changing not in script
    # No output goes anywhere but the screen.
    assert not re.search(r">\s*(?!&|/dev/null)", script.replace("2>&1", ""))


def test_check_app_shows_the_three_agents_of_the_id_nova_app_goes_by_and_any_other_which_runs_it():
    script = code(CHECK_APP)
    read_at = script.index("id=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' \"$bundle/Contents/Info.plist\"")
    assert read_at < script.index('for label in "$id" "$id.start" "$id.update"; do')
    # One left by an earlier id would start a second launcher at login: it is shown, by what it runs.
    others = script[script.index('echo "== Other LaunchAgents which run Nova.app"'):]
    assert 'grep -F "$nova<" "$file" >/dev/null' in others
    assert '"$id" | "$id.start" | "$id.update") continue ;;' in others


def test_the_plist_names_nova_and_asks_for_the_microphone():
    with open(os.path.join(MAC, "Info.plist"), "rb") as file:
        plist = plistlib.load(file)
    # The id is filled in by install.sh, with the one the Mac's own Nova goes by.
    assert plist["CFBundleIdentifier"] == mac_identity.PLACEHOLDER == "@NOVA_BUNDLE_ID@"
    assert plistlib.loads(info_plist(NEW_ID).encode()) == {**plist, "CFBundleIdentifier": NEW_ID}
    assert plist["CFBundleName"] == plist["CFBundleExecutable"] == "Nova"
    assert plist["CFBundleIconFile"] == "Nova"
    assert plist["LSUIElement"] is True
    assert plist["LSMinimumSystemVersion"] == "13.0"
    assert plist["NSMicrophoneUsageDescription"] == "Nova listens when you press its shortcut."
    assert plist["NSAppleEventsUsageDescription"] == (
        "Nova asks System Events to shut down or restart the Mac when you tell it to.")
    assert plist["CFBundlePackageType"] == "APPL"


def test_the_launcher_runs_the_venv_and_opens_with_no_arguments():
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    assert "Library/Application Support/Nova/app/venv" in swift
    assert '"/pyvenv.cfg"' in swift
    assert '"/Python"' in swift
    assert '"PYTHONEXECUTABLE"' in swift
    assert '"Py_BytesMain"' in swift
    assert '"-psn_"' in swift
    assert '"/scripts/mac/launcher.py"' in swift and '"--open"' in swift
    assert "execv(" in swift


def test_the_mac_requirements_are_pinned():
    lines = [line for line in read(REQUIREMENTS).splitlines() if line and not line.startswith("#")]
    pins = dict(line.split("==") for line in lines)
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.!]*", line) for line in lines)
    objc = {name: version for name, version in pins.items() if name.startswith("pyobjc-")}
    assert len(set(objc.values())) == 1
    for name in ("pyobjc-core", "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz",
                 "pyobjc-framework-LocalAuthentication", "pyobjc-framework-MediaPlayer",
                 "pyobjc-framework-ApplicationServices"):
        assert name in objc
    # The computer's audio stack, at the PC's versions.
    pc = dict(line.split("==") for line in read(os.path.join(ROOT, "requirements-pc.txt")).splitlines()
              if line and not line.startswith("#"))
    for name in ("cffi", "numpy", "pycparser", "python-dotenv", "PyYAML", "sounddevice", "soundfile", "soxr",
                 "typing_extensions", "websocket-client", "zstandard"):
        assert pins[name] == pc[name]


@pytest.mark.parametrize("path", [INSTALL, DEPLOY, CHECK_APP, UPDATE, STOP, SETUP, UNINSTALL])
def test_install_is_bash_3_2(path):
    # The Mac's own bash is 3.2, which has none of these.
    script = code(path)
    for newer in ("declare -A", "mapfile", "readarray", "${", "&>>", "|&", "coproc", "local -n", "read -i", "wait -n",
                  "$EPOCHSECONDS", "globstar", "lastpipe"):
        if newer == "${":
            assert not re.search(r"\$\{\w+(,,|\^\^|,|\^)\}", script)
            assert not re.search(r"\$\{\w+@[QEPAa]\}", script)
        else:
            assert newer not in script
    # Plain ASCII, as each file's header says: the Mac's own bash reads bytes.
    read(path)


@pytest.mark.parametrize("name", sorted(name for name in os.listdir(MAC) if name.endswith(".sh")) + ["../deploy_mac.sh"])
def test_every_mac_script_parses(name):
    # Read through by bash without running a line: a quote or a bracket left open anywhere
    # in a script is otherwise found only when a Mac reaches it.
    parsed = subprocess.run(["bash", "-n", os.path.join(MAC, name)], capture_output=True, text=True)
    assert parsed.returncode == 0, parsed.stderr
    # No apostrophe in the words given for an unset variable, which the Mac's bash 3.2 takes
    # for the start of a quoted string even between double quotes.
    assert not re.search(r"\$\{\w+:?[-=+?][^}\n]*'", code(os.path.join(MAC, name)))
    # Nor a quoted pattern inside a quoted expansion, "${name#"$other"}", whose inner quotes
    # the two read differently: it is taken apart into a line of its own instead.
    assert not re.search(r'"\$\{\w+[#%]{1,2}"', code(os.path.join(MAC, name)))


def test_nothing_a_mac_script_says_speaks_of_the_user_as_he():
    # The lines were only ever read by their author; through the installer anyone reads them.
    for name in sorted(os.listdir(MAC)):
        if name.endswith(".sh"):
            said = [line for line in code(os.path.join(MAC, name)).splitlines() if "echo" in line or "stop_with" in line]
            assert not [line for line in said if re.search(r"\b(he|his|him)\b", line)], name
    assert "Warning: couldn't load $label (are you logged in at the Mac?); it loads at the next login" in code(INSTALL)
