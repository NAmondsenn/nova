"""
Plans Test
The writer thread which keeps a plan note up to date and saves it to the vault, against a
fake vault and a fake write-up, with real temp folders and the clock moved by hand.
"""

import os
import threading
import time
from datetime import date, datetime

import pytest

from voice_assistant import plan_notes
from voice_assistant.plans import RETRY_EVERY, Plans

# How long any test waits on the writer thread before it counts as stuck.
WAIT = 5


class FakeVault:
    """The members of Vault that Plans uses, with results set by the test."""

    def __init__(self, root):
        self.folder = os.path.join(root, "vault")
        self.plans_folder = os.path.join(self.folder, "plans")
        os.makedirs(self.plans_folder)
        self.set_up = True
        self.last_error = ""
        self.last_ok = None
        self.last_name = ""
        self.clone_ok = True
        self.pull_ok = True
        self.save_ok = True
        self.leftover_names = []
        self.is_ahead = False
        # Set to block save until released.
        self.save_gate = None
        self.save_entered = threading.Event()
        self.calls = []
        self.threads = set()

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

    def ahead(self):
        self._note("ahead")
        return self.is_ahead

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
    assert plans.mark("kitchen") == "started"
    plans.answered(turns(2))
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


def test_no_mark_writes_nothing_and_end_does_nothing(rig):
    plans = started(rig)
    plans.answered(turns(1))
    plans.ended(turns(1))
    assert plans.wait_idle(WAIT)
    assert rig.write_up.calls == []
    assert rig.vault.calls == []
    assert os.listdir(rig.vault.plans_folder) == []
    assert rig.told == []


def test_rewrites_collapse_to_newest(rig):
    plans = started(rig)
    rig.write_up.gate.clear()
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert rig.write_up.entered.wait(WAIT)
    plans.answered(turns(2))
    plans.answered(turns(3))
    # An older snapshot arriving late is not newer than what's waiting.
    plans.answered(turns(2))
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
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert plans.wait_idle(WAIT)
    plans.answered(turns(2))
    assert plans.wait_idle(WAIT)
    assert os.listdir(rig.vault.plans_folder) == ["2026-11-28-garage-shelving.md"]
    text = read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")
    assert "# Garage shelving and a bike rack\n" in text
    assert "Step 2." in text


def test_failed_rewrite_keeps_last_note(rig):
    rig.write_up.fail_on = {2}
    rig.write_up.raise_on = {3}
    plans = started(rig)
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert plans.wait_idle(WAIT)
    first = read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")
    plans.answered(turns(2))
    assert plans.wait_idle(WAIT)
    plans.answered(turns(3))
    assert plans.wait_idle(WAIT)
    assert read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md") == first
    # The thread lived through the error, and the next try starts from the last good note.
    plans.answered(turns(4))
    assert plans.wait_idle(WAIT)
    assert rig.write_up.calls[1][1] == first and rig.write_up.calls[3][1] == first
    assert "Step 4." in read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")


def test_end_saves_once_with_message(rig):
    plans = started(rig)
    plans.mark("kitchen")
    plans.answered(turns(2))
    assert plans.wait_idle(WAIT)
    plans.ended(turns(2))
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
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert plans.wait_idle(WAIT)
    plans.ended(turns(2))
    assert plans.wait_idle(WAIT)
    assert len(rig.write_up.calls) == 2 and rig.write_up.calls[1][0] == turns(2)
    calls = [call[0] for call in rig.vault.calls]
    assert calls[-1] == "save"
    assert "Step 2." in read(rig.vault.plans_folder, "2026-11-28-garage-shelving.md")


def test_push_fails_then_lands_tells_twice(rig):
    rig.vault.save_ok = False
    plans = started(rig)
    plans.mark("kitchen")
    plans.answered(turns(1))
    plans.ended(turns(1))
    assert plans.wait_idle(WAIT)
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "couldn't reach GitHub. I'll keep trying."]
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
    plans.mark("kitchen")
    plans.answered(turns(1))
    original = rig.vault.save

    def renaming(name, message):
        result = original(name, message)
        rig.vault.last_name = "2026-11-28-garage-shelving-2.md"
        return result

    rig.vault.save = renaming
    plans.ended(turns(1))
    assert plans.wait_idle(WAIT)
    rig.later()
    assert rig.vault.saves()[-1][1] == "2026-11-28-garage-shelving-2.md"


