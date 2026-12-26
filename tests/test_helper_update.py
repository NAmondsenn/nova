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
        self.going_to = 0           # Where the updater moves the code to
        self.refuses = False        # Whether a file in the way keeps the code from being taken back, but by hand
        self.silent = False         # Whether systemd gives no answer
        self.restarted = {}         # How often she has restarted by herself, by the update's id
        self.requests = []          # The jobs each request to it was for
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
        if name == "request":
            # One he asks for in the first minute of the last one is only his own.
            self.requests.append([job["id"] for job in self.kept() if job.get("update_run")
                                  and not job.get("update_end") and not self.update._in_first_minute()])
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
            newest, self.stage = len(self.main) - 1, None
            if self.fails == "fetch":
                self.says("failed", error="Couldn't fetch the update from GitHub.")
            elif self.fails == "changes":
                why = "The brain's code has local changes, so it wasn't updated. Run this on the brain, as root."
                self.says("needs_you", newest, error=why, needs_you=[{"why": why, "command": "git status"}])
            elif self.disk == newest:
                self.says("current", self.disk)
            else:
                (self.folder / "previous").write_text(self.commit(self.disk) + "\n")
                self.disk, self.going_to, self.stage = newest, newest, "moved"
                return
            self.fails = None
        else:
            self.stage = None
            if self.fails == "refused" and self.disk != self.came_from:
                self.refuses = True
                self.says("needs_you", self.going_to, error=STUCK, needs_you=[{"why": STUCK, "command": self.reset()}])
            elif self.fails in ("step", "refused"):
                self.disk = self.came_from
                (self.folder / "previous").unlink(missing_ok=True)
                self.says("failed", self.going_to, error="The update failed at the packages.")
            else:
                self.says("ready", self.going_to)
            self.fails = None

    def reset(self):
        """What the page has him run where the updater couldn't take the new code back."""
        return f"git reset --keep {self.commit(self.came_from)}"

    def takes_back_by_hand(self):
        """He runs that, with whatever was in the way put right. Nothing is noted of it."""
        self.disk, self.refuses = self.came_from, False

    def restarts_by_herself(self):
        """She restarts for an update, which is to have an end."""
        run = json.loads((self.folder / "run.json").read_text())["id"]
        self.restarted[run] = self.restarted.get(run, 0) + 1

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
        self.brain.caught_up.add("kitchen")
        self.update.caught_up("kitchen")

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


def test_an_update_of_his_own_failing_in_the_first_minute_of_the_last_changes_nothing(life):
    # It takes away where to go back to, and how the last one went is told all the same, once its minute is over.
    light = life.goes_live()
    door = change(life.helper, DOOR)
    life.goes_on(40)
    assert life.starts_made == 2 and life.server.sent == 0
    life.on_github(door)
    life.server.jobs[door]["update"], life.fails = False, "step"
    life.update.start("study")
    life.goes_on(5)
    assert life.requests == [[light], []] and not (life.folder / "previous").exists() and life.server.sent == 0
    life.server.jobs[door]["update"] = True
    life.goes_on(HOUR)
    assert life.requests == [[light], [], [door]]
    assert life.server.heard == [(light, True, ""), (door, True, "")]


def test_an_update_of_his_own_still_going_as_the_first_minute_ends_leaves_nothing_untold(life):
    # It has moved the code on by then, and fails after that.
    id = life.goes_live()
    life.goes_on(40)
    life.main.append(life.main[-1])
    life.update.start("study")
    taking = life.updater
    until = life.clock.at + 100
    life.updater = lambda: taking() if life.stage != "moved" or life.clock.at > until else None
    life.fails = "step"
    life.goes_on(300)
    assert life.starts_made == 2 and life.update.outcome()["state"] == "failed"
    held(life, id, True, 2)


@pytest.mark.parametrize("fails", [None, "fetch"])
def test_stopped_in_an_update_of_his_own_in_the_first_minute_of_the_last(life, fails):
    # The updater looks once more, and has nothing newer or can't look. What the last one brought is still in its
    # first minute, and is only there once that's over.
    id = life.goes_live()
    life.goes_on(40)
    assert life.starts_made == 2 and life.server.sent == 0
    life.update.start("study")
    life.meanwhile = lambda: life.stage == "checking" and life.starts_made == 2 and life.stop()
    life.goes_on()
    assert life.dead
    life.fails = fails
    life.starts()
    life.goes_on(40)
    if fails is None:
        assert life.server.sent == 0
    life.goes_on(HOUR)
    # Not knowing what there was to bring, it can't be said to be there.
    assert [heard[:2] for heard in life.server.heard] == [(id, fails is None)]
    assert not (life.folder / "previous").exists() and not (life.folder / "run.json").exists()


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
    is killed, loses the power, is told to update, the updater fails and the helper is away. What the helper was told
    is held against what she runs as it's told.
    """

    def __init__(self, folder, monkeypatch, seed):
        super().__init__(folder, monkeypatch)
        self.random = random.Random(seed)
        self.calm, self.changes, self.kills = False, [], 0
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
        if self.chance(0.05):
            self.fails = self.random.choice(["fetch", "changes", "step"])
        if self.chance(0.04):
            self.update.start("kitchen")
        if self.chance(0.06) and len(self.changes) < 5 and not self.server.down:
            self.changes.append(self.goes_live(f"thing {len(self.changes)}"))
            if self.chance(0.25):
                self.wont_start.add(self.changes[-1])
        if self.chance(0.03):
            self.killed()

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
                self.starts(self.random.choice([0, 0, 1, 2]))
                return
            except Stopped:
                pass

    def restarts(self, meanwhile=0):
        self.helper.close()
        self.begins_again()

    def told_through(self):
        self.goes_on(1500, once_killed=self.begins_again)
        self.calm, self.busy, self.fails = True, None, None
        self.server.down = self.server.cant_change = False
        self.server.lost.clear()
        self.goes_on(4 * HOUR, every=40, once_killed=self.begins_again)
        heard = [id for id, _, _ in self.server.heard]
        assert sorted(heard) == sorted(self.changes), "not every change was told of once"
        for id in self.changes:
            assert sum(id in asked for asked in self.requests) <= 1, "two updates for one change"
            assert (id in self.main[-1]) == next(ok for told, ok, _ in self.server.heard if told == id)
        # What's left is only what he asked for as she was killed, and never put live.
        assert not {job["id"] for job in self.kept()} & set(self.changes)
        assert not self.update.running and not (self.folder / "run.json").exists()
        assert not self.main[self.runs] & self.wont_start


def test_whatever_happens_each_change_is_told_of_once_and_truly(tmp_path, monkeypatch):
    done, failed, kills = 0, 0, 0
    for seed in range(300):
        folder = tmp_path / str(seed)
        folder.mkdir()
        with monkeypatch.context() as patched:
            try:
                story = Story(folder, patched, seed)
                story.begins_again()
                story.told_through()
            except (Exception, Untrue) as error:
                raise AssertionError(f"story {seed}: {type(error).__name__}: {error}") from error
            finally:
                story.helper.close()
        done += sum(ok for _, ok, _ in story.server.heard)
        failed += sum(not ok for _, ok, _ in story.server.heard)
        kills += story.kills
    # The stories do come to both ends, and she's killed in most of them.
    assert done > 200 and failed > 200 and kills > 300
