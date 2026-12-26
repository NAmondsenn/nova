"""
Brain Update Test
Checks the brain's own update: it waits until Nova is free, asks its updater by dropping a
request, reads what the updater says, restarts into the new code, and once it is back says
how it went where he asked - with the waits shortened, and the updater played by the test.
"""

import datetime
import json
import os
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from voice_assistant import brain_update as brain_update_module
from voice_assistant.brain_update import BrainUpdate, updater_runs

OLD = "a" * 40
NEW = "b" * 40
# Where every command the brain's page shows is run, said with it until the page says so itself.
ON_THE_BRAIN = " Run this on the brain, as root."


def wait_for(condition, seconds=5):
    """Waits for something done on another thread."""
    give_up = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > give_up:
            return False
        time.sleep(0.01)
    return True


class FakeBrain:
    """Stands in for the brain, keeping what was said, offered, kept and restarted."""

    def __init__(self):
        # What busy_reason gives at each look, in turn; once used up, `busy` is given.
        self.looks = []
        self.busy = None
        self.looked = 0
        self.said = []
        self.behind = []
        self.offers = 0
        self.kept = 0
        self.resumed = 0
        self.restarts = 0
        self.service = True
        self._lock = threading.Lock()

    def busy_reason(self):
        with self._lock:
            self.looked += 1
            if self.looks:
                return self.looks.pop(0)
        return self.busy() if callable(self.busy) else self.busy

    def offer_all(self, retry=True):
        self.offers += 1
        return list(self.behind)

    def spoken_name(self, name):
        return {"pi": "the Pi", "pc": "the PC"}.get(name, name)

    def _say_update(self, satellite, message):
        self.said.append((satellite, message))

    def keep_music_for_update(self):
        self.kept += 1

    def resume_kept_music(self):
        self.resumed += 1

    def restart_for_update(self):
        self.restarts += 1
        return self.service


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(brain_update_module, "IDLE_LOOK", 0.01)
    monkeypatch.setattr(brain_update_module, "STATUS_LOOK", 0.01)
    monkeypatch.setattr(brain_update_module, "MINUTE", 0.2)
    # Never this machine's own systemd.
    monkeypatch.setattr(brain_update_module, "updater_runs", lambda: False)


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "update"
    path.mkdir()
    return path


def now_iso(later=0):
    moment = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=later)
    return moment.isoformat(timespec="seconds")


def write_status(folder, state, **rest):
    """Writes brain.json as the updater does."""
    status = {"state": state, "from": OLD, "to": NEW, "at": now_iso()}
    status.update(rest)
    (folder / "brain.json.tmp").write_text(json.dumps(status))
    os.replace(folder / "brain.json.tmp", folder / "brain.json")


def updater(folder, *states, **rest):
    """Plays the updater on a thread: waits for the request, takes it, and writes each state in turn."""
    taken = threading.Event()

    def run():
        if not wait_for(lambda: (folder / "request").exists()):
            return
        os.remove(folder / "request")
        taken.set()
        for state in states:
            write_status(folder, state, **(rest if state != "checking" else {}))
            time.sleep(0.05)

    threading.Thread(target=run, daemon=True).start()
    return taken


def make(brain, folder, version=OLD, minutes=10, project="/home/nova/Home-Assistant", **given):
    return BrainUpdate(brain, version, str(folder), lambda: {"idle_wait_minutes": minutes}, project=project, **given)


def test_nothing_is_asked_of_the_updater_while_busy(folder):
    brain = FakeBrain()
    brain.busy = "talking at kitchen"
    update = make(brain, folder)
    assert update.start("kitchen") == "Updating. I'll be back in a minute."
    assert update.running
    assert wait_for(lambda: brain.looked > 5)
    assert not (folder / "request").exists()
    # Free again, so the updater is asked.
    updater(folder, "checking", "current")
    brain.busy = None
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date.")]


def test_the_turn_that_asked_holds_it_only_while_it_lasts(folder):
    # The asking turn is busy as it is answered ("thinking", then "speaking" the reply), then
    # free: a moment free part way through isn't taken for free, as it takes two looks in a row.
    brain = FakeBrain()
    brain.looks = ["talking at kitchen", None, "talking at kitchen", None]
    update = make(brain, folder)
    seen = []

    def run():
        assert wait_for(lambda: (folder / "request").exists())
        seen.append(brain.looked)
        os.remove(folder / "request")
        write_status(folder, "current")

    threading.Thread(target=run, daemon=True).start()
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert seen == [5]
    assert brain.said == [("kitchen", "Already up to date.")]


def test_busy_too_long_gives_up_and_says_so(folder):
    brain = FakeBrain()
    brain.busy = "a conversation"
    update = make(brain, folder, minutes=1)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "I couldn't update, as I was busy for 1 minute. Ask again when I'm free.")]
    assert not (folder / "request").exists()
    assert update.outcome()["state"] == "busy"
    # Plural for more than one.
    brain.said.clear()
    update = make(brain, folder, minutes=3)
    update.start("kitchen")
    assert wait_for(lambda: not update.running, 10)
    assert brain.said == [("kitchen", "I couldn't update, as I was busy for 3 minutes. Ask again when I'm free.")]


