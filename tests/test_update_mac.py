"""
Update Mac Test
Checks scripts/mac/update_mac.sh, the Mac's installer for an update its brain sent, by running
it under bash with stand-ins for macOS's tools and a stub install.sh in the new code: that it
waits on the satellite's hold, stops Nova, keeps a copy of what it replaces, installs, starts
Nova and waits for the new code to say it reconnected, and that anything else takes the old
code back and says why in result.json and failed.json. And that it stops Nova exactly as
deploy_mac.sh does, through the one scripts/mac/stop_nova.sh. The real proof is an update on
the Mac.
"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
MAC = ROOT / "scripts" / "mac"
SCRIPT = MAC / "update_mac.sh"
STOP = MAC / "stop_nova.sh"
DEPLOY = ROOT / "scripts" / "deploy_mac.sh"

# update_mac.sh keeps the code before, and puts it back, with rsync, which every Mac has. Where it's
# missing, a test which runs an update as far as that is skipped, as one which decodes real audio is
# without ffmpeg (test_navidrome.py) - rather than failing, or passing only because nothing was kept.
needs_rsync = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync")

OLD = "a" * 40
NEW = "b" * 40

# The id the Nova.app on this Mac goes by: not the one new installs get, as a Mac installed
# under an earlier id keeps it, and its agents' names with it.
ID = "org.example.nova"
INFO_PLIST = f"""<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
	<key>CFBundleDisplayName</key>
	<string>Nova</string>
	<key>CFBundleIdentifier</key>
	<string>{ID}</string>
