"""
Update Scripts Test
Checks scripts/update_satellite.sh against a scratch clone whose update.sh is a stub:
it moves the clone to the brain's commit (forward, or back if the Pi is ahead), runs
update.sh, waits to be told the new code reconnected, and takes the code back, and says
why in result.json, if anything goes wrong. And that setup.sh's needs_you notes a
"needs you" line for the result.
"""

import json
import os
import pwd
import re
import signal
import subprocess
import shlex
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "update_satellite.sh"
SETUP = ROOT / "setup.sh"

# update.sh as the clone has it: notes how it was run, and either confirms, fails, or does nothing.
STUB = """#!/bin/bash
folder=$(dirname "$NOVA_UPDATE_NOTES")
echo "$* from=$NOVA_UPDATED_FROM head=$(git -C "$(dirname "$0")" rev-parse HEAD) hold=$NOVA_UPDATE_HOLD" >> "$folder/stub.log"
case "$STUB_MODE" in
    confirm) git -C "$(dirname "$0")" rev-parse HEAD > "$folder/confirmed" ;;
    dirty) echo mine > "$(dirname "$0")/file" ;;
    fail) echo "first line"; echo "It broke here, at the last step"; echo "Failed at: the Python packages"; exit 3 ;;
    unmarked) echo "first line"; echo "Somebody said what's the time"; exit 3 ;;
    needs) printf 'The update needs system packages installed.\tbash setup.sh\n' >> "$NOVA_UPDATE_NOTES" ;;
    asks) echo "Failed at: the settings check: 'assistant.nme' isn't a setting. Did you mean 'name'?"; exit 1 ;;
esac
"""


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, unit=True):
    """A commit of the clone; with unit=False, one from before the satellite's unit was nova-satellite."""
    (repo / "file").write_text(name)
    (repo / "update.sh").write_text(STUB)
    if unit:
        (repo / "nova-satellite.service").write_text("[Unit]\nDescription=Nova's satellite\n")
    else:
        (repo / "nova-satellite.service").unlink(missing_ok=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD")


def setup_world(tmp_path):
    """A brain repo with commits one, two; the Pi's clone at one; returns the pieces."""
    brain = tmp_path / "brain"
    brain.mkdir()
    git(brain, "init", "-q", "-b", "main")
    one = commit(brain, "one")
    pi = tmp_path / "pi"
    subprocess.run(["git", "clone", "-q", str(brain), str(pi)], check=True)
    two = commit(brain, "two")
    return brain, pi, one, two


def bundle_of(repo, tmp_path, name="nova.bundle"):
    path = tmp_path / name
    git(repo, "bundle", "create", "-q", str(path), "HEAD")
    return path


def run_script(tmp_path, pi, version, bundle, mode="confirm", seed_confirmed=None, renamed=True, starts=True):
    """
    renamed: whether the Pi's unit is nova-satellite yet; if not, systemd knows no unit of that name.
    starts: whether the satellite starts; if not, systemd's restart of it fails as a unit's does.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    systemctl = bin_directory / "systemctl"
    missing = "" if renamed else (
        'if [[ "$*" == *nova-satellite* ]]; then echo "Unit nova-satellite.service not found." >&2; exit 5; fi\n')
    if not starts:
        missing += 'if [[ "$*" == *restart* ]]; then echo "Job failed. See journalctl." >&2; exit 1; fi\n'
    systemctl.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path / "systemctl.log"}"\n' + missing)
    systemctl.chmod(0o755)
    folder = tmp_path / "updates"
    folder.mkdir(exist_ok=True)
    if seed_confirmed:
        (folder / "confirmed").write_text(seed_confirmed)
    env = dict(os.environ, PATH=f"{bin_directory}:{os.environ['PATH']}", NOVA_CONFIRM_WAIT="2",
               STUB_MODE=mode)
    process = subprocess.run(["bash", str(SCRIPT), str(pi), version, str(bundle), str(folder)],
                             env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    result_file = folder / "result.json"
    result = json.loads(result_file.read_text()) if result_file.exists() else None
    return process, folder, result


def calls(tmp_path):
    log = tmp_path / "systemctl.log"
    return log.read_text().splitlines() if log.exists() else []


def test_a_pi_whose_unit_has_its_old_name_still_is_restarted_by_that(tmp_path):
    # Its code moved by hand, without update.sh, so its unit is still voice-assistant: a take-back
    # restarting only nova-satellite would leave Nova stopped.
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="silent", renamed=False)
    assert git(pi, "rev-parse", "HEAD") == one
    assert calls(tmp_path)[-2:] == ["--user restart nova-satellite", "--user restart voice-assistant"]


def test_a_satellite_which_wont_start_is_started_once_not_again_by_its_old_name(tmp_path):
    # Only a unit systemd doesn't know is tried by the old name: one which fails to start is the same
    # unit under its other name, and would only fail again.
    brain, pi, one, two = setup_world(tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="silent",
                                         starts=False)
    assert git(pi, "rev-parse", "HEAD") == one
    restarts = [call for call in calls(tmp_path) if "restart" in call]
    assert restarts == ["--user restart nova-satellite"]


def test_a_brain_gone_back_to_before_the_units_rename_isnt_followed_back(tmp_path):
    # Its older update.sh would stop the satellite, write its unit through the new one's other
    # name and be refused by systemd - so the page said "Refusing to operate on linked unit file".
    brain = tmp_path / "brain"
    brain.mkdir()
    git(brain, "init", "-q", "-b", "main")
    old = commit(brain, "old", unit=False)
    pi = tmp_path / "pi"
    subprocess.run(["git", "clone", "-q", str(brain), str(pi)], check=True)
    new = commit(pi, "new")
    bundle = bundle_of(brain, tmp_path)

    process, folder, result = run_script(tmp_path, pi, old, bundle)

    assert git(pi, "rev-parse", "HEAD") == new
    assert result == {"version": old, "ok": False,
                      "error": "The brain's code is from before the Pi's satellite was renamed, so the Pi stays on "
                               "its own code until the brain is updated again."}
    assert not (folder / "stub.log").exists()
    # Started again on its own code, as after any refusal, so it reconnects and sends the result.
    assert calls(tmp_path) == ["--user restart nova-satellite"]
    assert not bundle.exists()


def test_a_pi_ahead_of_a_brain_which_has_the_renamed_unit_too_is_still_moved_back(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    git(pi, "pull", "-q")
    commit(pi, "three")
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path))
    assert result is None and git(pi, "rev-parse", "HEAD") == two


def test_a_newer_commit_is_fast_forwarded_installed_and_confirmed(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle)
    assert result is None
    assert git(pi, "rev-parse", "HEAD") == two
    assert f"--no-pull from={one} head={two}" in (folder / "stub.log").read_text()
    assert not bundle.exists()


def test_a_pi_ahead_of_the_brain_is_moved_back_to_it(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    git(pi, "pull", "-q")
    three = commit(pi, "three")
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle)
    assert result is None
    assert git(pi, "rev-parse", "HEAD") == two
    assert f"from={three} head={two}" in (folder / "stub.log").read_text()


def test_local_changes_need_you_and_change_nothing(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    (pi / "file").write_text("mine")
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle)
    assert git(pi, "rev-parse", "HEAD") == one
    assert (pi / "file").read_text() == "mine"
    assert result == {"version": two, "ok": False,
                      "error": "The Pi's code has local changes, so it wasn't updated.",
                      "needs_you": [{"why": "The Pi's code has local changes, so it wasn't updated.",
                                     "command": f"cd {pi} && git status"}]}
    assert not (folder / "stub.log").exists()
    assert not bundle.exists()
    # Nothing changed, but the old code is restarted so it reconnects and sends the result.
    assert "--user restart nova-satellite" in calls(tmp_path)


def test_a_clone_gone_its_own_way_needs_you(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    mine = commit(pi, "mine")
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle)
    assert git(pi, "rev-parse", "HEAD") == mine
    assert result["ok"] is False
    assert result["needs_you"] == [{"why": "The Pi's code has gone its own way, so it wasn't updated.",
                                    "command": f"cd {pi} && git log --oneline -3"}]
    assert not (folder / "stub.log").exists()


def test_a_bundle_of_another_commit_changes_nothing(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, "c" * 40, bundle)
    assert git(pi, "rev-parse", "HEAD") == one
    assert result["ok"] is False
    assert not (folder / "stub.log").exists()
    assert not bundle.exists()


def test_a_failed_update_sh_is_reported_by_the_step_it_marked(tmp_path):
    # It said update.sh's last line, which could be a general warning with its glyph, or a line
    # of the satellite's own journal - something somebody said.
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="fail")
    assert result["ok"] is False and result["version"] == two
    assert result["error"] == "The update failed at the Python packages, and was taken back."
    # The rest stays in the job's own log.
    assert "It broke here, at the last step" in process.stdout
    # HEAD was still the new version after the failure, so the script took it back.
    assert git(pi, "rev-parse", "HEAD") == one
    assert "--user restart nova-satellite" in calls(tmp_path)


def test_an_update_sh_which_marked_no_step_puts_none_of_its_lines_on_the_page(tmp_path):
    # update.sh from before the marked line, as a take-back to older code runs it.
    brain, pi, one, two = setup_world(tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="unmarked")
    assert result["error"] == "The update failed and was taken back."
    assert git(pi, "rev-parse", "HEAD") == one


def test_a_marked_step_ending_its_own_sentence_isnt_run_on_into_the_take_back(tmp_path):
    # The settings check's own sentence can end in a question.
    brain, pi, one, two = setup_world(tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="asks")
    assert result["error"] == ("The update failed at the settings check: 'assistant.nme' isn't a setting. "
                               "Did you mean 'name'? It was taken back.")


def test_a_marked_line_with_nothing_to_go_back_to_doesnt_claim_a_take_back(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    git(pi, "pull", "-q")
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="fail")
    assert result["error"] == "The update failed at the Python packages."


def test_what_update_sh_noted_for_him_is_in_the_result_of_new_code_taken_back(tmp_path):
    # A release which needs a system package doesn't reconnect without it, and the note saying
    # to run setup went with the code taken back.
    brain, pi, one, two = setup_world(tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="needs")
    assert result["error"] == "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."
    assert result["needs_you"] == [{"why": "The update needs system packages installed.", "command": "bash setup.sh"}]


def test_a_note_left_by_an_earlier_update_isnt_taken_for_this_ones(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    folder = tmp_path / "updates"
    folder.mkdir()
    (folder / "notes").write_text("From a run before.\tbash old.sh\n")
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="silent")
    assert "needs_you" not in result


def test_no_confirmation_takes_the_code_back_and_restarts(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="silent")
    assert git(pi, "rev-parse", "HEAD") == one
    assert "--user restart nova-satellite" in calls(tmp_path)
    assert result == {"version": two, "ok": False,
                      "error": "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."}
    assert not bundle.exists()


def test_needs_you_goes_to_the_notes_file(tmp_path):
    notes = tmp_path / "notes"
    process = subprocess.run(
        ["bash", "-c", f'source "{SETUP}"; export NOVA_UPDATE_NOTES="{notes}"; needs_you "Why it is" "do this"'],
        capture_output=True, text=True, env=dict(os.environ, HOME=str(tmp_path), NOVA_CONFIG=str(tmp_path / "c")))
    assert "Why it is" in process.stderr
    assert notes.read_text() == "Why it is\tdo this\n"
    again = subprocess.run(["bash", "-c", f'source "{SETUP}"; unset NOVA_UPDATE_NOTES; needs_you a b'],
                           capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(tmp_path), NOVA_CONFIG=str(tmp_path / "c")))
    assert again.returncode == 0


def test_a_stale_confirmed_file_does_not_confirm_the_new_code(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="silent", seed_confirmed=two)
    assert result["ok"] is False
    assert git(pi, "rev-parse", "HEAD") == one


def test_a_refused_take_back_says_so_and_still_restarts(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="dirty")
    assert git(pi, "rev-parse", "HEAD") == two
    assert result["error"] == "The new code couldn't be taken back."
    assert result["needs_you"] == [{"why": "The new code couldn't be taken back.",
                                    "command": f"cd {pi} && git reset --keep {one}"}]
    assert "--user restart nova-satellite" in calls(tmp_path)


def test_with_nothing_to_go_back_to_it_does_not_claim_a_take_back(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    git(pi, "pull", "-q")
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="silent")
    assert "taken back" not in result["error"]
    assert "--user restart nova-satellite" in calls(tmp_path)


def test_being_stopped_part_way_takes_the_code_back(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    folder = tmp_path / "updates"
    folder.mkdir()
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    systemctl = bin_directory / "systemctl"
    systemctl.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path / "systemctl.log"}"\n')
    systemctl.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_directory}:{os.environ['PATH']}", NOVA_CONFIRM_WAIT="30",
               STUB_MODE="silent")
    process = subprocess.Popen(["bash", str(SCRIPT), str(pi), two, str(bundle), str(folder)], env=env,
                               stdin=subprocess.DEVNULL)
    for _ in range(100):
        if (folder / "stub.log").exists():
            break
        time.sleep(0.1)
    process.send_signal(signal.SIGTERM)
    process.wait(timeout=10)
    assert git(pi, "rev-parse", "HEAD") == one
    result = json.loads((folder / "result.json").read_text())
    assert result["error"] == "The update was stopped part way, so it was taken back."
    assert "--user restart nova-satellite" in calls(tmp_path)


def test_a_failure_is_kept_in_failed_json_for_the_brains_next_offer(tmp_path):
    from voice_assistant.update_state import UpdateState
    brain, pi, one, two = setup_world(tmp_path)
    bundle = bundle_of(brain, tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle, mode="fail")
    assert UpdateState(str(folder)).failed_before(two) == result["error"]


def stub_clock(tmp_path, asleep: str, confirms_at: int = 0, pi=None, folder=None):
    """
    Stand-ins for sleep and date: each wait of a second moves a clock file on by a second, or
    by an hour for the waits numbered in asleep (the machine slept through them), and the wait
    numbered confirms_at confirms what the clone holds, as the new code does once it reconnects.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    confirm = (f'if [ "$count" = {confirms_at} ]; then git -C "{pi}" rev-parse HEAD > "{folder}/confirmed"; fi\n'
               if confirms_at else "")
    (bin_directory / "sleep").write_text(
        "#!/bin/bash\n"
        f'count=$(( $(cat "{tmp_path}/sleeps" 2> /dev/null || echo 0) + 1 ))\n'
        f'echo "$count" > "{tmp_path}/sleeps"\n'
        "step=1\n"
        f'for asleep in {asleep}; do if [ "$asleep" = "$count" ]; then step=3600; fi; done\n'
        f'echo $(( $(cat "{tmp_path}/clock" 2> /dev/null || echo 1000000) + step )) > "{tmp_path}/clock"\n'
        + confirm)
    (bin_directory / "date").write_text(
        "#!/bin/bash\n"
        f'if [ "$1" = +%s ]; then cat "{tmp_path}/clock" 2> /dev/null || echo 1000000; exit 0; fi\n'
        'exec /bin/date "$@"\n')
    for name in ("sleep", "date"):
        (bin_directory / name).chmod(0o755)


def test_a_wait_the_satellite_slept_through_starts_the_three_minutes_again(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    stub_clock(tmp_path, asleep="2")
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="silent")
    # One wait, the one it slept through, then the two of NOVA_CONFIRM_WAIT awake, then taken back.
    assert (tmp_path / "sleeps").read_text().strip() == "4"
    assert result["error"] == "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."
    assert git(pi, "rev-parse", "HEAD") == one


def test_new_code_which_reconnects_once_the_satellite_is_awake_is_kept(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    folder = tmp_path / "updates"
    stub_clock(tmp_path, asleep="2 4", confirms_at=5, pi=pi, folder=folder)
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path), mode="silent")
    assert result is None, process.stdout + process.stderr
    assert git(pi, "rev-parse", "HEAD") == two
    # Said once, not at every jump.
    assert process.stdout.count("start again") == 1