def test_already_current_updates_the_satellites_behind(folder):
    brain = FakeBrain()
    brain.behind = ["pi"]
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.offers == 1
    assert brain.said == [("kitchen", "Already up to date; updating the Pi.")]
    assert update.outcome()["state"] == "current"
    # The page's line and toast read what was offered, not only that the brain was current.
    assert update.outcome()["message"] == "Already up to date; updating the Pi."
    assert update.outcome()["updating"] == ["pi"]
    brain.behind, brain.said = ["pi", "pc"], []
    updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date; updating the Pi and the PC.")]


def test_already_current_with_none_behind(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    update.start(None)
    assert wait_for(lambda: not update.running)
    assert brain.offers == 1 and brain.said == [(None, "Already up to date.")]
    assert update.outcome()["message"] == "Already up to date." and update.outcome()["updating"] == []
    assert brain.restarts == 0


def test_following_releases_with_none_yet_it_says_there_is_none_not_that_it_is_up_to_date(folder):
    # The updater names the newest release when there is one. "Already up to date." with none
    # would have an install which follows releases think it had the newest of something.
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD, follow="releases")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "There's no release to update to yet.")]
    kept = update.outcome()
    assert (kept["state"], kept["message"], kept["no_release"]) == (
        "current", "There's no release to update to yet.", True)
    # The satellites behind the brain are brought level with it all the same.
    brain.behind, brain.said = ["pi"], []
    updater(folder, "checking", "current", to=OLD, follow="releases")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.offers == 2
    assert brain.said == [("kitchen", "There's no release to update to yet; updating the Pi.")]
    assert update.outcome()["updating"] == ["pi"] and update.outcome()["no_release"] is True


def test_following_releases_on_the_newest_or_past_it_is_up_to_date_as_ever(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD, follow="releases", newest="1.0.1")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date.")]
    assert update.outcome()["no_release"] is False


def test_an_updater_from_before_releases_is_read_as_it_was(folder):
    # The update which brings this is run by the updater from before, which says nothing of
    # what is followed: no release is only said by an updater which looked for one.
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date.")]
    assert update.outcome()["no_release"] is False
    # And an outcome kept before this has no such note.
    (folder / "outcome.json").write_text(json.dumps({"state": "current", "at": now_iso(), "from": OLD, "to": OLD}))
    assert update.outcome()["no_release"] is False


def test_an_earlier_runs_status_isnt_taken_for_this_ones(folder):
    # brain.json from an earlier run says failed: this run waits for its own answer.
    write_status(folder, "failed", error="Old news", at="2026-11-01T10:00:00+00:00")
    brain = FakeBrain()
    update = make(brain, folder)
    taken = updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert taken.is_set()
    assert brain.said == [("kitchen", "Already up to date.")]


def test_ready_restarts_into_the_new_code_once_idle(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    taken = updater(folder, "checking", "ready")
    free = threading.Event()
    # Busy from the moment the updater has the request: ready, but no restart until it's
    # free, however long that takes.
    brain.busy = lambda: "something ringing" if taken.is_set() and not free.is_set() else None
    update.start("kitchen")
    assert wait_for(lambda: (folder / "brain.json").exists()
                    and json.loads((folder / "brain.json").read_text())["state"] == "ready")
    time.sleep(0.5)
    assert brain.restarts == 0 and brain.kept == 0
    free.set()
    assert wait_for(lambda: brain.restarts == 1)
    assert brain.kept == 1
    assert json.loads((folder / "asked.json").read_text())["satellite"] == "kitchen"
    # Still updating until the brain has gone, so a press meanwhile starts nothing.
    assert update.running
    assert update.start(None) == "I'm already updating."
    time.sleep(0.1)
    assert brain.restarts == 1 and brain.said == []


def test_a_failed_update_says_so_and_doesnt_restart(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "failed", error="Couldn't fetch the update from GitHub.", to="")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "The update didn't work, so I'm still on the old version. "
                                      "The settings page says why, under Updates.")]
    assert brain.restarts == 0
    outcome = update.outcome()
    assert outcome["state"] == "failed" and outcome["reason"] == "Couldn't fetch the update from GitHub."
    # "" is not knowing where it would have gone.
    assert outcome["from"] == OLD and outcome["to"] is None
    # Kept across a restart.
    assert make(brain, folder).outcome() == outcome


def test_needs_you_says_so(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    needs = [{"why": "The brain's code has local changes, so it wasn't updated.",
              "command": "cd /home/nova/Home-Assistant && git status"},
             {"why": "Another thing.", "command": "true"}]
    updater(folder, "checking", "needs_you", error=needs[0]["why"], needs_you=needs)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "The update needs you. The settings page says what to run, under Updates.")]
    outcome = update.outcome()
    assert outcome["state"] == "needs_you" and outcome["needs_you"] == needs
    assert outcome["reason"] == needs[0]["why"] and outcome["command"] == needs[0]["command"]
    assert brain.restarts == 0


