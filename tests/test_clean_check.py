"""
Clean Check Test
Checks the library check (decision 0022, section 5): which songs it hears, that it swaps the
clean ones quietly, that it saves its progress after each song and carries on after a restart,
that it stops after the song it's on, and that a download's hearing goes first - with fakes in
place of Navidrome, the Ears and the Swapper, and the store and music folder in the test's own
folder. Nothing real is asked and nothing is said.
"""

import os
import threading
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np
import pytest
import requests
import yaml

from voice_assistant import clean_check, clean_store, clean_swap, deezer
from voice_assistant.clean_check import CleanCheck
from voice_assistant.clean_ear import Verdict
from voice_assistant.clean_store import CleanStore
from voice_assistant.clean_swap import NO_NAVIDROME, Ears, Outcome, Swapper
from voice_assistant.downloads import Wanted
from voice_assistant.music_folder import HELD, MusicFolder
from voice_assistant.navidrome import NavidromeError, NavidromeLibrary

FILE = {"size": 4096, "updated": "2026-11-16T10:00:00Z"}

KNOWN = {"id": "a1", "title": "Known", "artist": "Artist", "album": "One"}
CHANGED = {"id": "b1", "title": "Changed", "artist": "Artist", "album": "One"}
ONLY_CLEAN = {"id": "c1", "title": "Only Clean", "artist": "Artist", "album": "One"}
SICKO = {"id": "d1", "title": "SICKO MODE (Clean)", "artist": "Travis Scott", "album": "ASTROWORLD (clean)",
         "duration": 312, "path": "Travis Scott/ASTROWORLD/SICKO MODE.mp3"}
ENDLESS = {"id": "e1", "title": "endless", "artist": "Gunna", "album": "The Last Wun", "duration": 120}

EXPLICIT = Verdict("explicit", 10, 5)
CLEAN = Verdict("clean", 10, 1)


class FakeLibrary:
    """Stands in for Navidrome: its albums, a page at a time, each album's songs, and each song's file."""

    def __init__(self, albums, files=None, fails=None, failures=1000):
        self.albums = albums
        self.files = files or {}
        self.fails = fails
        # How many times listing fails before it works.
        self.failures = failures
        self.pages = []
        self.audio_asked = []
        # Set by a test to run as an album's songs are asked for.
        self.on_album = None
        self.scans = 0
        self.scan_refused = False

    def _call(self, endpoint, **params):
        assert endpoint == "getAlbumList2" and params["type"] == "alphabeticalByName"
        self.pages.append(params["offset"])
        if self.fails and self.failures:
            self.failures -= 1
            raise self.fails
        names = sorted(self.albums)[params["offset"]:params["offset"] + params["size"]]
        return {"status": "ok", "albumList2": {"album": [{"id": name, "name": name} for name in names]}}

    def _album_songs(self, album_id):
        if self.on_album:
            self.on_album()
        return self.albums[album_id]

    def audio(self, song_id):
        self.audio_asked.append(song_id)
        return b"made-up audio"

    def song_file(self, song_id):
        return {"path": f"Artist/One/{song_id}.mp3", **self.files.get(song_id, FILE)}

    def find_songs(self, title, artist, also=None):
        return [song for songs in self.albums.values() for song in songs
                if song.get("title") == title and song.get("artist") == artist]

    def start_scan(self):
        self.scans += 1
        return not self.scan_refused


class FakeEars:
    """Stands in for Ears: hears each song as told (explicit unless told otherwise), noting which."""

    def __init__(self, verdicts=None, busy=()):
        self.verdicts = verdicts or {}
        self.heard = []
        self.busy = list(busy)
        # Set by a test to run as a song is heard.
        self.on_hear = None
        # Why listening isn't working, set by a test, as Ears says it after songs in a row fail.
        self.broken = None

    def busy_with_download(self):
        return self.busy.pop(0) if self.busy else False

    def listening_broken(self):
        return self.broken

    def hear(self, song, download=False):
        assert not download
        self.heard.append(song["id"])
        if self.on_hear:
            self.on_hear(song)
        verdict = self.verdicts.get(song["id"], EXPLICIT)
        if isinstance(verdict, list):
            return verdict.pop(0) if len(verdict) > 1 else verdict[0]
        return verdict


class FakeSwapper:
    """Stands in for the Swapper: notes each swap, and says it was swapped."""

    def __init__(self):
        self.swaps = []
        self.retries = []
        self.fetches = []
        self.cancels = []
        # The songs it is swapping or asking for again just now.
        self.busy = set()
        # Set by a test to run as a song is taken by Put back.
        self.on_hold = None
        # Set by a test to run as a song is asked for again.
        self.on_retry = None

    def swap(self, song, wanted, satellite, quiet, fetch=True):
        self.swaps.append((song["id"], wanted, satellite, quiet))
        self.fetches.append(fetch)
        return Outcome("swapped")

    def busy_with(self, song_id):
        return song_id in self.busy

    def hold(self, song_id):
        if song_id in self.busy:
            return False
        if self.on_hold:
            self.on_hold(song_id)
        self.busy.add(song_id)
        return True

    def release(self, song_id):
        self.busy.discard(song_id)

    def lacks(self):
        return None

    def retry(self, entry, cancel=None):
        self.retries.append(entry["song_id"])
        self.cancels.append(cancel)
        if self.on_retry:
            self.on_retry(entry)
        return Outcome("only_clean", "still clean")


# The time every list entry is stamped with, so a list can be compared whole.
AT = 1763000000


@pytest.fixture
def store(tmp_path):
    return CleanStore(str(tmp_path / "clean_songs.json"), clock=lambda: AT)


@pytest.fixture
def music(tmp_path):
    folder = tmp_path / "music"
    folder.mkdir()
    return str(folder)


@pytest.fixture
def make_check(store, music):
    """A CleanCheck with the fakes given, or ones over one album of the five songs."""
    def make(library="five", ears=None, swapper=None, folder=None, waits=None, switch=None):
        if library == "five":
            library = FakeLibrary({"One": [KNOWN, CHANGED, ONLY_CLEAN, SICKO, ENDLESS]})
        ears = ears or FakeEars()
        swapper = swapper or FakeSwapper()
        waits = [] if waits is None else waits

        def wait(seconds):
            waits.append(seconds)
            return False

        # The settings page's "Keep clean songs out of the library", on unless a test says.
        switch = switch if switch is not None else {"on": True}
        check = CleanCheck(ears, swapper, store, lambda: library, lambda: MusicFolder(folder or music),
                           wait=wait, now=lambda: 1763290000.0, switched_on=lambda: switch["on"])
        check.fakes = SimpleNamespace(library=library, ears=ears, swapper=swapper, waits=waits, switch=switch)
        return check

    return make


def finished(check):
    """Waits for the check's thread to end."""
    thread = check._thread
    if thread is not None:
        thread.join(5)
        assert not thread.is_alive()
    return check.state()


def judged_before(store):
    """Three songs judged by an earlier check: one with the same file, one changed since, one left out."""
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Known")
    store.set_verdict("b1", 2048, "2026-11-01T10:00:00Z", EXPLICIT, "Artist - Changed")
    store.set_verdict("c1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Only Clean")


# Which songs are heard, and what's done with them

def test_a_check_hears_only_new_or_changed_songs_and_quietly_swaps_a_clean_one(make_check, store):
    judged_before(store)
    check = make_check(ears=FakeEars({"d1": CLEAN}))

    assert check.start() == {"success": True, "message": "Checking the library."}
    state = finished(check)

    assert check.fakes.ears.heard == ["b1", "d1", "e1"]
    # Asked for again by its title without the clean note SoulSync would never find an
    # explicit copy under; quiet, and for no satellite.
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]
    assert state["running"] is False and state["done"] == 3 and state["total"] == 3
    assert state["current"] is None and state["last_finished"] == 1763290000.0


