"""
Helper Update Test
Checks Nova updates herself once a change to her is on GitHub and tells the helper how that went, whenever she's
stopped on the way: never a second update for the same job, never "done" for something she doesn't run, and never
silence. The Helper and the BrainUpdate are the real ones, over as many starts as it takes; git, systemd, the updater
and the network are played by the test, on a clock of its own.
"""

import json
import logging
import os
import random
import threading
from types import SimpleNamespace

import pytest
import requests

from test_brain_update import FakeBrain
from test_helper import Answer, Clock, by_hand
from test_helper_changes import Changer, change
from voice_assistant import brain_update as brain_update_module
from voice_assistant import code_version, storage
from voice_assistant.brain_update import BrainUpdate
from voice_assistant.helper import Helper

LIGHT, DOOR = "the clock's light", "the door sensor"
STARTING = "Updating. I'll be back in a minute."
FAILED = ("The update didn't work, so I'm still on the old version. The settings page says why, under Updates.")
NEEDS_YOU = "The update needs you. The settings page says what to run, under Updates."
HOUR, DAY = 3600, 24 * 3600
# How often she may restart by herself for one update, and more starts than any test here has a use for.
MOST_RESTARTS, MOST_STARTS = 2, 150
STUCK = "The new code couldn't be taken back. Run this on the brain, as root."


class Stopped(BaseException):
    """Nova killed in the middle of something."""


class Untrue(BaseException):
    """The helper was told something which isn't so. No Exception, as those of a request are dealt with by Nova."""


class Door(Changer):
    """The helper, which puts a change to Nova on GitHub and is then told how her update went."""

    def __init__(self, life):
        super().__init__(life.clock)
        self.life = life
        self.heard = []             # Each word on an update it took: (the job's id, ok, why)
        self.sent = 0               # The words on updates which got to it, taken or not
        self.cant_change = False    # Has a 404 for whatever is about changes, as when it can't make any just now
        self.deaf = False           # Goes on saying that she's to update, though it has been told how that went

    def __call__(self, method, url, headers=None, json=None, timeout=None, **more):
        if not url.endswith("/updated") or self.down:
            return super().__call__(method, url, headers=headers, json=json, timeout=timeout, **more)
        if method != "POST" or set(json) != {"ok", "why"} or len(json["why"]) > 2000 or timeout != 5:
            raise Untrue(f"not as docs/helper.md has it: {method} {json} within {timeout} seconds")
        self.sent += 1
        id = url.split("/")[-2]
        job = self.jobs[id]
        if self.cant_change:
            return Answer(404, {"error": "not_found"})
        if not job["update"]:
            return Answer(409, {"error": "answered"})
        self.life.hears(id, json["ok"], json["why"])
        self.heard.append((id, json["ok"], json["why"]))
        if not self.deaf:
            job["update"] = False
            self.ends(id, "done" if json["ok"] else "failed", "The change is live, and I've updated myself."
                      if json["ok"] else "I couldn't update myself with this change, so it was taken off GitHub again.")
        if not json["ok"]:
            self.life.off_github(id)
        if "updated" in self.lost:
            self.lost.discard("updated")
            raise requests.ReadTimeout()
        return Answer(200, job)


class Rooms(FakeBrain):
    """The brain as the update sees it, whose restart is up to the test."""

    def __init__(self, life):
        super().__init__()
        self.life = life
        self.stopping = False
        self.caught_up = set()

    def _say_change_update(self, satellite, message, needs_him):
        self.said.append((satellite, message))

    def _satellite_caught_up(self, satellite):
        return satellite in self.caught_up

    def default_satellite(self):
        return "kitchen"

    def restart_for_update(self):
        self.restarts += 1
        if self.life.restart_breaks:
            raise RuntimeError("no restart")
        self.stopping = self.service
        if self.service:
            self.life.restarts_by_herself()
        return self.service


