"""
Plans Test
The writer thread which keeps a plan note up to date and saves it to the vault, against a
fake vault and a fake write-up, with real temp folders and the clock moved by hand.
"""

import logging
import os
import threading
import time
from datetime import date, datetime

import pytest

from voice_assistant import plan_notes
from voice_assistant import plans as plans_module
from voice_assistant.plans import NOT_WRITTEN, RETRY_EVERY, Plans

# How long any test waits on the writer thread before it counts as stuck.
WAIT = 5


class FakeVault:
    """The members of Vault that Plans uses, with results set by the test."""

    def __init__(self, root):
        self.folder = os.path.join(root, "vault")
        self.plans_folder = os.path.join(self.folder, "plans")
        os.makedirs(self.plans_folder)
        self.set_up_flag = True
        # Whether the writer thread sees it set up, for putting off its recovery.
        self.writer_sees_set_up = True
        self.last_error = ""
        self.last_ok = None
        self.last_name = ""
        self.clone_ok = True
        self.pull_ok = True
        self.save_ok = True
        self.leftover_names = []
        self.ahead_list = []
        self.push_ok = True
        # Set to block save until released.
        self.save_gate = None
        self.save_entered = threading.Event()
        self.calls = []
        self.threads = set()

    @property
    def set_up(self):
        if threading.current_thread().name == "plans" and not self.writer_sees_set_up:
            return False
        return self.set_up_flag

    @set_up.setter
    def set_up(self, value):
        self.set_up_flag = value

    def _note(self, *call):
        self.calls.append(call)
        self.threads.add(threading.current_thread().name)

    def ensure_clone(self):
        self._note("ensure_clone")
        if not self.clone_ok:
            self.last_error = "couldn't reach GitHub"
        return self.clone_ok

    def pull(self):
        self._note("pull")
        if not self.pull_ok:
            self.last_error = "couldn't reach GitHub"
        return self.pull_ok

    def save(self, name, message):
        self._note("save", name, message)
        self.last_name = name
        self.save_entered.set()
        if self.save_gate is not None:
            assert self.save_gate.wait(WAIT)
        if not self.save_ok:
            self.last_error = "couldn't reach GitHub"
            return False
        self.last_ok = datetime(2026, 11, 28, 15, 0)
        return True

    def leftovers(self):
        self._note("leftovers")
        return list(self.leftover_names)

    def ahead_names(self):
        self._note("ahead_names")
        return list(self.ahead_list)

    def push(self):
        self._note("push")
        if not self.push_ok:
            self.last_error = "couldn't reach GitHub"
            return False
        self.last_ok = datetime(2026, 11, 28, 15, 0)
        return True

    def saves(self):
        return [call for call in self.calls if call[0] == "save"]


class FakeWriteUp:
    """Stands in for plan_writing.write_up: titles in turn, and a gate to hold it."""

    def __init__(self, titles=("Garage shelving",)):
        self.titles = list(titles)
        self.calls = []
        self.gate = threading.Event()
        self.gate.set()
        self.entered = threading.Event()
        self.fail_on = set()
        self.raise_on = set()

    def __call__(self, exchanges, previous):
        self.calls.append((list(exchanges), previous))
        self.entered.set()
        assert self.gate.wait(WAIT)
        number = len(self.calls)
        if number in self.raise_on:
            raise RuntimeError("boom")
        if number in self.fail_on:
            return None
        title = self.titles[min(number, len(self.titles)) - 1]
        return title, f"## Goal\nStep {number}."


def turns(count, start=0, first_minute=5):
    """Exchanges as OpenConversation keeps them, a minute apart from 14:05."""
    return [{"user": f"Point {n}", "assistant": f"Noted {n}",
             "at": f"2026-11-28T14:{first_minute + n:02d}:00", "model": "a-model"}
            for n in range(start, start + count)]