def test_not_reachable_goes_to_waiting_then_moves_in(rig):
    rig.vault.clone_ok = False
    plans = started(rig)
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert plans.wait_idle(WAIT)
    name = "2026-11-28-garage-shelving.md"
    assert os.listdir(rig.waiting) == [name]
    assert os.listdir(rig.vault.plans_folder) == []
    plans.ended(turns(1))
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves() == []
    assert rig.told == ["Plan 'Garage shelving' is saved on Nova but not in the vault yet: "
                        "couldn't reach GitHub. I'll keep trying."]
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


def test_second_conversation_while_first_still_saving(rig):
    rig.write_up.titles = ["Garage shelving", "Garage shelving", "Bike rack"]
    plans = started(rig)
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert plans.wait_idle(WAIT)
    rig.vault.save_gate = threading.Event()
    plans.ended(turns(2))
    assert rig.vault.save_entered.wait(WAIT)
    # The first is mid-push when the second begins.
    assert plans.mark("office") == "started"
    second = turns(2, first_minute=40)
    plans.answered(second[:1])
    plans.answered(second)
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
    plans.ended(second)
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
        "Plan 'Bike rack' reached the vault late (the brain was down).",
        "Plan 'Garage shelving' reached the vault late (the brain was down)."]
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
                        "couldn't reach GitHub. I'll keep trying."]
    rig.vault.save_ok = True
    rig.later()
    assert rig.told[1:] == ["Plan 'Garage shelving' is in the vault now."]


def test_start_pushes_a_commit_left_ahead(rig):
    with open(os.path.join(rig.vault.plans_folder, "2026-11-27-garage-shelving.md"), "w") as f:
        f.write("# Garage shelving\n")
    rig.vault.is_ahead = True
    rig.plans.start()
    assert rig.plans.wait_idle(WAIT)
    assert rig.vault.saves() == [("save", "2026-11-27-garage-shelving.md",
                                  "Add plan: Garage shelving")]


def test_pulls_every_ten_minutes_while_idle(rig):
    plans = started(rig)
    rig.later(RETRY_EVERY - 1)
    assert rig.vault.calls == []
    rig.later(1)
    assert rig.vault.calls == [("pull",)]
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert plans.wait_idle(WAIT)
    rig.vault.calls.clear()
    # Not while a plan is being written.
    rig.later()
    assert rig.vault.calls == []


def test_hooks_return_at_once(rig):
    plans = started(rig)
    rig.write_up.gate.clear()
    plans.mark("kitchen")
    plans.answered(turns(1))
    assert rig.write_up.entered.wait(WAIT)
    begun = time.monotonic()
    plans.answered(turns(2))
    plans.ended(turns(3))
    assert time.monotonic() - begun < 0.5
    rig.write_up.gate.set()
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves() == [("save", "2026-11-28-garage-shelving.md",
                                  "Add plan: Garage shelving")]


def test_mark_off_when_not_ready(rig):
    plans = started(rig)
    rig.config["enabled"] = False
    assert plans.mark("kitchen") == "off"
    rig.config["enabled"] = True
    rig.vault.set_up = False
    assert not plans.ready
    assert plans.mark("kitchen") == "off"
    rig.vault.set_up = True
    assert plans.ready
    assert plans.mark("kitchen") == "started"
    assert plans.mark("kitchen") == "already"
    plans.ended([])
    assert plans.mark("kitchen") == "started"


def test_status_and_folders(rig):
    plans = started(rig)
    assert plans.folders() == [rig.vault.plans_folder, rig.waiting]
    assert plans.status() == {"set_up": True, "last_ok": None, "last_error": "",
                              "waiting": []}
    plans.mark("kitchen")
    plans.answered(turns(1))
    plans.ended(turns(1))
    assert plans.wait_idle(WAIT)
    assert plans.status()["last_ok"] == "2026-11-28T15:00:00"


def test_failure_logged_when_error_changes(rig, caplog):
    rig.vault.save_ok = False
    plans = started(rig)
    plans.mark("kitchen")
    plans.answered(turns(1))
    plans.ended(turns(1))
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
    plans.mark("kitchen")
    plans.answered(turns(1))
    plans.ended(turns(1))
    assert plans.wait_idle(WAIT)
    del rig.vault.ensure_clone
    assert plans.mark("office") == "started"
    plans.answered(turns(1, first_minute=40))
    plans.ended(turns(1, first_minute=40))
    assert plans.wait_idle(WAIT)
    assert rig.vault.saves()[-1][0] == "save"