class Life:
    """
    Nova over as many starts as it takes, and the world around her. Nothing is timed: her threads are run one after
    another, and whenever one of them sleeps the clock goes on, the updater takes a step and the helper is looked at.
    """

    def __init__(self, folder, monkeypatch):
        self.clock = Clock()
        self.project, self.folder = folder / "code", folder / "data" / "update"
        self.project.mkdir()
        self.folder.mkdir(parents=True)
        # GitHub's main, as the changes each of its commits holds, the oldest first; and which the clone is on.
        self.main, self.disk = [frozenset()], 0
        self.runs = None            # Which of them Nova runs
        self.wont_start = set()     # The changes she doesn't start with
        # The updater: how far it is, what goes wrong with it next, and whether systemd has it at all.
        self.stage, self.fails, self.installed, self.came_from = None, None, True, 0
        self.follow, self.service, self.restart_breaks = "every_change", True, False
        self.moved = (0, 0)         # Where the updater last moved the code from and to
        self.refuses = False        # Whether a file in the way keeps the code from being taken back, but by hand
        self.broken = None          # Which commit's packages couldn't be installed, and is there as it was in the way
        self.silent = False         # Whether systemd gives no answer
        self.away = set()           # The satellites which aren't back after a start
        self.own = 0                # How many commits of his own are on top of GitHub's
        self.brought = {}           # Which changes had an update by the time the code was moved to a commit
        self.unknown = 0            # How often the helper was told that a change isn't in which is
        self.restarted = {}         # How often she has restarted by herself, by the update's id
        self.requests = []          # The jobs each request to it was for
        self.for_change = []        # And whether it was started for a change, and not by him
        self.dead = False
        # Whether she's killed as a file is written: called with "before" or "after" and which.
        self.stops = None
        self.breaks = lambda name: False    # Whether a file can't be written
        self.meanwhile = lambda: None       # What else happens as she sleeps
        self.first = lambda: None           # And as she starts, just before she reads what an earlier start left
        self.busy = None
        self.said, self.told, self.starts_made = [], [], 0
        self.threads, self.timers = [], []
        self.server = Door(self)
        self.helper = self.update = self.brain = None
        monkeypatch.setattr(brain_update_module, "time", SimpleNamespace(time=self.clock, monotonic=self.clock,
                                                                         sleep=self.sleep))
        monkeypatch.setattr(brain_update_module, "threading", SimpleNamespace(
            Lock=threading.Lock, Thread=self.thread, Timer=self.timer))
        monkeypatch.setattr(brain_update_module, "updater_runs",
                            lambda: None if self.silent else self.stage is not None, raising=False)
        monkeypatch.setattr(code_version, "_git", self.git)
        write = storage.save_text
        monkeypatch.setattr(storage, "save_text", lambda path, text: self.writes(write, path, text))

    # What it's made of

    @staticmethod
    def commit(at):
        return f"{at + 1:040x}"

    def git(self, project, *what):
        assert project == str(self.project)
        if what == ("rev-parse", "HEAD"):
            return self.commit(self.disk)
        assert what[:2] == ("merge-base", "--is-ancestor"), what
        return "" if int(what[2], 16) <= int(what[3], 16) else None

    def thread(self, target, args=(), daemon=None, name=None):
        return SimpleNamespace(start=lambda: self.threads.append((target, args)))

    def timer(self, seconds, function, args=()):
        return SimpleNamespace(start=lambda: self.timers.append((self.clock.at + seconds, function, args)))

    def writes(self, write, path, text):
        name = os.path.basename(path)
        self.stop_if("before", name)
        if self.breaks(name):
            raise OSError("no space")
        write(path, text)
        if name == "outcome.json" and self.disk != self.broken:
            for need in json.loads(text)["needs_you"]:
                if need["why"] != STUCK:
                    continue
                if need["command"].split()[-1] != self.commit(self.disk):
                    raise Untrue("told to take out code which installed well")
                # Already where it would go, as he was quicker than she, it takes out only what she still runs.
                if self.runs == self.disk:
                    raise Untrue("told to take back what he has taken back already")
        if name == "request":
            self.requests.append([job["id"] for job in self.kept() if job.get("update_run")
                                  and not job.get("update_end")])
            self.for_change.append(json.loads((self.folder / "run.json").read_text())["change"])
        self.stop_if("after", name)

    def stop_if(self, when, name):
        if self.stops is not None and self.stops(when, name):
            self.stops, self.dead = None, True
        if self.dead:
            # Nothing a killed Nova would still do on her way out is done.
            raise Stopped

    def stop(self):
        """Kills Nova where she is, if she's in the middle of something."""
        self.dead = True
        raise Stopped

    def kept(self):
        """The jobs as they are in the file."""
        try:
            return json.loads((self.folder / "helper_jobs.json").read_text())
        except FileNotFoundError:
            return []

    # The updater, and what goes on

    def says(self, state, to=None, **more):
        """The updater writes how it's going."""
        said = {"state": state, "from": self.commit(self.came_from), "to": "" if to is None else self.commit(to),
                **more}
        if self.follow == "releases":
            said["follow"] = "releases"
        (self.folder / "brain.json.tmp").write_text(json.dumps(said))
        os.replace(self.folder / "brain.json.tmp", self.folder / "brain.json")

    def updater(self):
        """What systemd and the updater do, one step on."""
        if self.stage is None:
            if self.installed and (self.folder / "request").exists():
                os.remove(self.folder / "request")
                self.stage, self.came_from = "checking", self.disk
                self.says("checking")
        elif self.stage == "checking":
            newest, self.stage = len(self.main) - 1 - self.own, None
            if self.fails == "fetch":
                self.says("failed", error="Couldn't fetch the update from GitHub.")
            elif self.fails == "changes":
                why = "The brain's code has local changes, so it wasn't updated. Run this on the brain, as root."
                self.says("needs_you", newest, error=why, needs_you=[{"why": why, "command": "git status"}])
            elif self.disk == newest:
                self.says("current", self.disk)
            else:
                (self.folder / "previous").write_text(self.commit(self.disk) + "\n")
                self.disk, self.moved, self.stage, self.refuses = newest, (self.disk, newest), "moved", False
                self.brought[newest] = {id for asked in self.requests for id in asked}
                return
            self.fails = None
        else:
            self.stage = None
            if self.fails == "refused" and self.disk != self.came_from:
                self.refuses, self.broken = True, self.disk
                self.says("needs_you", self.moved[1], error=STUCK, needs_you=[{"why": STUCK, "command": self.reset()}])
            elif self.fails in ("step", "refused"):
                self.disk = self.came_from
                (self.folder / "previous").unlink(missing_ok=True)
                self.says("failed", self.moved[1], error="The update failed at the packages.")
            else:
                self.broken = None if self.broken == self.moved[1] else self.broken
                self.says("ready", self.moved[1])
            self.fails = None

    def reset(self):
        """What the page has him run where the updater couldn't take the new code back."""
        return f"git reset --keep {self.commit(self.moved[0])}"

    def takes_back_by_hand(self):
        """He runs that, with whatever was in the way put right. Nothing is noted of it."""
        self.disk, self.refuses = self.moved[0], False

    def restarts_by_herself(self):
        """She restarts for an update, which is to have an end - and never into code the page says to take back."""
        run = json.loads((self.folder / "run.json").read_text())["id"]
        self.restarted[run] = self.restarted.get(run, 0) + 1
        if self.restarted[run] > MOST_RESTARTS:
            raise Untrue(f"restarted {self.restarted[run]} times for one update")
        if self.disk == self.broken != self.runs:
            raise Untrue("restarted into code whose packages couldn't be installed")

    def sleep(self, seconds):
        self.clock.at += seconds
        self.updater()
        due = [timer for timer in self.timers if timer[0] <= self.clock.at]
        self.timers = [timer for timer in self.timers if timer[0] > self.clock.at]
        for _, function, args in due:
            function(*args)
        self.brain.busy, self.brain.service = self.busy, self.service
        self.helper._look()
        self.meanwhile()

    def starts(self, meanwhile=0):
        """
        Nova starts, on the code the clone is on. Code she doesn't start with is taken back first, as systemd has it.
        Meanwhile is how far the updater gets as she starts, once she knows which code she runs.
        """
        while self.main[self.disk] & self.wont_start:
            self.clock.at += 90
            previous = self.folder / "previous"
            if self.refuses or not previous.exists():
                # Nothing takes it back, so it's dead until he does, to the last which started.
                self.disk, self.refuses = self.runs, False
                continue
            self.disk = int(previous.read_text().strip(), 16) - 1
            (self.folder / "taken_back").write_text(self.commit(self.disk) + "\n")
            previous.unlink()
        self.threads, self.timers, self.dead, self.runs = [], [], False, self.disk
        self.starts_made += 1
        assert self.starts_made <= MOST_STARTS, "she restarts for ever"
        self.brain = Rooms(self)
        self.brain.said, self.brain.busy = self.said, self.busy
        self.update = BrainUpdate(self.brain, code_version.running_version(str(self.project)), str(self.folder),
                                  lambda: {"idle_wait_minutes": 10, "follow": self.follow}, project=str(self.project))
        for _ in range(meanwhile):
            self.updater()
        self.helper = by_hand(Helper(
            lambda: {"url": "http://helper.test", "job_limit": 1, "day_limit": 5}, lambda: "secret", lambda *what: True,
            str(self.folder / "helper_jobs.json"), ask=self.server, now=self.clock, clock=self.clock,
            tell=lambda *what: self.told.append(what) or True, update=self.update))
        self.update.begins, self.update.ended = self.helper.update_begins, self.helper.update_ended
        self.helper.start()
        self.helper._about_thread.join(5)
        # The jobs are looked at from here on, whatever else there is to do first.
        self.helper._look()
        self.first()
        self.update.after_start()
        self.catches_up()

    def catches_up(self):
        """The satellites are back, once she has started."""
        for satellite in ("kitchen", "study"):
            if satellite not in self.away:
                self.brain.caught_up.add(satellite)
                self.update.caught_up(satellite)

    def restarts(self, meanwhile=0):
        """Nova is started again, by systemd or by hand, or because the power is back."""
        self.helper.close()
        self.starts(meanwhile)

    def goes_on(self, seconds=600, every=5, once_killed=None):
        """
        Time goes by. A restart of her own is made here, but once she's killed this returns, unless what's to be done
        then is given.
        """
        until = self.clock.at + seconds
        while True:
            try:
                while self.threads:
                    target, args = self.threads.pop(0)
                    target(*args)
                    if self.brain.stopping:
                        self.restarts()
                if self.clock.at >= until:
                    return
                self.sleep(every)
            except Stopped:
                if once_killed is None:
                    return
                once_killed()

    # Changes to Nova

    def goes_live(self, about=LIGHT, satellite="kitchen"):
        """He has asked for a change to Nova, has put it live at the helper's page, and it's on GitHub."""
        id = change(self.helper, about, satellite)
        self.on_github(id)
        return id

    def on_github(self, id):
        self.main.append(self.main[-1] | {id})
        self.server.goes_on(id, "going_live")
        self.server.jobs[id]["update"] = True

    def off_github(self, id):
        if id in self.main[-1]:
            self.main.append(self.main[-1] - {id})

    def hears(self, id, ok, why):
        """The helper is told how an update went, which has to be so."""
        if ok and id not in self.main[self.runs]:
            raise Untrue("told that it's done, and she doesn't run it")
        back = self.update.may_go_back_to()
        if ok and back is not None and id not in self.main[int(back, 16) - 1]:
            raise Untrue("told that it's done while it can still be taken back")
        if not ok and self.runs_change(id) and id in self.main[self.disk]:
            # One which came in with another's update before it had one can't be known to have, nor one in a release.
            # And one whose packages couldn't be installed is told of as that, though she may start on it later.
            self.unknown += 1
            if id in self.brought.get(self.runs, ()) and self.runs != self.broken and self.follow != "releases":
                raise Untrue("told that it isn't done, and she runs it")
        if not ok and self.disk != self.runs and id in self.main[self.disk] and self.disk != self.broken \
                and id in self.brought.get(self.disk, ()) and self.follow != "releases":
            raise Untrue("told that it isn't done, and she starts on it next")
        if not ok and not why:
            raise Untrue("told that it isn't done without a word of why")

    def runs_change(self, id):
        return id in self.main[self.runs]


@pytest.fixture
def life(tmp_path, monkeypatch):
    life = Life(tmp_path, monkeypatch)
    life.starts()
    yield life
    life.helper.close()


# One update for a change

def test_an_approved_change_to_nova_starts_one_update(life):
    id = life.goes_live(satellite="kitchen")
    life.goes_on()
    assert life.requests == [[id]] and life.starts_made == 2 and life.runs_change(id)
    assert life.server.heard == [(id, True, "")]
    # What an update asked for by voice says, where he asked for the change, and then the job's own line.
    assert life.said == [("kitchen", STARTING), ("kitchen", "I'm updated.")]
    assert life.told == [("kitchen", f"About {LIGHT}: The change is live, and I've updated myself.", LIGHT, id, "")]
    # And that's all of it, however long she goes on.
    life.restarts()
    life.goes_on(HOUR)
    assert len(life.requests) == 1 and life.server.sent == 1 and life.starts_made == 3
    assert sorted(os.listdir(life.folder)) == ["brain.json", "helper_jobs.json", "outcome.json"]


def test_a_change_which_isnt_to_nova_or_isnt_on_github_yet_starts_none(life):
    id = change(life.helper)
    life.server.goes_on(id, "going_live")
    life.goes_on()
    life.server.ends(id)
    life.goes_on()
    assert life.requests == [] and life.server.sent == 0 and life.said == [] and len(life.told) == 1