@pytest.fixture
def rig(tmp_path):
    vault = FakeVault(str(tmp_path))
    waiting = str(tmp_path / "vault-waiting")
    write_up = FakeWriteUp()
    told = []
    config = {"enabled": True}
    clock = [1000.0]
    plans = Plans(vault, waiting, write_up, lambda: config, told.append,
                  now=lambda: datetime(2026, 11, 28, 14, 0), clock=lambda: clock[0])

    class Rig:
        pass

    r = Rig()
    r.vault, r.waiting, r.write_up, r.told, r.config, r.plans = \
        vault, waiting, write_up, told, config, plans

    def later(seconds=RETRY_EVERY):
        clock[0] += seconds
        assert plans.wait_idle(WAIT)

    r.later = later
    yield r
    write_up.gate.set()
    if vault.save_gate is not None:
        vault.save_gate.set()
    plans.stop()


def started(rig):
    rig.plans.start()
    assert rig.plans.wait_idle(WAIT)
    rig.vault.calls.clear()
    return rig.plans


def read(folder, name):
    with open(os.path.join(folder, name)) as f:
        return f.read()


def test_mark_then_turn_writes_file(rig):
    plans = started(rig)
    assert plans.mark("kitchen", 1) == "started"
    plans.answered(turns(2), 1)
    assert plans.wait_idle(WAIT)
    name = "2026-11-28-garage-shelving.md"
    assert os.listdir(rig.vault.plans_folder) == [name]
    expected = plan_notes.render("Garage shelving", "## Goal\nStep 1.", date(2026, 11, 28),
                                 datetime(2026, 11, 28, 14, 5), datetime(2026, 11, 28, 14, 6))
    assert read(rig.vault.plans_folder, name) == expected
    assert rig.write_up.calls == [(turns(2), None)]
    # Pulled before the name was chosen, so it is checked against what he has.
    assert rig.vault.calls[:2] == [("ensure_clone",), ("pull",)]
    assert rig.vault.saves() == []


def test_writing_is_only_a_marked_conversation_until_it_ends(rig):
    # So Claude isn't offered the write-up of one being written already - see ActionExecutor.tool_schemas.
    plans = started(rig)
    assert not plans.writing(1)
    plans.mark("kitchen", 1)
    assert plans.writing(1) and not plans.writing(2)
    plans.ended(turns(1), 1)
    assert not plans.writing(1)


def test_no_mark_writes_nothing_and_end_does_nothing(rig):
    plans = started(rig)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert rig.write_up.calls == []
    assert rig.vault.calls == []
    assert os.listdir(rig.vault.plans_folder) == []
    assert rig.told == []


def test_rewrites_collapse_to_newest(rig):
    plans = started(rig)
    rig.write_up.gate.clear()
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert rig.write_up.entered.wait(WAIT)
    plans.answered(turns(2), 1)
    plans.answered(turns(3), 1)
    # An older snapshot arriving late is not newer than what's waiting.
    plans.answered(turns(2), 1)
    rig.write_up.gate.set()
    assert plans.wait_idle(WAIT)
    assert len(rig.write_up.calls) == 2
    assert rig.write_up.calls[1][0] == turns(3)
    first = plan_notes.render("Garage shelving", "## Goal\nStep 1.", date(2026, 11, 28),
                              datetime(2026, 11, 28, 14, 5), datetime(2026, 11, 28, 14, 5))
    assert rig.write_up.calls[1][1] == first


def test_name_fixed_at_first_write(rig):
    rig.write_up.titles = ["Garage shelving", "Garage shelving and a bike rack"]
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    plans.answered(turns(2), 1)
    assert plans.wait_idle(WAIT)
    assert os.listdir(rig.vault.plans_folder) == ["2026-11-28-garage-shelving.md"]
    text = read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")
    assert "# Garage shelving and a bike rack\n" in text
    assert "Step 2." in text