def test_an_updater_which_never_answers_needs_installing(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "PICKED_UP_WITHIN", 0.2)
    brain = FakeBrain()
    update = make(brain, folder, project="/srv/nova")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "The update needs you. The settings page says what to run, under Updates.")]
    outcome = update.outcome()
    assert outcome["state"] == "needs_you"
    assert outcome["reason"] == "The brain's updater isn't installed yet." + ON_THE_BRAIN
    # Root's, without sudo, which a brain set up as root needn't have.
    assert outcome["command"] == "bash /srv/nova/update.sh"
    # Taken away, so it doesn't start an update the moment the updater is installed.
    assert not (folder / "request").exists()


def test_not_a_service_cant_restart_and_says_what_to_run(folder):
    brain = FakeBrain()
    brain.service = False
    update = make(brain, folder)
    updater(folder, "checking", "ready")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.restarts == 1
    assert brain.said == [("kitchen", "The update needs you. The settings page says what to run, under Updates.")]
    outcome = update.outcome()
    assert outcome["state"] == "needs_you"
    assert outcome["reason"] == "Nova isn't running as a service, so it can't restart itself." + ON_THE_BRAIN
    assert outcome["command"] == "systemctl restart nova-backend"
    assert not (folder / "asked.json").exists()


def test_a_second_start_while_updating_doesnt_start_another(folder):
    brain = FakeBrain()
    brain.busy = "an approval"
    update = make(brain, folder)
    assert update.start(None) == "Updating. I'll be back in a minute."
    assert update.start("kitchen") == "I'm already updating."
    starts = []
    for _ in range(5):
        threading.Thread(target=lambda: starts.append(update.start("kitchen"))).start()
    assert wait_for(lambda: len(starts) == 5)
    assert starts == ["I'm already updating."] * 5
    updater(folder, "checking", "current", to=OLD)
    brain.busy = None
    assert wait_for(lambda: not update.running)
    # One run, said where the first start asked (the page: nowhere).
    assert brain.offers == 1 and brain.said == [(None, "Already up to date.")]
    assert update.outcome()["message"] == "Already up to date." and update.outcome()["updating"] == []


@pytest.mark.parametrize("said, runs", [
    ("activating", True), ("active", True), ("deactivating", True), ("inactive", False), ("failed", False),
    ("unknown", None), ("", None), (OSError("no systemctl"), None), (subprocess.TimeoutExpired("systemctl", 5), None)])
def test_whether_the_updater_runs_is_asked_of_systemd(monkeypatch, said, runs):
    asked = []

    def run(command, **more):
        asked.append(command)
        if isinstance(said, Exception):
            raise said
        return SimpleNamespace(stdout=f"{said}\n", returncode=0 if said == "active" else 3)

    monkeypatch.setattr(brain_update_module.subprocess, "run", run)
    assert updater_runs() is runs
    assert asked == [["systemctl", "is-active", "nova-update.service"]]


def back_from(folder, needs=None, satellite="kitchen"):
    """Leaves what an update which restarted the brain leaves."""
    (folder / "previous").write_text(OLD + "\n")
    write_status(folder, "ready", **({"needs_you": needs} if needs else {}))
    (folder / "asked.json").write_text(json.dumps({"satellite": satellite, "at": time.time()}))


def test_back_on_the_new_code_says_im_updated_where_he_asked(folder):
    back_from(folder)
    brain = FakeBrain()
    update = make(brain, folder, version=NEW)
    update.after_start()
    outcome = update.outcome()
    assert outcome["state"] == "done" and outcome["from"] == OLD and outcome["to"] == NEW
    update.caught_up("bedroom")
    time.sleep(0.1)
    assert brain.said == []
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    update.caught_up("kitchen")
    time.sleep(0.1)
    assert brain.said == [("kitchen", "I'm updated.")]
    # Kept, marked said, until the new code has run its minute - see below.
    assert json.loads((folder / "asked.json").read_text())["said"] is True


def test_back_with_something_needing_him_says_so_too(folder):
    back_from(folder, needs=[{"why": "The update changes the system's own service files.",
                              "command": "bash /home/nova/Home-Assistant/update.sh --no-pull"}])
    brain = FakeBrain()
    update = make(brain, folder, version=NEW)
    update.after_start()
    assert update.outcome()["command"] == "bash /home/nova/Home-Assistant/update.sh --no-pull"
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    assert brain.said == [("kitchen", "I'm updated. One thing needs you on the settings page, under Updates.")]


def test_a_brain_taken_back_shows_it_failed(folder):
    # The take-back moved the code back and noted it; previous is left, as if its removal failed.
    back_from(folder)
    (folder / "taken_back").write_text(OLD + "\n")
    brain = FakeBrain()
    update = make(brain, folder, version=OLD)
    update.after_start()
    outcome = update.outcome()
    assert outcome["state"] == "failed"
    assert outcome["reason"] == "The new code didn't start, so it was taken back."
    assert not (folder / "taken_back").exists() and not (folder / "previous").exists()
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    assert brain.said == [("kitchen", "The update didn't work, so I'm still on the old version. "
                                      "The settings page says why, under Updates.")]