def test_a_job_nova_never_handed_over_starts_none(life):
    # The Jobs page shows whatever the helper does, and he pressed Stop for this one. It couldn't be delivered at
    # first, so it's followed from then on, and by the time it was the change had gone live.
    theirs = "c" * 32
    life.server.jobs[theirs] = {"id": theirs, "job": "x", "about": "x", "from": "", "asked_at": life.clock.at,
                                "say": ""}
    life.on_github(theirs)
    life.server.stop = requests.ReadTimeout()
    assert life.helper.stop_job(theirs)["success"]
    life.goes_on()
    life.restarts()
    life.goes_on()
    assert life.server.jobs[theirs]["update"] and [job["id"] for job in life.kept()] == [theirs]
    assert life.requests == [] and life.server.sent == 0 and life.said == []


def test_a_change_she_has_put_back_or_answered_for_him_starts_one(life):
    id = life.goes_live()
    life.goes_on()
    back = life.helper.put_back(id)["job"]["id"]
    life.on_github(back)
    life.goes_on()
    assert life.requests == [[id], [back]] and life.server.heard[1:] == [(back, True, "")]
    theirs = "c" * 32
    life.server.jobs[theirs] = {"id": theirs, "job": "x", "about": "x", "from": "", "asked_at": life.clock.at,
                                "say": ""}
    life.server.needs(theirs, "question", 1)
    assert life.helper.answer(theirs, 1, "This")["success"]
    life.on_github(theirs)
    life.goes_on()
    assert life.requests[2:] == [[theirs]] and life.server.heard[2:] == [(theirs, True, "")]


def test_the_outcome_is_sent_after_the_restart_and_once(life):
    id = life.goes_live()
    life.goes_on(40)
    # Back on the new code, which can still be taken back.
    assert life.starts_made == 2 and life.runs_change(id) and life.server.sent == 0
    life.server.lost.add("updated")
    life.goes_on(120)
    # The answer to the first was lost, so it's sent again, and the helper knows it already.
    assert life.server.heard == [(id, True, "")] and life.server.sent == 2
    life.goes_on(HOUR)
    assert life.server.sent == 2 and len(life.requests) == 1


@pytest.mark.parametrize("fails, why, said", [
    ("fetch", "Couldn't fetch the update from GitHub.", FAILED),
    ("step", "The update failed at the packages.", FAILED),
    # What to run is on her own page, as the command is there.
    ("changes", "The brain's code has local changes, so it wasn't updated.", NEEDS_YOU)])
def test_a_failed_update_is_reported_with_why(life, fails, why, said):
    life.fails, life.server.deaf = fails, True
    id = life.goes_live()
    life.goes_on()
    assert life.server.heard == [(id, False, why)] and life.starts_made == 1
    assert life.said == [("kitchen", STARTING), ("kitchen", said)]
    # The helper goes on saying that she's to update, which changes nothing, whatever starts again.
    life.goes_on(HOUR)
    life.restarts()
    life.goes_on(HOUR)
    assert len(life.requests) == 1 and life.server.sent == 1


def test_new_code_which_doesnt_start_is_reported_as_taken_back(life):
    life.server.deaf = True
    id = life.goes_live()
    life.wont_start.add(id)
    life.goes_on()
    assert life.server.heard == [(id, False, "The new code didn't start, so it was taken back.")]
    assert not life.runs_change(id) and life.said == [("kitchen", STARTING), ("kitchen", FAILED)]
    life.goes_on(DAY, every=60)
    assert len(life.requests) == 1 and life.server.sent == 1


def test_with_no_updater_it_is_said_so(life):
    life.installed = False
    id = life.goes_live()
    life.goes_on()
    assert life.server.heard == [(id, False, "The brain's updater isn't installed yet.")]
    assert not (life.folder / "request").exists()


def test_an_install_which_follows_releases_starts_none_and_says_so(life):
    life.follow = "releases"
    id = life.goes_live()
    life.goes_on()
    (heard, ok, why), = life.server.heard
    assert (heard, ok) == (id, False) and "releases" in why
    assert life.requests == [] and life.said == [] and life.starts_made == 1


def test_a_release_found_by_her_own_update_isnt_taken_for_the_change(life):
    # Every change was followed as it began, and what's followed was changed on the page meanwhile.
    id = life.goes_live()

    def meanwhile():
        if life.stage is not None:
            life.follow = "releases"

    life.meanwhile = meanwhile
    life.goes_on()
    (heard, ok, why), = life.server.heard
    assert (heard, ok) == (id, False) and "releases" in why


def test_code_whose_commit_isnt_known_starts_none_and_says_so(life, monkeypatch):
    monkeypatch.setattr(code_version, "running_version", lambda project: None)
    life.restarts()
    id = life.goes_live()
    life.goes_on()
    (heard, ok, why), = life.server.heard
    assert (heard, ok) == (id, False) and why and life.requests == []


# While she's busy

def free(life):
    life.busy = None


def test_it_waits_until_shes_free_however_long_that_takes(life):
    id = life.goes_live()
    life.busy = "a conversation"
    at = life.clock.at

    def meanwhile():
        if life.clock.at < at + 3 * HOUR:
            assert life.update.running and life.requests == [] and life.said == []
            assert life.update.waiting == {"what": "a conversation", "satellite": None}
        elif life.starts_made == 1:
            # Nothing was started yet, so a restart starts afresh.
            life.stop()

    life.sleep(5)
    life.meanwhile = meanwhile
    life.goes_on()
    assert life.dead and life.requests == [] and life.server.sent == 0
    life.busy = None
    life.starts()
    held(life, id, True, 1)


def test_with_nothing_waiting_any_more_none_is_started(life):
    # Taken off its address while she's busy, the helper has nothing she's to do.
    life.goes_live()
    life.busy = "a conversation"
    at = life.clock.at

    def meanwhile():
        if life.clock.at > at + 60:
            life.helper._jobs = []
            free(life)

    life.meanwhile = meanwhile
    life.goes_on()
    assert life.requests == [] and not life.update.running and life.starts_made == 1
    assert not (life.folder / "run.json").exists()


# More than one

def test_two_changes_ready_at_once_share_one_update(life):
    light, door = life.goes_live(), life.goes_live(DOOR, "study")
    life.goes_on()
    assert life.requests == [[light, door]] and life.starts_made == 2
    assert sorted(life.server.heard) == sorted([(light, True, ""), (door, True, "")])
    assert {(line[0], line[2]) for line in life.told} == {("kitchen", LIGHT), ("study", DOOR)}


@pytest.mark.parametrize("stage", ["checking", "moved"])
def test_a_change_which_comes_while_another_goes_in_has_its_own_update(life, stage):
    light, door = life.goes_live(), change(life.helper, DOOR)

    def meanwhile():
        if life.stage == stage and not life.server.jobs[door]["update"]:
            life.on_github(door)

    life.meanwhile = meanwhile
    life.goes_on(HOUR)
    # The one under way is waited for, and may have brought it, which only the next one can tell.
    assert life.requests == [[light], [door]]
    assert life.server.heard == [(light, True, ""), (door, True, "")]


def test_an_update_he_asked_for_himself_brings_what_waits(life):
    life.busy = "talking at study"
    life.update.start("kitchen")
    id = life.goes_live(satellite="study")
    life.meanwhile = lambda: free(life) if life.clock.at > at + 30 else None
    at = life.clock.at
    life.goes_on()
    assert life.requests == [[id]] and life.server.heard == [(id, True, "")]
    # It's his own update, and says what it always has, where he asked for it.
    assert life.said == [("kitchen", "I'm updated.")]


def test_an_update_of_his_own_which_gives_up_leaves_it_to_the_next(life):
    life.busy = "a conversation"
    life.update.start("study")
    id = life.goes_live()
    life.meanwhile = lambda: free(life) if life.clock.at > at + 20 * 60 else None
    at = life.clock.at
    life.goes_on(HOUR)
    assert life.said[0] == ("study", "I couldn't update, as I was busy for 10 minutes. Ask again when I'm free.")
    assert life.requests == [[id]] and life.server.heard == [(id, True, "")]


def test_an_update_of_his_own_which_brought_it_already_is_said_to_have(life):
    # He pressed Update Nova as soon as he had put it live, before the helper said that she's to update.
    id = change(life.helper)
    life.on_github(id)
    life.server.jobs[id]["update"] = False
    life.update.start("kitchen")
    life.goes_on(300)
    assert life.requests == [[]] and life.runs_change(id) and life.server.sent == 0
    life.server.jobs[id]["update"] = True
    life.goes_on()
    assert life.server.heard == [(id, True, "")] and life.starts_made == 2


def test_none_is_started_in_the_first_minute_of_the_last_one(life):
    first = life.goes_live()
    door = change(life.helper, DOOR)
    life.goes_on(40)
    assert life.starts_made == 2 and life.server.sent == 0
    life.on_github(door)
    life.goes_on(30)
    assert len(life.requests) == 1
    life.goes_on()
    assert life.requests == [[first], [door]] and [heard[1] for heard in life.server.heard] == [True, True]


# Wherever she's stopped

def killed_as(life, when, name):
    """Kills Nova just before or after a file is written, and gives whether that came."""
    life.stops = lambda *at: at == (when, name)
    life.goes_on()
    return life.dead