def test_a_plan_is_saved_under_what_it_turned_out_to_be(rig):
    # First written from only "I want to make a plan", a plan for a toothbrush was saved as "new-plan" on 25 Dec.
    rig.write_up.titles = ["New plan", "Electric toothbrush"]
    taken = "2026-11-28-electric-toothbrush.md"
    plans = started(rig)
    with open(os.path.join(rig.vault.plans_folder, taken), "w") as f:
        f.write("Another of the same day")
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    plans.answered(turns(2), 1)
    assert plans.wait_idle(WAIT)
    # Not while it's being written, as it may be open on the page.
    assert sorted(os.listdir(rig.vault.plans_folder)) == [taken, "2026-11-28-new-plan.md"]
    plans.ended(turns(2), 1)
    assert plans.wait_idle(WAIT)
    name = "2026-11-28-electric-toothbrush-2.md"
    assert sorted(os.listdir(rig.vault.plans_folder)) == [name, taken]
    assert rig.vault.saves() == [("save", name, "Add plan: Electric toothbrush")]


def test_a_plan_which_cant_be_renamed_is_saved_as_it_is(rig, monkeypatch):
    rig.write_up.titles = ["New plan", "Electric toothbrush"]
    plans = started(rig)
    plans.mark("kitchen", 1)
    for count in (1, 2):
        plans.answered(turns(count), 1)
        assert plans.wait_idle(WAIT)

    def refuse(*paths):
        raise PermissionError("no")

    monkeypatch.setattr(plans_module.os, "replace", refuse)
    plans.ended(turns(2), 1)
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves() == [("save", "2026-11-28-new-plan.md", "Add plan: Electric toothbrush")]


def test_failed_rewrite_keeps_last_note(rig):
    rig.write_up.fail_on = {2}
    rig.write_up.raise_on = {3}
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    first = read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")
    plans.answered(turns(2), 1)
    assert plans.wait_idle(WAIT)
    plans.answered(turns(3), 1)
    assert plans.wait_idle(WAIT)
    assert read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md") == first
    # The thread lived through the error, and the next try starts from the last good note.
    plans.answered(turns(4), 1)
    assert plans.wait_idle(WAIT)
    assert rig.write_up.calls[1][1] == first and rig.write_up.calls[3][1] == first
    assert "Step 4." in read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")


def test_end_saves_once_with_message(rig):
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(2), 1)
    assert plans.wait_idle(WAIT)
    plans.ended(turns(2), 1)
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves() == [("save", "2026-11-28-garage-shelving.md",
                                  "Add plan: Garage shelving")]
    # The end brought nothing new, so the note already written is the last one.
    assert len(rig.write_up.calls) == 1
    rig.later()
    assert len(rig.vault.saves()) == 1
    assert rig.told == []
    assert rig.vault.threads == {"plans"}


def test_end_rewrites_when_the_last_turn_is_new(rig):
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    plans.ended(turns(2), 1)
    assert plans.wait_idle(WAIT)
    assert len(rig.write_up.calls) == 2 and rig.write_up.calls[1][0] == turns(2)
    calls = [call[0] for call in rig.vault.calls]
    assert calls[-1] == "save"
    assert "Step 2." in read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")


def test_push_fails_then_lands_tells_twice(rig):
    rig.vault.save_ok = False
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "couldn't reach GitHub. Nova will keep trying."]
    assert plans.status()["waiting"] == ["2026-11-28-garage-shelving.md"]
    for _ in range(3):
        rig.later()
    assert len(rig.vault.saves()) == 4
    assert len(rig.told) == 1
    rig.vault.save_ok = True
    rig.later()
    assert rig.told[1:] == ["Plan 'Garage shelving' is in the vault now."]
    rig.later()
    assert len(rig.vault.saves()) == 5
    assert len(rig.told) == 2
    assert plans.status()["waiting"] == []


def test_retry_uses_the_name_save_moved_it_to(rig):
    rig.vault.save_ok = False
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    original = rig.vault.save

    def renaming(name, message):
        result = original(name, message)
        moved = "2026-11-28-garage-shelving-2.md"
        os.replace(os.path.join(rig.vault.plans_folder, name),
                   os.path.join(rig.vault.plans_folder, moved))
        rig.vault.last_name = moved
        return result

    rig.vault.save = renaming
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    rig.later()
    assert rig.vault.saves()[-1][1] == "2026-11-28-garage-shelving-2.md"