def test_back_on_the_previous_code_is_taken_for_taken_back(folder):
    # The take-back moved the code back, but its note never came.
    back_from(folder)
    update = make(FakeBrain(), folder, version=OLD)
    update.after_start()
    assert update.outcome()["state"] == "failed"
    assert update.outcome()["reason"] == "The new code didn't start, so it was taken back."
    assert not (folder / "previous").exists()


def test_an_update_killed_after_it_moved_the_code_says_it_may_not_be_finished(folder, monkeypatch):
    # A power cut or a kill while the packages went in: the new code runs, and the page said
    # "Nova is updated." and, at the next press, "Already up to date."
    (folder / "previous").write_text(OLD + "\n")
    write_status(folder, "checking", to="")
    brain = FakeBrain()
    update = make(brain, folder, version=NEW)
    update.after_start()
    outcome = update.outcome()
    note = {"why": "The update was stopped part way, so it may not be finished. Run this on the brain, as root.",
            "command": "bash /home/nova/Home-Assistant/update.sh --no-pull"}
    assert outcome["state"] == "done" and outcome["needs_you"] == [note]
    assert outcome["message"] == "Nova is updated. One thing needs you on the settings page, under Updates."
    # A press with nothing newer keeps the note.
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.2)
    update.after_start()
    updater(folder, "checking", "current", to=NEW)
    update.start(None)
    assert wait_for(lambda: update.outcome()["state"] == "current")
    assert update.outcome()["needs_you"] == [note]
    assert update.outcome()["message"] == ("Already up to date. "
                                           "One thing needs you on the settings page, under Updates.")
    assert wait_for(lambda: not update.running)
    # And it goes once root has run it, which restarts the brain.
    (folder / "previous").unlink(missing_ok=True)
    (folder / "rooted").write_text(NEW + " units\n")
    again = make(FakeBrain(), folder, version=NEW)
    again.after_start()
    assert again.outcome()["needs_you"] == []
    assert again.outcome()["message"] == "Already up to date."


def test_an_update_stopped_before_it_moved_the_code_isnt_taken_for_a_take_back(folder):
    # The updater notes where to go back to before it moves the code, so a power cut or a kill
    # in between leaves previous naming the commit the brain runs, with nothing taken back.
    (folder / "previous").write_text(OLD + "\n")
    write_status(folder, "checking", to="")
    brain = FakeBrain()
    update = make(brain, folder, version=OLD)
    update.after_start()
    outcome = update.outcome()
    assert outcome["state"] == "failed"
    assert outcome["reason"] == "The brain's updater was stopped part way, so Nova is still on the code it had."
    assert not (folder / "previous").exists()
    update.caught_up("kitchen")
    time.sleep(0.1)
    assert brain.said == []


def test_a_stale_note_of_where_to_go_back_to_is_removed_without_a_word(folder):
    # Left by a run that died, and found after a later run said the brain was current.
    (folder / "previous").write_text(OLD + "\n")
    write_status(folder, "current", to=OLD)
    update = make(FakeBrain(), folder, version=OLD)
    update.after_start()
    assert update.outcome()["state"] is None
    assert not (folder / "previous").exists()


def test_a_failure_the_brain_kept_for_a_run_that_died_is_left_as_it_was(folder):
    # The brain heard the updater start and kept that it never finished; a restart later says no more.
    (folder / "previous").write_text(OLD + "\n")
    write_status(folder, "checking", to="")
    update = make(FakeBrain(), folder, version=OLD)
    update._keep("failed", "The brain's updater didn't finish within 30 minutes.")
    update.after_start()
    assert update.outcome()["reason"] == "The brain's updater didn't finish within 30 minutes."
    assert not (folder / "previous").exists()


def test_a_taken_back_outcome_reads_from_the_new_code_to_the_version_it_went_back_to(folder, caplog):
    back_from(folder)
    (folder / "taken_back").write_text(OLD + "\n")
    update = make(FakeBrain(), folder, version=OLD)
    with caplog.at_level("WARNING"):
        update.after_start()
    outcome = update.outcome()
    assert (outcome["from"], outcome["to"]) == (NEW, OLD)
    assert f"({NEW[:7]} to {OLD[:7]})" in caplog.text


def test_a_restart_in_the_first_minute_doesnt_report_the_same_update_again(folder, caplog, monkeypatch):
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.3)
    back_from(folder)
    first = make(FakeBrain(), folder, version=NEW)
    with caplog.at_level("INFO"):
        first.after_start()
    kept = first.outcome()
    assert kept["state"] == "done"
    # Stopped and started again, with previous still there.
    (folder / "asked.json").write_text(json.dumps({"satellite": "kitchen", "at": time.time(), "said": True}))
    time.sleep(1.1)
    (folder / "previous").write_text(OLD + "\n")
    caplog.clear()
    brain = FakeBrain()
    second = make(brain, folder, version=NEW)
    with caplog.at_level("INFO"):
        second.after_start()
    assert second.outcome() == kept
    assert "The brain's update" not in caplog.text
    second.caught_up("kitchen")
    time.sleep(0.1)
    assert brain.said == []