def jobs_say(life, field):
    """Kills Nova just after the jobs file has something in it."""
    life.stops = lambda when, name: when == "after" and name == "helper_jobs.json" \
        and any(job.get(field) for job in life.kept())
    life.goes_on(HOUR)
    return life.dead


def held(life, id, ok, requests, why=None):
    """Holds that it's told once how it went, with no more than one update for it, whatever starts again."""
    life.goes_on()
    life.restarts()
    life.goes_on(HOUR)
    assert [(heard[0], heard[1]) for heard in life.server.heard] == [(id, ok)]
    assert why is None or life.server.heard[0][2] == why
    assert len(life.requests) == requests
    assert life.kept() == [] and not (life.folder / "run.json").exists() and not life.update.running


def test_stopped_once_its_noted_and_before_the_updater_is_asked(life):
    id = life.goes_live()
    assert jobs_say(life, "update_run")
    life.starts()
    held(life, id, False, 0, "Nova was stopped before she could tell how the update went.")


def test_stopped_just_before_the_updater_is_asked(life):
    id = life.goes_live()
    assert killed_as(life, "before", "request")
    life.starts()
    held(life, id, False, 0, "The brain's updater was stopped part way, so Nova is still on the code it had.")


def test_stopped_once_the_updater_is_asked(life):
    id = life.goes_live()
    assert killed_as(life, "after", "request")
    life.starts()
    held(life, id, True, 1)
    assert life.said == [("kitchen", STARTING), ("kitchen", "I'm updated.")]


@pytest.mark.parametrize("meanwhile", [0, 1, 2])
@pytest.mark.parametrize("stage", ["checking", "moved"])
def test_stopped_while_the_updater_runs(life, stage, meanwhile):
    # She starts again on the old code or the new, and the updater gets on with it as she does.
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == stage and life.starts_made == 1 and life.stop()
    life.goes_on()
    assert life.dead
    life.starts(meanwhile)
    held(life, id, True, 1)
    assert life.disk == life.runs


def test_stopped_while_the_updater_runs_and_it_fails(life):
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.fails = "fetch"
    life.starts()
    held(life, id, False, 1, "Couldn't fetch the update from GitHub.")
    assert life.said == [("kitchen", STARTING), ("kitchen", FAILED)]


def test_what_the_updater_said_while_she_was_down_is_reported(life):
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.fails = "fetch"
    life.updater()
    life.starts()
    held(life, id, False, 1, "Couldn't fetch the update from GitHub.")


def test_started_on_new_code_which_is_then_taken_back_she_goes_back_to_the_old(life):
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "moved" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.fails = "step"
    life.starts()
    assert life.runs_change(id)
    life.goes_on()
    assert not life.runs_change(id) and life.disk != 1
    held(life, id, False, 1, "The update failed at the packages.")


def test_the_power_going_while_the_updater_looks(life):
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.stage = None
    life.starts()
    held(life, id, False, 1, "The brain's updater was stopped part way, so Nova is still on the code it had.")


def test_the_power_going_just_before_the_code_moves(life):
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.stage = None
    (life.folder / "previous").write_text(life.commit(life.disk) + "\n")
    life.starts()
    held(life, id, False, 1, "The brain's updater was stopped part way, so Nova is still on the code it had.")


def test_the_power_going_once_the_code_has_moved(life):
    # She runs it, so it's there once it has held its minute, and her page says that it may not be finished.
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "moved" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.stage = None
    life.starts()
    held(life, id, True, 1)
    assert "may not be finished" in life.update.outcome()["reason"]


def test_stopped_once_the_new_code_is_in_place(life):
    id = life.goes_live()
    assert killed_as(life, "before", "asked.json")
    life.starts()
    held(life, id, True, 1)


def test_new_code_in_place_which_doesnt_start_after_she_was_stopped(life):
    id = life.goes_live()
    life.wont_start.add(id)
    assert killed_as(life, "before", "asked.json")
    life.starts()
    held(life, id, False, 1, "The new code didn't start, so it was taken back.")


def test_stopped_in_the_first_minute(life):
    id = life.goes_live()
    for _ in range(3):
        life.goes_on(40)
        assert life.server.sent == 0
        life.restarts()
    held(life, id, True, 1)
    # Which is said once.
    assert life.said == [("kitchen", STARTING), ("kitchen", "I'm updated.")]


def test_stopped_once_the_first_minute_is_over_and_before_thats_kept(life):
    id = life.goes_live()
    life.stops = lambda when, name: when == "before" and name == "helper_jobs.json" and life.starts_made == 2 \
        and not (life.folder / "previous").exists()
    life.goes_on()
    assert life.dead and (life.folder / "run.json").exists()
    life.starts()
    held(life, id, True, 1)


@pytest.mark.parametrize("fails", [None, "fetch"])
def test_stopped_once_how_it_went_is_kept(life, fails):
    life.fails = fails
    id = life.goes_live()
    assert jobs_say(life, "update_end") and life.server.sent == 0
    life.starts()
    held(life, id, fails is None, 1)


@pytest.mark.parametrize("fails", [None, "fetch"])
def test_stopped_once_the_helper_is_told_and_before_thats_kept(life, fails):
    life.fails = fails
    id = life.goes_live()
    life.stops = lambda when, name: name == "helper_jobs.json" and life.server.heard != []
    life.goes_on()
    assert life.dead and not any(job.get("update_told") for job in life.kept())
    life.starts()
    held(life, id, fails is None, 1)


@pytest.mark.parametrize("satellite", ["kitchen", None])
@pytest.mark.parametrize("stage", ["checking", "moved"])
def test_an_update_he_asked_for_himself_is_taken_up_as_well(life, stage, satellite):
    # No change waits for it. She would have run the old code on, with the new one there for her next start.
    life.main.append(life.main[-1])
    life.update.start(satellite)
    life.meanwhile = lambda: life.stage == stage and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.starts()
    assert life.update.start("kitchen") == "I'm already updating."
    life.goes_on()
    assert life.runs == life.disk == 1 and life.update.outcome()["state"] == "done"
    assert life.said == [(satellite, "I'm updated.")] * bool(satellite)
    assert len(life.requests) == 1 and not (life.folder / "run.json").exists()


def test_pressed_as_she_starts_before_what_was_left_is_read(life):
    # The page is there first, and there is an update under way, though she hasn't taken it up yet.
    id = life.goes_live()
    assert killed_as(life, "after", "request")
    pressed = []
    life.first = lambda: pressed.append(life.update.start(None))
    life.starts()
    life.first = lambda: None
    assert pressed == ["I'm already updating."] and len(life.threads) == 1
    held(life, id, True, 1)


JUST_UPDATED = "I've only just updated, so I'll look for anything newer in a minute."


@pytest.mark.parametrize("ends", ["wont_start", "step", "fetch", "refused"])
def test_an_update_of_his_own_in_the_first_minute_of_the_last_changes_nothing_for_that(life, ends):
    # The change runs, whatever becomes of what he pressed for. His update waits until the minute is over, and the page
    # and she say so meanwhile.
    id = life.goes_live()
    life.goes_on(40)
    assert life.starts_made == 2 and life.server.sent == 0
    life.main.append(life.main[-1] | {"newer"})
    if ends == "wont_start":
        life.wont_start.add("newer")
    else:
        life.fails = ends
    assert life.update.start("study") == JUST_UPDATED
    waited = []

    def meanwhile():
        if life.update.waiting:
            waited.append(life.update.waiting)
            assert life.update.running and len(life.requests) == 1
            assert life.update.start(None) == "I'm already updating."

    life.meanwhile = meanwhile
    life.goes_on(300)
    assert waited and all(what == {"what": "the last update's first minute", "satellite": None} for what in waited)
    assert life.said[-1] == ("study", NEEDS_YOU if ends == "refused" else FAILED)
    held(life, id, True, 2)
    assert life.requests == [[id], []]


def test_a_first_minute_which_cant_be_timed_holds_no_update_back(life, monkeypatch):
    light, door = life.goes_live(), change(life.helper, DOOR)

    def no_thread():
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(brain_update_module.threading, "Timer", lambda *given: SimpleNamespace(start=no_thread))
    life.goes_on(120)
    assert life.starts_made == 2 and life.runs == 1 and life.said[-1] == ("kitchen", "I'm updated.")
    # It can be again, and he presses for what is newer.
    monkeypatch.setattr(brain_update_module.threading, "Timer", life.timer)
    life.on_github(door)
    assert life.update.start("study") != JUST_UPDATED
    # The helper is looked at before she's free, so his update is for that change as well.
    life.clock.at += 60
    life.goes_on(HOUR)
    assert life.runs == 2 and life.said[-1] == ("study", "I'm updated.")
    assert sorted(heard[:2] for heard in life.server.heard) == sorted([(light, True), (door, True)])