def test_not_reachable_goes_to_waiting_then_moves_in(rig):
    rig.vault.clone_ok = False
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    name = "2026-11-28-garage-shelving.md"
    assert os.listdir(rig.waiting) == [name]
    assert os.listdir(rig.vault.plans_folder) == []
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves() == []
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "couldn't reach GitHub. Nova will keep trying."]
    assert plans.status()["waiting"] == [name]
    assert [entry.name for entry in plans.latest(5)] == [name]
    # Meanwhile he wrote a plan of the same name on his side.
    with open(os.path.join(rig.vault.plans_folder, name), "w") as f:
        f.write("# His own\n")
    rig.vault.clone_ok = True
    rig.later()
    moved = "2026-11-28-garage-shelving-2.md"
    assert os.listdir(rig.waiting) == []
    assert "Step 1." in read(rig.vault.plans_folder, moved)
    assert read(rig.vault.plans_folder, name) == "# His own\n"
    assert rig.vault.saves() == [("save", moved, "Add plan: Garage shelving")]
    assert rig.told[1:] == ["Plan 'Garage shelving' is in the vault now."]


def test_a_plans_name_is_logged_only_along_with_whats_said(rig, caplog):
    # Its name is made from what the conversation was about, so the switch for transcripts in the
    # log covers it as it's written, saved and moved in.
    caplog.set_level(logging.INFO, logger="voice_assistant.plans")
    rig.vault.clone_ok = False
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    rig.vault.clone_ok = True
    rig.later()
    named = [record for record in caplog.records
             if record.levelno == logging.INFO and "garage-shelving" in record.getMessage()]
    assert [record.getMessage().split(":")[0] for record in named] == [
        "Plan written", "Plan moved into the vault copy", "Plan saved to the vault"]
    assert all(getattr(record, "transcript", False) for record in named)


def test_second_conversation_while_first_still_saving(rig):
    rig.write_up.titles = ["Garage shelving", "Garage shelving", "Bike rack"]
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    rig.vault.save_gate = threading.Event()
    plans.ended(turns(2), 1)
    assert rig.vault.save_entered.wait(WAIT)
    # The first is mid-push when the second begins.
    assert plans.mark("office", 2) == "started"
    second = turns(2, first_minute=40)
    plans.answered(second[:1], 2)
    plans.answered(second, 2)
    rig.vault.save_gate.set()
    assert plans.wait_idle(WAIT)
    assert sorted(os.listdir(rig.vault.plans_folder)) == ["2026-11-28-bike-rack.md",
                                                          "2026-11-28-garage-shelving.md"]
    garage = read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")
    bike = read(rig.vault.plans_folder, "2026-11-28-bike-rack.md")
    assert "# Garage shelving\n" in garage and "14:05-14:06" in garage
    assert "# Bike rack\n" in bike and "14:40-14:41" in bike
    assert rig.vault.saves() == [("save", "2026-11-28-garage-shelving.md",
                                  "Add plan: Garage shelving")]
    # The second plan starts from nothing, with only its own exchanges.
    assert rig.write_up.calls[2] == (second, None)
    plans.ended(second, 2)
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves()[-1] == ("save", "2026-11-28-bike-rack.md", "Add plan: Bike rack")