def test_a_song_with_too_few_swears_is_passed_over_without_listening(make_check, make_config, store, monkeypatch):
    # One swear is nothing to bleep: Deezer's releases are asked about it (none here), the ear never.
    monkeypatch.setattr(clean_swap, "decode", lambda audio: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(deezer, "versions", lambda *args, **kwargs: [])
    library = FakeLibrary({"Gunna": [ENDLESS]})
    listener = SimpleNamespace(lock=threading.RLock(), transcribe=lambda *args, **kwargs: pytest.fail("listened"))
    ears = Ears(make_config(), lambda: library, listener,
                lambda _library: SimpleNamespace(for_song=lambda song: ("fuck this\nla la", "navidrome")), store)
    check = make_check(library=library, ears=ears)

    check.start()

    assert finished(check)["done"] == 1
    assert check.fakes.swapper.swaps == []
    assert store.verdict("e1")["verdict"]["kind"] == "too_few"


def test_a_song_with_no_lyrics_isnt_asked_about_again_until_its_file_changes(make_check, make_config, store,
                                                                            monkeypatch):
    asked, decoded = [], []
    monkeypatch.setattr(clean_swap, "decode", lambda audio: decoded.append(audio) or np.zeros(16000, np.float32))
    monkeypatch.setattr(deezer, "versions", lambda *args, **kwargs: asked.append(args) or [])
    library = FakeLibrary({"Gunna": [ENDLESS]})
    listener = SimpleNamespace(lock=threading.RLock(), transcribe=lambda *args, **kwargs: pytest.fail("listened"))
    ears = Ears(make_config(), lambda: library, listener, lambda _library: SimpleNamespace(
        for_song=lambda song: (None, "navidrome")), store)
    check = make_check(library=library, ears=ears)

    check.start()
    finished(check)
    check.start()
    finished(check)

    # Once for the file, nothing the second time: it was kept as having nothing to judge it by.
    assert len(asked) == 1 and decoded == []
    assert store.verdict("e1")["verdict"]["kind"] == "not_judged"


def test_a_song_heard_unsure_is_swapped_as_a_clean_one_is(make_check):
    # Doubt counts as clean (decision 0044, section 3).
    check = make_check(ears=FakeEars({"d1": Verdict("unsure", 10, 2)}), library=FakeLibrary({"Astro": [SICKO]}))
    check.start()
    finished(check)
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


@pytest.mark.parametrize("verdict", [Verdict("clean", 10, 1, settled=False), Verdict("unsure", 10, 2, settled=False)])
def test_a_song_heard_clean_while_deezer_couldnt_be_compared_with_stays_in_the_library(make_check, verdict):
    # The ear alone was wrong 43 times in 46 on clean and unsure: without the comparison, it moves nothing.
    check = make_check(ears=FakeEars({"d1": verdict}), library=FakeLibrary({"Astro": [SICKO]}))
    check.start()
    finished(check)
    assert check.fakes.swapper.swaps == []


def test_a_song_judged_unsure_before_is_swapped_by_the_next_check_without_hearing_it(make_check, store):
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", Verdict("unsure", 10, 2), "Travis Scott - SICKO MODE")
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))
    check.start()
    finished(check)
    assert check.fakes.ears.heard == []
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


@pytest.mark.parametrize("verdict", [Verdict("not_judged", 0, 0, "no lyrics")])
def test_a_song_neither_explicit_nor_clean_is_never_swapped(make_check, verdict):
    check = make_check(ears=FakeEars({"e1": verdict}))
    check.start()
    assert finished(check)["done"] == 5
    assert check.fakes.swapper.swaps == []


@pytest.mark.parametrize("kind", ["explicit", "too_few"])
def test_a_check_takes_a_song_already_judged_plainly_off_the_unsure_list(make_check, store, kind):
    # The live store held Love Bomb and Different Species as explicit and still under Unsure.
    judged_before(store)
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", Verdict(kind, 10, 9), "Artist - Known")
    store.add("unsure", "Artist - Known", "heard 2 of its 10 swears", song_id="a1")
    store.add("unsure", "Artist - Other", "heard 2 of its 10 swears", song_id="z9")
    check = make_check()

    check.start()
    finished(check)

    assert [e["song_id"] for e in store.listed("unsure")] == ["z9"]


def test_every_page_of_albums_is_listed_and_a_song_on_two_is_heard_once(make_check, monkeypatch):
    monkeypatch.setattr(clean_check, "PAGE", 2)
    library = FakeLibrary({"A": [KNOWN], "B": [CHANGED], "C": [ENDLESS, KNOWN]})
    check = make_check(library=library)

    check.start()
    finished(check)

    assert library.pages == [0, 2]
    assert check.fakes.ears.heard == ["a1", "b1", "e1"]


def test_progress_is_saved_after_each_song(make_check, store):
    saved = []
    check = make_check()
    check.fakes.ears.on_hear = lambda song: saved.append((store.check(), check.state()["current"]))

    check.start()
    finished(check)

    second, current = saved[1]
    assert second["running"] is True and second["done"] == 1 and second["total"] == 5
    # The song being heard is still the first to do, so a restart hears it again.
    assert [song["id"] for song in second["queue"]] == ["b1", "c1", "d1", "e1"]
    assert current == "Artist - Changed"
    assert store.check()["queue"] is None and store.check()["running"] is False


def test_the_page_sees_the_lists_and_how_many_songs_are_held(make_check, store, music):
    os.makedirs(os.path.join(music, HELD, "Gunna"))
    for name in ("endless.mp3", "endless.lrc"):
        with open(os.path.join(music, HELD, "Gunna", name), "w") as file:
            file.write("x")
    store.add("swapped", "Gunna - endless", "", song_id="e1")

    state = make_check().state()

    assert state["held"] == 1
    assert state["swapped"] == [{"song_id": "e1", "name": "Gunna - endless", "reason": "", "at": AT}]
    assert state["only_clean"] == state["unsure"] == state["couldnt"] == []
    assert state["running"] is False and state["last_finished"] is None


def test_no_held_songs_are_counted_without_a_usable_music_folder(make_check, tmp_path):
    assert make_check(folder=str(tmp_path / "nowhere")).state()["held"] == 0


def test_a_song_heard_clean_but_not_swapped_is_swapped_by_the_next_check_without_hearing_it(make_check, store):
    # Its swap couldn't be made - with no music folder set, say - so it's tried again.
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.add("couldnt", "Travis Scott - SICKO MODE (Clean)", "no music folder is set", song_id="d1")
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))

    check.start()
    finished(check)

    assert check.fakes.ears.heard == []
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


def test_a_queued_swap_whose_file_has_changed_since_is_heard_rather_than_swapped(make_check, store):
    # Queued to swap, then a new copy landed in its place before the check reached it: the
    # copy there now has never been heard, so it's heard, never set aside unheard.
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.save_check({"running": True, "done": 0, "total": 1, "current": None, "queue": [{**SICKO, "swap": True}],
                      "last_finished": None})
    library = FakeLibrary({"Astro": [SICKO]}, files={"d1": {"size": 9999, "updated": "2026-11-17T09:00:00Z"}})
    check = make_check(library=library)

    check.resume()

    assert finished(check)["done"] == 1
    assert check.fakes.ears.heard == ["d1"] and check.fakes.swapper.swaps == []


def test_a_queued_swap_of_a_song_left_out_before_decision_0044_is_swapped_once_more(make_check, store):
    # Such an entry has no held copies: the original is still in the library, clean.
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.save_check({"running": True, "done": 0, "total": 1, "current": None, "queue": [{**SICKO, "swap": True}],
                      "last_finished": None})
    store.add("only_clean", "Travis Scott - SICKO MODE (Clean)", "3 copies came down clean", song_id="d1")
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))

    check.resume()

    assert finished(check)["done"] == 1
    assert check.fakes.ears.heard == []
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