</dict>
</plist>
"""

# Stand-ins for macOS's tools, each writing its command line to $STUB_LOG. Nova "runs" while
# the file $STUB_DIR/running is there: a kickstart or open makes it, pkill removes it, and
# pgrep finds it, or always finds Nova if STUB_NEVER_STOPS is set. A kickstart confirms the
# version in app/COMMIT if STUB_CONFIRMS is set, as the new code does once it reconnects.
# With STUB_SPAWN_FAILS=N the first N kickstarts exit 0 but don't make the file, as launchd does when
# its spawn fails, and launchctl print then says why. sleep waits a moment only, so the counted
# waits are quick, and moves the clock date +%s reads on by its second: by an hour instead for
# each wait numbered in STUB_ASLEEP (the Mac slept through it), and the wait numbered
# STUB_CONFIRMS_AT confirms the version, as the new code does once the Mac is properly awake.
STUBS = {
    "launchctl": r'''
if [ "$1" = print ]; then
    if [ -n "${STUB_SPAWN_FAILS:-}" ]; then
        echo "${2##*/} = {"
        echo "	state = not running"
        echo "	last exit reason = OS_REASON_CODESIGNING"
        echo "}"
    fi
    exit 0
fi
if [ "$1" = kickstart ]; then
    echo kick >> "$STUB_DIR/kicks"
    # A kickstart which fails starts nothing.
    if [ -n "${STUB_KICKSTART_FAILS:-}" ]; then exit 1; fi
    if [ -n "${STUB_SPAWN_FAILS:-}" ] && [ "$(wc -l < "$STUB_DIR/kicks")" -le "$STUB_SPAWN_FAILS" ]; then exit 0; fi
    : > "$STUB_DIR/running"
    if [ -n "${STUB_CONFIRMS:-}" ]; then cp "$NOVA_MAC_BASE/app/COMMIT" "$NOVA_MAC_BASE/data/update/confirmed"; fi
fi
''',
    "open": ': > "$STUB_DIR/running"\n'
            'if [ -n "${STUB_CONFIRMS:-}" ]; then cp "$NOVA_MAC_BASE/app/COMMIT" "$NOVA_MAC_BASE/data/update/confirmed"; fi\n',
    "pgrep": 'if [ -n "${STUB_NEVER_STOPS:-}" ] || [ -e "$STUB_DIR/running" ]; then exit 0; fi\nexit 1\n',
    "pkill": 'if [ -z "${STUB_NEVER_STOPS:-}" ]; then rm -f "$STUB_DIR/running"; fi\n',
    "ditto": 'cp -R "$1" "$2"\n',
    "sleep": r'''/bin/sleep 0.01
if [ "$1" = 1 ]; then
    count=$(( $(cat "$STUB_DIR/sleeps" 2> /dev/null || echo 0) + 1 ))
    echo "$count" > "$STUB_DIR/sleeps"
    step=1
    for asleep in ${STUB_ASLEEP:-}; do if [ "$asleep" = "$count" ]; then step=3600; fi; done
    echo $(( $(cat "$STUB_DIR/clock" 2> /dev/null || echo 1000000) + step )) > "$STUB_DIR/clock"
    if [ "$count" = "${STUB_CONFIRMS_AT:-}" ]; then cp "$NOVA_MAC_BASE/app/COMMIT" "$NOVA_MAC_BASE/data/update/confirmed"; fi
fi
''',
}

# The clock, as the sleep stand-in moves it; any other date is the real one. Not logged, so the
# order of the calls the tests look at is the script's own.
DATE_STUB = r'''#!/bin/bash
if [ "$1" = +%s ]; then cat "$STUB_DIR/clock" 2> /dev/null || echo 1000000; exit 0; fi
exec /bin/date "$@"
'''

# install.sh as the new code has it: copies the code over as the real one does, then does
# what STUB_INSTALL says. "packages" changes the venv; "fail" fails saying why on its last
# line; "sign" exits 3 as a Mac which couldn't sign with its certificate does, saying so;
# "three" exits 3 as any other failed command could (rsync's 3); "adhoc" rebuilds Nova.app
# signed ad hoc.
INSTALL_STUB = r'''#!/bin/bash
echo "$*" >> "$STUB_DIR/install.log"
app="$NOVA_MAC_BASE/app"
case "${STUB_INSTALL:-}" in
    stream)
        # Says a line, then waits a moment for the test to have seen it in the log.
        echo "Copying the code"
        tries=0
        while [ ! -e "$STUB_DIR/seen" ] && [ "$tries" -lt 100 ]; do /bin/sleep 0.05; tries=$((tries + 1)); done
        if [ -e "$STUB_DIR/seen" ]; then echo streamed >> "$STUB_DIR/install.log"; fi ;;
    sign)
        echo "Couldn't sign Nova.app with Nova's certificate, so it isn't signed ad hoc in an update" >&2
        echo "Nova.app couldn't be signed with Nova's certificate, so the Nova.app before is left in place and the install stops here (exit 3)" >&2
        exit 3 ;;
    three) echo "Copying the code"; echo "rsync error: some files could not be transferred (code 3)"; exit 3 ;;
esac
rsync -a --checksum --delete --exclude venv "$2/" "$app/"
case "${STUB_INSTALL:-}" in
    fail) echo "Copying the code"; echo "pip couldn't install numpy"; echo; exit 1 ;;
    packages) echo new > "$app/venv/lib/package.py"; shasum -a 256 "$app/requirements-mac.txt" | cut -d ' ' -f 1 > "$app/venv/requirements-mac.sha256" ;;
    adhoc) echo new > "$NOVA_MAC_APP_BUNDLE/Contents/MacOS/Nova"; echo "Nova.app rebuilt, signed: adhoc" ;;
    *) echo new > "$NOVA_MAC_APP_BUNDLE/Contents/MacOS/Nova"; echo "Nova.app rebuilt, signed: certificate" ;;
esac
echo "Installed"
'''

SIGNING = "Nova couldn't sign itself on the Mac, so the update was taken back."
ADHOC = ("Nova.app was rebuilt, so the Mac needs its permissions again. Open Nova there and allow the microphone. "
         "Under Accessibility, remove Nova with the minus button and add it with +, or run this there.")
# What clears the Accessibility entry macOS no longer honours, for the id the Nova.app on this Mac goes by.
ADHOC_COMMAND = f"tccutil reset Accessibility {ID}"
# What he is told to do when only the installer can mend the Mac, and the command for it.
RUN_AGAIN = "Run Nova's installer again on that Mac, from the folder Nova's code is in."
INSTALLER = "bash scripts/mac/setup.sh"
NO_CONFIRM = "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Mac:
    """A Mac's Nova (app, venv, Nova.app) at the old commit, with the brain's new code unpacked
    in the update folder as voice_assistant/update_install.py leaves it."""

    def __init__(self, tmp_path: Path, under: str = "Library"):
        self.tmp = tmp_path
        self.base = tmp_path / under / "Nova"
        self.app = self.base / "app"
        self.venv = self.app / "venv"
        self.bundle = tmp_path / "My Applications" / "Nova.app"
        self.nova = self.bundle / "Contents" / "MacOS" / "Nova"
        self.folder = self.base / "data" / "update"
        self.new = self.folder / "new"
        self.stubs = tmp_path / "stubs"
        self.log = tmp_path / "calls.log"
        self.running = tmp_path / "running"
        for path in (self.app, self.venv / "bin", self.venv / "lib", self.nova.parent, self.new / "scripts" / "mac",
                     self.stubs):
            path.mkdir(parents=True, exist_ok=True)
        # The old code, and a venv whose packages are as its requirements say.
        (self.app / "satellite.py").write_text("old\n")
        (self.app / "gone.py").write_text("old\n")
        (self.app / "requirements-mac.txt").write_text("numpy==1\n")
        (self.app / "COMMIT").write_text(OLD + "\n")
        (self.venv / "bin" / "python3").symlink_to(sys.executable)
        (self.venv / "lib" / "package.py").write_text("old\n")
        (self.venv / "requirements-mac.sha256").write_text(sha256(self.app / "requirements-mac.txt") + "\n")
        (self.venv / "nova-app.sha256").write_text("old mark\n")
        self.nova.write_text("old")
        (self.bundle / "Contents" / "Info.plist").write_text(INFO_PLIST)
        # The new code, with the same packages unless a test says otherwise.
        (self.new / "satellite.py").write_text("new\n")
        # Written in the same second as the old, with the same size, so only the contents tell
        # them apart, as rsync's quick check can't: the take-back must still put the old back.
        os.utime(self.new / "satellite.py", ns=(os.stat(self.app / "satellite.py").st_mtime_ns,) * 2)
        (self.new / "requirements-mac.txt").write_text("numpy==1\n")
        install = self.new / "scripts" / "mac" / "install.sh"
        install.write_text(INSTALL_STUB)
        install.chmod(0o755)
        for name in ("update_mac.sh", "stop_nova.sh"):
            (self.folder / name).write_bytes((MAC / name).read_bytes())
        (self.folder / "job.json").write_text(json.dumps({"version": NEW, "previous": OLD, "source": str(self.new)}))
        for name, body in STUBS.items():
            stub = self.stubs / name
            stub.write_text('#!/bin/bash\nprintf "%s" "$(basename "$0")" >> "$STUB_LOG"\nprintf " %s" "$@" >> "$STUB_LOG"\n'
                            'echo >> "$STUB_LOG"\n' + body)
            stub.chmod(0o755)
        (self.stubs / "date").write_text(DATE_STUB)
        (self.stubs / "date").chmod(0o755)
        self.log.write_text("")
        # The satellite was running to receive the offer.
        self.running.write_text("")

    def env(self, **extra) -> dict:
        return {**os.environ, "PATH": f"{self.stubs}:{os.environ['PATH']}", "HOME": str(self.tmp),
                "NOVA_MAC_BASE": str(self.base), "NOVA_MAC_APP_BUNDLE": str(self.bundle), "STUB_LOG": str(self.log),
                "STUB_DIR": str(self.tmp), "NOVA_CONFIRM_WAIT": "2", "NOVA_HOLD_MOST": "4", **extra}

    def run(self, **extra) -> subprocess.CompletedProcess:
        # From /, as launchd runs it, with no arguments.
        return subprocess.run(["/bin/bash", str(self.folder / "update_mac.sh")], cwd="/", env=self.env(**extra),
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)

    def calls(self, name: str) -> list:
        return [line for line in self.log.read_text().splitlines() if line.split(" ")[0] == name]

    def result(self, name: str = "result.json"):
        path = self.folder / name
        return json.loads(path.read_text()) if path.exists() else None

    def assert_old(self):
        """Everything is as it was before the update."""
        assert (self.app / "satellite.py").read_text() == "old\n"
        assert (self.app / "gone.py").read_text() == "old\n"
        assert (self.app / "COMMIT").read_text().strip() == OLD
        assert self.nova.read_text() == "old"
        assert (self.venv / "nova-app.sha256").read_text() == "old mark\n"

    def assert_cleaned(self):
        assert not self.new.exists()
        assert not (self.folder / "job.json").exists()


@needs_rsync
def test_an_install_that_confirms_writes_no_result(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_CONFIRMS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.result() is None and mac.result("failed.json") is None
    assert (mac.app / "COMMIT").read_text().strip() == NEW
    assert (mac.app / "satellite.py").read_text() == "new\n"
    assert not (mac.app / "gone.py").exists()
    assert mac.nova.read_text() == "new\n"
    kicks = mac.calls("launchctl")
    # The agent of the id the Nova.app here goes by, whichever id the new code would give a new install.
    assert kicks == [f"launchctl kickstart gui/{os.getuid()}/{ID}.start"]
    assert mac.calls("open") == []
    # Run with the new code as its source, from an update, reading nothing.
    assert (tmp_path / "install.log").read_text() == f"--source {mac.new} --from-update\n"
    assert not (mac.folder / "notes").exists()
    mac.assert_cleaned()


@needs_rsync
def test_no_confirmation_takes_everything_back(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(NOVA_CONFIRM_WAIT="2")
    assert process.returncode != 0
    mac.assert_old()
    for name in ("result.json", "failed.json"):
        assert mac.result(name) == {"version": NEW, "ok": False, "error": NO_CONFIRM}
    # Started with the new code, stopped, and started again with the old.
    assert len(mac.calls("launchctl")) == 2
    assert mac.running.exists()
    # Nothing is left half written.
    assert not list(mac.folder.glob("*.tmp"))
    mac.assert_cleaned()


@needs_rsync
def test_a_failed_install_is_taken_back_with_its_last_line(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_INSTALL="fail")
    assert process.returncode != 0
    mac.assert_old()
    for name in ("result.json", "failed.json"):
        assert mac.result(name) == {"version": NEW, "ok": False, "error": "The install failed: pip couldn't install numpy"}
    # Nova, stopped for the install, is started again, once.
    assert len(mac.calls("launchctl")) == 1 and mac.running.exists()
    mac.assert_cleaned()


@needs_rsync
def test_a_signing_failure_takes_back_with_its_own_note(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_INSTALL="sign")
    assert process.returncode != 0
    mac.assert_old()
    for name in ("result.json", "failed.json"):
        assert mac.result(name) == {"version": NEW, "ok": False, "error": SIGNING,
                                    "needs_you": [{"why": f"{SIGNING} {RUN_AGAIN}", "command": INSTALLER}]}
    assert len(mac.calls("launchctl")) == 1 and mac.running.exists()
    mac.assert_cleaned()


@needs_rsync
def test_an_exit_3_without_the_signing_line_is_an_ordinary_failure(tmp_path):
    # Any command under install.sh's set -e can end it with 3, rsync's own among them.
    mac = Mac(tmp_path)
    process = mac.run(STUB_INSTALL="three")
    assert process.returncode != 0
    mac.assert_old()
    for name in ("result.json", "failed.json"):
        assert mac.result(name) == {"version": NEW, "ok": False,
                                    "error": "The install failed: rsync error: some files could not be transferred (code 3)"}


def test_the_signing_line_looked_for_is_the_one_install_sh_says():
    said = re.search(r'^signing_stop="([^"]+)"$', SCRIPT.read_text(), re.MULTILINE).group(1)
    install = (MAC / "install.sh").read_text()
    assert f'echo "{said}" >&2\n    exit 3\n' in install
    assert said in INSTALL_STUB


@needs_rsync
def test_an_ad_hoc_rebuild_leaves_its_note(tmp_path):
    from voice_assistant.update_state import UpdateState
    mac = Mac(tmp_path)
    process = mac.run(STUB_INSTALL="adhoc", STUB_CONFIRMS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    assert (mac.folder / "notes").read_text() == f"{ADHOC}\t{ADHOC_COMMAND}\n"
    # The satellite reads it as something he must do, whole (a why is cut at 200 characters),
    # with the command which does it. Switching Nova off and on under Accessibility, which the
    # note used to ask for, is what decision 0043 found doesn't mend it.
    assert UpdateState(str(mac.folder))._needs_you() == [{"why": ADHOC, "command": ADHOC_COMMAND}]
    assert len(ADHOC) <= 200 and "off and on" not in ADHOC


@needs_rsync
def test_the_notes_command_names_the_id_of_the_nova_app_installed_and_none_if_it_gives_none(tmp_path):
    # The id is the Mac's own, never one written into the helper: the helper which runs is the
    # running code's copy, and a Mac may go by an earlier id than the code would give.
    mac = Mac(tmp_path)
    (mac.bundle / "Contents" / "Info.plist").write_text(INFO_PLIST.replace(ID, "org.example.another"))
    mac.run(STUB_INSTALL="adhoc", STUB_CONFIRMS="1")
    assert (mac.folder / "notes").read_text() == f"{ADHOC}\ttccutil reset Accessibility org.example.another\n"
    assert "tccutil reset Accessibility $" in SCRIPT.read_text() and "nova_id" not in SCRIPT.read_text()
    other = Mac(tmp_path / "none")
    (other.bundle / "Contents" / "Info.plist").unlink()
    other.run(STUB_INSTALL="adhoc", STUB_CONFIRMS="1")
    assert (other.folder / "notes").read_text() == ADHOC + "\t\n"


@needs_rsync
def test_a_certificate_rebuild_leaves_no_note(tmp_path):
    mac = Mac(tmp_path)
    mac.run(STUB_CONFIRMS="1")
    assert not (mac.folder / "notes").exists()


@needs_rsync
def test_an_ad_hoc_rebuild_taken_back_takes_its_note_back(tmp_path):
    mac = Mac(tmp_path)
    # Notes from before this run, the same note among them, from an earlier rebuild.
    before = f"Something else\tdo this\n{ADHOC}\t{ADHOC_COMMAND}\n"
    (mac.folder / "notes").write_text(before)
    mac.run(STUB_INSTALL="adhoc")
    # The old Nova.app, which macOS knows, is back, so the notes are as they were.
    mac.assert_old()
    assert (mac.folder / "notes").read_text() == before
    assert not (mac.folder / "notes.before").exists()


@needs_rsync
def test_an_ad_hoc_rebuild_taken_back_leaves_no_notes_if_there_were_none(tmp_path):
    mac = Mac(tmp_path)
    mac.run(STUB_INSTALL="adhoc")
    assert not (mac.folder / "notes").exists()


@needs_rsync
def test_the_installs_output_reaches_the_log_as_it_runs(tmp_path):
    mac = Mac(tmp_path)
    process = subprocess.Popen(["/bin/bash", str(mac.folder / "update_mac.sh")], cwd="/",
                               env=mac.env(STUB_INSTALL="stream", STUB_CONFIRMS="1"), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, text=True)
    try:
        for line in process.stdout:
            if line.strip() == "Copying the code":
                (tmp_path / "seen").write_text("")
                break
        rest = process.stdout.read()
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
    # Seen while install.sh still ran, and its exit code still counted.
    assert "streamed" in (tmp_path / "install.log").read_text()
    assert process.returncode == 0, rest
    assert not (mac.folder / "install.out").exists()


@needs_rsync
def test_each_run_begins_the_log_with_its_date_and_time(tmp_path):
    # launchd appends every run to one log, so without it nobody can tell when a line was written.
    mac = Mac(tmp_path)
    said = mac.run(STUB_CONFIRMS="1").stdout.splitlines()
    assert re.fullmatch(r"== \d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4} An update begins", said[0]), said[0]
    assert sum(line.startswith("== ") for line in said) == 1
    # Even a run which can do nothing else.
    (mac.venv / "bin" / "python3").unlink()
    assert mac.run().stdout.splitlines()[0].endswith(" An update begins")


def test_no_python_says_so_in_the_log(tmp_path):
    mac = Mac(tmp_path)
    (mac.venv / "bin" / "python3").unlink()
    process = mac.run()
    assert process.returncode != 0
    assert "There's no Python at /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" in process.stdout
    assert mac.calls("pkill") == [] and mac.calls("launchctl") == []
    mac.assert_old()


@needs_rsync
def test_the_venv_is_kept_only_when_the_packages_change(tmp_path):
    same = Mac(tmp_path / "same")
    same.run(STUB_INSTALL="fail")
    assert not (same.folder / "previous" / "venv").exists()
    assert (same.folder / "previous" / "marks" / "requirements-mac.sha256").exists()
    assert (same.venv / "lib" / "package.py").read_text() == "old\n"

    changed = Mac(tmp_path / "changed")
    (changed.new / "requirements-mac.txt").write_text("numpy==2\n")
    old_mark = (changed.venv / "requirements-mac.sha256").read_text()
    changed.run(STUB_INSTALL="packages")
    assert (changed.folder / "previous" / "venv" / "lib" / "package.py").read_text() == "old\n"
    # Taken back whole: the old packages and the mark which says so.
    assert (changed.venv / "lib" / "package.py").read_text() == "old\n"
    assert (changed.venv / "requirements-mac.sha256").read_text() == old_mark
    assert (changed.venv / "bin" / "python3").is_symlink()
    changed.assert_old()


def test_nova_which_wont_stop_changes_nothing(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_NEVER_STOPS="1")
    assert process.returncode != 0
    mac.assert_old()
    assert (tmp_path / "install.log").exists() is False
    assert not (mac.folder / "previous").exists()
    assert mac.calls("launchctl") == [] and mac.calls("open") == []
    for name in ("result.json", "failed.json"):
        assert mac.result(name) == {"version": NEW, "ok": False, "error": "The install failed: Nova didn't stop"}
    mac.assert_cleaned()


@needs_rsync
def test_the_confirm_wait_counts_seconds_waited(tmp_path):
    script = SCRIPT.read_text()
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    # Seconds waited awake, never a deadline: bash's SECONDS runs on through a sleep.
    assert "SECONDS" not in code
    assert 'CONFIRM_WAIT="${NOVA_CONFIRM_WAIT:-180}"' in script
    assert 'HOLD_MOST="${NOVA_HOLD_MOST:-600}"' in script
    assert re.search(r"do sleep 2; waited=\$\(\(waited \+ 2\)\); done", script)
    # And run: five waits of a second, then taken back.
    mac = Mac(tmp_path)
    mac.run(NOVA_CONFIRM_WAIT="5")
    assert mac.calls("sleep").count("sleep 1") == 5
    assert mac.result()["error"] == NO_CONFIRM


@needs_rsync
def test_a_mac_asleep_during_the_wait_isnt_judged_until_it_has_been_awake_for_all_of_it(tmp_path):
    # As on the night a good release was taken back: handed over, then asleep, with the Mac's
    # own wakes of a second or two (each wait it slept through took an hour by the clock), none
    # long enough for the new code to reach the brain; then properly awake, when it does.
    mac = Mac(tmp_path)
    process = mac.run(NOVA_CONFIRM_WAIT="5", STUB_ASLEEP="3 6 9 12 15", STUB_CONFIRMS_AT="18")
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.result() is None and mac.result("failed.json") is None
    assert (mac.app / "COMMIT").read_text().strip() == NEW
    # Said once, not at every wake.
    assert process.stdout.count("The Mac slept") == 1


@needs_rsync
def test_a_mac_awake_after_a_sleep_has_the_whole_wait_from_then_and_no_more(tmp_path):
    mac = Mac(tmp_path)
    mac.run(NOVA_CONFIRM_WAIT="5", STUB_ASLEEP="3")
    # Two waits, the one it slept through, then five awake, then taken back.
    assert mac.calls("sleep").count("sleep 1") == 8
    assert mac.result()["error"] == NO_CONFIRM
    mac.assert_old()


@needs_rsync
def test_a_clock_put_back_during_the_wait_is_an_ordinary_second(tmp_path):
    mac = Mac(tmp_path)
    (tmp_path / "clock").write_text("1000000\n")
    # The clock goes back a day at the third wait: no sleep, so the wait is not made longer.
    (mac.stubs / "sleep").write_text((mac.stubs / "sleep").read_text().replace(
        'step=1\n', 'step=1\n    if [ "$count" = 3 ]; then step=-86400; fi\n'))
    mac.run(NOVA_CONFIRM_WAIT="5")
    assert mac.calls("sleep").count("sleep 1") == 5
    assert mac.result()["error"] == NO_CONFIRM


@needs_rsync
def test_a_hold_is_waited_on_then_gone_ahead_with(tmp_path):
    mac = Mac(tmp_path)
    (mac.folder / "hold").write_text("")
    process = mac.run(NOVA_HOLD_MOST="4", STUB_CONFIRMS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    calls = [line for line in mac.log.read_text().splitlines() if not line.startswith("pgrep")]
    # Two looks two seconds apart, then Nova is stopped anyway.
    assert calls[:2] == ["sleep 2", "sleep 2"]
    assert calls[2].startswith("pkill")
    assert (mac.app / "COMMIT").read_text().strip() == NEW


@needs_rsync
def test_the_log_says_each_step_and_how_long_it_held(tmp_path):
    # As the hand checks read it: the hold, the stop, the snapshot, the install and the confirmation.
    mac = Mac(tmp_path)
    (mac.folder / "hold").write_text("")
    process = mac.run(NOVA_HOLD_MOST="4", STUB_CONFIRMS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    said = process.stdout.splitlines()
    steps = ["Waiting while Nova is busy", "Nova was still busy after 4 seconds, so it is stopped anyway",
             "Held 4 seconds", "Stopping Nova", "Keeping the code before", f"Installing {NEW}", "Starting Nova",
             "The new code reconnected"]
    assert [line for line in said if line in steps] == steps
    # With no hold, nothing is said of one.
    mac = Mac(tmp_path / "free")
    said = mac.run(STUB_CONFIRMS="1").stdout.splitlines()
    assert "Waiting while Nova is busy" not in said and not any(line.startswith("Held") for line in said)
    assert "Keeping the code before" in said


@needs_rsync
def test_being_stopped_part_way_takes_it_back(tmp_path):
    mac = Mac(tmp_path)
    process = subprocess.Popen(["/bin/bash", str(mac.folder / "update_mac.sh")], cwd="/",
                               env=mac.env(NOVA_CONFIRM_WAIT="3000"), stdin=subprocess.DEVNULL)
    try:
        for _ in range(200):
            if "sleep 1" in mac.log.read_text():
                break
            time.sleep(0.05)
        assert "sleep 1" in mac.log.read_text()
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
    mac.assert_old()
    assert mac.result()["error"] == "The update was stopped part way, so it was taken back."
    assert len(mac.calls("launchctl")) == 2 and mac.running.exists()
    mac.assert_cleaned()


@needs_rsync
def test_a_stale_confirmed_does_not_confirm(tmp_path):
    mac = Mac(tmp_path)
    # From an earlier update which held this very version.
    (mac.folder / "confirmed").write_text(NEW + "\n")
    mac.run()
    mac.assert_old()
    assert mac.result()["error"] == NO_CONFIRM


@needs_rsync
def test_paths_with_spaces_install_and_confirm(tmp_path):
    mac = Mac(tmp_path / "a home", under="Library/Application Support")
    process = mac.run(STUB_CONFIRMS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    assert (mac.app / "COMMIT").read_text().strip() == NEW
    assert mac.result() is None
    mac.assert_cleaned()


@needs_rsync
def test_a_failed_take_back_says_what_to_run(tmp_path):
    mac = Mac(tmp_path)
    # A stand-in for ditto which can't copy the old Nova.app back.
    ditto = mac.stubs / "ditto"
    ditto.write_text('#!/bin/bash\ncase "$1" in */previous/Nova.app) exit 1 ;; esac\ncp -R "$1" "$2"\n')
    mac.run()
    why = "The new code couldn't be taken back."
    assert mac.result() == {"version": NEW, "ok": False, "error": why,
                            "needs_you": [{"why": f"{why} {RUN_AGAIN}", "command": INSTALLER}]}
    # Whatever is there is started: with Nova.app gone no agent can be named from it, so it is opened.
    assert len(mac.calls("launchctl")) == 1 and mac.calls("open") == [f"open {mac.bundle}"]
    assert mac.running.exists()


@needs_rsync
def test_a_failed_kickstart_opens_nova_app(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_CONFIRMS="1", STUB_KICKSTART_FAILS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.calls("open") == [f"open {mac.bundle}"]


def kickstarts(mac):
    return [c for c in mac.calls("launchctl") if c.startswith("launchctl kickstart")]


@needs_rsync
def test_a_spawn_failure_is_tried_again_and_the_update_confirms(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_CONFIRMS="1", STUB_SPAWN_FAILS="1")
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.result() is None
    assert len(kickstarts(mac)) == 2 and mac.calls("open") == []
    assert "OS_REASON_CODESIGNING" in process.stdout


@needs_rsync
def test_three_spawn_failures_open_nova_app(tmp_path):
    mac = Mac(tmp_path)
    process = mac.run(STUB_CONFIRMS="1", STUB_SPAWN_FAILS="3")
    assert process.returncode == 0, process.stdout + process.stderr
    assert len(kickstarts(mac)) == 3
    assert mac.calls("open") == [f"open {mac.bundle}"]
    assert mac.running.exists()


def test_a_nova_already_running_is_not_started_again(tmp_path):
    mac = Mac(tmp_path)
    script = f'. "{STOP}"; start_nova_checked "{mac.bundle}"'
    process = subprocess.run(["/bin/bash", "-c", script], env=mac.env(), capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=60)
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.calls("launchctl") == [] and mac.calls("open") == []


def test_a_nova_that_never_starts_returns_1(tmp_path):
    mac = Mac(tmp_path)
    mac.running.unlink()
    (mac.stubs / "open").write_text("#!/bin/bash\nexit 0\n")
    script = f'. "{STOP}"; start_nova_checked "{mac.bundle}"'
    process = subprocess.run(["/bin/bash", "-c", script], env=mac.env(STUB_SPAWN_FAILS="9"), capture_output=True,
                             text=True, stdin=subprocess.DEVNULL, timeout=60)
    assert process.returncode == 1
    assert "Nova didn't start" in process.stdout


def start_by_hand(mac, **env):
    """Runs stop_nova.sh's start, as a deploy, an update and the installer do, with Nova stopped."""
    mac.running.unlink()
    script = f'. "{STOP}"; start_nova_checked "{mac.bundle}"'
    return subprocess.run(["/bin/bash", "-c", script], env=mac.env(**env), capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60)