def test_start_pushes_leftover_and_tells_once(rig):
    note = plan_notes.render("Garage shelving", "## Goal\nShelves.", date(2026, 11, 27),
                             datetime(2026, 11, 27, 9, 0), datetime(2026, 11, 27, 9, 30))
    with open(os.path.join(rig.vault.plans_folder, "2026-11-27-garage-shelving.md"), "w") as f:
        f.write(note)
    os.makedirs(rig.waiting)
    parked = plan_notes.render("Bike rack", "## Goal\nA rack.", date(2026, 11, 27),
                               datetime(2026, 11, 27, 10, 0), datetime(2026, 11, 27, 10, 5))
    with open(os.path.join(rig.waiting, "2026-11-27-bike-rack.md"), "w") as f:
        f.write(parked)
    rig.vault.leftover_names = ["2026-11-27-garage-shelving.md"]
    rig.plans.start()
    assert rig.plans.wait_idle(WAIT)
    assert sorted(rig.vault.saves()) == [
        ("save", "2026-11-27-bike-rack.md", "Add plan: Bike rack"),
        ("save", "2026-11-27-garage-shelving.md", "Add plan: Garage shelving")]
    assert os.listdir(rig.waiting) == []
    assert sorted(rig.told) == [
        "Plan 'Bike rack' reached the vault late (Nova was down).",
        "Plan 'Garage shelving' reached the vault late (Nova was down)."]
    rig.vault.leftover_names = []
    rig.later()
    rig.later()
    assert len(rig.vault.saves()) == 2
    assert len(rig.told) == 2


def test_start_leftover_failing_joins_retries(rig):
    with open(os.path.join(rig.vault.plans_folder, "2026-11-27-garage-shelving.md"), "w") as f:
        f.write("# Garage shelving\n")
    rig.vault.leftover_names = ["2026-11-27-garage-shelving.md"]
    rig.vault.save_ok = False
    rig.plans.start()
    assert rig.plans.wait_idle(WAIT)
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "couldn't reach GitHub. Nova will keep trying."]
    rig.vault.save_ok = True
    rig.later()
    assert rig.told[1:] == ["Plan 'Garage shelving' is in the vault now."]


def test_start_pushes_a_commit_left_ahead(rig):
    for name, title in (("2026-11-27-garage-shelving.md", "Garage shelving"),
                        ("2026-11-28-his-own.md", "His own")):
        with open(os.path.join(rig.vault.plans_folder, name), "w") as f:
            f.write(f"# {title}\n")
    rig.vault.ahead_list = ["2026-11-27-garage-shelving.md"]
    rig.vault.push_ok = False
    rig.plans.start()
    assert rig.plans.wait_idle(WAIT)
    # Only pushed, never saved again, and his file is never picked.
    assert rig.vault.saves() == []
    assert [call for call in rig.vault.calls if call[0] == "push"] == [("push",)]
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "couldn't reach GitHub. Nova will keep trying."]
    assert rig.plans.status()["waiting"] == ["2026-11-27-garage-shelving.md"]
    rig.vault.push_ok = True
    rig.later()
    assert rig.told[1:] == ["Plan 'Garage shelving' is in the vault now."]
    assert rig.plans.status()["waiting"] == []
    rig.later()
    assert len([call for call in rig.vault.calls if call[0] == "push"]) == 2
    assert len(rig.told) == 2


def test_start_ahead_plan_lands_late(rig):
    with open(os.path.join(rig.vault.plans_folder, "2026-11-27-garage-shelving.md"), "w") as f:
        f.write("# Garage shelving\n")
    rig.vault.ahead_list = ["2026-11-27-garage-shelving.md"]
    rig.plans.start()
    assert rig.plans.wait_idle(WAIT)
    assert rig.told == ["Plan 'Garage shelving' reached the vault late (Nova was down)."]


def test_pulls_every_ten_minutes_while_idle(rig):
    plans = started(rig)
    rig.later(RETRY_EVERY - 1)
    assert rig.vault.calls == []
    rig.later(1)
    # The copy is made first, so the page shows his plans before Nova has written one.
    assert rig.vault.calls == [("ensure_clone",), ("pull",)]
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    rig.vault.calls.clear()
    # Not while a plan is being written.
    rig.later()
    assert rig.vault.calls == []