def test_a_clean_copy_landing_at_a_left_out_songs_path_is_heard_and_swapped(make_check, store):
    # The left out song's every copy is in .nova-held, so what Navidrome lists under its id is a new file.
    store.set_verdict("d1", 2048, "2026-11-01T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.add("only_clean", "Travis Scott - SICKO MODE (Clean)", "3 copies came down clean", song_id="d1",
              kept=["d1"], held=[{"original": "a.mp3", "held": "a.mp3", "sidecars": []}], at=CHECK_NOW - DAY)
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}, files={"d1": MOVED}), ears=FakeEars({"d1": CLEAN}))

    check.start()
    finished(check)

    assert check.fakes.ears.heard == ["d1"]
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


DAY = 86400
# The clock the check is made with, in make_check.
CHECK_NOW = 1763290000.0


# The file Navidrome gives now differs from the one heard: after a put-back it records the file afresh.
MOVED = {"size": 4096, "updated": "2026-11-17T05:00:00Z"}


@pytest.mark.parametrize("entry", [
    ("couldnt", {"original_back": True, "kept": ["d2"]}),
    ("unsure", {"kept": ["d2"]}),
    ("unsure", {"kept": ["x1"]}),
    ("couldnt", {"original_back": True, "kept": ["x1"]}),
])
def test_a_clean_original_back_in_the_library_is_swapped_whatever_an_old_entry_says_of_it(make_check, store, entry):
    # Before 0044 a swap which ended with the original put back was left alone for 7 or 30 days. Now the original
    # is never put back, so an entry like that is the old Nova's, and its clean original is swapped at once.
    kind, extra = entry
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.add(kind, "Travis Scott - SICKO MODE (Clean)", "heard 2 of its 10 swears", song_id="d1",
              at=CHECK_NOW - DAY, **extra)
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))

    check.start()

    assert finished(check)["total"] == 1
    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


def test_an_entry_without_copies_or_a_time_doesnt_hold_a_swap_back(make_check, store):
    # Ears' own unsure entry and a plain couldnt keep no copies, and one with copies but no time is old.
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.add("unsure", "Other", "heard 2 of its 10 swears", song_id="d1", at=CHECK_NOW)
    store.add("couldnt", "Travis Scott - SICKO MODE (Clean)", "Navidrome still lists it", song_id="d1")
    store.add("couldnt", "Another", "why", song_id="d1", kept=["d1"], at=None)
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))

    check.start()
    finished(check)

    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]


@pytest.mark.parametrize("swap", [{"song_id": "d1"}, {"song_id": "x1", "copy": {"id": "d1"}},
                                  {"song_id": "x1", "copy": {"id": "x2"}, "pending": [{"id": "d1"}]}])
def test_a_song_a_saved_swap_is_handling_is_left_to_it(make_check, store, swap):
    store.save_swap({"key": "k1", "name": "Travis Scott - SICKO MODE", "stage": "watching", **swap})
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}), ears=FakeEars({"d1": CLEAN}))

    check.start()

    assert finished(check)["done"] == 1
    assert check.fakes.ears.heard == [] and check.fakes.swapper.swaps == []


def test_the_page_sees_the_check_listing_then_checking(make_check):
    check = make_check()
    seen = []
    check.fakes.library.on_album = lambda: seen.append((check.state()["phase"], check.state()["current"]))
    check.fakes.ears.on_hear = lambda song: seen.append((check.state()["phase"], check.state()["current"]))

    check.start()
    state = finished(check)

    assert seen[0] == ("listing", None) and seen[1] == ("checking", "Artist - Known")
    assert state["phase"] is None


# Starting and stopping

def test_a_check_wont_start_while_one_is_running(make_check):
    release = threading.Event()
    check = make_check()
    check.fakes.ears.on_hear = lambda song: release.wait(5)

    check.start()
    try:
        assert check.start() == {"success": False, "message": "The library check is already running."}
    finally:
        release.set()
    finished(check)
    assert check.fakes.ears.heard == ["a1", "b1", "c1", "d1", "e1"]


def test_a_check_wont_start_without_navidrome(store, music):
    check = CleanCheck(FakeEars(), FakeSwapper(), store, lambda: None, lambda: MusicFolder(music))
    assert check.start() == {"success": False, "message": "Checking the library needs Navidrome, which isn't set up. "
                                                          "Add its address and user under Music, and its password under Keys."}
    assert check._thread is None


def test_with_clean_songs_switched_off_the_check_wont_start_and_says_where_the_switch_is(make_check):
    check = make_check(switch={"on": False})

    assert check.start() == {"success": False, "message": clean_check.SWITCHED_OFF}
    assert clean_check.SWITCHED_OFF == ("Keeping clean songs out is switched off. Switch on \"Keep clean songs out of "
                                        "the library\" under Music, to check the library.")
    assert check._thread is None and check.fakes.ears.heard == []


def test_with_clean_songs_switched_off_a_check_saved_by_a_restart_isnt_carried_on(make_check, store):
    store.save_check({"running": True, "done": 3, "total": 5, "current": None, "queue": [SICKO, ENDLESS],
                      "last_finished": None})
    check = make_check(switch={"on": False})

    check.resume()

    assert check._thread is None and check.fakes.ears.heard == []


def test_switching_clean_songs_off_ends_a_check_after_the_song_its_on(make_check):
    check = make_check()
    check.fakes.ears.on_hear = lambda song: check.fakes.switch.update(on=False)

    check.start()
    state = finished(check)

    assert check.fakes.ears.heard == ["a1"] and check.fakes.swapper.retries == []
    assert state["running"] is False and state["paused"] is False


def test_stop_ends_the_check_after_the_song_its_on(make_check, store):
    check = make_check()
    stopped = []
    check.fakes.ears.on_hear = lambda song: stopped.append(check.stop()) if not stopped else None

    check.start()
    state = finished(check)

    assert stopped == [{"success": True, "message": "The library check will stop after this song."}]
    assert check.fakes.ears.heard == ["a1"]
    assert state["running"] is False and state["done"] == 1 and state["last_finished"] is None
    # Stopped by the user, so the next start of Nova doesn't carry it on.
    assert store.check()["running"] is False and store.check()["queue"] is None
    assert check.stop() == {"success": False, "message": "The library check isn't running."}


def test_a_check_started_again_after_a_stop_runs_from_the_start(make_check):
    check = make_check()
    check.fakes.ears.on_hear = lambda song: check.stop()
    check.start()
    finished(check)

    check.fakes.ears.on_hear = None
    check.start()
    assert finished(check)["done"] == 5
    assert check.fakes.ears.heard == ["a1", "a1", "b1", "c1", "d1", "e1"]


def test_a_check_waits_while_a_download_is_heard(make_check):
    check = make_check(ears=FakeEars(busy=[True, True]))
    check.start()
    finished(check)
    assert check.fakes.waits == [5, 5]
    assert check.fakes.ears.heard == ["a1", "b1", "c1", "d1", "e1"]


def test_a_stop_while_waiting_for_a_download_ends_the_check_without_hearing_more(make_check):
    check = make_check(ears=FakeEars(busy=[True, True, True]))
    check.fakes.waits = waits = []

    def wait(seconds):
        waits.append(seconds)
        check.stop()
        return True

    check._wait = wait
    check.start()

    assert finished(check)["done"] == 0
    assert check.fakes.ears.heard == [] and waits == [5]


# Carrying on after a restart

def test_a_check_stopped_by_a_restart_carries_on_from_its_saved_queue(make_check, store):
    store.save_check({"running": True, "done": 3, "total": 5, "current": "Travis Scott - SICKO MODE (Clean)",
                      "queue": [SICKO, ENDLESS], "last_finished": 1763000000.0})
    check = make_check(ears=FakeEars({"d1": CLEAN}))

    check.resume()
    state = finished(check)

    assert check.fakes.ears.heard == ["d1", "e1"]
    assert check.fakes.library.pages == []
    assert [swap[0] for swap in check.fakes.swapper.swaps] == ["d1"]
    assert state["done"] == 5 and state["total"] == 5 and state["last_finished"] == 1763290000.0