def test_a_repeated_start_still_removes_previous_after_the_minute(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.3)
    back_from(folder)
    make(FakeBrain(), folder, version=NEW).after_start()
    (folder / "previous").write_text(OLD + "\n")
    make(FakeBrain(), folder, version=NEW).after_start()
    assert wait_for(lambda: not (folder / "previous").exists())


def test_an_im_updated_never_said_is_still_said_once_after_a_quick_restart(folder):
    # The first start queued it, but the brain restarted before the satellite caught up.
    back_from(folder)
    make(FakeBrain(), folder, version=NEW).after_start()
    assert json.loads((folder / "asked.json").read_text()).get("said") is not True
    (folder / "previous").write_text(OLD + "\n")
    brain = FakeBrain()
    second = make(brain, folder, version=NEW)
    second.after_start()
    second.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    second.caught_up("kitchen")
    time.sleep(0.1)
    assert brain.said == [("kitchen", "I'm updated.")]


def test_a_note_for_root_is_matched_by_its_script_not_a_substring(folder):
    odd = {"why": "Look at the old file.", "command": "cat /home/nova/old/update.sh.bak"}
    back_from(folder, needs=[odd])
    (folder / "rooted").write_text(f"{NEW} units\n")
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["needs_you"] == [odd]


UNITS = {"why": "The update changes the system's own service files.",
         "command": "bash /home/nova/Home-Assistant/update.sh --no-pull"}
PACKAGES = {"why": "The update needs system packages installed.", "command": "bash /home/nova/Home-Assistant/setup.sh"}


# What the updater leaves when its take-back was refused: the clone still on the new code, and
# previous kept, so the take-back unit can still go back if the new code won't start.
NOT_TAKEN_BACK = {"why": "The new code couldn't be taken back. Run this on the brain, as root.",
                  "command": f"runuser -u nova -- git -C /home/nova/Home-Assistant reset --keep {OLD}"}


def refused_take_back(folder, needs):
    (folder / "previous").write_text(OLD + "\n")
    write_status(folder, "needs_you", error=NOT_TAKEN_BACK["why"], needs_you=needs)


def test_new_code_which_holds_after_a_refused_take_back_drops_the_reset_note(folder, monkeypatch):
    # The reset it named would now move a brain which works back to the code before.
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.2)
    refused_take_back(folder, [NOT_TAKEN_BACK])
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert wait_for(lambda: not (folder / "previous").exists())
    outcome = update.outcome()
    assert outcome["state"] == "done" and outcome["message"] == "Nova is updated."
    assert outcome["needs_you"] == [] and outcome["reason"] is None and outcome["command"] is None


def test_other_notes_stay_when_the_reset_note_goes(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.2)
    refused_take_back(folder, [NOT_TAKEN_BACK, UNITS])
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert wait_for(lambda: not (folder / "previous").exists())
    outcome = update.outcome()
    assert outcome["state"] == "done" and outcome["needs_you"] == [UNITS]
    assert outcome["reason"] == UNITS["why"] and outcome["command"] == UNITS["command"]
    assert outcome["message"] == "Nova is updated. One thing needs you on the settings page, under Updates."


def test_the_reset_note_stays_until_the_new_code_has_held(folder, monkeypatch):
    # Until then the take-back unit may still move it back, and the note is still true.
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 30)
    refused_take_back(folder, [NOT_TAKEN_BACK])
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["needs_you"] == [NOT_TAKEN_BACK]


def test_a_reset_note_about_code_she_doesnt_run_isnt_kept(folder):
    # He has gone further back by hand than to where the update came from, and what the note names is newer than that.
    refused_take_back(folder, [NOT_TAKEN_BACK, UNITS])
    update = make(FakeBrain(), folder, version="c" * 40)
    update.after_start()
    assert update.outcome()["needs_you"] == [UNITS]


def test_root_having_done_the_work_clears_its_note_after_the_restart(folder):
    back_from(folder, needs=[UNITS, PACKAGES])
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["command"] == UNITS["command"]
    # Root runs update.sh, which notes (as the service user) that it installed the units, then Nova restarts.
    (folder / "rooted").write_text(f"{NEW} units\n")
    again = make(FakeBrain(), folder, version=NEW)
    again.after_start()
    outcome = again.outcome()
    assert outcome["state"] == "done" and outcome["needs_you"] == [PACKAGES]
    assert outcome["command"] == PACKAGES["command"]


def test_a_note_kept_in_the_words_from_before_is_still_cleared_once_root_has_done_it(folder):
    # A brain updated across the change from "sudo bash ..." still holds notes written that way.
    old_units = dict(UNITS, command="sudo " + UNITS["command"])
    old_packages = dict(PACKAGES, command="sudo " + PACKAGES["command"])
    back_from(folder, needs=[old_units, old_packages])
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    (folder / "rooted").write_text(f"{NEW} units\n{NEW} packages\n")
    again = make(FakeBrain(), folder, version=NEW)
    again.after_start()
    assert again.outcome()["needs_you"] == []