def test_hooks_return_at_once(rig):
    plans = started(rig)
    rig.write_up.gate.clear()
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert rig.write_up.entered.wait(WAIT)
    begun = time.monotonic()
    plans.answered(turns(2), 1)
    plans.ended(turns(3), 1)
    assert time.monotonic() - begun < 0.5
    rig.write_up.gate.set()
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves() == [("save", "2026-11-28-garage-shelving.md",
                                  "Add plan: Garage shelving")]


def test_mark_off_when_not_ready(rig):
    plans = started(rig)
    rig.config["enabled"] = False
    assert plans.mark("kitchen", 1) == "off"
    rig.config["enabled"] = True
    rig.vault.set_up = False
    assert not plans.ready
    assert plans.mark("kitchen", 1) == "off"
    rig.vault.set_up = True
    assert plans.ready
    assert plans.mark("kitchen", 1) == "started"
    assert plans.mark("kitchen", 1) == "already"
    plans.ended([], 1)
    assert plans.mark("kitchen", 2) == "started"


def test_a_mark_for_a_conversation_which_has_ended_is_refused(rig):
    plans = started(rig)
    # Ended, unmarked, before the mark reached here: nothing would ever finish it.
    plans.ended(turns(1), 1)
    assert plans.mark("kitchen", 1) == "over"
    plans.answered(turns(2), 2)
    plans.ended(turns(2), 2)
    assert plans.wait_idle(WAIT)
    assert rig.write_up.calls == [] and rig.vault.saves() == []
    assert os.listdir(rig.vault.plans_folder) == []


def test_only_the_marked_conversations_turns_and_end_are_taken(rig):
    plans = started(rig)
    assert plans.mark("kitchen", 2) == "started"
    # A late turn and a late end from the conversation before.
    plans.answered(turns(3, first_minute=30), 1)
    plans.ended(turns(3, first_minute=30), 1)
    assert plans.wait_idle(WAIT)
    assert rig.write_up.calls == []
    plans.answered(turns(1), 2)
    plans.ended(turns(1), 2)
    assert plans.wait_idle(WAIT)
    assert [calls[0] for calls in rig.write_up.calls] == [turns(1)]
    assert rig.vault.saves() == [("save", "2026-11-28-garage-shelving.md",
                                  "Add plan: Garage shelving")]


def test_status_and_folders(rig):
    plans = started(rig)
    assert plans.folders() == [rig.vault.plans_folder, rig.waiting]
    assert plans.status() == {"set_up": True, "enabled": True, "fetch_failed": False, "last_ok": None,
                              "last_error": "", "waiting": []}
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert plans.status()["last_ok"] == "2026-11-28T15:00:00"
    # Switched off on the settings page, with the vault still set up: the plans page says which.
    rig.config["enabled"] = False
    assert (plans.status()["set_up"], plans.status()["enabled"]) == (True, False)


def test_status_says_whether_the_last_fetch_of_the_vault_failed(rig):
    # For the plans page, which then says its list may be old. The vault's last_error can't say:
    # it is kept after the vault is reached again, as the reason a plan waited.
    plans = started(rig)
    assert plans.status()["fetch_failed"] is False
    rig.vault.pull_ok = False
    rig.later()
    assert plans.status()["fetch_failed"] is True
    rig.vault.pull_ok = True
    rig.later()
    status = plans.status()
    assert (status["fetch_failed"], status["last_error"]) == (False, "couldn't reach GitHub")
    # A copy which can't be made is a fetch which failed, and a save which lands has fetched.
    rig.vault.clone_ok = False
    rig.later()
    assert plans.status()["fetch_failed"] is True
    rig.vault.clone_ok = True
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert plans.status()["fetch_failed"] is False
    # Nothing to fetch once the vault isn't set up: the page says that instead.
    rig.vault.pull_ok = False
    rig.later()
    assert plans.status()["fetch_failed"] is True
    rig.vault.set_up = False
    assert plans.status()["fetch_failed"] is False


def test_failure_logged_when_error_changes(rig, caplog):
    rig.vault.save_ok = False
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    for _ in range(3):
        rig.later()
    lines = [r for r in caplog.records if "Vault not reached" in r.getMessage()]
    assert len(lines) == 1
    assert "Step" not in caplog.text and "Point" not in caplog.text