def test_a_check_cut_short_while_listing_lists_again(make_check, store):
    store.save_check({"running": True, "done": 0, "total": 0, "current": None, "queue": None, "last_finished": None})
    check = make_check()
    check.resume()
    assert finished(check)["done"] == 5


@pytest.mark.parametrize("saved", [{}, {"running": False, "done": 5, "total": 5, "queue": None,
                                        "last_finished": 1763000000.0}])
def test_a_check_not_running_when_nova_stopped_isnt_carried_on(make_check, store, saved):
    if saved:
        store.save_check(saved)
    check = make_check()
    check.resume()
    assert check._thread is None and check.fakes.ears.heard == []


def test_as_nova_stops_the_check_is_kept_to_carry_on_and_the_song_cut_short_is_heard_again(make_check, store):
    # The worker is closed under the song being heard, which comes back not judged.
    ears = FakeEars({"a1": Verdict("not_judged", 0, 0, "the listening worker stopped")})
    check = make_check(ears=ears)
    ears.on_hear = lambda song: check.close()

    check.start()
    finished(check)

    saved = store.check()
    assert saved["running"] is True and saved["done"] == 0
    assert [song["id"] for song in saved["queue"]] == ["a1", "b1", "c1", "d1", "e1"]
    assert ears.heard == ["a1"]


def test_a_clean_song_heard_as_nova_stops_is_heard_again_rather_than_swapped(make_check, store):
    ears = FakeEars({"a1": CLEAN})
    check = make_check(ears=ears)
    ears.on_hear = lambda song: check.close()

    check.start()
    finished(check)

    assert check.fakes.swapper.swaps == []
    assert store.check()["queue"][0]["id"] == "a1"


def test_a_swap_stopped_as_nova_stops_leaves_its_song_to_be_heard_again(make_check, store):
    # Its saved swap is carried on, or ended if nothing had moved yet; heard again, the song
    # is either swapped afresh or, set aside already, no longer there to hear.
    swapper = FakeSwapper()
    check = make_check(ears=FakeEars({"a1": CLEAN}), swapper=swapper)

    def stopping(song, wanted, satellite, quiet, fetch=True):
        check.close()
        return Outcome("stopped")

    swapper.swap = stopping
    check.start()
    finished(check)

    assert store.check()["running"] is True and store.check()["queue"][0]["id"] == "a1"


# Failures

UNREACHABLE = Verdict("not_judged", 0, 0, "couldn't reach Navidrome (ConnectionError)")
PAUSED = "Navidrome couldn't be reached, so the library check stopped here and carries on next time."


def test_a_library_out_of_reach_is_listed_again_each_minute_then_carried_on_next_time(make_check, store):
    library = FakeLibrary({"One": [ENDLESS]}, fails=requests.ConnectionError("http://secret?t=token"))
    check = make_check(library=library)

    check.start()
    state = finished(check)

    # Tried, and ten times more a minute apart.
    assert len(library.pages) == 11 and check.fakes.waits == [60] * 10
    assert state["running"] is False and state["last_finished"] is None and state["error"] == PAUSED
    assert state["paused"] is True and state["phase"] is None
    assert "token" not in str(store.check())

    # Carried on as Nova starts again, once Navidrome is there.
    library.failures = 0
    again = make_check(library=library)
    again.resume()
    assert finished(again)["done"] == 1 and again.fakes.ears.heard == ["e1"]


class FileOutOfReach(FakeLibrary):
    """Navidrome which can list its albums but, for a while, not give a song's file: as it starts after the machine it runs on restarts."""

    def __init__(self, albums, failures):
        super().__init__(albums)
        self.file_failures = failures

    def song_file(self, song_id):
        if self.file_failures:
            self.file_failures -= 1
            raise NavidromeLibrary._cant_ask("the song's file", requests.ConnectionError("http://secret?t=token"))
        return super().song_file(song_id)


def test_a_songs_file_out_of_reach_while_listing_lists_again(make_check, store):
    # Taken for a song to hear, it would be heard as not judged; the listing waits instead.
    store.set_verdict("e1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Gunna - endless")
    library = FileOutOfReach({"One": [ENDLESS]}, failures=1)
    check = make_check(library=library)

    check.start()
    state = finished(check)

    assert library.pages == [0, 0] and check.fakes.waits == [60]
    assert state["total"] == 0 and check.fakes.ears.heard == []


def test_a_queued_swaps_file_out_of_reach_is_tried_again(make_check, store):
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.save_check({"running": True, "done": 0, "total": 1, "current": None, "queue": [{**SICKO, "swap": True}],
                      "last_finished": None})
    check = make_check(library=FileOutOfReach({"Astro": [SICKO]}, failures=1))

    check.resume()

    assert finished(check)["done"] == 1 and check.fakes.waits == [60]
    assert [swap[0] for swap in check.fakes.swapper.swaps] == ["d1"]


@pytest.mark.parametrize("what", ["the song's file", "the lyrics", "the song's audio"])
@pytest.mark.parametrize("error", ["ConnectionError", "ReadTimeout", "HTTPError 502"])
def test_navidrome_out_of_reach_is_known_by_the_librarys_own_words(what, error):
    if error == "HTTPError 502":
        response = requests.Response()
        response.status_code = 502
        failure = requests.HTTPError(response=response)
    else:
        failure = getattr(requests, error)("http://secret?t=token")

    assert clean_check.OUT_OF_REACH.match(str(NavidromeLibrary._cant_ask(what, failure)))


def test_a_library_which_answers_with_an_error_isnt_listed_again_till_next_time(make_check, store):
    check = make_check(library=FakeLibrary({}, fails=NavidromeError("Wrong username or password", 40)))
    check.start()
    state = finished(check)

    assert check.fakes.waits == [] and state["paused"] is True
    assert state["error"] == ("Navidrome couldn't list the songs (Wrong username or password), "
                              "so the library check stopped here and carries on next time.")


def test_a_song_heard_while_navidrome_is_out_of_reach_is_heard_again_each_minute(make_check):
    check = make_check(ears=FakeEars({"a1": [UNREACHABLE, UNREACHABLE, EXPLICIT]}))

    check.start()
    state = finished(check)

    assert check.fakes.ears.heard == ["a1", "a1", "a1", "b1", "c1", "d1", "e1"]
    assert check.fakes.waits == [60, 60]
    assert state["done"] == 5 and state["last_finished"] == 1763290000.0 and state["error"] is None


def test_a_check_with_navidrome_gone_pauses_with_its_queue_and_carries_on_next_time(make_check, store):
    # As after the home server restarts, with the brain up before Navidrome: no song is used up, and the
    # check isn't called finished.
    ears = FakeEars({song: UNREACHABLE for song in ("a1", "b1", "c1", "d1", "e1")})
    check = make_check(ears=ears)
    library = check.fakes.library

    check.start()
    state = finished(check)

    assert ears.heard == ["a1"] * 11 and check.fakes.waits == [60] * 10
    assert state["running"] is False and state["paused"] is True and state["error"] == PAUSED
    assert state["last_finished"] is None and state["done"] == 0 and state["total"] == 5
    assert [song["id"] for song in store.check()["queue"]] == ["a1", "b1", "c1", "d1", "e1"]

    # Carried on from its queue as Nova starts again, not listed afresh.
    again = make_check(library=library)
    again.resume()
    state = finished(again)
    assert again.fakes.ears.heard == ["a1", "b1", "c1", "d1", "e1"] and library.pages == [0]
    assert state["done"] == 5 and state["paused"] is False and state["error"] is None


def test_a_check_whose_listening_isnt_working_pauses_with_its_queue_and_says_why(make_check, store):
    # A broken worker or ffmpeg would otherwise have each song fail, night after night.
    ears = FakeEars()
    check = make_check(ears=ears)
    ears.on_hear = lambda song: setattr(ears, "broken", "the listening stopped part way through") \
        if song["id"] == "b1" else None

    check.start()
    state = finished(check)

    assert ears.heard == ["a1", "b1"]
    assert state["paused"] is True and state["done"] == 2
    assert state["error"] == ("Listening isn't working (the listening stopped part way through), so the "
                              "library check stopped here and carries on next time.")
    assert [song["id"] for song in store.check()["queue"]] == ["c1", "d1", "e1"]