def test_an_update_of_his_own_in_the_first_minute_brings_what_is_newer(life):
    light, door = life.goes_live(), change(life.helper, DOOR)
    life.goes_on(40)
    life.on_github(door)
    life.update.start("study")
    life.goes_on(HOUR)
    assert life.requests == [[light], [door]] and life.said[-1] == ("study", "I'm updated.")
    assert life.server.heard == [(light, True, ""), (door, True, "")]


@pytest.mark.parametrize("fails", [None, "fetch"])
def test_stopped_in_an_update_of_his_own_just_after_the_last_ones_first_minute(life, fails):
    id = life.goes_live()
    life.goes_on(40)
    life.update.start("study")
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == 2 and life.stop()
    life.goes_on()
    assert life.dead
    life.fails = fails
    life.starts()
    held(life, id, True, 2)


def test_pressed_on_the_page_before_the_first_minute_is_known_of(life):
    # The page is there before what the last update left is read, as in a start of that one's own.
    life.main.append(life.main[-1])
    life.disk = 1
    (life.folder / "previous").write_text(life.commit(0) + "\n")
    pressed = []
    life.first = lambda: pressed.append(life.update.start(None))
    life.starts()
    life.first = lambda: None
    assert pressed == [JUST_UPDATED]
    at = life.clock.at
    life.meanwhile = lambda: life.requests and life.clock.at < at + 60 and pytest.fail("asked in the first minute")
    life.goes_on()
    assert len(life.requests) == 1 and not life.update.running


def test_what_she_runs_is_there_though_its_update_needs_him(life):
    # She was moved on by hand to something of his own on top of it, which the updater won't touch.
    id = life.goes_live()
    life.main.append(life.main[-1])
    life.disk, life.own = 2, 1
    life.restarts()
    life.fails = "changes"
    life.goes_on()
    assert life.runs_change(id) and [heard[:2] for heard in life.server.heard] == [(id, True)]
    assert life.said[-1] == ("kitchen", NEEDS_YOU)


# Code which goes back, by hand or by itself

def in_place(life):
    """An update of his own whose code is in place and which she couldn't restart into."""
    life.main.append(life.main[-1])
    life.service = False
    life.update.start("kitchen")
    life.goes_on()
    assert life.disk == 1 and life.runs == 0 and life.said[-1] == ("kitchen", NEEDS_YOU)
    life.service = True


def pressed_again(life, id=None):
    """He presses Update Nova, which finds nothing newer."""
    if id is not None:
        life.main[1] = frozenset({id})
        life.server.goes_on(id, "going_live")
        life.server.jobs[id]["update"] = True
    life.update.start("study")
    # The helper is looked at before she's free, so his update is for the change as well.
    life.clock.at += 60


def ends_on_the_old_code(life, id):
    """Holds that she stays on the code he went back to, tells how it is once, and doesn't restart any more."""
    starts = life.starts_made
    life.goes_on(HOUR)
    assert life.starts_made == starts and life.runs == life.disk == 0
    life.restarts()
    life.goes_on(HOUR)
    assert life.starts_made == starts + 1 and max(life.restarted.values(), default=0) <= MOST_RESTARTS
    assert [heard[:2] for heard in life.server.heard] == [(id, False)] and life.server.heard[0][2]
    assert not (life.folder / "run.json").exists() and not life.update.running
    # And nothing says that she's on the new.
    assert life.update.outcome()["state"] == "failed"


def test_taken_back_by_hand_in_the_first_minute_she_stays_on_the_old_code(life):
    in_place(life)
    id = change(life.helper)
    pressed_again(life, id)
    life.goes_on(30)
    assert life.runs == 1 and life.starts_made == 2 and life.server.sent == 0
    life.takes_back_by_hand()
    life.restarts()
    ends_on_the_old_code(life, id)


def test_taken_back_by_hand_while_she_waits_to_be_free_she_doesnt_restart(life):
    in_place(life)
    id = change(life.helper)
    pressed_again(life, id)

    def meanwhile():
        if life.requests[1:] and life.busy is None and life.stage is None and life.disk == 1 and life.runs == 0:
            life.busy = "a conversation"
        if life.busy and life.update.waiting and life.stage is None:
            life.takes_back_by_hand()
            free(life)

    life.meanwhile = meanwhile
    life.goes_on(HOUR)
    assert life.starts_made == 1
    ends_on_the_old_code(life, id)


def test_a_take_back_cut_off_before_its_note_leaves_her_on_the_old_code(life):
    in_place(life)
    id = change(life.helper)
    pressed_again(life, id)
    life.goes_on(30)
    assert life.runs == 1
    # nova-takeback.service had moved the code, and the power went before it noted that.
    life.disk = 0
    life.restarts()
    ends_on_the_old_code(life, id)


@pytest.mark.parametrize("breaks", [True, False])
def test_with_no_word_from_systemd_an_end_which_wasnt_kept_is_read_and_not_waited_for(life, breaks):
    # The new code has held its first minute, and that couldn't be kept, or she was killed just before it was.
    id = life.goes_live()
    life.goes_on(40)
    if breaks:
        life.breaks = lambda name: name == "helper_jobs.json"
        life.server.down = True
        life.goes_on(60)
        life.breaks, life.server.down = lambda name: False, False
    else:
        life.stops = lambda when, name: when == "before" and name == "helper_jobs.json" \
            and not (life.folder / "previous").exists()
        life.goes_on(60)
        assert life.dead
    assert (life.folder / "run.json").exists() and not (life.folder / "previous").exists()
    life.silent = True
    life.restarts()
    held(life, id, True, 1)
    assert life.starts_made == 4 and life.said == [("kitchen", STARTING), ("kitchen", "I'm updated.")]


def test_stopped_with_a_request_of_his_own_not_taken_after_the_last_one(life):
    id = life.goes_live()
    life.goes_on(40)
    life.installed = False
    life.update.start("study")
    life.meanwhile = lambda: (life.folder / "request").exists() and life.starts_made == 2 and life.stop()
    life.goes_on()
    assert life.dead
    life.starts()
    held(life, id, True, 2)
    assert life.starts_made == 4 and life.said[-1] == ("study", NEEDS_YOU)


@pytest.mark.parametrize("full", [False, True])
def test_whatever_is_read_wrongly_she_restarts_twice_for_an_update_at_most(life, monkeypatch, full):
    # Everything found at a start is taken for new code in place, which is what would have her restart for ever.
    monkeypatch.setattr(BrainUpdate, "_rest_of", lambda self, run, status, *what: lambda: dict(
        status, state="ready", **{"from": life.commit(0), "to": life.commit(1)}))
    monkeypatch.setattr(BrainUpdate, "_there", lambda self, commit: True)
    id = life.goes_live()
    if full:
        # From the first restart on nothing more can be written, so none of them can be counted.
        life.breaks = lambda name: life.starts_made > 1
    life.goes_on(HOUR)
    assert life.restarted == {run: 1 if full else MOST_RESTARTS for run in life.restarted} and len(life.restarted) == 1
    assert life.starts_made == (2 if full else 3)
    assert life.update.outcome()["state"] == "needs_you" or full
    assert life.said[-1] == ("kitchen", NEEDS_YOU)
    life.breaks = lambda name: False
    life.goes_on(HOUR)
    if not full:
        assert life.server.heard == [(id, True, "")] and not (life.folder / "run.json").exists()


def test_a_restart_which_cant_be_counted_isnt_made(life):
    id = life.goes_live()
    life.breaks = lambda name: name == "run.json" and life.stage == "moved" or life.disk == 1 and name == "run.json"
    life.goes_on(HOUR)
    assert life.starts_made == 1 and life.server.sent == 0 and life.said[-1] == ("kitchen", NEEDS_YOU)
    assert life.update.outcome()["command"] == "systemctl restart nova-backend"
    # It's in place, so it's there once he has restarted her.
    life.breaks = lambda name: False
    life.restarts()
    held(life, id, True, 1)


@pytest.mark.parametrize("between", [None, "fetch", "changes"])
def test_code_which_couldnt_be_taken_back_isnt_started_by_a_press(life, between):
    life.main.append(life.main[-1])
    life.fails = "refused"
    life.update.start("kitchen")
    life.goes_on()
    assert life.disk == 1 and life.runs == 0 and life.said == [("kitchen", NEEDS_YOU)]
    command = life.reset()
    assert life.update.outcome()["command"] == command
    if between:
        # Whatever a press in between came to, he's still told of it.
        life.main.append(life.main[-1])
        life.fails = between
        life.update.start("study")
        life.goes_on()
        assert command in [need["command"] for need in life.update.outcome()["needs_you"]]
        life.main = life.main[:2]
    for _ in range(2):
        life.update.start("study")
        life.goes_on()
        kept = life.update.outcome()
        assert (kept["state"], kept["command"], kept["message"]) == ("needs_you", command, NEEDS_YOU)
        assert kept["reason"] == STUCK and life.said[-1] == ("study", NEEDS_YOU)
    assert life.starts_made == 1 and life.runs == 0
    # Once he has done it an update goes as ever, and says nothing of it any more.
    life.takes_back_by_hand()
    life.restarts()
    life.main.append(frozenset())
    life.update.start("study")
    life.goes_on()
    assert life.runs == life.disk == len(life.main) - 1 and life.said[-1] == ("study", "I'm updated.")
    assert life.update.outcome()["needs_you"] == []