def test_the_three_update_scripts_give_the_new_code_the_same_three_minutes_awake():
    mac = (ROOT / "scripts" / "mac" / "update_mac.sh").read_text()
    pc = (ROOT / "scripts" / "windows" / "update_pc.ps1").read_text()
    for script in (SCRIPT.read_text(), mac):
        assert 'CONFIRM_WAIT="${NOVA_CONFIRM_WAIT:-180}"' in script
        assert "SLEPT_AT_LEAST=10\n" in script
        assert "before=$(date +%s)\n    sleep 1\n" in script
        assert 'if [ $(( $(date +%s) - before )) -ge "$SLEPT_AT_LEAST" ]; then' in script
    assert "$confirmWait = 180\n" in pc and "$sleptAtLeast = 10\n" in pc
    assert "$before = [DateTime]::UtcNow\n            Start-Sleep -Seconds 1\n" in pc
    assert "if (([DateTime]::UtcNow - $before).TotalSeconds -ge $sleptAtLeast) {" in pc
    # Never a deadline by the clock, which a machine asleep past it meets as it wakes.
    assert "$deadline" not in pc and "Get-Date" not in pc


def test_update_sh_is_told_where_the_satellite_holds_it_off(tmp_path):
    brain, pi, one, two = setup_world(tmp_path)
    process, folder, result = run_script(tmp_path, pi, two, bundle_of(brain, tmp_path))
    assert result is None
    assert f"hold={folder}/hold" in (folder / "stub.log").read_text()


# ---------------------------------------------------------------------------------------
# scripts/update_brain.sh and the units around it
# ---------------------------------------------------------------------------------------

BRAIN_SCRIPT = ROOT / "scripts" / "update_brain.sh"

# update.sh as the brain's clone has it: notes how it was run, and passes, fails, or hangs.
BRAIN_STUB = """#!/bin/bash
echo "$* from=$NOVA_UPDATED_FROM head=$(git -C "$(dirname "$0")" rev-parse HEAD)" >> "$NOVA_DATA/stub.log"
echo "previous=$(cat "$NOVA_DATA/update/previous" 2> /dev/null)" >> "$NOVA_DATA/stub.log"
case "$STUB_MODE" in
    fail) echo "first line"; echo "It broke here, at the last step"; echo "Failed at: the Python packages"; exit 3 ;;
    unmarked) echo "first line"; echo "  ✗ Python packages it installed stay installed"; exit 3 ;;
    notes) printf 'The update needs system packages installed.\tbash setup.sh\n' >> "${NOVA_UPDATE_NOTES:-/dev/null}" ;;
    asks) echo "Failed at: the settings check: 'assistant.nme' isn't a setting. Did you mean 'name'?"; exit 1 ;;
    hang) sleep 30 ;;
esac
"""

SETUP_STUB = "install_system_packages() {\n    apt-get install -y python3-venv\n}\n\nother() {\n    :\n}\n"


def brain_commit(repo, name, files=None):
    (repo / "file").write_text(name)
    (repo / "update.sh").write_text(BRAIN_STUB)
    if not (repo / "setup.sh").exists():
        (repo / "setup.sh").write_text(SETUP_STUB)
    for path, text in (files or {}).items():
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD")


def brain_world(tmp_path):
    """A bare origin with main at two commits, and the brain's clone on main at the first."""
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    one = brain_commit(seed, "one")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(origin)], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    return seed, origin, clone, one


def publish(seed, origin, name, files=None):
    """Adds a commit to the world's main, and returns it."""
    new = brain_commit(seed, name, files)
    git(seed, "push", "-q", str(origin), "main")
    return new


# Where every command the brain's page shows is run, said with it until the page says so itself.
ON_THE_BRAIN = " Run this on the brain, as root."


def as_owner(clone, command):
    """A git command as the page gives it for root to paste: run as the clone's owner, in the clone."""
    return f"runuser -u {pwd.getpwuid(clone.stat().st_uid).pw_name} -- git -C {clone} {command}"


def run_brain_script(tmp_path, clone, mode="", signal_after=None):
    data = tmp_path / "data"
    (data / "update").mkdir(parents=True, exist_ok=True)
    (data / "update" / "request").write_text("")
    # Its settings are where follows_releases writes them: no file there unless a test makes one,
    # whatever settings folder the tests themselves were started with.
    env = dict(os.environ, NOVA_DATA=str(data), NOVA_CONFIG=str(tmp_path / "config"), HOME=str(tmp_path),
               STUB_MODE=mode)
    process = subprocess.run(["bash", str(BRAIN_SCRIPT)], cwd=clone, env=env, capture_output=True,
                             text=True, stdin=subprocess.DEVNULL)
    status_file = data / "update" / "brain.json"
    status = json.loads(status_file.read_text()) if status_file.exists() else None
    return process, data / "update", status