def test_start_carries_a_paused_check_on_from_its_queue(make_check, store):
    store.save_check({"running": False, "paused": True, "done": 3, "total": 5, "current": None,
                      "queue": [SICKO, ENDLESS], "last_finished": None, "error": PAUSED})
    check = make_check()

    assert check.start()["success"] is True
    state = finished(check)

    assert check.fakes.ears.heard == ["d1", "e1"] and check.fakes.library.pages == []
    assert state["done"] == 5 and state["total"] == 5


def test_stop_drops_a_paused_check_so_the_next_starts_afresh(make_check, store):
    # The page's way to give up on a check paused for Navidrome, rather than carry it on.
    store.save_check({"running": False, "paused": True, "done": 3, "total": 5, "current": None,
                      "queue": [SICKO, ENDLESS], "last_finished": 1763000000.0, "error": PAUSED})
    check = make_check()

    assert check.stop() == {"success": True, "message": "The paused library check is dropped."}

    state = check.state()
    assert state["paused"] is False and state["error"] is None and state["last_finished"] == 1763000000.0
    assert store.check()["paused"] is False and store.check()["queue"] is None
    # Nothing is left for Nova's next start to carry on, and Start checks the whole library.
    check.resume()
    assert check._thread is None
    assert check.stop() == {"success": False, "message": "The library check isn't running."}
    check.start()
    finished(check)
    assert check.fakes.ears.heard == ["a1", "b1", "c1", "d1", "e1"]


def test_a_stop_while_waiting_for_navidrome_ends_the_check(make_check, store):
    check = make_check(ears=FakeEars({"a1": UNREACHABLE}))

    def wait(seconds):
        check.stop()
        return True

    check._wait = wait
    check.start()
    state = finished(check)

    assert check.fakes.ears.heard == ["a1"]
    assert state["paused"] is False and store.check()["queue"] is None


def test_a_stop_during_the_last_try_for_a_song_ends_the_check_rather_than_pausing_it(make_check, store):
    ears = FakeEars({"a1": UNREACHABLE})
    check = make_check(ears=ears)
    ears.on_hear = lambda song: check.stop() if len(ears.heard) == 11 else None

    check.start()
    state = finished(check)

    assert ears.heard == ["a1"] * 11
    assert state["paused"] is False and state["error"] is None and store.check()["queue"] is None


def test_a_stop_during_the_last_try_at_listing_ends_the_check_rather_than_pausing_it(make_check, store):
    library = FakeLibrary({"One": [ENDLESS]}, fails=requests.ConnectionError("made-up refusal"))
    real_call = library._call

    def call(endpoint, **params):
        if len(library.pages) == 10:
            check.stop()
        return real_call(endpoint, **params)

    library._call = call
    check = make_check(library=library)

    check.start()
    state = finished(check)

    assert len(library.pages) == 11
    assert state["paused"] is False and state["error"] is None and store.check()["queue"] is None


def test_a_surprise_part_way_ends_the_check_with_a_sentence(make_check):
    check = make_check()

    def odd():
        raise RuntimeError("odd")

    check.fakes.library.on_album = odd
    check.start()

    assert finished(check)["error"] == "Something went wrong part way through the library check, so it stopped."


def test_one_songs_surprise_doesnt_end_the_check(make_check):
    ears = FakeEars()

    def odd(song):
        if song["id"] == "b1":
            raise RuntimeError("odd")

    ears.on_hear = odd
    check = make_check(ears=ears)
    check.start()

    assert finished(check)["done"] == 5


# Without the music folder or SoulSync's admin profile

@pytest.mark.parametrize("folder_set, reason", [(False, "no music folder is set"), (True, NO_NAVIDROME)])
def test_without_the_folder_or_navidrome_a_clean_song_is_listed_unmoved_and_nothing_is_said(
        make_check, make_config, store, music, folder_set, reason):
    said = []
    swapper = Swapper(make_config(), FakeEars(), lambda: MusicFolder(music if folder_set else ""),
                      lambda: SimpleNamespace(), lambda: SimpleNamespace(), lambda: None, store,
                      lambda satellite, message: said.append(message))
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}), ears=FakeEars({"d1": CLEAN}), swapper=swapper)

    check.start()
    state = finished(check)

    assert state["couldnt"] == [{"song_id": "d1", "name": "Travis Scott - SICKO MODE (Clean)", "reason": reason,
                                 "at": AT}]
    assert state["swapped"] == [] and store.swaps() == []
    assert said == [] and not os.path.exists(os.path.join(music, HELD))


def test_the_page_is_told_what_swapping_lacks(make_check, make_config, store, music, monkeypatch):
    monkeypatch.setenv("SOULSYNC_API_KEY", "made-up-key")
    monkeypatch.delenv("SOULSYNC_ADMIN_PASSWORD", raising=False)
    folder = {"path": ""}
    settings = make_config(soulsync={"url": ""}, clean_check={"soulsync_admin": ""})
    swapper = Swapper(settings, FakeEars(), lambda: MusicFolder(folder["path"]), lambda: None, lambda: None,
                      lambda: FakeLibrary({}), store, lambda satellite, message: None)
    check = make_check(swapper=swapper)

    assert check.state()["lacks"] == "no music folder is set"
    folder["path"] = music
    assert check.state()["lacks"] == clean_swap.NO_SOULSYNC
    settings.apply({("soulsync", "url"): "http://soulsync.local:8008"})
    assert check.state()["lacks"] == clean_swap.NO_ADMIN
    settings.apply({("clean_check", "soulsync_admin"): "nova"})
    monkeypatch.setenv("SOULSYNC_ADMIN_PASSWORD", "made-up-password")
    assert check.state()["lacks"] is None


def test_an_entry_left_out_before_decision_0044_is_shown_as_couldnt_swap_until_it_holds_its_copies(make_check,
                                                                                                  store):
    store.add("only_clean", "Old - Entry", "3 copies came down clean", song_id="o1")
    store.add("only_clean", "New - Entry", "3 copies came down clean", song_id="n1",
              held=[{"original": "a.mp3", "held": "a.mp3", "sidecars": []}])

    state = make_check().state()

    assert [entry["name"] for entry in state["only_clean"]] == ["New - Entry"]
    assert [entry["name"] for entry in state["couldnt"]] == ["Old - Entry"]


# Put back (decision 0044, section 6)

ORIGINAL = "Artist/One/e1.mp3"


@pytest.fixture
def left_out(make_check, store, music):
    """
    A Left out song whose original, its lyrics and one try's copy are held, as a swap which found no
    explicit copy leaves them - and a check over a library with no songs.
    """
    folder = MusicFolder(music)
    for rel, data in ((ORIGINAL, b"the clean original"), ("Artist/One/e1.lrc", b"[00:01] words"),
                      ("Artist/One/try.mp3", b"a clean try")):
        os.makedirs(os.path.dirname(os.path.join(music, rel)), exist_ok=True)
        with open(os.path.join(music, rel), "wb") as file:
            file.write(data)
    original = {**asdict(folder.set_aside(ORIGINAL)), "id": "e1"}
    attempt = {**asdict(folder.set_aside("Artist/One/try.mp3")), "id": "t1"}
    store.set_verdict("e1", 18, "2026-11-16T10:00:00Z", CLEAN, "Gunna - endless")
    store.add("only_clean", "Gunna - endless", "every try came down clean", song_id="e1", held=[original, attempt])
    check = make_check(library=FakeLibrary({}))
    check.folder = folder
    return check