def test_a_note_in_todays_words_is_cleared_once_root_has_done_it(folder):
    back_from(folder, needs=[UNITS, PACKAGES])
    (folder / "rooted").write_text(f"{NEW} packages\n")
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["needs_you"] == [UNITS]


def test_a_note_of_root_work_for_another_commit_clears_nothing(folder):
    back_from(folder, needs=[UNITS])
    (folder / "rooted").write_text(f"{OLD} units\n")
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["needs_you"] == [UNITS]


def test_root_work_noted_after_an_ordinary_restart_still_clears_the_kept_note(folder):
    # previous went after the first minute, so the restart root's run caused is an "ordinary" start.
    back_from(folder, needs=[UNITS])
    make(FakeBrain(), folder, version=NEW).after_start()
    (folder / "previous").unlink()
    (folder / "rooted").write_text(f"{NEW} units\n")
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    outcome = update.outcome()
    assert outcome["state"] == "done" and outcome["needs_you"] == [] and outcome["command"] is None


def test_the_marker_stays_for_the_first_minute(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.5)
    back_from(folder)
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    time.sleep(0.2)
    assert (folder / "previous").exists()
    assert wait_for(lambda: not (folder / "previous").exists())


def test_an_ordinary_start_says_nothing(folder):
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["state"] is None
    brain = update.brain
    update.caught_up("kitchen")
    time.sleep(0.1)
    assert brain.said == []


def test_a_broken_outcome_reads_as_nothing(folder):
    (folder / "outcome.json").write_text("{not json")
    update = make(FakeBrain(), folder)
    assert update.outcome() == {"state": None, "at": None, "from": None, "to": None, "reason": None,
                                "command": None, "message": None, "updating": None, "needs_you": [],
                                "no_release": False}
    (folder / "outcome.json").write_text("[1, 2]")
    assert update.outcome()["state"] is None


# Round 1 of the review.

def test_a_busy_reason_which_keeps_failing_is_logged_once(folder, caplog):
    brain = FakeBrain()
    fails = [0]

    def busy():
        if fails[0] < 6:
            fails[0] += 1
            raise RuntimeError("no clock")
        return None

    brain.busy = busy
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    with caplog.at_level("INFO"):
        update.start("kitchen")
        assert wait_for(lambda: not update.running)
    assert sum("Couldn't tell whether Nova is busy" in record.getMessage() for record in caplog.records) == 1
    assert brain.said == [("kitchen", "Already up to date.")]


def test_a_wait_whose_reason_flips_is_logged_once_and_again_when_it_ends(folder, caplog):
    brain = FakeBrain()
    looks = [0]

    def busy():
        looks[0] += 1
        if looks[0] > 6:
            return None
        return "something ringing" if looks[0] % 2 else "talking at home-assistant"

    brain.busy = busy
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    with caplog.at_level("INFO"):
        update.start("kitchen")
        assert wait_for(lambda: not update.running)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("The brain's update is waiting")
             or r.getMessage().startswith("The brain's update waited")]
    assert len(lines) == 2
    assert "waiting for something ringing" in lines[0]
    assert "waited" in lines[1]


def test_a_wait_which_gives_up_says_so(folder, caplog, monkeypatch):
    brain = FakeBrain()
    brain.busy = lambda: "something ringing"
    monkeypatch.setattr(brain_update_module, "MINUTE", 0.05)
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    with caplog.at_level("INFO"):
        update.start("kitchen")
        assert wait_for(lambda: not update.running)
    assert any("gave up after" in r.getMessage() for r in caplog.records)