def test_writer_survives_a_vault_error(rig):
    plans = started(rig)

    def broken():
        raise OSError("disk")

    rig.vault.ensure_clone = broken
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    del rig.vault.ensure_clone
    assert plans.mark("office", 2) == "started"
    plans.answered(turns(1, first_minute=40), 2)
    plans.ended(turns(1, first_minute=40), 2)
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves()[-1][0] == "save"


def test_every_write_up_failing_tells_once(rig):
    rig.write_up.fail_on = {1, 2, 3}
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    plans.answered(turns(2), 1)
    plans.ended(turns(3), 1)
    assert plans.wait_idle(WAIT)
    assert rig.told == [NOT_WRITTEN]
    assert rig.vault.saves() == []
    rig.later()
    assert rig.told == [NOT_WRITTEN]


def test_failed_first_write_saves_nothing(rig):
    rig.vault.clone_ok = False
    # The holding folder can't be made, so the first write fails.
    with open(rig.waiting, "w") as f:
        f.write("not a folder")
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert rig.told == [NOT_WRITTEN]
    assert rig.vault.saves() == []
    assert plans.status()["waiting"] == []


def test_plan_gone_from_retries_is_dropped(rig):
    rig.vault.save_ok = False
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    os.remove(os.path.join(rig.vault.plans_folder, "2026-11-28-garage-shelving.md"))
    rig.later()
    rig.later()
    assert len(rig.vault.saves()) == 1
    assert plans.status()["waiting"] == []
    # He is told once that it won't reach the vault, not left thinking it's still being tried.
    assert rig.told[1:] == ["Plan 'Garage shelving' couldn't be sent to the vault: "
                            "its file has gone."]


def test_recovery_skips_a_plan_already_retrying(rig):
    name = "2026-11-28-garage-shelving.md"
    rig.vault.writer_sees_set_up = False
    rig.vault.save_ok = False
    rig.vault.leftover_names = [name]
    plans = rig.plans
    plans.start()
    # The plan is finished, and its save failed, before the recovery put off until the
    # vault was set up.
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    plans.ended(turns(1), 1)
    give_up = time.monotonic() + WAIT
    while not rig.told and time.monotonic() < give_up:
        time.sleep(0.01)
    assert len(rig.told) == 1
    rig.vault.writer_sees_set_up = True
    assert plans.wait_idle(WAIT)
    assert "leftovers" in [call[0] for call in rig.vault.calls]
    assert len(rig.vault.saves()) == 1
    assert len(rig.told) == 1


def test_start_after_a_slow_stop_keeps_one_writer(rig, monkeypatch):
    monkeypatch.setattr(plans_module, "STOP_WAIT", 0.05)
    plans = started(rig)
    rig.write_up.gate.clear()
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert rig.write_up.entered.wait(WAIT)
    plans.stop()
    plans.start()
    rig.write_up.gate.set()
    assert plans.wait_idle(WAIT)
    writers = [t for t in threading.enumerate() if t.name == "plans"]
    assert len(writers) == 1
    # And the one left still works.
    plans.answered(turns(2), 1)
    assert plans.wait_idle(WAIT)
    assert len(rig.write_up.calls) == 2


def test_read_out_is_three_unless_set(rig):
    assert rig.plans.read_out == 3
    rig.config["read_out"] = 5
    assert rig.plans.read_out == 5


def test_vault_no_longer_set_up_at_the_end_still_gives_a_reason(rig):
    plans = started(rig)
    plans.mark("kitchen", 1)
    plans.answered(turns(1), 1)
    assert plans.wait_idle(WAIT)
    # Unset between mark and end: Vault.save then fails with no error of its own.
    rig.vault.set_up = False
    rig.vault.save = lambda name, message: False
    plans.ended(turns(1), 1)
    assert plans.wait_idle(WAIT)
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "the vault isn't set up. Nova will keep trying."]