def test_put_back_returns_the_original_and_its_lyrics_scans_and_takes_it_off_the_list(left_out, store, music):
    result = left_out.put_back("e1")

    assert result["success"] is True
    assert result["message"].startswith("Gunna - endless is back in the library as explicit.")
    assert "Navidrome is scanning" in result["message"]
    with open(os.path.join(music, ORIGINAL), "rb") as file:
        assert file.read() == b"the clean original"
    assert os.path.exists(os.path.join(music, "Artist/One/e1.lrc"))
    # The try's copy stays held, and nothing is deleted.
    assert os.path.exists(os.path.join(music, HELD, "Artist/One/try.mp3"))
    assert left_out.fakes.library.scans == 1
    assert store.listed("only_clean") == []
    # His word, by the file's path and size, and the old clean verdict is gone: neither takes it out again.
    assert store.on_his_word(ORIGINAL, len(b"the clean original"))
    assert not store.on_his_word(ORIGINAL, 1)
    assert store.verdict("e1") is None


def test_put_back_takes_the_song_off_the_unsure_list(left_out, store):
    store.add("unsure", "Gunna - endless", "heard 2 of its 10 swears", song_id="e1")

    left_out.put_back("e1")

    assert store.listed("unsure") == []


def test_put_back_returns_the_copy_with_the_songs_own_id_even_when_a_try_is_listed_first(left_out, store, music):
    [entry] = store.listed("only_clean")
    store.add("only_clean", entry["name"], entry["reason"], **{**{k: v for k, v in entry.items()
                                                                  if k not in ("name", "reason")},
                                                                "held": list(reversed(entry["held"]))})

    result = left_out.put_back("e1")

    assert result["success"] is True
    with open(os.path.join(music, ORIGINAL), "rb") as file:
        assert file.read() == b"the clean original"
    assert os.path.exists(os.path.join(music, HELD, "Artist/One/try.mp3"))


def test_put_back_keeps_the_try_copies_listed_as_held_and_out_of_the_weeks_count(left_out, store, music):
    left_out.put_back("e1")

    # On the Swapped list, whose entries the page shows with their reason: the original is back, the copies
    # the tries brought are still in .nova-held and still listed. Its time is 0, so the weekly note, which
    # counts what went on the lists that week, doesn't count a put back as a swap.
    [entry] = store.listed("swapped")
    assert entry["song_id"] == "e1" and entry["at"] == 0
    assert entry["reason"] == "put back on your word; the copies its tries brought are in the holding folder"
    assert [saved["held"] for saved in entry["held"]] == ["Artist/One/try.mp3"]
    assert os.path.exists(os.path.join(music, HELD, "Artist/One/try.mp3"))


def test_put_back_with_no_tries_still_leaves_an_entry_on_the_page(left_out, store):
    [entry] = store.listed("only_clean")
    store.discard("only_clean", "e1")
    store.add("only_clean", entry["name"], entry["reason"], song_id="e1", held=[entry["held"][0]])

    left_out.put_back("e1")

    [listed] = store.listed("swapped")
    assert listed["song_id"] == "e1" and listed["at"] == 0
    # Spoken to the user, whose word it was.
    assert listed["reason"] == "put back on your word" and "held" not in listed