def refused(life):
    """An update of his own whose install failed, and which couldn't be taken back. Gives what he's to run."""
    life.main.append(life.main[-1])
    life.fails = "refused"
    life.update.start("kitchen")
    life.goes_on()
    assert life.disk == 1 and life.runs == 0 and life.update.outcome()["command"] == life.reset()
    return life.reset()


def test_what_he_takes_back_as_the_updater_says_so_isnt_asked_of_him(life):
    id = life.goes_live()
    life.fails = "refused"
    # He's quicker than she is to read it.
    life.meanwhile = lambda: life.refuses and life.takes_back_by_hand()
    life.goes_on()
    kept = life.update.outcome()
    assert life.disk == life.runs == 0 and life.requests == [[id]]
    assert (kept["state"], kept["command"], kept["needs_you"], kept["message"]) == ("failed", None, [], FAILED)
    assert kept["reason"] == "The new code was put in place, and has been taken back since."
    assert life.said[-1] == ("kitchen", FAILED)
    assert life.server.heard == [(id, False, "The new code was put in place, and has been taken back since.")]


def test_what_he_is_to_take_back_is_said_though_where_the_code_is_cant_be_told(life, monkeypatch):
    life.fails = "refused"
    life.main.append(life.main[-1])
    git = life.git
    monkeypatch.setattr(code_version, "_git", lambda *what: None if life.refuses else git(*what))
    life.update.start("kitchen")
    life.goes_on()
    kept = life.update.outcome()
    assert (kept["state"], kept["command"], kept["reason"]) == ("needs_you", life.reset(), STUCK)


def pages_while_busy(life, disk):
    """She's busy for a quarter of an hour once that code is in place. Gives what the page has him run meanwhile."""
    seen, began = [], []

    def meanwhile():
        if life.disk == disk != life.runs and life.stage is None:
            began.append(life.clock.at)
            life.busy = "a conversation" if life.clock.at - began[0] < 900 else None
            seen.append([need["command"] for need in life.update.outcome()["needs_you"]])

    life.meanwhile = meanwhile
    return seen


@pytest.mark.parametrize("restarted", [False, True])
def test_once_it_has_installed_well_nothing_says_to_take_it_back(life, restarted):
    refused(life)
    life.takes_back_by_hand()
    if restarted:
        life.restarts()
        life.goes_on(120)
    seen = pages_while_busy(life, 1)
    life.update.start("study")
    life.goes_on(HOUR)
    assert seen[-2] == ["systemctl restart nova-backend"]
    assert life.runs == 1 and life.said[-1] == ("study", "I'm updated.") and life.update.outcome()["needs_you"] == []


def test_once_it_has_installed_well_a_press_starts_it(life):
    refused(life)
    life.takes_back_by_hand()
    life.restart_breaks = True
    life.update.start("study")
    life.goes_on()
    assert [need["command"] for need in life.update.outcome()["needs_you"]] == ["systemctl restart nova-backend"]
    life.restart_breaks = False
    life.update.start("study")
    life.goes_on()
    assert life.runs == 1 and life.said[-1] == ("study", "I'm updated.")


def test_what_he_was_to_take_back_isnt_asked_for_again_by_a_later_update(life):
    refused(life)
    # She starts on it all the same, and it holds.
    life.restarts()
    life.goes_on(300)
    assert life.runs == 1 and life.update.outcome()["needs_you"] == []
    life.main.append(life.main[-1])
    seen = pages_while_busy(life, 2)
    life.update.start("study")
    life.goes_on(HOUR)
    assert seen[-2] == ["systemctl restart nova-backend"] and life.runs == 2


def test_what_hes_to_take_back_outlives_newer_code_which_fails_a_step(life):
    command = refused(life)
    life.main.append(life.main[-1])
    life.fails = "step"
    life.update.start("study")
    life.goes_on()
    kept = life.update.outcome()
    assert life.disk == 1 and life.runs == 0
    assert (kept["state"], kept["command"]) == ("failed", command)
    assert kept["reason"] == f"The update failed at the packages. {STUCK}"
    # And goes once she has started on what's there, as it would take out what she runs.
    life.restarts()
    life.goes_on(120)
    kept = life.update.outcome()
    assert life.runs == 1 and (kept["state"], kept["command"], kept["needs_you"]) == ("failed", None, [])
    assert kept["reason"] == "The update failed at the packages."


def test_what_he_has_taken_back_isnt_asked_for_after_the_next_start(life):
    refused(life)
    life.takes_back_by_hand()
    life.restarts()
    life.goes_on(120)
    kept = life.update.outcome()
    assert life.runs == 0 and (kept["state"], kept["command"], kept["needs_you"]) == ("failed", None, [])
    assert kept["reason"] == "The new code was put in place, and has been taken back since."
    assert kept["message"] == FAILED


def test_an_update_which_needs_him_isnt_said_to_have_gone_in(life):
    # She runs the newest there is, and the clone was moved elsewhere by hand, with changes of his own.
    life.main.append(life.main[-1])
    life.disk = 1
    life.restarts()
    life.disk, life.fails = 0, "changes"
    life.update.start("study")
    life.goes_on()
    kept = life.update.outcome()
    assert life.said[-1] == ("study", NEEDS_YOU)
    assert (kept["state"], kept["command"], kept["message"]) == ("needs_you", "git status", NEEDS_YOU)


@pytest.mark.parametrize("fails", ["fetch", "changes", "step", None])
@pytest.mark.parametrize("to", [0, 3])
def test_an_update_from_before_he_went_elsewhere_by_hand_is_only_passed_on(life, fails, to):
    # A version which knows nothing of run.json leaves it, and what the updater last said with it.
    life.main.append(life.main[-1])
    life.disk = 1
    life.restarts()
    id = life.goes_live()
    life.fails = fails
    life.meanwhile = lambda: life.stage == "checking" and life.stop()
    life.goes_on()
    life.updater()
    life.updater()
    assert life.dead and life.stage is None
    (life.folder / "previous").unlink(missing_ok=True)
    life.main.append(life.main[-1])
    life.disk = to
    life.meanwhile = lambda: None
    life.said.clear()
    life.starts()
    life.goes_on(HOUR)
    assert life.said == [] and life.starts_made == 3 and life.update.outcome()["state"] is None
    # Where the updater never got to see what there was, she can't know that she runs it.
    assert [heard[:2] for heard in life.server.heard] == [(id, to == 3 and fails != "fetch")]
    assert not (life.folder / "run.json").exists()


def on_code_taken_back(life):
    """She has started on new code whose packages the updater can't install after all."""
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "moved" and life.starts_made == 1 and life.stop()
    life.goes_on()
    life.fails = "step"
    life.starts()
    assert life.runs_change(id)
    return id


@pytest.mark.parametrize("breaks", [True, False])
def test_the_music_plays_on_when_she_cant_go_back_to_the_old_code(life, breaks):
    id = on_code_taken_back(life)
    life.service, life.restart_breaks = breaks, breaks
    life.goes_on()
    assert life.starts_made == 2 and life.brain.kept == life.brain.resumed == 1
    # It's told as it stands: what's there for her next start is the old code, for which he's to restart her.
    kept = life.update.outcome()
    assert (kept["state"], kept["command"]) == ("needs_you", "systemctl restart nova-backend")
    assert life.said == [("kitchen", STARTING), ("kitchen", NEEDS_YOU)]
    life.service, life.restart_breaks = True, False
    held(life, id, False, 1, "The update failed at the packages.")


def test_that_she_runs_code_which_is_gone_isnt_said_once_she_has_restarted(life):
    on_code_taken_back(life)
    life.breaks = lambda name: name == "run.json"
    life.goes_on()
    kept = life.update.outcome()
    assert life.runs == 1 and life.disk == 0
    assert (kept["state"], kept["command"]) == ("needs_you", "systemctl restart nova-backend")
    life.breaks = lambda name: False
    life.restarts()
    life.goes_on(HOUR)
    kept = life.update.outcome()
    assert life.runs == 0 and (kept["state"], kept["command"], kept["needs_you"]) == ("failed", None, [])
    assert kept["reason"] == "The update failed at the packages." and kept["message"] == FAILED


def test_that_it_didnt_work_is_said_though_the_satellite_is_only_back_after_the_second_start(life):
    life.away = {"kitchen"}
    id = on_code_taken_back(life)
    life.goes_on()
    assert life.starts_made == 3 and life.said == [("kitchen", STARTING)]
    life.away = set()
    life.catches_up()
    life.goes_on(5)
    assert life.said == [("kitchen", STARTING), ("kitchen", FAILED)]
    held(life, id, False, 1, "The update failed at the packages.")