def test_the_brain_already_on_main_is_current(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "current" and status["from"] == one and status["to"] == one
    assert "T" in status["at"]
    assert not (folder / "request").exists()
    assert not (folder / "previous").exists()


def test_a_newer_main_is_fast_forwarded_installed_and_ready(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    two = publish(seed, origin, "two")
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready", process.stderr
    assert (status["from"], status["to"]) == (one, two) and "needs_you" not in status
    assert git(clone, "rev-parse", "HEAD") == two
    assert (folder / "previous").read_text().strip() == one
    assert not (folder / "request").exists()
    log = (tmp_path / "data" / "stub.log").read_text()
    assert f"--no-pull --no-restart from={one} head={two}" in log
    assert not list(folder.glob("*.tmp"))


def test_where_to_go_back_to_is_noted_before_the_code_moves(tmp_path):
    # Noted only once the new code's steps were done, a power cut or a kill while they ran left
    # the brain to reboot onto the new code with nothing for the take-back to go back to.
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready"
    assert f"previous={one}" in (tmp_path / "data" / "stub.log").read_text()
    # After the refusals, which change nothing and so leave nothing to go back to; before the move.
    text = BRAIN_SCRIPT.read_text()
    noted = text.index("\nwrite_previous ")
    assert text.index('refuse "The brain\'s code has gone its own way') < noted < text.index("\nif ! git -C \"$project\" merge -q --ff-only")
    assert text.count("write_previous ") == 1


def test_a_failed_install_is_reported_and_leaves_the_old_code(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    process, folder, status = run_brain_script(tmp_path, clone, mode="fail")
    assert status["state"] == "failed" and status["from"] == one
    # The step update.sh marked, and nothing else it printed, which stays in the updater's log.
    assert status["error"] == "The update failed at the Python packages."
    assert "It broke here, at the last step" in process.stdout
    assert git(clone, "rev-parse", "HEAD") == one
    assert not (folder / "previous").exists()


def test_a_marked_step_ending_its_own_sentence_gets_no_second_stop(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    process, folder, status = run_brain_script(tmp_path, clone, mode="asks")
    assert status["error"] == ("The update failed at the settings check: 'assistant.nme' isn't a setting. "
                               "Did you mean 'name'?")


def test_a_failure_update_sh_marked_no_step_for_says_no_more_than_that(tmp_path):
    # It said "The update failed:   ✗ Python packages it installed stay installed, ...".
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    process, folder, status = run_brain_script(tmp_path, clone, mode="unmarked")
    assert status["state"] == "failed" and status["error"] == "The update failed."
    assert git(clone, "rev-parse", "HEAD") == one


def test_the_brains_local_changes_need_you_and_change_nothing(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    (clone / "file").write_text("mine")
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"] == [{"why": "The brain's code has local changes, so it wasn't updated." + ON_THE_BRAIN,
                                    "command": as_owner(clone, "status")}]
    assert status["error"] == status["needs_you"][0]["why"]
    assert git(clone, "rev-parse", "HEAD") == one and (clone / "file").read_text() == "mine"
    assert not (tmp_path / "data" / "stub.log").exists()
    assert not (folder / "previous").exists()


def test_a_branch_other_than_main_needs_you(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    git(clone, "checkout", "-q", "-b", "work")
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"][0]["why"] == "The brain's code is on work, not main." + ON_THE_BRAIN
    assert status["needs_you"][0]["command"] == as_owner(clone, "checkout main")
    assert git(clone, "rev-parse", "HEAD") == one


def test_a_diverged_clone_needs_you(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    mine = brain_commit(clone, "mine")
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"][0]["why"] == "The brain's code has gone its own way, so it wasn't updated." + ON_THE_BRAIN
    assert status["needs_you"][0]["command"] == as_owner(clone, "log --oneline -3")
    assert git(clone, "rev-parse", "HEAD") == mine


def test_a_changed_unit_file_is_ready_and_left_to_update_sh_to_judge(tmp_path):
    # This copy of the updater is the code before's, so it judged a release by four unit names it
    # knew; update.sh is the new code's, and judges by what the new setup.sh installs.
    seed, origin, clone, one = brain_world(tmp_path)
    two = publish(seed, origin, "two", {"nova-update.path": "changed"})
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready" and git(clone, "rev-parse", "HEAD") == two
    assert "needs_you" not in status
    assert (folder / "previous").read_text().strip() == one


def test_what_update_sh_notes_for_root_is_on_the_page_once(tmp_path):
    # update.sh compares the system packages itself now, so the updater doing it too said it twice.
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two", {"setup.sh": SETUP_STUB.replace("python3-venv", "python3-venv sox")})
    process, folder, status = run_brain_script(tmp_path, clone, mode="notes")
    assert status["state"] == "ready"
    assert status["needs_you"] == [{"why": "The update needs system packages installed.", "command": "bash setup.sh"}]
    assert not (folder / "notes").exists()


def test_the_updater_says_what_update_sh_noted_and_no_more(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two", {"nova-takeback.service": "changed",
                                  "setup.sh": SETUP_STUB.replace("python3-venv", "python3-venv sox")})
    process, folder, status = run_brain_script(tmp_path, clone, mode="notes")
    assert status["state"] == "ready"
    assert [n["command"] for n in status["needs_you"]] == ["bash setup.sh"]


def test_the_request_is_removed_even_when_nothing_else_can_run(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    data = tmp_path / "data"
    (data / "update").mkdir(parents=True)
    (data / "update" / "request").write_text("")
    # Not a clone at all, so the script stops at once - but the request must not stay.
    env = dict(os.environ, NOVA_DATA=str(data), HOME=str(tmp_path))
    subprocess.run(["bash", str(BRAIN_SCRIPT)], cwd=tmp_path, env=env, capture_output=True)
    assert not (data / "update" / "request").exists()


def test_a_brain_whose_code_isnt_a_git_clone_says_so(tmp_path):
    # A zip or a copied folder: the updater stopped at once without a word, so all the page
    # could say was that it had stopped without saying how it went.
    code = tmp_path / "code"
    code.mkdir()
    data = tmp_path / "data"
    (data / "update").mkdir(parents=True)
    (data / "update" / "request").write_text("")
    env = dict(os.environ, NOVA_DATA=str(data), HOME=str(tmp_path))
    process = subprocess.run(["bash", str(BRAIN_SCRIPT)], cwd=code, env=env, capture_output=True, text=True,
                             stdin=subprocess.DEVNULL)
    status = json.loads((data / "update" / "brain.json").read_text())
    assert process.returncode == 1
    assert status["state"] == "failed" and (status["from"], status["to"]) == ("", "")
    assert status["error"] == ("Nova's code here isn't a git clone, so it can't update itself. "
                               "Install it from a git clone, as the README says.")
    assert not (data / "update" / "request").exists() and not (data / "update" / "previous").exists()
    # Before anything else is tried, so whatever later chooses what to move to never meets it.
    text = BRAIN_SCRIPT.read_text()
    assert text.index("isn't a git clone") < text.index("\nwrite_status checking\n")


def test_a_tag_called_main_isnt_taken_for_the_branch():
    assert "fetch -q origin refs/heads/main" in BRAIN_SCRIPT.read_text()


def test_a_change_elsewhere_in_setup_sh_needs_no_root(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two", {"setup.sh": SETUP_STUB.replace("    :\n", "    echo hi\n")})
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready" and "needs_you" not in status


def test_an_update_stopped_part_way_is_taken_back(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    data = tmp_path / "data"
    (data / "update").mkdir(parents=True)
    (data / "update" / "request").write_text("")
    env = dict(os.environ, NOVA_DATA=str(data), HOME=str(tmp_path), STUB_MODE="hang")
    process = subprocess.Popen(["bash", str(BRAIN_SCRIPT)], cwd=clone, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        for _ in range(100):
            if (data / "stub.log").exists():
                break
            time.sleep(0.1)
        assert (data / "stub.log").exists()
        # The whole group, as systemd stops a unit: the script and the step it is waiting on.
        os.killpg(process.pid, signal.SIGTERM)
        process.communicate(timeout=20)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    status = json.loads((data / "update" / "brain.json").read_text())
    assert status["state"] == "failed"
    assert status["error"] == "The update was stopped part way, so it was taken back."
    assert git(clone, "rev-parse", "HEAD") == one
    # Noted before the move, and taken away with it.
    assert not (data / "update" / "previous").exists()


def test_a_refused_take_back_needs_you(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    # The new update.sh fails after editing a file the new commit also changed, so the
    # reset back to where it was is refused rather than throwing the edit away.
    publish(seed, origin, "two", {"update.sh": BRAIN_STUB + 'echo mine > "$(dirname "$0")/file"\nexit 3\n'})
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"][0] == {"why": "The new code couldn't be taken back." + ON_THE_BRAIN,
                                      "command": as_owner(clone, f"reset --keep {one}")}


def unit(name):
    return (ROOT / name).read_text()


def test_the_updater_starts_only_on_its_request_file():
    text = unit("nova-update.path")
    assert "PathExists=__HOME__/.local/share/nova/update/request\n" in text
    assert "Unit=nova-update.service\n" in text and "WantedBy=multi-user.target\n" in text


def test_the_updater_is_outside_the_brains_sandbox_but_never_root():
    text = unit("nova-update.service")
    for line in ("Type=oneshot", "User=__USER__", "WorkingDirectory=__PROJECT_DIRECTORY__",
                 "ExecStart=/bin/bash __PROJECT_DIRECTORY__/scripts/update_brain.sh", "UMask=0077",
                 "NoNewPrivileges=yes", "TimeoutStartSec=1800"):
        assert f"\n{line}\n" in text
    assert "\nProtectSystem" not in text and "\nProtectHome" not in text
    assert "ProtectSystem" in text and "ProtectHome" in text  # the comment saying why


def test_the_brain_takes_back_after_five_failed_starts():
    text = unit("nova-backend.service")
    unit_section = text[text.index("[Unit]"):text.index("[Service]")]
    for line in ("StartLimitIntervalSec=600", "StartLimitBurst=5", "OnFailure=nova-takeback.service"):
        assert f"\n{line}\n" in unit_section
    # Without it systemd 254 and later pass every automatic restart - the update's own
    # exit-75 one included - through "failed", which fires OnFailure= at once.
    service_section = text[text.index("[Service]"):text.index("[Install]")]
    assert "\nRestartMode=direct\n" in service_section
    # The lock stays.
    for line in ("NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=read-only"):
        assert f"\n{line}\n" in text


def test_only_starts_which_failed_count_towards_the_take_back(tmp_path):
    """
    systemd counts good starts too: without this, five restarts in ten minutes had the next
    update's good code taken back, and a start by hand refused.
    """
    text = unit("nova-backend.service").replace("\\\n", " ")
    line = re.search(r"^ExecStopPost=\+-/bin/sh -c '(.*)'$", text, re.M)
    assert line
    asked = tmp_path / "asked"
    systemctl = tmp_path / "systemctl"
    systemctl.write_text(f'#!/bin/sh\necho "$*" >> "{asked}"\n')
    systemctl.chmod(0o755)
    for result, status, cleared in (("success", "0", True), ("success", "TERM", True), ("exit-code", "75", True),
                                    ("exit-code", "1", False), ("exit-code", "78", False),
                                    ("watchdog", "ABRT", False), ("timeout", "KILL", False)):
        asked.write_text("")
        subprocess.run(["/bin/sh", "-c", line.group(1).replace("$$", "$")], check=True,
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin", "SERVICE_RESULT": result, "EXIT_STATUS": status})
        assert asked.read_text() == ("reset-failed nova-backend.service\n" if cleared else ""), (result, status)


def _takeback_run(tmp_path, previous):
    """Runs the take-back unit's inline script as this user, against a clone and a data folder."""
    text = unit("nova-takeback.service")
    line = next(row for row in text.replace("\\\n", " ").splitlines()
                if row.startswith("ExecStart=-/usr/sbin/runuser"))
    assert line.startswith("ExecStart=-/usr/sbin/runuser -u __USER__ -- /bin/sh -c '")
    inline = line.split("/bin/sh -c ", 1)[1]
    script = shlex.split(inline)[0].replace("$$", "$")
    seed, origin, clone, one = brain_world(tmp_path)
    two = publish(seed, origin, "two")
    git(clone, "pull", "-q")
    data = tmp_path / "home" / ".local" / "share" / "nova" / "update"
    data.mkdir(parents=True)
    if previous is not None:
        (data / "previous").write_text(previous.replace("ONE", one))
    script = script.replace("__HOME__", str(tmp_path / "home")).replace("__PROJECT_DIRECTORY__", str(clone))
    done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, cwd=tmp_path)
    return done, data, clone, one, two


def test_the_take_back_only_takes_a_commit_id_and_starts_the_brain_again(tmp_path):
    text = unit("nova-takeback.service")
    assert "\nType=oneshot\n" in text
    # Started again after the take-back, and when - see _takeback_around.
    assert text.index("runuser") < text.index("reset-failed nova-backend.service") < text.index("start --no-block")
    done, data, clone, one, two = _takeback_run(tmp_path, "ONE\n")
    assert done.returncode == 0, done.stderr
    assert git(clone, "rev-parse", "HEAD") == one
    assert (data / "taken_back").read_text().strip() == one and not (data / "previous").exists()


def _takeback_around(tmp_path, status, previous, taken_back=True):
    """
    Runs what the take-back unit does around taking back - whether it goes on at all, then
    whether it starts the brain again - with the brain's last exit status as given, and a
    stand-in systemctl noting what it was asked. The step between, which takes back, is
    stood in for by removing previous, as a take-back which worked does, or leaving it, as
    one which was refused does.

    Returns:
        What systemctl was asked to do, beyond saying the status.
    """
    text = unit("nova-takeback.service").replace("\\\n", " ")
    condition = next(row for row in text.splitlines() if row.startswith("ExecCondition=/bin/sh -c "))
    again = next(row for row in text.splitlines()
                 if row.startswith("ExecStart=/bin/sh -c ") and "start --no-block" in row)
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    asked = tmp_path / "asked"
    systemctl = bin_folder / "systemctl"
    systemctl.write_text(f'#!/bin/sh\nif [ "$1" = show ]; then echo {status}; else echo "$*" >> {asked}; fi\n')
    systemctl.chmod(0o755)
    data = tmp_path / "home" / ".local" / "share" / "nova" / "update"
    data.mkdir(parents=True)
    if previous:
        (data / "previous").write_text("0" * 40 + "\n")
    env = dict(os.environ, PATH=f"{bin_folder}:{os.environ['PATH']}")

    def run(line):
        script = shlex.split(line.split("/bin/sh -c ", 1)[1])[0].replace("$$", "$")
        script = script.replace("__HOME__", str(tmp_path / "home"))
        return subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=env).returncode

    if run(condition) == 0:
        if taken_back:
            (data / "previous").unlink(missing_ok=True)
        assert run(again) == 0
    return asked.read_text().splitlines() if asked.exists() else []


def test_a_brain_which_failed_for_any_other_reason_is_started_again_as_before(tmp_path):
    assert _takeback_around(tmp_path, 1, previous=False) == [
        "reset-failed nova-backend.service", "start --no-block nova-backend.service"]


def test_a_brain_which_cant_start_until_something_is_put_right_is_left_stopped(tmp_path):
    # Started again, it failed the same way at once, and ran this again, for ever.
    assert _takeback_around(tmp_path, 78, previous=False) == []


def test_an_update_which_couldnt_start_is_still_taken_back_whatever_it_said(tmp_path):
    # The new code may be what refused the settings, so the old is started again.
    assert _takeback_around(tmp_path, 78, previous=True) == [
        "reset-failed nova-backend.service", "start --no-block nova-backend.service"]


def test_an_update_whose_take_back_was_refused_is_left_stopped_too(tmp_path):
    # The same code, started again, would fail the same way.
    assert _takeback_around(tmp_path, 78, previous=True, taken_back=False) == []


@pytest.mark.parametrize("hostile", ["--hard\n", "HEAD~1\n", "abc123\n", "$(touch pwned)\n", "ONE;touch pwned\n",
                                     "ONEONE\n", "\n", "ABCDEF" + "0" * 34 + "\n"])
def test_the_take_back_refuses_anything_but_forty_hex_digits(tmp_path, hostile):
    done, data, clone, one, two = _takeback_run(tmp_path, hostile)
    assert git(clone, "rev-parse", "HEAD") == two
    assert not (data / "taken_back").exists() and not (tmp_path / "pwned").exists()


def test_a_refused_take_back_writes_nothing_and_keeps_previous(tmp_path):
    done, data, clone, one, two = _takeback_run(tmp_path, "0" * 40 + "\n")
    assert git(clone, "rev-parse", "HEAD") == two
    assert not (data / "taken_back").exists() and (data / "previous").exists()


def test_the_take_back_doesnt_follow_a_link(tmp_path):
    done, data, clone, one, two = _takeback_run(tmp_path, None)
    (data / "elsewhere").write_text(one + "\n")
    (data / "previous").symlink_to(data / "elsewhere")
    again = subprocess.run(["/bin/sh", "-c", done.args[2]], capture_output=True, text=True, cwd=tmp_path)
    assert again.returncode == 0 and git(clone, "rev-parse", "HEAD") == two
    assert not (data / "taken_back").exists()


def test_the_take_back_only_moves_along_the_clones_own_history(tmp_path):
    done, data, clone, one, two = _takeback_run(tmp_path, None)
    git(clone, "checkout", "-q", "-b", "side", one)
    side = brain_commit(clone, "side")
    git(clone, "checkout", "-q", "main")
    (data / "previous").write_text(side + "\n")
    again = subprocess.run(["/bin/sh", "-c", done.args[2]], capture_output=True, text=True, cwd=tmp_path)
    assert again.returncode == 0 and git(clone, "rev-parse", "HEAD") == two
    assert not (data / "taken_back").exists() and (data / "previous").exists()


# ---------------------------------------------------------------------------------------
# update.sh itself, run as its callers run it
# ---------------------------------------------------------------------------------------

UPDATE = ROOT / "update.sh"
# Added to setup.sh in the scratch clone, as the models would be downloaded for real.
SETUP_TAIL = ('\n# Stood in for by the tests.\n'
              'download_models() { step "Models"; [ "${STUB_MODELS:-}" != fail ] || return 1; done_ "Stood in for"; }\n')
# The brain's units and the satellite's, and raspotify's, as the top of the repository has them.
UNIT_FILES = ("nova-backend.service", "nova-update.service", "nova-update.path", "nova-takeback.service",
              "nova-satellite.service", "raspotify-restart.service", "raspotify-restart.timer")

# Nova's venv Python, stood in for: pip notes each list it's given, one line a list, and fails on
# one holding STUB_PIP_FAILS; the satellite's check for Python 3.13 passes unless STUB_NOT_313
# says otherwise; the settings check passes unless STUB_SETTINGS says otherwise.
STAND_IN_PYTHON = """#!/bin/bash
if [ "$1" = -m ] && [ "$2" = pip ]; then
    while [ $# -gt 0 ]; do [ "$1" = -r ] && list="$2"; shift; done
    pinned=$(cat "$list")
    echo "pip" $pinned >> "$STUB_LOG"
    if [ -n "${STUB_PIP_FAILS:-}" ] && [[ "$pinned" == *"$STUB_PIP_FAILS"* ]]; then
        echo "ERROR: No matching distribution found for $STUB_PIP_FAILS"
        exit 1
    fi
    exit 0
fi
case "$2" in
    *version_info*) exit "${STUB_NOT_313:-0}" ;;
esac
exit "${STUB_SETTINGS:-0}"
"""

# A line of the satellite's own journal, which can hold what somebody said.
OWN_LOG_LINE = "Heard: what's the time"


def update_clone(tmp_path, change=None):
    """
    A clone holding this tree's update.sh and setup.sh at two commits, on the second, as an update
    leaves it: the commit before is returned, to be given as NOVA_UPDATED_FROM.

    Args:
        change: The second commit's files: each a text, or a function of the first's text.
    """
    clone = tmp_path / "clone"
    clone.mkdir()
    git(clone, "init", "-q", "-b", "main")
    files = {"update.sh": UPDATE.read_text(), "setup.sh": SETUP.read_text() + SETUP_TAIL,
             "requirements-backend.txt": "brain==1\n", "requirements.lock": "satellite==1\n",
             "requirements.txt": "satellite\n", "file": "before\n",
             # What update.sh sources when it fetches code itself, a run by hand: no caller's.
             "scripts/update_target.sh": (ROOT / "scripts" / "update_target.sh").read_text()}
    files.update({name: "[Unit]\n" for name in UNIT_FILES})
    for name, text in files.items():
        (clone / name).parent.mkdir(exist_ok=True)
        (clone / name).write_text(text)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "before")
    before = git(clone, "rev-parse", "HEAD")
    for name, text in {"file": "after\n", **(change or {})}.items():
        path = clone / name
        path.write_text(text(path.read_text()) if callable(text) else text)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "after")
    python = clone / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(STAND_IN_PYTHON)
    python.chmod(0o755)
    return clone, before


def run_update(tmp_path, clone, before, role="brain", args=("--no-pull", "--no-restart"), as_root=False,
               notes=False, **stubs):
    """
    Runs the clone's update.sh as its callers do: scripts/update_brain.sh with --no-pull
    --no-restart, the Pi's update_satellite.sh with --no-pull, each with NOVA_UPDATED_FROM the
    commit before and nothing to read - the copies from before this tree as much as these, as an
    update runs the caller of the code it starts from. With notes, NOVA_UPDATE_NOTES is given, as
    the Pi's caller and this tree's brain caller give it. Stand-ins note what sudo, apt-get,
    systemctl and journalctl are asked; systemd never says the satellite is active, journalctl
    prints a line of the satellite's own, and sleep returns at once. With as_root, id says root
    and runuser runs what follows its "--".

    Returns:
        The finished run, its output and errors together as the callers read them, and what the
        stand-ins were asked, a line a call.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    log = tmp_path / "asked.log"
    stand_ins = {"sudo": "", "apt-get": "",
                 "systemctl": '[[ "$*" == *is-active* ]] && exit 3\n',
                 "journalctl": f'echo "{OWN_LOG_LINE}"\n',
                 "loginctl": 'echo "Linger=yes"\n', "sleep": ""}
    if as_root:
        stand_ins["id"] = '[ "$1" = -u ] && echo 0 && exit 0\nexec /usr/bin/id "$@"\n'
        stand_ins["runuser"] = 'while [ "$1" != -- ]; do shift; done\nshift\nexec "$@"\n'
    for name, body in stand_ins.items():
        noted = "" if name in ("id", "runuser", "sleep") else f'echo "{name} $*" >> "{log}"\n'
        (bin_directory / name).write_text("#!/bin/bash\n" + noted + body + ("exit 0\n" if noted else ""))
        (bin_directory / name).chmod(0o755)
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    (config / "role").write_text(role + "\n")
    env = dict(os.environ, PATH=f"{bin_directory}:{os.environ['PATH']}", HOME=str(tmp_path), NOVA_CONFIG=str(config),
               NOVA_DATA=str(tmp_path / "data"), STUB_LOG=str(log), **stubs)
    for name in ("NOVA_UPDATED_FROM", "NOVA_UPDATE_NOTES", "NOVA_UPDATE_HOLD", "NOVA_SETUP_ROLE"):
        env.pop(name, None)
    # None for a run by hand, which fetches the code itself.
    if before:
        env["NOVA_UPDATED_FROM"] = before
    if notes:
        env["NOVA_UPDATE_NOTES"] = str(tmp_path / "notes")
    process = subprocess.run(["bash", str(clone / "update.sh"), *args], env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return process, (log.read_text().splitlines() if log.exists() else [])


def last_line(output):
    """The last line with anything on it: what the callers from before this tree put on the page."""
    return [line for line in output.splitlines() if line.strip()][-1]


def test_a_failed_package_install_ends_with_the_step_marked_for_its_caller(tmp_path):
    # Its last line was the general warning, glyph and indent included, which the page showed.
    clone, before = update_clone(tmp_path, {"requirements-backend.txt": "brain==2\n"})
    process, asked = run_update(tmp_path, clone, before, STUB_PIP_FAILS="brain==2")
    assert process.returncode != 0
    assert last_line(process.stdout) == "Failed at: the Python packages"
    assert git(clone, "rev-parse", "HEAD") == before


def test_a_satellite_which_doesnt_start_ends_with_the_step_marked_not_its_own_log(tmp_path):
    # Its last line was the satellite's own journal, which the page then showed.
    clone, before = update_clone(tmp_path)
    process, asked = run_update(tmp_path, clone, before, role="satellite", args=("--no-pull",))
    assert process.returncode != 0
    assert OWN_LOG_LINE in process.stdout
    assert last_line(process.stdout) == "Failed at: starting Nova"
    assert "systemctl --user start nova-satellite" in asked


@pytest.mark.parametrize("status, said", [(1, "Nova's settings won't start the new code"),
                                          (2, "the new code won't start on this machine")])
def test_settings_the_new_code_refuses_end_with_the_step_marked(tmp_path, status, said):
    clone, before = update_clone(tmp_path)
    process, asked = run_update(tmp_path, clone, before, STUB_SETTINGS=str(status))
    assert process.returncode == 1
    assert last_line(process.stdout) == f"Failed at: the settings check, as {said}"
    assert git(clone, "rev-parse", "HEAD") == before


def test_an_update_which_goes_through_marks_nothing(tmp_path):
    clone, before = update_clone(tmp_path)
    process, asked = run_update(tmp_path, clone, before)
    assert process.returncode == 0, process.stdout
    assert "Failed at" not in process.stdout
    assert git(clone, "rev-parse", "HEAD") != before


# setup.sh's system packages with one more, for the brain or for the satellite.
def brain_package(text):
    return text.replace("libsndfile1 ffmpeg bzip2", "libsndfile1 ffmpeg sox bzip2", 1)


def satellite_package(text):
    return text.replace("alsa-utils curl tar git", "alsa-utils sox curl tar git", 1)


BRAIN_NEEDS_PACKAGES = "The update needs system packages installed, which only root can do. Run this on the brain, as root."
SATELLITE_NEEDS_PACKAGES = ("The update needs system packages installed, which setup does. Run this on the satellite, "
                            "as its own user.")


def notes_of(tmp_path):
    notes = tmp_path / "notes"
    return notes.read_text().splitlines() if notes.exists() else []


def test_a_new_system_package_on_a_satellite_needs_its_setup_run(tmp_path):
    # Nothing an update ran installed it, so a release which needs one arrived without it, and
    # its new code was taken back as not reconnecting, with nothing said.
    clone, before = update_clone(tmp_path, {"setup.sh": satellite_package})
    process, asked = run_update(tmp_path, clone, before, role="satellite", notes=True)
    assert process.returncode == 0, process.stdout
    assert notes_of(tmp_path) == [f"{SATELLITE_NEEDS_PACKAGES}\tbash {clone}/setup.sh"]
    assert not [call for call in asked if call.startswith(("sudo", "apt-get"))]


def test_a_new_system_package_on_the_brain_updated_by_its_updater_needs_root(tmp_path):
    clone, before = update_clone(tmp_path, {"setup.sh": brain_package})
    process, asked = run_update(tmp_path, clone, before, notes=True)
    assert process.returncode == 0, process.stdout
    assert notes_of(tmp_path) == [f"{BRAIN_NEEDS_PACKAGES}\tbash {clone}/setup.sh"]
    assert not [call for call in asked if call.startswith(("sudo", "apt-get"))]


def test_a_new_system_package_on_the_brain_is_installed_when_root_runs_the_update(tmp_path):
    clone, before = update_clone(tmp_path, {"setup.sh": brain_package})
    process, asked = run_update(tmp_path, clone, before, as_root=True, notes=True)
    assert process.returncode == 0, process.stdout
    installs = [call for call in asked if call.startswith("apt-get install")]
    assert len(installs) == 1 and " sox " in installs[0]
    assert notes_of(tmp_path) == []
    # Noted as done for this commit, so the brain takes any such note off its page.
    head = git(clone, "rev-parse", "HEAD")
    assert (tmp_path / "data" / "update" / "rooted").read_text() == f"{head} packages\n"


def test_the_brains_updater_from_before_still_gets_through_and_says_it_once_itself(tmp_path):
    # It gives update.sh no notes file and compares the packages itself, so update.sh only says it.
    clone, before = update_clone(tmp_path, {"setup.sh": brain_package})
    process, asked = run_update(tmp_path, clone, before)
    assert process.returncode == 0, process.stdout
    assert BRAIN_NEEDS_PACKAGES in process.stdout
    assert not (tmp_path / "notes").exists()
    assert not [call for call in asked if call.startswith(("sudo", "apt-get"))]


@pytest.mark.parametrize("role, change", [("satellite", brain_package), ("brain", satellite_package),
                                          ("brain", lambda text: text.replace("step \"Python packages\"",
                                                                              "step \"Python's packages\"", 1))],
                         ids=["the brains", "the satellites", "elsewhere"])
def test_a_change_to_another_roles_packages_or_elsewhere_in_setup_needs_nothing(tmp_path, role, change):
    clone, before = update_clone(tmp_path, {"setup.sh": change})
    assert git(clone, "diff", "--stat", before, "HEAD", "--", "setup.sh")
    process, asked = run_update(tmp_path, clone, before, role=role, notes=True)
    assert process.returncode == 0, process.stdout
    assert notes_of(tmp_path) == [] and "system packages" not in process.stdout


BRAIN_NEEDS_UNITS = ("The update changes the system's own service files, which only root can install. "
                     "Run this on the brain, as root.")
# install_service's list of the brain's units, with one more: a timer, a name no list knew.
NEW_UNIT = {"setup.sh": lambda text: text.replace('"${PROJECT_DIRECTORY}/nova-takeback.service"; do',
                                                  '"${PROJECT_DIRECTORY}/nova-takeback.service" '
                                                  '"${PROJECT_DIRECTORY}/nova-tidy.timer"; do', 1),
            "nova-tidy.timer": "[Timer]\n"}


@pytest.mark.parametrize("change", [
    NEW_UNIT,
    {"nova-update.path": "[Path]\nchanged\n"},
    {"setup.sh": lambda text: text.replace("        root_do systemctl daemon-reload\n",
                                           "        root_do systemctl daemon-reload\n"
                                           "        root_do systemctl enable -q nova-tidy.timer\n", 1)},
], ids=["a unit it names now", "a unit's template", "how they are installed"])
def test_a_change_to_what_the_brains_setup_installs_needs_root(tmp_path, change):
    # Judged by four unit names known by heart, by the copy of the code before: a release which
    # added a unit, or changed what install_service does, restarted with nothing said.
    clone, before = update_clone(tmp_path, change)
    process, asked = run_update(tmp_path, clone, before, notes=True)
    assert process.returncode == 0, process.stdout
    assert notes_of(tmp_path) == [f"{BRAIN_NEEDS_UNITS}\tbash {clone}/update.sh --no-pull"]


@pytest.mark.parametrize("name", ["nova-satellite.service", "raspotify-restart.timer", "raspotify-restart.service"])
def test_the_satellites_units_beside_the_brains_need_nothing_of_it(tmp_path, name):
    clone, before = update_clone(tmp_path, {name: "[Unit]\nchanged\n"})
    process, asked = run_update(tmp_path, clone, before, notes=True)
    assert process.returncode == 0, process.stdout
    assert notes_of(tmp_path) == []


def test_a_satellite_needs_nothing_for_the_brains_units(tmp_path):
    clone, before = update_clone(tmp_path, NEW_UNIT)
    process, asked = run_update(tmp_path, clone, before, role="satellite", notes=True)
    assert process.returncode == 0, process.stdout
    assert notes_of(tmp_path) == []


def test_system_packages_are_said_before_the_service_files(tmp_path):
    clone, before = update_clone(tmp_path, {**NEW_UNIT, "setup.sh": lambda text: brain_package(NEW_UNIT["setup.sh"](text))})
    process, asked = run_update(tmp_path, clone, before, notes=True)
    assert [line.split("\t")[1] for line in notes_of(tmp_path)] == [f"bash {clone}/setup.sh",
                                                                     f"bash {clone}/update.sh --no-pull"]


PACKAGES_STAY = "Python packages it installed stay installed"
NOT_PUT_BACK = (", and the Python packages from before couldn't be put back - update again soon, as the code "
                "before may not start with the new ones")


def pip_lists(asked):
    return [call for call in asked if call.startswith("pip ")]


@pytest.mark.parametrize("stubs, stage", [({"STUB_PIP_FAILS": "brain==2"}, "the Python packages"),
                                          ({"STUB_MODELS": "fail"}, "the models"),
                                          ({"STUB_SETTINGS": "1"},
                                           "the settings check, as Nova's settings won't start the new code")],
                         ids=["packages", "models", "settings"])
def test_a_brain_update_taken_back_puts_back_the_packages_the_code_before_pinned(tmp_path, stubs, stage):
    # The new packages stayed, so the old code might not start with them at its next restart:
    # on the brain, a crash loop the take-back can't end.
    clone, before = update_clone(tmp_path, {"requirements-backend.txt": "brain==2\n"})
    process, asked = run_update(tmp_path, clone, before, **stubs)
    assert process.returncode != 0
    assert git(clone, "rev-parse", "HEAD") == before
    assert pip_lists(asked) == ["pip brain==2", "pip brain==1"]
    assert "Put back the Python packages from before" in process.stdout and PACKAGES_STAY not in process.stdout
    assert last_line(process.stdout) == f"Failed at: {stage}"


def test_a_satellite_on_python_3_13_puts_back_its_locked_packages(tmp_path):
    clone, before = update_clone(tmp_path, {"requirements.lock": "satellite==2\n"})
    process, asked = run_update(tmp_path, clone, before, role="satellite", args=("--no-pull",),
                                STUB_PIP_FAILS="satellite==2")
    assert pip_lists(asked) == ["pip satellite==2", "pip satellite==1"]
    assert last_line(process.stdout) == "Failed at: the Python packages"


def test_a_satellite_on_another_python_has_no_pinned_list_to_put_back(tmp_path):
    clone, before = update_clone(tmp_path, {"requirements.txt": "satellite>=2\n"})
    process, asked = run_update(tmp_path, clone, before, role="satellite", args=("--no-pull",), STUB_NOT_313="1",
                                STUB_PIP_FAILS="satellite>=2")
    assert pip_lists(asked) == ["pip satellite>=2"]
    assert PACKAGES_STAY in process.stdout
    assert last_line(process.stdout) == "Failed at: the Python packages"


def test_packages_which_cant_be_put_back_leave_the_old_sentence_and_say_so_in_the_marked_line(tmp_path):
    clone, before = update_clone(tmp_path, {"requirements-backend.txt": "brain==2\n"})
    process, asked = run_update(tmp_path, clone, before, STUB_PIP_FAILS="brain==")
    assert pip_lists(asked) == ["pip brain==2", "pip brain==1"]
    assert PACKAGES_STAY in process.stdout
    assert last_line(process.stdout) == "Failed at: the Python packages" + NOT_PUT_BACK
    assert git(clone, "rev-parse", "HEAD") == before


def test_the_packages_put_back_are_read_from_git_at_the_commit_before_never_the_tree():
    text = UPDATE.read_text()
    put_back = text[text.index("\nput_back_packages() {"):]
    put_back = put_back[:put_back.index("\n}\n")]
    assert '"${NOVA_UPDATED_FROM}:${list}"' in put_back and "show" in put_back
    assert "${PROJECT_DIRECTORY}/requirements" not in put_back


FOLLOWS_ITS_BRAIN = ("This satellite follows its brain, which puts its own version back once it reconnects. "
                     "Update the brain instead: press Update Nova on the settings page, under Updates.")


def cloned_from(tmp_path, origin):
    """A clone of the one given, as an install by hand has it, with the stand-in venv Python."""
    clone = tmp_path / "installed"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    python = clone / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(STAND_IN_PYTHON)
    python.chmod(0o755)
    return clone


@pytest.mark.parametrize("role, args, said", [("satellite", ("--no-restart",), True),
                                              ("satellite", ("--no-pull", "--no-restart"), False),
                                              ("brain", ("--no-restart",), False)],
                         ids=["a satellite by hand", "a satellite with --no-pull", "the brain by hand"])
def test_a_satellite_updated_by_hand_is_told_first_that_it_follows_its_brain(tmp_path, role, args, said):
    # Its brain offers its own commit at every connection and moves a satellite ahead of it back,
    # so code pulled here was undone within seconds, with everything installed twice.
    origin, _ = update_clone(tmp_path)
    clone = cloned_from(tmp_path, origin)
    process, asked = run_update(tmp_path, clone, None, role=role, args=args)
    assert process.returncode == 0, process.stdout
    assert (FOLLOWS_ITS_BRAIN in process.stdout) is said
    if said:
        # Said, and the update carried on as before: it may be a script running this.
        assert process.stdout.index(FOLLOWS_ITS_BRAIN) < process.stdout.index("Already up to date")
        text = UPDATE.read_text()
        assert text.index("follows its brain") < text.index('    as_user git -C "$PROJECT_DIRECTORY" pull --ff-only\n')


# ---------------------------------------------------------------------------------------
# Which code an update moves to: the newest release, or every change
# ---------------------------------------------------------------------------------------

TARGET = ROOT / "scripts" / "update_target.sh"


def tag_it(seed, origin, name, commit="HEAD", annotated=False):
    """Puts a tag on a commit of the world's seed, moving it if it is there, and gives it to origin."""
    git(seed, "tag", "-f", *(["-a", "-m", name] if annotated else []), name, commit)
    git(seed, "push", "-q", "--force", str(origin), f"refs/tags/{name}")


def release(seed, origin, number, tag=None, version=None, annotated=False):
    """
    Publishes a commit on the world's main whose VERSION file says a number, tagged as that
    release, and returns the commit.

    Args:
        tag: The tag's name - v and the number unless given.
        version: What the VERSION file says - the number unless given.
    """
    made = publish(seed, origin, f"release {number}", {"VERSION": f"{version or number}\n"})
    tag_it(seed, origin, tag or f"v{number}", annotated=annotated)
    return made


def target_script(clone, body, python="python3"):
    """Runs a line of bash with update_target.sh sourced for the clone, as strictly as update.sh runs."""
    script = 'source "$1"; TARGET_GIT=(git -C "$2"); TARGET_PYTHON=("$3"); ' + body
    return subprocess.run(["bash", "-euo", "pipefail", "-c", script, "_", str(TARGET), str(clone), python],
                          capture_output=True, text=True)


def target(clone):
    """
    What update_target.sh makes of a clone once it has fetched: where the clone stands, the
    newest release's commit and number, and what was said of tags passed over.
    """
    done = target_script(clone, 'fetch_releases; release_target "$(git -C "$2" rev-parse HEAD)"; '
                                'echo "$TARGET_STATE,$TARGET_COMMIT,$TARGET_NUMBER"')
    assert done.returncode == 0, done.stderr
    state, commit, number = done.stdout.strip().split(",")
    return state, commit, number, done.stderr


def test_with_no_release_on_origin_there_is_none_to_move_to(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    assert target(clone)[:3] == ("none", "", "")


def test_the_newest_release_is_the_one_with_the_highest_number(tmp_path):
    # As numbers: read as words, 1.9.0 comes after 1.10.0.
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    release(seed, origin, "1.9.0")
    newest = release(seed, origin, "1.10.0")
    publish(seed, origin, "work in progress")
    assert target(clone)[:3] == ("newer", newest, "1.10.0")


@pytest.mark.parametrize("number, tag, version", [
    ("1.0", "v1.0", None), ("2.0.0", "v2.0.0-rc1", None), ("0.9.12", None, None), ("2.0.0", None, "1.0.1"),
    ("02.0.0", None, None), ("2.0.1234567", None, None), ("2.0.0", "v2.0.0;x", None), ("2.0.0", "2.0.0", None)],
    ids=["two numbers", "a release candidate", "before 1.0.0", "a VERSION file which says another number",
         "a zero in front", "too long to be a number", "more after the numbers", "no v"])
def test_a_tag_which_isnt_a_release_is_passed_over(tmp_path, number, tag, version):
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, number, tag, version)
    assert target(clone)[:3] == ("none", "", "")
    # And it doesn't stand in the way of one which is, though made later.
    good = release(seed, origin, "1.0.0")
    assert target(clone)[:3] == ("newer", good, "1.0.0")


def test_a_tag_on_a_side_branch_isnt_a_release(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    good = release(seed, origin, "1.0.0")
    git(seed, "checkout", "-q", "-b", "side")
    brain_commit(seed, "side", {"VERSION": "3.0.0\n"})
    tag_it(seed, origin, "v3.0.0")
    git(seed, "checkout", "-q", "main")
    state, commit, number, said = target(clone)
    assert (state, commit, number) == ("newer", good, "1.0.0")
    assert "Passing over v3.0.0: its commit isn't on main." in said


def test_a_tag_with_a_note_of_its_own_names_its_commit(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0", annotated=True)
    assert target(clone)[:3] == ("newer", made, "1.0.0")


def test_only_what_origin_holds_now_is_a_release(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    first = release(seed, origin, "1.0.0")
    # A tag made in the clone, on a commit of main whose VERSION agrees: everything but a release.
    unreleased = publish(seed, origin, "unreleased", {"VERSION": "9.0.0\n"})
    git(clone, "fetch", "-q", "origin")
    git(clone, "tag", "v9.0.0", unreleased)
    own = git(clone, "for-each-ref", "refs/tags")
    assert target(clone)[:3] == ("newer", first, "1.0.0")
    # Moved on origin, it is followed there, whatever copy the clone had.
    later = publish(seed, origin, "later", {"VERSION": "1.0.0\n"})
    tag_it(seed, origin, "v1.0.0")
    assert target(clone)[:3] == ("newer", later, "1.0.0")
    # Deleted on origin, it is gone.
    git(seed, "push", "-q", str(origin), ":refs/tags/v1.0.0")
    assert target(clone)[:3] == ("none", "", "")
    # And the clone's own tags are as they were.
    assert git(clone, "for-each-ref", "refs/tags") == own


@pytest.mark.parametrize("stands, state", [("behind", "newer"), ("level", "current"), ("past", "current")])
def test_where_a_clone_stands_to_the_newest_release(tmp_path, stands, state):
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0")
    unreleased = publish(seed, origin, "unreleased")
    if stands != "behind":
        git(clone, "fetch", "-q", "origin")
        git(clone, "reset", "-q", "--hard", made if stands == "level" else unreleased)
    assert target(clone)[:3] == (state, made, "1.0.0")


def test_a_clone_gone_its_own_way_is_left_for_its_caller_to_refuse(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0")
    brain_commit(clone, "mine")
    assert target(clone)[:3] == ("newer", made, "1.0.0")
    assert subprocess.run(["git", "-C", str(clone), "merge-base", "--is-ancestor", "HEAD", made]).returncode == 1


def test_a_shallow_clone_is_known_for_one(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{origin}", str(shallow)], check=True)
    assert target_script(shallow, "clone_is_whole").returncode == 1
    assert target_script(clone, "clone_is_whole").returncode == 0


@pytest.mark.parametrize("settings, follows", [
    ("updates:\n  follow: releases\n", "releases"), ('updates: {follow: "every_change"}\n', "every_change"),
    ("updates:\n  follow: Releases\n", "releases"), ("music:\n  player: navidrome\n", "every_change"),
    ("updates:\n  idle_wait_minutes: 5\n", "every_change"), ("updates:\n", "every_change"), ("", "every_change"),
    ("updates:\n  follow: release\n", None), ("updates:\n  follow:\n", None), ("updates: releases\n", None),
    ("updates: [\n", None), ("- releases\n", None)],
    ids=["releases", "every change", "in capitals", "another section only", "another setting only",
         "an empty section", "an empty file", "a word which is neither", "left empty", "not a section",
         "not YAML", "not sections"])
def test_what_an_install_follows_is_read_from_its_settings_or_not_guessed(tmp_path, settings, follows):
    file = tmp_path / "config.yaml"
    file.write_text(settings)
    done = target_script(tmp_path, 'update_follow "$2/config.yaml"', sys.executable)
    assert (done.stdout.strip() or None) == follows
    assert done.returncode == (0 if follows else 1)


def test_an_install_with_no_settings_file_follows_every_change_with_no_python_asked(tmp_path):
    # As every scratch clone above is, and every install from before releases whose file has no line.
    done = target_script(tmp_path, 'update_follow "$2/config.yaml"', "false")
    assert (done.returncode, done.stdout.strip()) == (0, "every_change")


def test_what_no_line_means_to_the_scripts_is_what_config_yaml_ships():
    # The settings page shows config.yaml's value for an install with no line of its own, so the
    # scripts must do that same thing with one.
    import yaml
    shipped = yaml.safe_load((ROOT / "config.yaml").read_text())["updates"]["follow"]
    assert f'\nFOLLOW_DEFAULT="{shipped}"\n' in TARGET.read_text()


# The brain's updater, following releases

def real_python(clone):
    """Gives a scratch clone a venv Python which reads YAML, as an install's own does: the one running these tests."""
    python = clone / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)


def follows(tmp_path, clone, settings="updates:\n  follow: releases\n"):
    """Writes the settings file of the install a scratch clone is: following releases, unless given others."""
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    (config / "config.yaml").write_text(settings)
    real_python(clone)


@pytest.mark.parametrize("settings", [None, "music:\n  player: navidrome\n", "updates:\n  idle_wait_minutes: 5\n"],
                         ids=["no settings file", "no updates section", "no follow line"])
def test_an_install_from_before_releases_still_moves_to_the_head_of_main(tmp_path, settings):
    # Nothing is written into an install from before, so no line is what it has, for good or
    # until it is switched: it goes past a release to the newest code, exactly as it did.
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    head = publish(seed, origin, "work in progress")
    if settings:
        follows(tmp_path, clone, settings)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready", process.stderr
    assert (status["from"], status["to"]) == (one, head) and git(clone, "rev-parse", "HEAD") == head
    assert "follow" not in status and "newest" not in status
    # Nor does it fetch anything it didn't before: no release is looked for.
    assert git(clone, "for-each-ref", "refs/nova") == ""


def test_following_releases_the_brain_moves_to_the_newest_release_not_the_head_of_main(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    newest = release(seed, origin, "1.0.1")
    publish(seed, origin, "work in progress")
    follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready", process.stderr
    assert (status["from"], status["to"]) == (one, newest) and git(clone, "rev-parse", "HEAD") == newest
    assert (status["follow"], status["newest"]) == ("releases", "1.0.1")
    assert (folder / "previous").read_text().strip() == one
    assert f"--no-pull --no-restart from={one} head={newest}" in (tmp_path / "data" / "stub.log").read_text()


def test_following_releases_with_none_yet_nothing_moves_and_none_is_named(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "work in progress")
    follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "current", process.stderr
    assert (status["from"], status["to"]) == (one, one) and git(clone, "rev-parse", "HEAD") == one
    assert status["follow"] == "releases" and "newest" not in status
    assert not (folder / "previous").exists()


@pytest.mark.parametrize("stands", ["on the newest release", "past it"])
def test_following_releases_a_brain_on_the_newest_or_past_it_is_current(tmp_path, stands):
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0")
    unreleased = publish(seed, origin, "work in progress")
    git(clone, "fetch", "-q", "origin")
    here = made if stands == "on the newest release" else unreleased
    git(clone, "reset", "-q", "--hard", here)
    follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "current", process.stderr
    assert (status["from"], status["to"]) == (here, here) and git(clone, "rev-parse", "HEAD") == here
    assert (status["follow"], status["newest"]) == ("releases", "1.0.0")


def test_following_releases_a_brain_gone_its_own_way_needs_you_as_ever(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    mine = brain_commit(clone, "mine")
    follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"] == [{"why": "The brain's code has gone its own way, so it wasn't updated." + ON_THE_BRAIN,
                                    "command": as_owner(clone, "log --oneline -3")}]
    assert git(clone, "rev-parse", "HEAD") == mine and not (folder / "previous").exists()


def test_following_releases_a_shallow_clone_is_refused_with_the_command_that_makes_it_whole(tmp_path):
    # It can't say what is on main or what came before what, so it would find no release where
    # the truth is that it is past the newest.
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{origin}", str(shallow)], check=True)
    release(seed, origin, "1.0.1")
    before = git(shallow, "rev-parse", "HEAD")
    follows(tmp_path, shallow)
    process, folder, status = run_brain_script(tmp_path, shallow)
    assert status["state"] == "needs_you"
    assert status["needs_you"] == [{
        "why": "The brain's code is a shallow clone, so Nova can't tell which release is newest." + ON_THE_BRAIN,
        "command": as_owner(shallow, "fetch --unshallow")}]
    assert git(shallow, "rev-parse", "HEAD") == before
    # Made whole by that command, it updates.
    git(shallow, "fetch", "-q", "--unshallow")
    process, folder, status = run_brain_script(tmp_path, shallow)
    assert (status["state"], status["newest"]) == ("ready", "1.0.1"), process.stderr


def test_following_every_change_a_shallow_clone_updates_as_it_did(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{origin}", str(shallow)], check=True)
    two = publish(seed, origin, "two")
    process, folder, status = run_brain_script(tmp_path, shallow)
    assert (status["state"], status["to"]) == ("ready", two), process.stderr


def test_following_releases_a_clone_made_at_a_releases_tag_moves_to_the_next(tmp_path):
    # git clone --branch v1.0.0 leaves the clone on no branch: how a release is installed.
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    at_tag = tmp_path / "at-tag"
    subprocess.run(["git", "clone", "-q", "--branch", "v1.0.0", str(origin), str(at_tag)], check=True,
                   capture_output=True)
    newest = release(seed, origin, "1.0.1")
    follows(tmp_path, at_tag)
    process, folder, status = run_brain_script(tmp_path, at_tag)
    assert status["state"] == "ready", process.stderr
    assert git(at_tag, "rev-parse", "HEAD") == newest
    assert git(at_tag, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"


@pytest.mark.parametrize("releases", [True, False], ids=["following releases", "following every change"])
def test_a_branch_with_a_name_other_than_main_needs_you_whatever_is_followed(tmp_path, releases):
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    git(clone, "checkout", "-q", "-b", "work")
    if releases:
        follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"][0]["why"] == "The brain's code is on work, not main." + ON_THE_BRAIN
    assert git(clone, "rev-parse", "HEAD") == one


def at_a_tag(tmp_path, origin, tag="v1.0.0"):
    """A clone made at a release's tag, which is how a release is installed: on no branch, with no main of its own."""
    clone = tmp_path / "at-tag"
    subprocess.run(["git", "clone", "-q", "--branch", tag, str(origin), str(clone)], check=True, capture_output=True)
    assert git(clone, "for-each-ref", "refs/heads") == ""
    return clone


@pytest.mark.parametrize("settings", ["updates:\n  follow: every_change\n", "music:\n  player: navidrome\n"],
                         ids=["every change said", "every change by having no line"])
def test_following_every_change_a_clone_made_at_a_releases_tag_moves_to_the_head_of_main(tmp_path, settings):
    # It was refused as "on HEAD, not main" with "git checkout main" to paste, which on such a
    # clone makes a main at origin's newest commit: the code moved by hand with nothing installed
    # for it and nowhere noted to go back to, and the next press said "Already up to date."
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0")
    at_tag = at_a_tag(tmp_path, origin)
    head = publish(seed, origin, "work in progress")
    follows(tmp_path, at_tag, settings)
    process, folder, status = run_brain_script(tmp_path, at_tag)
    assert status["state"] == "ready", process.stderr
    assert (status["from"], status["to"]) == (made, head) and git(at_tag, "rev-parse", "HEAD") == head
    # With the release to go back to, the new code's own steps run, and nothing left to paste.
    assert (folder / "previous").read_text().strip() == made
    assert f"--no-pull --no-restart from={made} head={head}" in (tmp_path / "data" / "stub.log").read_text()
    assert "needs_you" not in status
    # Still on no branch: no main was made behind its back.
    assert git(at_tag, "for-each-ref", "refs/heads") == ""
    # And pressed again, it is where the head is.
    process, folder, status = run_brain_script(tmp_path, at_tag)
    assert (status["state"], status["from"]) == ("current", head)


def test_following_every_change_a_commit_of_main_checked_out_by_hand_is_moved_on_as_any_other(tmp_path):
    # What "on HEAD, not main" was first written for. A press is the asking, and it is the whole
    # update, with where it came from noted; the clone's own main is left where it was.
    seed, origin, clone, one = brain_world(tmp_path)
    two = publish(seed, origin, "two")
    git(clone, "checkout", "-q", "--detach")
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "ready", process.stderr
    assert git(clone, "rev-parse", "HEAD") == two and (folder / "previous").read_text().strip() == one
    assert git(clone, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD" and git(clone, "rev-parse", "main") == one


@pytest.mark.parametrize("releases", [True, False], ids=["following releases", "following every change"])
def test_on_no_branch_a_commit_which_isnt_on_main_needs_you_and_nothing_moves(tmp_path, releases):
    # Taking a clone on no branch is safe because of the test which follows it: only code that
    # leads to where the update goes is moved.
    seed, origin, clone, one = brain_world(tmp_path)
    release(seed, origin, "1.0.0")
    git(clone, "checkout", "-q", "--detach")
    mine = brain_commit(clone, "mine")
    if releases:
        follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert status["state"] == "needs_you"
    assert status["needs_you"] == [{"why": "The brain's code has gone its own way, so it wasn't updated." + ON_THE_BRAIN,
                                    "command": as_owner(clone, "log --oneline -3")}]
    assert git(clone, "rev-parse", "HEAD") == mine and not (folder / "previous").exists()


def test_a_named_branch_with_no_main_to_go_to_is_given_a_command_which_moves_nothing(tmp_path):
    # A branch made in a clone installed at a tag: "git checkout main" there makes a main at
    # origin's newest commit, as it did for a clone on no branch.
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0")
    at_tag = at_a_tag(tmp_path, origin)
    git(at_tag, "checkout", "-q", "-b", "work")
    head = publish(seed, origin, "work in progress")
    process, folder, status = run_brain_script(tmp_path, at_tag)
    assert status["needs_you"] == [{"why": "The brain's code is on work, not main." + ON_THE_BRAIN,
                                    "command": as_owner(at_tag, "checkout -b main")}]
    # Done, as the clone's owner, the code is where it was, on a main of its own...
    git(at_tag, "checkout", "-q", "-b", "main")
    assert git(at_tag, "rev-parse", "HEAD") == made
    # ...and the next press is a whole update, with the way back noted.
    process, folder, status = run_brain_script(tmp_path, at_tag)
    assert (status["state"], status["to"]) == ("ready", head), process.stderr
    assert (folder / "previous").read_text().strip() == made


@pytest.mark.parametrize("settings", ["updates:\n  follow: main\n", "updates: [\n"],
                         ids=["a word which is neither", "not YAML"])
def test_settings_which_cant_say_what_is_followed_stop_the_update_before_it_fetches(tmp_path, settings):
    seed, origin, clone, one = brain_world(tmp_path)
    publish(seed, origin, "two")
    follows(tmp_path, clone, settings)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert process.returncode == 1
    assert (status["state"], status["error"]) == ("failed", "Nova couldn't read its settings to see which updates "
                                                            "to follow.")
    assert git(clone, "rev-parse", "HEAD") == one and "needs_you" not in status
    assert git(clone, "for-each-ref", "refs/nova") == "" and not (clone / ".git" / "FETCH_HEAD").exists()


@pytest.mark.parametrize("releases", [True, False], ids=["following releases", "following every change"])
def test_a_tag_called_main_on_origin_isnt_taken_for_the_branch_whatever_is_followed(tmp_path, releases):
    seed, origin, clone, one = brain_world(tmp_path)
    # Made on origin alone: in the seed too, its own push of main couldn't tell the two apart.
    git(origin, "tag", "main", one)
    made = release(seed, origin, "1.0.0")
    if releases:
        follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone)
    assert (status["state"], status["to"]) == ("ready", made), process.stderr


def test_a_release_which_fails_a_step_is_taken_back_and_tried_again_at_the_next_press(tmp_path):
    seed, origin, clone, one = brain_world(tmp_path)
    made = release(seed, origin, "1.0.0")
    follows(tmp_path, clone)
    process, folder, status = run_brain_script(tmp_path, clone, mode="fail")
    assert (status["state"], status["error"]) == ("failed", "The update failed at the Python packages.")
    assert git(clone, "rev-parse", "HEAD") == one and not (folder / "previous").exists()
    # Nothing is kept of the failure: a press is the asking.
    process, folder, status = run_brain_script(tmp_path, clone)
    assert (status["state"], status["to"]) == ("ready", made), process.stderr
    # And pressed again once there, it is current.
    process, folder, status = run_brain_script(tmp_path, clone)
    assert (status["state"], status["newest"]) == ("current", "1.0.0")


# update.sh by hand, following releases

# The stand-in venv Python, which answers what update_target.sh asks of the settings as a real one.
READS_SETTINGS = f'#!/bin/bash\n[ "$1" != -I ] || exec "{sys.executable}" "$@"\n' + STAND_IN_PYTHON.split("\n", 1)[1]


def by_hand(tmp_path, releases, settings="updates:\n  follow: releases\n", change=None, role="brain", **stubs):
    """
    An install to update by hand: a clone of a scratch origin (two commits of this tree's update.sh
    and setup.sh, the clone on the second) whose settings follow releases unless given others.

    Args:
        releases: Makes the origin's commits and tags after the clone was made, given the origin.
        settings: The install's settings file, or None for none.

    Returns:
        The finished run, the clone, and the commit it was on.
    """
    origin, _ = update_clone(tmp_path, change)
    clone = cloned_from(tmp_path, origin)
    (clone / "venv" / "bin" / "python").write_text(READS_SETTINGS)
    releases(origin)
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    if settings is not None:
        (config / "config.yaml").write_text(settings)
    before = git(clone, "rev-parse", "HEAD")
    process, _ = run_update(tmp_path, clone, None, role=role, args=("--no-restart",), **stubs)
    return process, clone, before


def released(origin, number, version=None):
    """Adds a commit to a scratch origin's main whose VERSION says a number, tagged as that release."""
    (origin / "VERSION").write_text(f"{version or number}\n")
    git(origin, "add", "VERSION")
    git(origin, "commit", "-q", "-m", f"release {number}")
    git(origin, "tag", f"v{number}")
    return git(origin, "rev-parse", "HEAD")


def unreleased(origin):
    (origin / "file").write_text("work in progress\n")
    git(origin, "commit", "-q", "-a", "-m", "work in progress")
    return git(origin, "rev-parse", "HEAD")


def test_by_hand_an_install_which_follows_releases_moves_to_the_newest_release(tmp_path):
    made = {}

    def releases(origin):
        made["release"] = released(origin, "1.0.1")
        unreleased(origin)

    process, clone, before = by_hand(tmp_path, releases)
    assert process.returncode == 0, process.stdout
    assert git(clone, "rev-parse", "HEAD") == made["release"]
    assert "Moving to Nova 1.0.1" in process.stdout
    # And it went on to the new code's own steps, with where it came from to go back to.
    assert "Ready, for Nova to restart into" in process.stdout


def test_by_hand_an_install_from_before_releases_still_takes_the_head_of_its_branch(tmp_path):
    made = {}

    def releases(origin):
        released(origin, "1.0.1")
        made["head"] = unreleased(origin)

    process, clone, before = by_hand(tmp_path, releases, settings=None)
    assert process.returncode == 0, process.stdout
    assert git(clone, "rev-parse", "HEAD") == made["head"]
    assert git(clone, "for-each-ref", "refs/nova") == ""


def test_by_hand_with_no_release_yet_the_code_is_left_and_the_steps_still_run(tmp_path):
    process, clone, before = by_hand(tmp_path, unreleased)
    assert process.returncode == 0, process.stdout
    assert git(clone, "rev-parse", "HEAD") == before
    assert "No release to update to yet, so the code is left as it is" in process.stdout
    assert "Ready, for Nova to restart into" in process.stdout


def test_by_hand_an_install_past_the_newest_release_is_left_there(tmp_path):
    # The release is the commit before the one the clone is on; nothing newer is tagged.
    origin, _ = update_clone(tmp_path, {"VERSION": "1.0.0\n"})
    git(origin, "tag", "v1.0.0")
    work = unreleased(origin)
    clone = cloned_from(tmp_path, origin)
    (clone / "venv" / "bin" / "python").write_text(READS_SETTINGS)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text("updates:\n  follow: releases\n")
    process, _ = run_update(tmp_path, clone, None, args=("--no-restart",))
    assert process.returncode == 0, process.stdout
    assert git(clone, "rev-parse", "HEAD") == work
    assert "Already on the newest release" in process.stdout


def test_by_hand_settings_which_cant_say_what_is_followed_stop_it_before_it_fetches(tmp_path):
    process, clone, before = by_hand(tmp_path, lambda origin: released(origin, "1.0.1"),
                                     settings="updates:\n  follow: main\n")
    assert process.returncode == 1
    assert "Nova couldn't read its settings to see which updates to follow." in process.stdout
    assert git(clone, "rev-parse", "HEAD") == before and git(clone, "for-each-ref", "refs/nova") == ""


def test_by_hand_a_clone_gone_its_own_way_is_refused_before_anything_moves(tmp_path):
    origin, _ = update_clone(tmp_path)
    clone = cloned_from(tmp_path, origin)
    (clone / "venv" / "bin" / "python").write_text(READS_SETTINGS)
    released(origin, "1.0.1")
    (clone / "file").write_text("mine\n")
    git(clone, "commit", "-q", "-a", "-m", "mine")
    mine = git(clone, "rev-parse", "HEAD")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text("updates:\n  follow: releases\n")
    process, _ = run_update(tmp_path, clone, None, args=("--no-restart",))
    assert process.returncode == 1
    assert ("The brain's code has gone its own way, so it wasn't updated. (To put it right, run: "
            f"git -C {clone} log --oneline -3)") in process.stdout
    assert git(clone, "rev-parse", "HEAD") == mine


def test_by_hand_a_satellite_which_follows_releases_takes_a_release_too(tmp_path):
    made = {}

    def releases(origin):
        made["release"] = released(origin, "1.0.1")
        unreleased(origin)

    process, clone, before = by_hand(tmp_path, releases, role="satellite")
    assert process.returncode == 0, process.stdout
    assert git(clone, "rev-parse", "HEAD") == made["release"]
    assert process.stdout.index(FOLLOWS_ITS_BRAIN) < process.stdout.index("Moving to Nova 1.0.1")


def test_by_hand_as_root_on_the_brain_it_is_all_done_as_the_clones_owner(tmp_path):
    # Root's own git is refused in another user's clone, and would leave root's files in it.
    made = {}

    def releases(origin):
        made["release"] = released(origin, "1.0.1")

    process, clone, before = by_hand(tmp_path, releases, as_root=True)
    assert process.returncode == 0, process.stdout
    assert git(clone, "rev-parse", "HEAD") == made["release"] and "Moving to Nova 1.0.1" in process.stdout
    # And a command it gives root to paste is run as that owner too.
    (clone / "file").write_text("mine\n")
    git(clone, "commit", "-q", "-a", "-m", "mine")
    released(tmp_path / "clone", "1.0.2")
    process, _ = run_update(tmp_path, clone, None, args=("--no-restart",), as_root=True)
    assert process.returncode == 1
    owner = pwd.getpwuid(clone.stat().st_uid).pw_name
    assert ("The brain's code has gone its own way, so it wasn't updated. (To put it right, run: "
            f"runuser -u {owner} -- git -C {clone} log --oneline -3)") in process.stdout


def at_a_tag_by_hand(tmp_path):
    """An install to update by hand which was made at a release's tag: on no branch, with no main of its own."""
    origin, _ = update_clone(tmp_path, {"VERSION": "1.0.0\n"})
    git(origin, "tag", "v1.0.0")
    clone = tmp_path / "installed"
    subprocess.run(["git", "clone", "-q", "--branch", "v1.0.0", str(origin), str(clone)], check=True,
                   capture_output=True)
    python = clone / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(READS_SETTINGS)
    python.chmod(0o755)
    (tmp_path / "config").mkdir(exist_ok=True)
    return origin, clone


def test_by_hand_following_every_change_on_no_branch_stops_at_gits_own_word_with_nothing_moved(tmp_path):
    # The pull is of the branch the clone is on, and it is on none. Safe as it is: nothing moves.
    origin, clone = at_a_tag_by_hand(tmp_path)
    unreleased(origin)
    before = git(clone, "rev-parse", "HEAD")
    process, _ = run_update(tmp_path, clone, None, args=("--no-restart",))
    assert process.returncode != 0
    assert "not currently on a branch" in process.stdout
    assert git(clone, "rev-parse", "HEAD") == before and git(clone, "for-each-ref", "refs/heads") == ""


def test_by_hand_a_named_branch_with_no_main_to_go_to_is_given_a_command_which_moves_nothing(tmp_path):
    origin, clone = at_a_tag_by_hand(tmp_path)
    git(clone, "checkout", "-q", "-b", "work")
    released(origin, "1.0.1")
    before = git(clone, "rev-parse", "HEAD")
    (tmp_path / "config" / "config.yaml").write_text("updates:\n  follow: releases\n")
    process, _ = run_update(tmp_path, clone, None, args=("--no-restart",))
    assert process.returncode == 1
    assert ("The brain's code is on work, not main. (To put it right, run: "
            f"git -C {clone} checkout -b main)") in process.stdout
    assert git(clone, "rev-parse", "HEAD") == before


def test_a_callers_run_reads_nothing_of_what_is_followed(tmp_path):
    # --no-pull, as both callers pass: the callers from before this know nothing of releases, and
    # the code they start may be from before it too, so neither may need the other's.
    clone, before = update_clone(tmp_path)
    (clone / "scripts" / "update_target.sh").unlink()
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text("updates:\n  follow: main\n")
    process, _ = run_update(tmp_path, clone, before)
    assert process.returncode == 0, process.stdout