def test_it_says_what_it_waits_for_while_it_waits_and_clears_it_after(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    free = threading.Event()
    brain.busy = lambda: None if free.is_set() else "talking at home-assistant"
    assert update.waiting is None
    update.start("kitchen")
    assert wait_for(lambda: update.waiting is not None)
    assert update.waiting == {"what": "talking", "satellite": "home-assistant"}
    brain.busy = lambda: "a conversation" if not free.is_set() else None
    assert wait_for(lambda: update.waiting == {"what": "a conversation", "satellite": None})
    free.set()
    assert wait_for(lambda: not update.running)
    assert update.waiting is None


def test_it_says_what_it_waits_for_after_ready_too(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "ready")
    seen = threading.Event()
    free = threading.Event()
    brain.busy = lambda: None if free.is_set() or not seen.is_set() else "something ringing"
    update.start("kitchen")
    assert wait_for(lambda: update.running and brain.looked >= 2)
    seen.set()
    assert wait_for(lambda: update.waiting == {"what": "something ringing", "satellite": None})
    free.set()
    assert wait_for(lambda: brain.restarts == 1)
    assert update.waiting is None


def test_new_code_waiting_too_long_to_restart_needs_him_but_still_waits(folder):
    brain = FakeBrain()
    update = make(brain, folder, minutes=1)
    taken = updater(folder, "checking", "ready")
    free = threading.Event()
    brain.busy = lambda: "talking at kitchen" if taken.is_set() and not free.is_set() else None
    update.start("kitchen")
    assert wait_for(lambda: update.outcome()["state"] == "needs_you")
    outcome = update.outcome()
    assert outcome["reason"] == ("The new code is in place, but Nova hasn't been free for 1 minute to restart "
                                 "into it." + ON_THE_BRAIN)
    assert outcome["command"] == "systemctl restart nova-backend"
    # Still waiting, not given up.
    assert update.running and brain.restarts == 0
    free.set()
    assert wait_for(lambda: brain.restarts == 1)
    # Replaced once back on the new code.
    back = make(FakeBrain(), folder, version=NEW)
    (folder / "previous").write_text(OLD + "\n")
    back.after_start()
    assert back.outcome()["state"] == "done"


def test_im_updated_isnt_said_again_and_a_later_take_back_still_says_it_failed(folder):
    back_from(folder)
    brain = FakeBrain()
    update = make(brain, folder, version=NEW)
    update.after_start()
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    # Kept, marked said, until the new code has run its minute.
    assert json.loads((folder / "asked.json").read_text())["said"] is True
    # The new code crashed and started again within the minute: nothing said twice.
    again = FakeBrain()
    update = make(again, folder, version=NEW)
    update.after_start()
    update.caught_up("kitchen")
    time.sleep(0.1)
    assert again.said == []
    # Then the take-back: the failure is said where he asked, though "I'm updated." was.
    (folder / "taken_back").write_text(OLD + "\n")
    os.remove(folder / "previous")
    last = FakeBrain()
    update = make(last, folder, version=OLD)
    update.after_start()
    update.caught_up("kitchen")
    assert wait_for(lambda: last.said)
    assert last.said == [("kitchen", "The update didn't work, so I'm still on the old version. "
                                     "The settings page says why, under Updates.")]


def test_asked_goes_with_previous_after_the_first_minute(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.5)
    back_from(folder)
    brain = FakeBrain()
    update = make(brain, folder, version=NEW)
    update.after_start()
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    assert (folder / "asked.json").exists()
    assert wait_for(lambda: not (folder / "previous").exists())
    assert wait_for(lambda: not (folder / "asked.json").exists())


def test_a_stale_taken_back_doesnt_keep_previous_for_ever(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "STARTED_AFTER", 0.3)
    back_from(folder)
    (folder / "taken_back").write_text("c" * 40 + "\n")
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["state"] == "done"
    assert not (folder / "taken_back").exists()
    assert wait_for(lambda: not (folder / "previous").exists())


def test_an_updater_which_stops_without_a_word_failed(folder, monkeypatch):
    monkeypatch.setattr(brain_update_module, "UNHEARD_AFTER", 0.3)
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    outcome = update.outcome()
    assert outcome["state"] == "failed"
    assert outcome["reason"] == "The brain's updater stopped without saying how it went." + ON_THE_BRAIN
    assert outcome["command"] == "journalctl -u nova-update"
    assert brain.said == [("kitchen", "The update didn't work, so I'm still on the old version. "
                                      "The settings page says why, under Updates.")]


def test_a_status_written_with_an_earlier_clock_is_still_heard(folder):
    # The last run's brain.json says a later time than now (the clock was put back): the
    # new file is this run's answer all the same.
    write_status(folder, "failed", error="Old news", at=now_iso(later=3600))
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date.")]


def test_a_restart_which_breaks_says_the_new_code_waits_for_the_next(folder):
    brain = FakeBrain()

    def broken():
        raise RuntimeError("no timer")

    brain.restart_for_update = broken
    update = make(brain, folder)
    updater(folder, "checking", "ready")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    outcome = update.outcome()
    assert outcome["state"] == "needs_you"
    assert outcome["reason"] == "The new code is in place, and will start the next time Nova restarts." + ON_THE_BRAIN
    assert outcome["command"] == "systemctl restart nova-backend"
    assert brain.said == [("kitchen", "The update needs you. The settings page says what to run, under Updates.")]
    assert not (folder / "asked.json").exists()


def test_a_restart_which_breaks_plays_the_kept_music_on(folder):
    brain = FakeBrain()

    def broken():
        raise RuntimeError("no timer")

    brain.restart_for_update = broken
    update = make(brain, folder)
    updater(folder, "checking", "ready")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.kept == 1 and brain.resumed == 1


def test_a_brain_which_isnt_a_service_plays_its_kept_music_on(folder):
    brain = FakeBrain()
    brain.service = False
    update = make(brain, folder)
    updater(folder, "checking", "ready")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.kept == 1 and brain.resumed == 1


def test_a_restarting_brain_leaves_its_kept_music_for_after(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "ready")
    update.start("kitchen")
    assert wait_for(lambda: brain.restarts == 1)
    time.sleep(0.1)
    assert brain.kept == 1 and brain.resumed == 0


# What the settings page is told of how it ended - the sentence Nova would say.

def test_the_outcome_carries_the_sentence_nova_would_say(folder):
    brain = FakeBrain()
    update = make(brain, folder)
    updater(folder, "checking", "current", to=OLD)
    update.start(None)
    assert wait_for(lambda: not update.running)
    assert update.outcome()["message"] == "Already up to date."
    brain.behind = ["pi", "pc"]
    updater(folder, "checking", "current", to=OLD)
    update.start(None)
    assert wait_for(lambda: not update.running)
    assert update.outcome()["message"] == "Already up to date; updating the Pi and the PC."
    updater(folder, "checking", "failed", error="Couldn't fetch.", to="")
    update.start(None)
    assert wait_for(lambda: not update.running)
    assert update.outcome()["message"] == ("The update didn't work, so I'm still on the old version. "
                                           "The settings page says why, under Updates.")
    updater(folder, "checking", "needs_you", error="Missing", to=NEW,
            needs_you=[{"why": "Missing", "command": "pip install x"}])
    update.start(None)
    assert wait_for(lambda: not update.running)
    assert update.outcome()["message"] == "The update needs you. The settings page says what to run, under Updates."


def test_a_busy_outcome_carries_its_sentence(folder):
    brain = FakeBrain()
    brain.busy = "a conversation"
    update = make(brain, folder, minutes=1)
    update.start(None)
    assert wait_for(lambda: not update.running)
    assert update.outcome()["message"] == "I couldn't update, as I was busy for 1 minute. Ask again when I'm free."


def test_a_done_outcome_says_nova_is_updated(folder):
    back_from(folder)
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["message"] == "Nova is updated."
    # A different update, not the same one again.
    (folder / "outcome.json").unlink()
    back_from(folder, needs=[{"why": "New unit", "command": "sudo systemctl enable y"}])
    update = make(FakeBrain(), folder, version=NEW)
    update.after_start()
    assert update.outcome()["message"] == "Nova is updated. One thing needs you on the settings page, under Updates."


NEW_APP = " There's a new app for your phone: it's under Updates."


def test_already_current_says_a_phone_has_a_new_app_to_install(folder):
    # "Already up to date." alone would be untrue of the phone, which only he can bring up to date.
    brain = FakeBrain()
    update = make(brain, folder, phone_behind=lambda: True)
    updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date." + NEW_APP)]
    assert update.outcome()["message"] == "Already up to date." + NEW_APP
    brain.behind, brain.said = ["pi"], []
    updater(folder, "checking", "current", to=OLD)
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert brain.said == [("kitchen", "Already up to date; updating the Pi." + NEW_APP)]


def test_back_on_the_new_code_says_a_phone_has_a_new_app_to_install(folder):
    back_from(folder)
    brain = FakeBrain()
    update = make(brain, folder, version=NEW, phone_behind=lambda: True)
    update.after_start()
    assert update.outcome()["message"] == "Nova is updated." + NEW_APP
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    assert brain.said == [("kitchen", "I'm updated." + NEW_APP)]


def test_a_phones_new_app_is_still_said_when_im_updated_was_owed(folder):
    back_from(folder)
    make(FakeBrain(), folder, version=NEW, phone_behind=lambda: True).after_start()
    (folder / "previous").write_text(OLD + "\n")
    brain = FakeBrain()
    second = make(brain, folder, version=NEW, phone_behind=lambda: True)
    second.after_start()
    second.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    assert brain.said == [("kitchen", "I'm updated." + NEW_APP)]


def test_the_new_app_comes_after_what_needs_him(folder):
    back_from(folder, needs=[{"why": "New unit", "command": "sudo systemctl enable y"}])
    update = make(FakeBrain(), folder, version=NEW, phone_behind=lambda: True)
    update.after_start()
    assert update.outcome()["message"] == ("Nova is updated. One thing needs you on the settings page, under Updates."
                                           + NEW_APP)


def test_an_update_which_failed_says_nothing_of_a_phones_app(folder):
    brain = FakeBrain()
    update = make(brain, folder, phone_behind=lambda: True)
    updater(folder, "checking", "failed", reason="No network")
    update.start("kitchen")
    assert wait_for(lambda: not update.running)
    assert len(brain.said) == 1 and "phone" not in brain.said[0][1]


def test_a_phone_which_cant_be_looked_up_never_spoils_an_update(folder, caplog):
    def broken():
        raise OSError("no passwords file")

    back_from(folder)
    brain = FakeBrain()
    update = make(brain, folder, version=NEW, phone_behind=broken)
    update.after_start()
    update.caught_up("kitchen")
    assert wait_for(lambda: brain.said)
    assert brain.said == [("kitchen", "I'm updated.")]
    assert "no passwords file" in caplog.text


def test_an_old_outcome_without_a_message_still_reads(folder):
    (folder / "outcome.json").write_text('{"state": "done", "at": "2026-11-26T09:30:00+00:00", "needs_you": []}')
    outcome = make(FakeBrain(), folder).outcome()
    assert outcome["state"] == "done" and outcome["message"] is None