def test_something_going_wrong_in_the_first_minute_leaves_nothing_to_go_back_to_after_it(life, monkeypatch):
    # Else a crash of some later day would take good code back.
    id = life.goes_live()
    life.meanwhile = lambda: life.stage == "moved" and life.starts_made == 1 and life.stop()
    life.goes_on()

    def breaks(*what):
        raise RuntimeError("secret words")

    with monkeypatch.context() as patched:
        patched.setattr(BrainUpdate, "_hear", breaks)
        life.starts()
        life.goes_on(30)
    assert life.runs_change(id) and (life.folder / "previous").exists() and life.server.sent == 0
    assert life.update.outcome()["reason"] == "Something went wrong in the brain while it updated."
    life.goes_on(60)
    assert not (life.folder / "previous").exists()
    held(life, id, True, 1)


# When something can't be written

def test_an_update_which_cant_be_noted_isnt_started(life):
    # After a restart nothing would say that there has been one.
    id = life.goes_live()
    life.helper._look()
    life.breaks = lambda name: name == "helper_jobs.json"
    life.goes_on()
    (heard, ok, why), = life.server.heard
    assert (heard, ok) == (id, False) and why and life.requests == [] and life.starts_made == 1


def test_an_update_whose_run_cant_be_noted_isnt_started(life):
    id = life.goes_live()
    life.breaks = lambda name: name == "run.json"
    life.goes_on()
    life.breaks = lambda name: False
    held(life, id, False, 0, "The brain couldn't ask its updater.")


def test_an_updater_which_cant_be_asked_is_said_so(life):
    id = life.goes_live()
    life.breaks = lambda name: name == "request"
    life.goes_on()
    life.breaks = lambda name: False
    held(life, id, False, 0, "The brain couldn't ask its updater.")


def test_something_going_wrong_on_the_way_is_reported_and_isnt_tried_for_ever(life, monkeypatch):
    id = life.goes_live()
    broke = []

    def breaks(*what):
        broke.append(what)
        raise RuntimeError("secret words")

    monkeypatch.setattr(BrainUpdate, "_wait_free", breaks)
    life.goes_on()
    assert life.server.heard == [(id, False, "Something went wrong in the brain while it updated.")]
    assert len(broke) == 1 and life.requests == [] and not life.update.running


# Code which is in place and isn't started into

def test_in_place_and_not_a_service_it_is_told_once_he_has_restarted_her(life):
    life.service = False
    id = life.goes_live()
    life.goes_on(HOUR)
    # It's neither done nor failed: she doesn't run it, and will from her next start.
    assert life.server.sent == 0 and not life.runs_change(id) and life.starts_made == 1
    assert life.said == [("kitchen", STARTING), ("kitchen", NEEDS_YOU)]
    life.restarts()
    assert life.runs_change(id)
    held(life, id, True, 1)


def test_in_place_from_an_update_she_was_stopped_in_she_restarts_into_it(life):
    # His own update, with no change waiting, whose restart never came.
    life.main.append(life.main[-1])
    life.service = False
    life.update.start("kitchen")
    life.goes_on()
    assert life.disk == 1 and life.runs == 0
    life.service = True
    id = change(life.helper)
    life.server.goes_on(id, "going_live")
    life.server.jobs[id]["update"] = True
    life.main[1] = frozenset({id})
    life.goes_on()
    assert life.server.heard == [(id, True, "")] and life.runs == 1


def test_code_moved_by_hand_which_she_doesnt_run_isnt_said_to_be_done(life):
    id = life.goes_live()
    life.disk = 1
    life.goes_on()
    (heard, ok, why), = life.server.heard
    assert (heard, ok) == (id, False) and why and life.starts_made == 1


def test_moved_on_by_hand_since_it_holds_the_change_all_the_same(life):
    id = life.goes_live()
    assert killed_as(life, "before", "asked.json")
    life.main.append(life.main[-1])
    life.disk = len(life.main) - 1
    life.starts()
    held(life, id, True, 1)


# The helper being told

def test_the_helper_is_told_once_its_back(life):
    id = life.goes_live()
    life.goes_on(40)
    life.server.down = True
    life.goes_on(20 * 60)
    calls = len(life.server.calls)
    life.goes_on(HOUR)
    # More and more seldom, as any request.
    assert len(life.server.calls) - calls <= HOUR / 25
    life.restarts()
    life.goes_on(HOUR)
    life.server.down = False
    held(life, id, True, 1)


@pytest.mark.parametrize("fails", [None, "fetch"])
def test_a_change_her_own_update_didnt_bring_is_in_if_the_next_one_did(life, fails):
    # Out of reach, the helper hasn't been told that it didn't go in, so the change is on GitHub still.
    life.meanwhile = lambda: setattr(life.server, "down", bool(life.requests))
    id, life.fails = life.goes_live(), "fetch"
    life.goes_on()
    assert life.requests == [[id]] and life.runs == 0 and life.server.heard == []
    life.fails = fails
    life.update.start("study")
    # Back just before that one is over, it isn't told what the one before came to.
    life.meanwhile = lambda: setattr(life.server, "down", life.stage != "checking" and life.server.down)
    held(life, id, fails is None, 2)


def test_the_helper_is_told_for_two_days_at_most(life):
    id = life.goes_live()
    life.goes_on(40)
    life.server.cant_change = True
    life.goes_on(2 * DAY - 200, every=60)
    sent = life.server.sent
    assert sent > 100
    life.goes_on(2 * DAY, every=60)
    # Whether it's looked at goes on, for how the job ends.
    assert life.server.sent - sent < 10
    life.server.ends(id, "done", "The change is on GitHub, but I don't know whether I've updated myself with it.")
    life.goes_on()
    assert len(life.told) == 1 and life.kept() == [] and len(life.requests) == 1


def test_a_helper_which_cant_make_changes_just_now_hasnt_lost_the_job(life, caplog):
    # A 404 for how her update went can say that, or that there's no such job, which only a look can tell.
    id = life.goes_live()
    life.goes_on(40)
    life.server.cant_change = True
    with caplog.at_level(logging.INFO):
        life.goes_on(HOUR)
    assert life.told == [] and [job["id"] for job in life.kept()] == [id]
    # Which is warned of once, and not each time.
    assert len([record for record in caplog.records if record.levelno >= logging.WARNING]) <= 1
    life.server.cant_change = False
    held(life, id, True, 1)


def test_nothing_of_the_job_is_logged(life, caplog):
    life.fails = "fetch"
    with caplog.at_level(logging.DEBUG):
        id = life.goes_live()
        life.goes_on()
    assert life.server.heard and id not in caplog.text and LIGHT not in caplog.text and "secret" not in caplog.text


def test_a_jobs_file_with_anything_in_it_is_read(life):
    id = life.goes_live()
    jobs = life.kept()
    for run, end, why, told in ((7, [], {}, "yes"), ("x" * 90, "maybe", 5, 1), (None, None, None, None)):
        jobs[0].update(update_run=run, update_end=end, update_why=why, update_told=told, foreign=0)
        (life.folder / "helper_jobs.json").write_text(json.dumps(jobs))
        life.starts()
        job, = life.helper._jobs
        assert (job.update_run, job.update_end, job.update_why) == ("", "", "")
        assert not job.update_told and not job.foreign
    life.goes_on()
    assert life.server.heard == [(id, True, "")]


# How it went when she couldn't restart into it, and he pressed again

@pytest.mark.parametrize("again", ["fetch", "step", "refused", "request", "run.json", "in_place.json", None])
def test_code_in_place_isnt_said_to_be_missing_as_a_later_update_fails(life, again):
    light, door = life.goes_live(), change(life.helper, DOOR)
    life.breaks = lambda name: life.disk == 1 and name == "run.json"
    life.goes_on()
    assert life.runs == 0 and life.disk == 1 and life.said[-1] == ("kitchen", NEEDS_YOU)
    # The next one is for another change as well, which its own code brings. It fails, or can't be noted or asked for.
    life.breaks = lambda name: name == again
    life.fails = again if again in ("fetch", "step", "refused") else None
    life.service = False
    life.on_github(door)
    life.update.start("study")
    # The helper is looked at before she's free, so his update is for that change as well.
    life.clock.at += 60
    life.goes_on()
    assert not any(told == light for told, *_ in life.server.heard)
    life.breaks, life.service = lambda name: False, True
    if again == "refused":
        life.takes_back_by_hand()
    life.restarts()
    life.goes_on(HOUR)
    assert sorted(heard[:2] for heard in life.server.heard) == sorted([(light, True), (door, life.runs == 2)])
    assert life.runs == (2 if again is None else 1)
    assert not (life.folder / "in_place.json").exists() and not (life.folder / "run.json").exists()


def test_an_update_put_in_place_over_another_is_started_on(life):
    # Where the code came from is then the one before, which she never ran either.
    light, door = life.goes_live(), change(life.helper, DOOR)
    life.service = False
    life.goes_on()
    life.on_github(door)
    life.server.jobs[door]["update"] = False
    life.update.start("study")
    life.goes_on()
    assert life.runs == 0 and life.disk == 2 and life.server.sent == 0
    life.server.jobs[door]["update"], life.service = True, True
    life.goes_on(HOUR)
    assert life.runs == 2 and life.said[-1] == ("kitchen", "I'm updated.")
    assert sorted(heard[:2] for heard in life.server.heard) == sorted([(light, True), (door, True)])