def test_put_back_which_cant_list_the_tries_leaves_them_listed_on_the_left_out_entry(left_out, store, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("made-up disk failure")

    monkeypatch.setattr(store, "add", refuse)

    result = left_out.put_back("e1")

    assert result["success"] is True and "couldn't take it off the Left out list" in result["message"]
    # The tries' copies are still on a list, as the entry which holds them was never taken off.
    [entry] = store.listed("only_clean")
    assert [saved["held"] for saved in entry["held"]][-1] == "Artist/One/try.mp3"


def test_put_back_moves_nothing_when_a_file_sits_at_the_original_path(left_out, store, music):
    os.makedirs(os.path.join(music, "Artist/One"), exist_ok=True)
    with open(os.path.join(music, ORIGINAL), "wb") as file:
        file.write(b"a newer file")

    result = left_out.put_back("e1")

    assert result["success"] is False
    assert result["message"].startswith(f"A file is already at {ORIGINAL}, so nothing was moved.")
    with open(os.path.join(music, ORIGINAL), "rb") as file:
        assert file.read() == b"a newer file"
    assert os.path.exists(os.path.join(music, HELD, ORIGINAL))
    assert [entry["song_id"] for entry in store.listed("only_clean")] == ["e1"]
    assert left_out.fakes.library.scans == 0
    assert not store.on_his_word(ORIGINAL, len(b"a newer file")) and store.verdict("e1") is not None


def test_put_back_says_so_when_the_original_has_left_the_holding_folder(left_out, store, music):
    os.rename(os.path.join(music, HELD, ORIGINAL), os.path.join(music, "elsewhere.mp3"))

    result = left_out.put_back("e1")

    assert result["success"] is False and "isn't in the holding folder any more" in result["message"]
    assert [entry["song_id"] for entry in store.listed("only_clean")] == ["e1"]


def test_put_back_is_only_for_a_left_out_entry_which_holds_its_original(left_out, store):
    assert left_out.put_back("nope") == {"success": False, "message": "That song isn't on the Left out list."}
    # One saved before 0044 has its original still in the library, so there is nothing to put back.
    store.add("only_clean", "Old - Entry", "kept", song_id="o1")
    assert left_out.put_back("o1") == {"success": False, "message": "That song isn't on the Left out list."}
    assert {entry["song_id"] for entry in store.listed("only_clean")} == {"e1", "o1"}


def test_put_back_is_refused_while_a_swap_is_asking_for_the_song(left_out, store, music):
    store.save_swap({"key": "k", "song_id": "e1", "name": "Gunna - endless", "stage": "watching"})

    result = left_out.put_back("e1")

    assert result["success"] is False and "being asked for again" in result["message"]
    assert os.path.exists(os.path.join(music, HELD, ORIGINAL))


def test_put_back_is_refused_while_the_swapper_is_starting_or_running_on_the_song(left_out, store, music):
    # Before any swap is saved the swapper already has the song in hand.
    left_out.fakes.swapper.busy.add("e1")

    result = left_out.put_back("e1")

    assert result["success"] is False and "being asked for again" in result["message"]
    assert os.path.exists(os.path.join(music, HELD, ORIGINAL)) and store.listed("only_clean")


def test_put_back_holds_the_song_against_a_retry_and_gives_it_back(left_out, store):
    seen = []
    left_out.fakes.swapper.on_hold = lambda song_id: seen.append(song_id)

    left_out.put_back("e1")

    assert seen == ["e1"] and left_out.fakes.swapper.busy == set()


def test_put_back_looks_again_once_it_holds_the_song_in_case_a_retry_ended_just_before(left_out, store, music):
    # A retry which ended swapped between Put back's first look and its hold has taken the entry off the list.
    left_out.fakes.swapper.on_hold = lambda song_id: store.discard("only_clean", song_id)

    result = left_out.put_back("e1")

    assert result == {"success": False, "message": "That song isn't on the Left out list."}
    assert os.path.exists(os.path.join(music, HELD, ORIGINAL)) and left_out.fakes.swapper.busy == set()
    assert not store.on_his_word(ORIGINAL, len(b"the clean original"))


def test_put_back_says_when_navidrome_couldnt_be_asked_to_scan_and_still_puts_it_back(left_out, store, music):
    left_out.fakes.library.scan_refused = True

    result = left_out.put_back("e1")

    assert result["success"] is True and "Navidrome couldn't be asked to scan" in result["message"]
    assert os.path.exists(os.path.join(music, ORIGINAL)) and store.listed("only_clean") == []


def test_put_back_without_a_usable_music_folder_moves_nothing(make_check, left_out, store, music, tmp_path):
    check = make_check(library=FakeLibrary({}), folder=str(tmp_path / "nowhere"))

    result = check.put_back("e1")

    assert result["success"] is False and result["message"].startswith("Couldn't put Gunna - endless back:")
    assert os.path.exists(os.path.join(music, HELD, ORIGINAL)) and store.listed("only_clean")


# Asking again for Left out songs (decision 0044, section 5)

NOW = 1763290000.0
DAY = 24 * 3600


def left_out_entry(store, song_id, name, at, **extra):
    store.add("only_clean", name, "every try came down clean", song_id=song_id, at=at,
              held=[{"original": f"A/{song_id}.mp3", "held": f"A/{song_id}.mp3", "sidecars": [], "id": song_id}],
              **extra)


def test_the_check_asks_again_for_each_left_out_song_last_tried_30_days_ago_after_the_library(make_check, store):
    left_out_entry(store, "l1", "A - Listed Long Ago", NOW - 31 * DAY)
    left_out_entry(store, "l2", "A - Tried Lately", NOW - 90 * DAY, tried=NOW - 29 * DAY)
    left_out_entry(store, "l3", "A - Listed Lately", NOW - 5 * DAY)
    left_out_entry(store, "l4", "A - Tried Long Ago", NOW - 90 * DAY, tried=NOW - 30 * DAY)
    store.add("only_clean", "Old - Entry", "kept", song_id="l5", at=NOW - 90 * DAY)
    check = make_check()
    order = []
    check.fakes.ears.on_hear = lambda song: order.append(f"heard {song['id']}")
    check.fakes.swapper.on_retry = lambda entry: order.append(f"retried {entry['song_id']}")

    check.start()
    finished(check)

    # Those without copies held (from before 0044) are swapped, not asked for again; the others are
    # asked for when their last try - or, with none, their listing - is 30 days ago or more.
    assert sorted(check.fakes.swapper.retries) == ["l1", "l4"]
    assert order[-2:] == ["retried l1", "retried l4"] or order[-2:] == ["retried l4", "retried l1"]
    assert all(item.startswith("heard") for item in order[:-2])


def test_asking_again_waits_for_a_download_being_heard_and_ends_with_a_stop(make_check, store):
    for number in (1, 2, 3):
        left_out_entry(store, f"l{number}", f"A - Song {number}", NOW - 40 * DAY)
    check = make_check(library=FakeLibrary({}), ears=FakeEars(busy=[True, False]))
    # Stop pressed as the first is asked for: the second and third are left for the next check.
    check.fakes.swapper.on_retry = lambda entry: check.stop()

    check.start()
    state = finished(check)

    # The list is newest first, so l3 is asked for first.
    assert check.fakes.swapper.retries == ["l3"]
    assert check.fakes.waits == [clean_check.BUSY_POLL]
    assert state["running"] is False and state["current"] is None


def test_a_check_which_stops_before_its_songs_are_done_asks_for_none_again(make_check, store):
    left_out_entry(store, "l1", "A - Song", NOW - 40 * DAY)
    check = make_check()
    check.fakes.ears.on_hear = lambda song: check.stop()

    check.start()
    finished(check)

    assert check.fakes.swapper.retries == []


def test_a_left_out_song_put_back_or_swapped_meanwhile_isnt_asked_for(make_check, store):
    left_out_entry(store, "l1", "A - First", NOW - 40 * DAY)
    left_out_entry(store, "l2", "A - Second", NOW - 40 * DAY)
    check = make_check(library=FakeLibrary({}))
    # Whichever is asked for first, the other is put back as it is.
    check.fakes.swapper.on_retry = lambda entry: store.discard("only_clean", "l1" if entry["song_id"] == "l2" else "l2")

    check.start()
    finished(check)

    assert len(check.fakes.swapper.retries) == 1


@pytest.mark.parametrize("how", ["judged", "his word"])
def test_a_left_out_song_with_an_explicit_copy_in_the_library_now_isnt_asked_for_again(make_check, store, how):
    # Downloaded since under another id, or put there by hand: SoulSync would drop the request as owned.
    left_out_entry(store, "l1", "A - Song", NOW - 40 * DAY, title="Song", artist="A")
    if how == "judged":
        store.set_verdict("x9", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "A - Song")
    else:
        store.give_word("Artist/One/x9.mp3", 4096, "A - Song")
    check = make_check(library=FakeLibrary({"Album": [{"id": "x9", "title": "Song", "artist": "A"}]}))

    check.start()
    finished(check)

    assert check.fakes.swapper.retries == []
    assert store.listed("only_clean") == []
    [entry] = store.listed("swapped")
    assert (entry["name"], entry["reason"]) == ("A - Song", "the explicit version is already in the library")
    # Its copies stay held, and listed: the only record of where they are. Not counted as this week's swap.
    assert entry["held"][0]["held"] == "A/l1.mp3" and entry["at"] == 0


def test_a_left_out_song_whose_copy_in_the_library_isnt_explicit_is_asked_for_again(make_check, store):
    left_out_entry(store, "l1", "A - Song", NOW - 40 * DAY, title="Song", artist="A")
    store.set_verdict("x9", 4096, "2026-11-16T10:00:00Z", Verdict("too_few", 2, 0), "A - Song")
    check = make_check(library=FakeLibrary({"Album": [{"id": "x9", "title": "Song", "artist": "A"}]}))

    check.start()
    finished(check)

    assert check.fakes.swapper.retries == ["l1"] and store.listed("swapped") == []


# Judging the library once more (decision 0044, section 7)

TEN_SWEARS = "\n".join(["fuck this", "shit that", "bitch please", "fuck it", "shit no"] * 2)
ONE_SWEAR = "fuck this\nla la"


def judged_the_old_way(store, song_id, verdict, name):
    """A verdict as an earlier Nova kept it: the same file as the library has now, and no method number."""
    store.set_verdict(song_id, 4096, "2026-11-16T10:00:00Z", verdict, name)
    store._state["verdicts"][song_id].pop("method")


@pytest.fixture
def old_library(store, make_check, make_config, monkeypatch):
    """
    A check, with real Ears, over four songs the library already judged: one heard explicit, one checked by
    hand, one compared explicit, one counted too few swears. Deezer lists nothing and is asked about each song it
    is asked about, noted in 'asked'; the listening worker must never be used.
    """
    songs = [{"id": f"h{number}", "title": title, "artist": "Artist", "album": "One", "duration": 120}
             for number, title in ((1, "Heard Explicit"), (2, "By Hand"), (3, "Compared"), (4, "Too Few"))]
    asked = []
    monkeypatch.setattr(clean_swap, "decode", lambda audio: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(deezer, "versions", lambda artist, title, duration: asked.append(title) or [])
    lyrics = {"h1": TEN_SWEARS, "h2": TEN_SWEARS, "h3": TEN_SWEARS, "h4": ONE_SWEAR}
    library = FakeLibrary({"One": songs})
    listener = SimpleNamespace(lock=threading.RLock(), transcribe=lambda *args, **kwargs: pytest.fail("listened"))
    ears = Ears(make_config(), lambda: library, listener,
                lambda _library: SimpleNamespace(for_song=lambda song: (lyrics[song["id"]], "navidrome")), store)
    judged_the_old_way(store, "h1", Verdict("explicit", 10, 9), "Artist - Heard Explicit")
    judged_the_old_way(store, "h2", Verdict("explicit", 10, 10, "checked by hand 20 Nov 2026: matches an explicit copy"),
                       "Artist - By Hand")
    judged_the_old_way(store, "h3", Verdict("explicit", 10, 0, how="compared", detail="explicit release 0.98 matches"),
                       "Artist - Compared")
    judged_the_old_way(store, "h4", Verdict("too_few", 1, 0), "Artist - Too Few")
    check = make_check(library=library, ears=ears)
    check.asked = asked
    return check


def test_the_first_check_judges_again_what_was_heard_or_wasnt_explicit_and_leaves_hand_and_compared_ones(
        old_library, store):
    old_library.start()
    state = finished(old_library)

    # Compared with Deezer: the heard explicit one and the too few one. Not the hand one, nor the one
    # compared as explicit before. The ear's verdict is reused where the comparison says nothing.
    assert sorted(old_library.asked) == ["Heard Explicit", "Too Few"]
    assert state["done"] == 2 and state["total"] == 2
    assert store.verdict("h1")["verdict"]["kind"] == "explicit" and store.verdict("h1")["method"] == clean_store.METHOD
    assert store.verdict("h4")["method"] == clean_store.METHOD
    reason = store.verdict("h2")["verdict"]["reason"]
    assert reason.startswith("checked by hand") and "method" not in store.verdict("h2")
    assert "method" not in store.verdict("h3")
    assert old_library.fakes.swapper.swaps == []


def test_a_second_check_doesnt_judge_them_again(old_library, store):
    old_library.start()
    finished(old_library)
    old_library.asked.clear()

    old_library.start()
    state = finished(old_library)

    assert old_library.asked == [] and state["total"] == 0


def test_a_check_stopped_part_way_leaves_the_rest_to_be_judged_next_time(old_library, store, monkeypatch):
    def stopping(artist, title, duration):
        # Stop pressed while the first song is judged: the check ends once that song is done.
        old_library.stop()
        old_library.asked.append(title)
        return []

    monkeypatch.setattr(deezer, "versions", stopping)
    old_library.start()
    finished(old_library)
    judged = [song for song in ("h1", "h4") if store.verdict(song).get("method") == clean_store.METHOD]
    assert len(judged) == 1

    old_library.asked.clear()
    monkeypatch.setattr(deezer, "versions", lambda artist, title, duration: old_library.asked.append(title) or [])
    old_library.start()
    finished(old_library)

    assert len(old_library.asked) == 1
    assert all(store.verdict(song).get("method") == clean_store.METHOD for song in ("h1", "h4"))


def test_a_song_whose_comparison_failed_isnt_stamped_with_the_new_method_and_is_compared_again(old_library, store,
                                                                                                monkeypatch):
    def failing(artist, title, duration):
        raise deezer.DeezerError("Deezer isn't answering")

    monkeypatch.setattr(deezer, "versions", failing)
    old_library.start()
    finished(old_library)

    # h1's ear verdict was reused and h4 (one swear) judged too few: neither says the comparison was made.
    for song_id in ("h1", "h4"):
        assert "method" not in store.verdict(song_id) and store.rejudge_due(song_id)

    monkeypatch.setattr(deezer, "versions", lambda artist, title, duration: old_library.asked.append(title) or [])
    old_library.start()
    finished(old_library)

    assert sorted(old_library.asked) == ["Heard Explicit", "Too Few"]
    assert all(store.verdict(song_id)["method"] == clean_store.METHOD for song_id in ("h1", "h4"))


def test_a_check_asks_again_for_at_most_five_left_out_songs_the_longest_waiting_first(make_check, store):
    for number in range(1, 8):
        left_out_entry(store, f"l{number}", f"A - Song {number}", NOW - (30 + number) * DAY)
    check = make_check(library=FakeLibrary({}))

    check.start()
    finished(check)

    # l7 has waited longest; l2 and l1 wait for the next night.
    assert check.fakes.swapper.retries == ["l7", "l6", "l5", "l4", "l3"]


def test_the_pages_stop_is_what_cuts_a_retrys_watch_short(make_check, store):
    left_out_entry(store, "l1", "A - Song", NOW - 40 * DAY)
    check = make_check(library=FakeLibrary({}))

    check.start()
    finished(check)
    [cancel] = check.fakes.swapper.cancels
    assert cancel() is False
    check._stop_asked.set()
    assert cancel() is True


def test_a_clean_copy_left_beside_an_explicit_one_is_only_taken_out_never_fetched_for(make_check, store):
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    store.mark_take_out("d1")
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))

    check.start()
    finished(check)

    assert check.fakes.swapper.swaps == [("d1", Wanted("SICKO MODE", "Travis Scott", "track"), None, True)]
    assert check.fakes.swapper.fetches == [False]