def test_nova_is_started_by_the_agent_of_the_id_its_own_app_goes_by(tmp_path):
    # The label was written into the script, so a Mac whose Nova.app goes by another id had
    # an agent nothing would ever start.
    mac = Mac(tmp_path)
    process = start_by_hand(mac)
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.calls("launchctl") == [f"launchctl kickstart gui/{os.getuid()}/{ID}.start"]
    # Whichever id that is: the one new installs get is only ever started on a Mac which has it.
    named = re.findall(r'^nova_id="([^"]+)"$', STOP.read_text(), re.MULTILINE)
    assert len(named) == 1 and named[0] != ID
    other = Mac(tmp_path / "new")
    (other.bundle / "Contents" / "Info.plist").write_text(INFO_PLIST.replace(ID, named[0]))
    assert start_by_hand(other).returncode == 0
    assert other.calls("launchctl") == [f"launchctl kickstart gui/{os.getuid()}/{named[0]}.start"]


@pytest.mark.parametrize("plist", [None, INFO_PLIST.replace(ID, "@NOVA_BUNDLE_ID@"), INFO_PLIST.replace(ID, "two words"),
                                   "bplist00 not text at all"])
def test_a_nova_app_which_gives_no_id_is_opened_instead(tmp_path, plist):
    # No agent can be named from it, and none is guessed: opening Nova.app starts Nova too.
    mac = Mac(tmp_path)
    if plist is None:
        (mac.bundle / "Contents" / "Info.plist").unlink()
    else:
        (mac.bundle / "Contents" / "Info.plist").write_text(plist)
    process = start_by_hand(mac)
    assert process.returncode == 0, process.stdout + process.stderr
    assert mac.calls("launchctl") == [] and mac.calls("open") == [f"open {mac.bundle}"]
    assert "Nova.app is opened instead" in process.stdout