def test_an_update_she_is_stopped_in_which_began_on_code_she_hadnt_run_is_gone_on_with(life):
    # The code of the one before is in place and not started, so the updater goes from that and not from what she runs.
    light = life.goes_live()
    life.service = False
    life.goes_on()
    assert life.disk == 1 and life.runs == 0
    life.service, door, starts = True, life.goes_live(DOOR), life.starts_made
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == starts and life.stop()
    life.goes_on()
    assert life.dead and life.disk == 1
    # She starts on what was in place, and the newest is put there once she has.
    life.starts(2)
    assert life.runs == 1 and life.disk == 2
    life.goes_on(HOUR)
    assert life.runs == 2 and life.said[-1] == ("kitchen", "I'm updated.")
    assert sorted(heard[:2] for heard in life.server.heard) == sorted([(light, True), (door, True)])
    assert life.update.outcome()["state"] == "done" and not (life.folder / "previous").exists()


def test_code_in_place_which_he_takes_back_is_told_as_gone(life):
    id = life.goes_live()
    life.service = False
    life.goes_on()
    life.fails = "fetch"
    life.update.start("study")
    life.goes_on()
    assert life.server.sent == 0
    life.takes_back_by_hand()
    life.service = True
    life.restarts()
    life.goes_on(HOUR)
    assert life.server.heard == [(id, False, "The new code was put in place, and has been taken back since.")]
    assert life.runs == 0 and not (life.folder / "in_place.json").exists()


@pytest.mark.parametrize("kept", ["", "[]", '{"x": "y"}', '{"' + "a" * 32 + '": 5}'])
def test_a_note_of_code_in_place_with_anything_in_it_is_read(life, kept):
    (life.folder / "in_place.json").write_text(kept)
    life.restarts()
    held(life, life.goes_live(), True, 1)


@pytest.mark.parametrize("run", ["", "{", "[]", '{"id": 5}',
                                 '{"id": "' + "a" * 32 + '", "satellite": 5, "before": "x"}'])
def test_a_note_of_a_run_with_anything_in_it_is_read(life, run):
    id = life.goes_live()
    assert killed_as(life, "before", "request")
    (life.folder / "run.json").write_text(run)
    life.starts()
    held(life, id, False, 0)


# Whatever happens, in whatever order

class Story(Life):
    """
    One made-up run of events from a seed: changes go live, some of them with code she doesn't start, while she's busy,
    is killed, loses the power, is told to update, the updater fails, can't take its code back, is killed or isn't
    there, systemd says nothing, he takes code back by hand, files can't be written and the helper is away. What the
    helper was told is held against what she runs as it's told, and her restarts against how many there may be.
    """

    FILES = ("helper_jobs.json", "run.json", "in_place.json", "outcome.json", "asked.json", "request")

    def __init__(self, folder, monkeypatch, seed):
        super().__init__(folder, monkeypatch)
        self.random = random.Random(seed)
        self.calm, self.changes, self.kills, self.by_hand = False, [], 0, 0
        self.full = ()              # The files which can't be written for now
        self.breaks = lambda name: name in self.full
        self.meanwhile = self.something
        self.first = lambda: self.update.start(None) if self.chance(0.1) else None

    def chance(self, of):
        return not self.calm and self.random.random() < of

    def something(self):
        if self.chance(0.2):
            self.busy = self.random.choice([None, None, "talking at kitchen"])
        if self.chance(0.05):
            self.server.down = not self.server.down
        if self.chance(0.04):
            self.server.cant_change = not self.server.cant_change
        if self.chance(0.05):
            self.server.lost.add("updated")
        if self.chance(0.1):
            self.fails = self.random.choice([None] * 12 + ["fetch", "changes", "step", "refused"])
        # These are over sooner than they begin, or nothing would ever go in.
        if self.chance(0.1 if not self.installed else 0.01):
            self.installed = not self.installed
        if self.chance(0.1 if self.silent else 0.02):
            self.silent = not self.silent
        if self.chance(0.2 if self.full else 0.02):
            self.full = () if self.full else self.random.choice([self.FILES, (self.random.choice(self.FILES),)])
        if self.chance(0.04):
            self.update.start("kitchen")
        if self.chance(0.06) and len(self.changes) < 5 and not self.server.down \
                and "helper_jobs.json" not in self.full:
            self.changes.append(self.goes_live(f"thing {len(self.changes)}"))
            if self.chance(0.25):
                self.wont_start.add(self.changes[-1])
        if self.chance(0.01):
            # The updater, by itself.
            self.stage = None
        if self.chance(0.01):
            self.taken_back()
        if self.chance(0.03):
            self.killed()

    def taken_back(self):
        """He takes the code back by hand to where the updater noted that it came from, if any. He may restart her."""
        previous = self.folder / "previous"
        if not previous.exists():
            return
        self.disk, self.refuses = int(previous.read_text().strip(), 16) - 1, False
        # What an update brought before that he has taken out again, so it isn't told of as there.
        self.brought.clear()
        self.by_hand += 1
        if self.chance(0.5):
            self.stop()

    def stop_if(self, when, name):
        if not self.dead and self.chance(0.02):
            self.kills += 1
            self.dead = True
        super().stop_if(when, name)

    def killed(self):
        self.kills += 1
        if self.chance(0.3):
            # The power, which the updater goes with.
            self.stage = None
        self.stop()

    def begins_again(self):
        """Up again after a while, in which the updater gets on with it - and may be killed as she starts."""
        while True:
            for _ in range(self.random.choice([0, 0, 1, 2, 3])):
                self.updater()
            try:
                if self.chance(0.1):
                    self.taken_back()
                self.starts(self.random.choice([0, 0, 1, 2]))
                return
            except Stopped:
                pass

    def restarts(self, meanwhile=0):
        self.helper.close()
        self.begins_again()

    def told_through(self):
        self.goes_on(1500, once_killed=self.begins_again)
        self.calm, self.busy, self.fails, self.installed, self.silent, self.full = True, None, None, True, False, ()
        self.server.down = self.server.cant_change = False
        self.server.lost.clear()
        self.goes_on(4 * HOUR, every=40, once_killed=self.begins_again)
        # What's in place, and she couldn't restart into, is told of only once he has restarted her.
        waits = [job["id"] for job in self.kept() if self.update.waits_for_start(job.get("update_run"))]
        assert sorted([id for id, _, _ in self.server.heard] + waits) == sorted(self.changes), "a change is waited for"
        self.restarts()
        self.goes_on(HOUR, every=40)
        heard = [id for id, _, _ in self.server.heard]
        assert sorted(heard) == sorted(self.changes), "not every change was told of once"
        had = set()
        for asked, change_started_it in zip(self.requests, self.for_change):
            # One of his own, or for another change, takes along one whose own is in place and not started into.
            assert not change_started_it or set(asked) - had, "a second update for a change"
            had |= set(asked)
        for id in self.changes:
            assert (id in self.main[-1]) == next(ok for told, ok, _ in self.server.heard if told == id)
        # What's left is only what he asked for as she was killed, and never put live.
        assert not {job["id"] for job in self.kept()} & set(self.changes)
        assert not self.update.running and not (self.folder / "run.json").exists()
        assert not self.main[self.runs] & self.wont_start


def test_whatever_happens_each_change_is_told_of_once_and_truly(tmp_path, monkeypatch):
    done, failed, kills, by_hand, unknown, restarts, starts, wrong = 0, 0, 0, 0, 0, [0], [], []
    for seed in range(300):
        folder = tmp_path / str(seed)
        folder.mkdir()
        with monkeypatch.context() as patched:
            try:
                story = Story(folder, patched, seed)
                story.begins_again()
                story.told_through()
            except (Exception, Untrue) as error:
                wrong.append(f"story {seed}: {type(error).__name__}: {str(error).splitlines()[0][:150]}")
            finally:
                story.helper.close()
        done += sum(ok for _, ok, _ in story.server.heard)
        failed += sum(not ok for _, ok, _ in story.server.heard)
        kills, by_hand = kills + story.kills, by_hand + story.by_hand
        restarts += story.restarted.values()
        starts.append(story.starts_made)
        unknown += story.unknown
    if wrong:
        pytest.fail(f"{len(wrong)} stories went wrong:\n" + "\n".join(wrong[:20]), pytrace=False)
    # The stories do come to both ends, and she's killed in most of them.
    seen = {"done": done, "failed": failed, "kills": kills, "by hand": by_hand, "unknown": unknown,
            "most restarts for one update": max(restarts), "most starts": max(starts)}
    print(seen)
    assert done > 400 and failed > 400 and kills > 3000 and by_hand > 300 and unknown < 30 and max(restarts), seen