def test_any_other_clean_song_is_swapped_with_a_fetch(make_check, store):
    store.set_verdict("d1", 4096, "2026-11-16T10:00:00Z", CLEAN, "Travis Scott - SICKO MODE (Clean)")
    check = make_check(library=FakeLibrary({"Astro": [SICKO]}))

    check.start()
    finished(check)

    assert check.fakes.swapper.fetches == [True]


# The switch, kept on for an install which already kept clean songs out

@pytest.fixture
def own_settings(tmp_path):
    """The install's own settings file, naming one setting, as setup.sh and the page leave it."""
    path = tmp_path / "config.yaml"
    path.write_text("# This install's own settings\nmusic:\n  player: navidrome\n")
    return path


def test_an_install_which_already_judged_songs_keeps_clean_songs_out_after_the_update(store, own_settings,
                                                                                    make_config):
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Known")
    config = make_config(clean_check={"enabled": False})

    clean_check.keep_switched_on(config, store, str(own_settings))

    saved = yaml.safe_load(own_settings.read_text())
    assert saved == {"music": {"player": "navidrome"}, "clean_check": {"enabled": True}}
    assert config.section("clean_check")["enabled"] is True
    # Once only: switched off on the page afterwards - the line dropped, as off is the default - it stays off.
    own_settings.write_text("music:\n  player: navidrome\n")
    clean_check.keep_switched_on(make_config(clean_check={"enabled": False}), store, str(own_settings))
    assert yaml.safe_load(own_settings.read_text()) == {"music": {"player": "navidrome"}}


def test_a_new_install_starts_with_clean_songs_switched_off(store, own_settings, make_config):
    config = make_config(clean_check={"enabled": False})

    clean_check.keep_switched_on(config, store, str(own_settings))

    assert yaml.safe_load(own_settings.read_text()) == {"music": {"player": "navidrome"}}
    assert config.section("clean_check")["enabled"] is False
    # Switched on and off again later, after it has judged songs: still the user's choice.
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Known")
    clean_check.keep_switched_on(config, store, str(own_settings))
    assert yaml.safe_load(own_settings.read_text()) == {"music": {"player": "navidrome"}}


def test_while_the_update_can_be_taken_back_the_switch_is_on_but_not_written(store, own_settings, make_config,
                                                                             tmp_path):
    # The version before refuses a setting it doesn't know, so a take-back to it would never start again.
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Known")
    update = tmp_path / "update"
    update.mkdir()
    (update / "previous").write_text("0123abcd\n")
    before = own_settings.read_text()
    config = make_config(clean_check={"enabled": False})

    clean_check.keep_switched_on(config, store, str(own_settings), update_folder=str(update))

    assert own_settings.read_text() == before and not os.path.exists(str(own_settings) + ".bak")
    assert config.section("clean_check")["enabled"] is True
    assert not store.done_once(clean_check.SWITCH_KEPT_ON)

    # The next start, once the new code has held and previous is gone, writes it and marks the step.
    (update / "previous").unlink()
    clean_check.keep_switched_on(make_config(clean_check={"enabled": False}), store, str(own_settings),
                                 update_folder=str(update))
    assert yaml.safe_load(own_settings.read_text())["clean_check"] == {"enabled": True}
    assert store.done_once(clean_check.SWITCH_KEPT_ON)


def test_the_settings_file_as_it_was_is_kept_beside_it_when_the_switch_is_written(store, own_settings, make_config,
                                                                                  tmp_path):
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Known")
    before = own_settings.read_text()

    clean_check.keep_switched_on(make_config(clean_check={"enabled": False}), store, str(own_settings),
                                 update_folder=str(tmp_path / "update"))

    # As the settings page and the kept defaults keep it, readable by this user only.
    backup = str(own_settings) + ".bak"
    assert open(backup).read() == before and os.stat(backup).st_mode & 0o777 == 0o600


def test_an_install_which_named_the_switch_itself_is_left_as_it_said(store, own_settings, make_config):
    store.set_verdict("a1", 4096, "2026-11-16T10:00:00Z", EXPLICIT, "Artist - Known")
    own_settings.write_text("clean_check:\n  enabled: false\n")

    clean_check.keep_switched_on(make_config(clean_check={"enabled": False}), store, str(own_settings))

    assert yaml.safe_load(own_settings.read_text()) == {"clean_check": {"enabled": False}}