def test_a_job_without_its_version_starts_and_stops_nothing(tmp_path):
    mac = Mac(tmp_path)
    (mac.folder / "job.json").write_text("{}")
    process = mac.run()
    assert process.returncode != 0
    mac.assert_old()
    assert mac.calls("pkill") == [] and mac.calls("launchctl") == []
    assert mac.result()["error"] == "The install failed: job.json has no version or source"
    assert "The install failed: job.json has no version or source" in process.stdout


def stop_patterns(home: str) -> tuple:
    """stop_nova.sh's patterns for all of Nova's processes and for its launchers, for this home."""
    made = subprocess.run(["bash", "-c", '. "$1"; printf "%s\\n" "$pattern" "$launchers"', "bash", str(STOP)],
                          env={"HOME": home, "PATH": os.environ["PATH"]},
                          capture_output=True, text=True, check=True).stdout.splitlines()
    return made[0], made[1]


def test_the_update_itself_is_not_one_of_novas_processes():
    everything, launchers = stop_patterns("/Users/u")
    folder = "/Users/u/Library/Application Support/Nova/data/update"
    for line in (f"/bin/bash {folder}/update_mac.sh",
                 f"bash {folder}/new/scripts/mac/install.sh --source {folder}/new --from-update"):
        assert not re.search(everything, line), line
        assert not re.search(launchers, line), line
    # And Nova itself is.
    assert re.search(everything, "/Users/u/Applications/Nova.app/Contents/MacOS/Nova")


def test_the_deploy_and_the_update_stop_nova_the_same_way():
    deploy = DEPLOY.read_text()
    remote = re.search(r"<<'MAC'\n(.*?)\nMAC\n", deploy, re.DOTALL).group(1)
    assert '. "$src/scripts/mac/stop_nova.sh"' in remote
    # Unpacked before anything is stopped, so the stop is the one in the code being installed.
    assert remote.index("tar -xf") < remote.index("stop_nova.sh") < remote.index("if ! stop_nova;")
    assert '. "$folder/stop_nova.sh"' in SCRIPT.read_text()
    for text in (remote, SCRIPT.read_text()):
        assert "pkill" not in text and "pgrep" not in text
        assert "pattern=" not in text and "launchers=" not in text
    stop = STOP.read_text()
    assert "nova_running() {" in stop and "stop_nova() {" in stop
