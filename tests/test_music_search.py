"""
Music Search Test
Checks the search Home Assistant and Nova's page show (decision 0048): SoulSync's songs as
rows, clean ones dropped by their words and by Deezer's mark, other versions labelled, Nova's
best match first, where each song stands, a Get handed to Downloads for the phone, and Home
Assistant's one shared Board of eight slots. Fakes stand in for SoulSync, Deezer and Downloads,
so nothing real is asked; threads are waited on by joins and events, never by sleeps.
"""

import logging
import threading
from types import SimpleNamespace

import pytest

from voice_assistant import music_search
from voice_assistant.clean_ear import Verdict
from voice_assistant.clean_store import CleanStore
from voice_assistant.deezer import DeezerError
from voice_assistant.downloads import NOT_SET_UP, PHONE, Downloads, Wanted
from voice_assistant.navidrome import _asked_for
from voice_assistant.music_search import (FAILED, GET, GETTING, IN_LIBRARY, NOTHING_FOUND, SEARCH_FAILED, Board,
                                          Found, MusicSearch, Row)
from voice_assistant.soulsync import KEY_REFUSED, NOT_ANSWERING, SEARCH_MOST, SoulSyncError

COVER_URL = "https://cdn-images.dzcdn.net/images/cover/made-up/250x250-000000-80-0-0.jpg"


def _track(track_id, name="Song One", artists=("Artist One",), album="Album One", image=COVER_URL):
    """A song as SoulSync's search lists it (the live shape: album a string, id a string of digits)."""
    track = {"id": str(track_id), "name": name, "artists": list(artists), "album": album, "duration_ms": 200000,
             "popularity": 50, "preview_url": "", "release_date": None}
    if image:
        track["image_url"] = image
    return track


def _many(count, start=1):
    """Songs which are all told apart: a title and album of their own each."""
    return [_track(number, name=f"Song {number}", album=f"Album {number}") for number in range(start, start + count)]


class FakeSoulSync:
    """Stands in for SoulSync: answers each search with its tracks, or its error, noting the words."""

    def __init__(self, tracks=(), error=None, hold=None):
        # A list, or a function of the words searched which gives one.
        self.tracks = tracks if callable(tracks) else list(tracks)
        self.error = error
        # Words -> an event the search waits for before answering, to hold one search back.
        self.hold = hold or {}
        self.queries = []
        self.limits = []

    def search_tracks(self, query, limit):
        self.queries.append(query)
        self.limits.append(limit)
        if query in self.hold:
            assert self.hold[query].wait(5)
        if self.error:
            raise self.error
        tracks = self.tracks(query) if callable(self.tracks) else self.tracks
        return [dict(track) for track in tracks]


class FakeMarks:
    """Stands in for deezer.marks: Deezer's marks by id, or its error, noting the words asked."""

    def __init__(self, found=None, error=None, hold=None):
        self.found = found or {}
        self.error = error
        self.hold = hold
        self.queries = []

    def __call__(self, query, session=None, timeout=None):
        self.queries.append(query)
        if self.hold is not None:
            self.hold.wait(5)
        if self.error:
            raise self.error
        return dict(self.found)


class FakeCover:
    """Stands in for deezer.cover: a picture for any address, counting each fetch."""

    def __init__(self, error=None):
        self.error = error
        self.fetched = []

    def __call__(self, url, session=None):
        self.fetched.append(url)
        if self.error:
            raise self.error
        return b"made-up-picture", "image/jpeg"


class FakeDownloads:
    """
    Stands in for Downloads: notes each start, waiting for what it started, answers what's
    waiting and what's had, and ends a watch as Downloads does - no longer waiting, then its
    done, then every watch-ended listener.
    """

    def __init__(self):
        self.started = []
        self.waiting = set()
        self.had = set()
        self.asked = []
        self.start_answer = True
        self.listeners = []

    def start(self, wanted, satellite, unless_large=False, chosen=None, done=None):
        self.started.append(SimpleNamespace(wanted=wanted, satellite=satellite, chosen=chosen, done=done))
        if self.start_answer is True:
            self.waiting.add((wanted.title, wanted.artist))
        return self.start_answer

    def add_watch_ended(self, listener):
        self.listeners.append(listener)

    def finish(self, index, last):
        """Ends the watch of the index-th start, with the last message said of it."""
        started = self.started[index]
        self.waiting.discard((started.wanted.title, started.wanted.artist))
        started.done(last)
        self.end(started.wanted.title, started.wanted.artist)

    def end(self, title, artist):
        """Ends a watch this fake didn't start, as a voice request's ends."""
        self.waiting.discard((title, artist))
        for listener in self.listeners:
            listener(title, artist)

    def is_waiting_for(self, title, artist):
        return (title, artist) in self.waiting

    def already_have(self, title, artist):
        self.asked.append((title, artist))
        return (title, artist) in self.had


class Changes:
    """An on_change which counts its calls, and lets a test wait for a number of them."""

    def __init__(self):
        self.count = 0
        self._condition = threading.Condition()

    def __call__(self):
        with self._condition:
            self.count += 1
            self._condition.notify_all()

    def wait_for(self, count):
        with self._condition:
            assert self._condition.wait_for(lambda: self.count >= count, 5)


def _settle():
    """Waits for every search and look-up thread there is to finish."""
    for thread in threading.enumerate():
        if thread.name == "music search":
            thread.join(5)
            assert not thread.is_alive()


@pytest.fixture
def downloads():
    return FakeDownloads()


@pytest.fixture
def make(downloads):
    """Makes a MusicSearch over the fakes given - by default no marks and a cover for anything."""
    def build(soulsync, marks=None, fetch_cover=None, on_change=None, set_up=True):
        return MusicSearch(lambda: soulsync if set_up else None, downloads, marks=marks or FakeMarks(),
                           fetch_cover=fetch_cover or FakeCover(), on_change=on_change or (lambda: None))

    return build


# Rows from SoulSync

def test_clean_rows_dropped_by_words(make):
    soulsync = FakeSoulSync([_track(1, name="Song One (Clean)"), _track(2), _track(3, album="Album One (Edited)")])

    found = make(soulsync).find("Song One")

    assert [row.id for row in found.rows] == ["2"]
    assert found.problem is None


def test_clean_rows_dropped_by_deezer_mark(make):
    soulsync = FakeSoulSync([_track(1), _track(2, album="Album Two")])
    marks = FakeMarks({1: 3, 2: 1})

    found = make(soulsync, marks=marks).find("Song One")

    assert [row.id for row in found.rows] == ["2"]
    # Deezer is asked the same words as SoulSync, so its ids overlap SoulSync's.
    assert marks.queries == soulsync.queries == ["Song One"]


def test_an_id_which_isnt_digits_is_never_marked(make):
    soulsync = FakeSoulSync([_track("x1"), _track("²", album="Album Two"), _track(3, album="Album Three")])

    found = make(soulsync, marks=FakeMarks({3: 3})).find("Song One")

    assert [row.id for row in found.rows] == ["x1", "²"]


def test_duplicate_keeps_the_explicit_one(make):
    # Two rows, same title, artists and album; SoulSync lists the unmarked one first.
    soulsync = FakeSoulSync([_track(1), _track(2), _track(3, name="Song Two")])
    search = make(soulsync, marks=FakeMarks({2: 1}))

    found = search.find("Song One")
    assert [row.id for row in found.rows] == ["2", "3"]

    # With neither marked, the first is kept, however the names are cased or spelt.
    soulsync.tracks = [_track(1), _track(2, name="song one!", artists=["ARTIST ONE"], album="album one")]
    assert [row.id for row in make(soulsync).find("Song One").rows] == ["1"]


def test_same_id_twice_is_shown_once(make):
    soulsync = FakeSoulSync([_track(1), _track(1, album="Album Two")])
    assert [row.id for row in make(soulsync).find("Song One").rows] == ["1"]


def test_versions_kept_and_labelled(make):
    soulsync = FakeSoulSync([_track(1), _track(2, name="Song One (Live)"), _track(3, name="Song One - Sped Up")])

    rows = {row.id: row for row in make(soulsync).find("Song One").rows}

    assert set(rows) == {"1", "2", "3"}
    assert rows["1"].label is None
    assert rows["2"].label == "Live"
    assert rows["3"].label == "Sped up"


def test_best_match_first_and_marked(make):
    soulsync = FakeSoulSync([_track(1, name="Song One (Live)"), _track(2, name="Song Two", artists=["Artist Two"]),
                             _track(3)])
    marks = FakeMarks()

    found = make(soulsync, marks=marks).find("Song One by Artist One")

    assert found.rows[0].best and found.rows[0].title == "Song One"
    assert [row.id for row in found.rows] == ["3", "1", "2"]
    assert [row.best for row in found.rows] == [True, False, False]
    assert soulsync.queries == ["Artist One - Song One"]
    assert marks.queries == ["Artist One - Song One"]


def test_no_best_match_keeps_soulsync_order(make):
    soulsync = FakeSoulSync([_track(1, name="Song One (Live)"), _track(2, name="Song Two"), _track(3)])

    found = make(soulsync).find("Song One Artist One")

    assert [row.id for row in found.rows] == ["1", "2", "3"]
    assert not any(row.best for row in found.rows)
    assert soulsync.queries == ["Song One Artist One"]


def test_at_most_24_rows(make):
    soulsync = FakeSoulSync(_many(30))

    found = make(soulsync).find("Song")

    assert len(found.rows) == SEARCH_MOST == 24
    assert soulsync.limits == [24]


def test_row_fields(make):
    soulsync = FakeSoulSync([_track(1, artists=["Artist One", "Artist Two"]), _track(2, name="Song Two", image="")])

    found = make(soulsync).find("Song One")
    first, second = found.rows

    assert first.as_dict() == {"id": "1", "title": "Song One", "artists": ["Artist One", "Artist Two"],
                               "album": "Album One", "label": None, "best": True, "cover": True, "state": GET,
                               "reason": None}
    assert second.cover is False


def test_deezer_down_falls_back_to_words(make):
    soulsync = FakeSoulSync([_track(1), _track(2, name="Song One (Clean)")])

    found = make(soulsync, marks=FakeMarks(error=DeezerError("couldn't search Deezer"))).find("Song One")

    assert [row.id for row in found.rows] == ["1"]
    assert found.problem is None


def test_deezer_slow_is_not_waited_for_past_its_time(make, monkeypatch):
    monkeypatch.setattr(music_search, "DEEZER_WAIT", 0.01)
    release = threading.Event()
    marks = FakeMarks({1: 3}, hold=release)
    try:
        found = make(FakeSoulSync([_track(1)]), marks=marks).find("Song One")
    finally:
        release.set()

    # Deezer's mark came too late to count, so the words rule alone applied.
    assert [row.id for row in found.rows] == ["1"]


def test_not_set_up(make):
    marks = FakeMarks()

    found = make(FakeSoulSync([_track(1)]), marks=marks, set_up=False).find("Song One")

    assert found == Found([], NOT_SET_UP)
    assert marks.queries == []


@pytest.mark.parametrize("reason, problem", [
    # Shown under the search box and on Home Assistant's card, never said, so neither says "I" or "my".
    (NOT_ANSWERING, "Nova can't reach SoulSync right now."),
    (KEY_REFUSED, "SoulSync didn't accept Nova's key. Check it on the settings page, under Keys."),
    (None, SEARCH_FAILED)])
def test_soulsync_error_is_the_problem(make, reason, problem):
    found = make(FakeSoulSync(error=SoulSyncError(reason))).find("Song One")

    assert found == Found([], problem)


def test_an_unforeseen_failure_is_a_problem_not_a_crash(make, caplog):
    found = make(FakeSoulSync(error=RuntimeError("made up"))).find("Song One")

    assert found == Found([], SEARCH_FAILED)
    assert "made up" in caplog.text


def test_nothing_found(make):
    assert make(FakeSoulSync([])).find("Song One") == Found([], NOTHING_FOUND)
    assert make(FakeSoulSync([_track(1, name="Song One (Radio Edit)")])).find("Song One") == Found([], NOTHING_FOUND)
    assert NOTHING_FOUND == "No songs found."


def test_search_words_logged_only_as_transcript(make, caplog):
    caplog.set_level(logging.INFO, logger="voice_assistant.music_search")

    make(FakeSoulSync([_track(1), _track(2, name="Song Two")])).find("Song One")

    with_words = [record for record in caplog.records if "Song One" in record.getMessage()]
    assert with_words and all(getattr(record, "transcript", False) for record in with_words)
    assert any(record.getMessage() == "Searched, 2 songs" for record in caplog.records)


# Where each song stands

def test_in_library_from_navidrome(make, downloads):
    downloads.had.add(("Song One", "Artist One"))
    search = make(FakeSoulSync([_track(1), _track(2, name="Song Two")]))

    found = search.find("Song One")
    assert [row.state for row in found.rows] == [GET, GET]
    search.look_up(found.rows)

    assert [row.state for row in found.rows] == [IN_LIBRARY, GET]
    assert downloads.asked == [("Song One", "Artist One"), ("Song Two", "Artist One")]
    assert search.state_of("1") == (IN_LIBRARY, None)
    assert search.state_of("2") == (GET, None)


def test_look_up_skips_a_row_being_got(make, downloads):
    search = make(FakeSoulSync([_track(1)]))
    found = search.find("Song One")
    search.get("1")

    search.look_up(found.rows)

    assert downloads.asked == []
    # The row itself is never frozen at Getting: where it stands now is shown's to say.
    assert found.rows[0].state == GET and search.shown(found.rows)[0].state == GETTING


def test_clean_copy_is_not_in_library(make_config, tmp_path):
    # Downloads as it is, over a library with only a copy Nova heard clean: not had, so Get.
    store = CleanStore(str(tmp_path / "clean_songs.json"))
    copy = {"id": "n1", "title": "Song One", "artist": "Artist One", "album": "Album One"}
    store.set_verdict("n1", 4096, "2026-12-13T10:00:00Z", Verdict("clean", 10, 1), "Song One")
    library = SimpleNamespace(find_songs=lambda title, artist, also=None: [dict(copy)])
    # Clean songs are kept out here: with the switch off every copy held is had.
    real = Downloads(make_config(music={}, clean_check={"enabled": True}), lambda satellite, message: None,
                     library=lambda: library, store=store)
    search = MusicSearch(lambda: FakeSoulSync([_track(1)]), real, marks=FakeMarks(), fetch_cover=FakeCover())

    found = search.find("Song One")
    search.look_up(found.rows)

    assert found.rows[0].state == GET
    # And a copy not heard clean is had.
    store.set_verdict("n1", 4096, "2026-12-13T10:00:00Z", Verdict("explicit", 10, 10), "Song One")
    found = search.find("Song One")
    search.look_up(found.rows)
    assert found.rows[0].state == IN_LIBRARY


def test_get_requests_that_exact_track(make, downloads):
    search = make(FakeSoulSync([_track(1, name="Song One (Live)"), _track(2, artists=["Artist One", "Artist Two"])]))
    search.find("Song One")

    row = search.get("2")

    assert len(downloads.started) == 1
    started = downloads.started[0]
    assert started.chosen.track["id"] == "2"
    assert started.satellite == PHONE and row.state == GETTING
    # Named by the row's own title and first artist, as it's looked for and waited on.
    assert started.wanted == Wanted("Song One", "Artist One", "track")
    assert (started.chosen.title, started.chosen.artist) == ("Song One", "Artist One")
    assert row.id == "2" and row.title == "Song One"
    assert search.state_of("2") == (GETTING, None)


@pytest.mark.parametrize("title", ["Song One (feat. Artist Two)", "Song One - 2011 Remaster"])
def test_a_credited_or_remastered_song_is_asked_for_as_voice_would(make, downloads, title):
    # Requested, waited on and looked for by the title as voice says it, with SoulSync's own
    # as the track chosen - which Downloads looks for as well.
    search = make(FakeSoulSync([_track(1, name=title)]))
    found = search.find("Song One")
    search.look_up(found.rows)

    row = search.get("1")

    assert downloads.asked == [("Song One", "Artist One")]
    assert downloads.started[0].wanted == Wanted("Song One", "Artist One", "track")
    assert (downloads.started[0].chosen.title, downloads.started[0].chosen.artist) == (title, "Artist One")
    # Shown as SoulSync has it.
    assert row.title == title and row.state == GETTING

    downloads.had.add(("Song One", "Artist One"))
    downloads.finish(0, f"{title} by Artist One has been downloaded.")
    assert search.state_of("1") == (IN_LIBRARY, None)


def test_a_credited_song_already_had_is_in_library(make, downloads):
    downloads.had.add(("Song One", "Artist One"))
    search = make(FakeSoulSync([_track(1, name="Song One (feat. Artist Two)")]))

    found = search.find("Song One")
    search.look_up(found.rows)

    assert found.rows[0].state == IN_LIBRARY


def test_a_credited_song_voice_is_getting_shows_getting(make, downloads):
    # "download Song One by Artist One" is waiting: the same request, so Getting, and a Get
    # starts nothing new; it ends as voice's watch ends.
    voice = Wanted.from_query("Song One by Artist One", None)
    downloads.waiting.add((voice.title, voice.artist))
    downloads.start_answer = False
    search = make(FakeSoulSync([_track(1, name="Song One (feat. Artist Two)")]))

    found = search.find("Song One")
    assert search.shown(found.rows)[0].state == GETTING

    assert search.get("1").state == GETTING
    assert downloads.started[0].wanted.key == voice.key

    downloads.had.add(("Song One", "Artist One"))
    downloads.end(voice.title, voice.artist)
    assert search.state_of("1") == (IN_LIBRARY, None)


class MatchingLibrary:
    """Stands in for Navidrome, matching its songs to a look as Navidrome's own find_songs does."""

    def __init__(self, songs=()):
        self.songs = list(songs)

    def find_songs(self, title, artist, also=None):
        return [dict(song) for song in self.songs if _asked_for(song, "title", title, artist, also)]


class RequestingSoulSync(FakeSoulSync):
    """FakeSoulSync which also takes a song onto its wishlist, noting its title."""

    def __init__(self, tracks):
        super().__init__(tracks)
        self.requested = []

    def request_song(self, song):
        self.requested.append(song.title)


class ExplicitEars:
    """Hears every copy explicit, noting each."""

    def __init__(self):
        self.heard = []

    def hear_each(self, copies, download=False):
        self.heard.extend(copy["id"] for copy in copies)
        return [(Verdict("explicit", 10, 10), copy) for copy in copies]


def _get_through_downloads(make_config, title, held, landed):
    """
    A search showing one song titled as given, over Downloads as it is and a library holding the
    titles held, looked up and then got; the copy titled landed comes while the first poll waits.

    Returns:
        The row's state when looked up, what SoulSync was asked for, the copies heard, what was
        said, and the row's state once the Get is over.
    """
    library, ears, said, clock = MatchingLibrary(), ExplicitEars(), [], [0.0]
    library.songs = [{"id": f"h{index}", "title": name, "artist": "Artist One", "album": "Album One"}
                     for index, name in enumerate(held)]
    soulsync = RequestingSoulSync([_track(1, name=title)])

    def wait(seconds):
        clock[0] += seconds
        if not any(song["id"] == "n1" for song in library.songs):
            library.songs.append({"id": "n1", "title": landed, "artist": "Artist One", "album": "Album One"})
        return False

    # Clean songs are kept out, so what lands is heard before it's called downloaded.
    real = Downloads(make_config(music={"song_download_minutes": 10}, clean_check={"enabled": True}),
                     lambda satellite, message: said.append((satellite, message)), soulsync=lambda: soulsync,
                     library=lambda: library, now=lambda: clock[0], wait=wait, ears=ears)
    changes = Changes()
    search = MusicSearch(lambda: soulsync, real, marks=FakeMarks(), fetch_cover=FakeCover(), on_change=changes)
    found = search.find("Song One")
    search.look_up(found.rows)
    looked_up = found.rows[0].state

    assert search.get("1").state == GETTING
    changes.wait_for(2)  # the Get, and its end
    for thread in threading.enumerate():
        if thread.name == "download":
            thread.join(5)
    return looked_up, soulsync.requested, ears.heard, said, search.state_of("1")[0]


def test_a_get_of_a_credited_song_lands_tagged_without_the_credit(make_config):
    # The copy that lands is tagged "Song One": it's seen landing, heard, said to the phone, and
    # the row is In library.
    looked_up, requested, heard, said, state = _get_through_downloads(
        make_config, "Song One (feat. Artist Two)", held=[], landed="Song One")

    assert looked_up == GET
    assert requested == ["Song One (feat. Artist Two)"] and heard == ["n1"]
    assert said == [(PHONE, "Song One (feat. Artist Two) by Artist One requested."),
                    (PHONE, "Song One (feat. Artist Two) by Artist One has been downloaded.")]
    assert state == IN_LIBRARY


@pytest.mark.parametrize("title,other", [("Song One (Made Up Remix)", "Song One (Other Remix)"),
                                         ("Song One (Live at the Arena)", "Song One (Live at the Hall)")])
def test_another_remix_or_live_take_held_is_not_this_one(make_config, title, other):
    # Holding another remix, or another live take, neither shows this one In library nor stops its
    # Get as already got; it's requested, and the copy that lands is it.
    looked_up, requested, heard, said, state = _get_through_downloads(make_config, title, held=[other],
                                                                      landed=title)

    assert looked_up == GET
    assert requested == [title] and heard == ["n1"]
    assert said == [(PHONE, f"{title} by Artist One requested."),
                    (PHONE, f"{title} by Artist One has been downloaded.")]
    assert state == IN_LIBRARY


def test_a_get_with_a_credit_inside_its_version_lands_as_itself(make_config):
    # The credit comes before the remix's word, and the copy lands tagged with the very title.
    title = "Song One (Made Up ft. Artist Two Remix)"
    looked_up, requested, heard, said, state = _get_through_downloads(make_config, title, held=[], landed=title)

    assert looked_up == GET and requested == [title] and heard == ["n1"]
    assert said[-1] == (PHONE, f"{title} by Artist One has been downloaded.")
    assert state == IN_LIBRARY


def test_an_acoustic_version_held_as_acoustic_is_in_library(make_config):
    library = MatchingLibrary([{"id": "h1", "title": "Song One (Acoustic)", "artist": "Artist One",
                                "album": "Album One"}])
    real = Downloads(make_config(music={}), lambda satellite, message: None, library=lambda: library)
    search = MusicSearch(lambda: FakeSoulSync([_track(1, name="Song One (Acoustic Version)")]), real,
                         marks=FakeMarks(), fetch_cover=FakeCover())

    found = search.find("Song One")
    search.look_up(found.rows)

    assert found.rows[0].state == IN_LIBRARY


def test_two_remixes_of_one_song_are_got_apart(make, downloads):
    search = make(FakeSoulSync([_track(1, name="Song One (Made Up Remix)"),
                                _track(2, name="Song One (Other Remix)", album="Album Two")]))
    search.find("Song One")

    search.get("1")
    search.get("2")

    wanted = [started.wanted for started in downloads.started]
    assert wanted[0].key != wanted[1].key
    assert [one.title for one in wanted] == ["Song One Made Up Remix", "Song One Other Remix"]
    # The first's end leaves the second Getting, as its own Get.
    downloads.had.add((wanted[0].title, "Artist One"))
    downloads.finish(0, "Song One (Made Up Remix) by Artist One has been downloaded.")
    assert search.state_of("1") == (IN_LIBRARY, None)
    assert search.state_of("2") == (GETTING, None)


def test_get_with_no_artist_names_none(make, downloads):
    search = make(FakeSoulSync([_track(1, artists=[])]))
    search.find("Song One")

    search.get("1")

    assert downloads.started[0].wanted == Wanted("Song One", None, "track")
    assert downloads.started[0].chosen.artist is None


def test_get_unknown_id_raises_keyerror(make, downloads):
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")

    with pytest.raises(KeyError):
        search.get("99")
    with pytest.raises(KeyError):
        search.state_of("99")
    assert downloads.started == []


def test_get_twice_requests_once(make, downloads):
    changes = Changes()
    search = make(FakeSoulSync([_track(1)]), on_change=changes)
    search.find("Song One")

    first = search.get("1")
    second = search.get("1")

    assert len(downloads.started) == 1
    assert first.state == second.state == GETTING
    assert changes.count == 1


def test_get_two_at_once_requests_once(make, downloads):
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")
    rows = []
    threads = [threading.Thread(target=lambda: rows.append(search.get("1"))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert len(downloads.started) == 1
    assert [row.state for row in rows] == [GETTING] * 4


@pytest.mark.parametrize("landed", [True, False])
def test_voice_wait_shows_getting(make, downloads, landed):
    # Voice is fetching Song One when the search is made: Getting, on the Board too, until its
    # watch ends - then In library if it landed, else Get again - with both told.
    downloads.waiting.add(("Song One", "Artist One"))
    changes, board_changes = Changes(), Changes()
    search = make(FakeSoulSync([_track(1), _track(2, name="Song Two")]), on_change=changes)
    board = Board(search, on_change=board_changes)

    board.search("Song One")
    _settle()

    assert [slot.state for slot in board.view().slots[:2]] == [GETTING, GET]
    assert search.state_of("1") == (GETTING, None)
    # Not looked up while it's being got.
    assert downloads.asked == [("Song Two", "Artist One")]
    told, board_told = changes.count, board_changes.count

    if landed:
        downloads.had.add(("Song One", "Artist One"))
    downloads.end("Song One", "Artist One")

    expected = IN_LIBRARY if landed else GET
    assert board.view().slots[0].state == expected
    assert search.state_of("1") == (expected, None)
    assert (changes.count, board_changes.count) == (told + 1, board_told + 1)


def test_a_watch_for_another_song_leaves_getting_alone(make, downloads):
    downloads.waiting.add(("Song One", "Artist One"))
    changes = Changes()
    search = make(FakeSoulSync([_track(1)]), on_change=changes)
    search.find("Song One")

    downloads.end("Song Two", "Artist One")

    assert search.state_of("1") == (GETTING, None)
    assert changes.count == 0 and downloads.asked == []


def test_getting_stays_while_another_watch_for_the_song_waits(make, downloads):
    # An album of the same name ended, say, while the song is still waited for.
    downloads.waiting.add(("Song One", "Artist One"))
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")

    for listener in downloads.listeners:
        listener("song one", "ARTIST ONE")

    assert search.state_of("1") == (GETTING, None)


def test_a_voice_wait_which_ends_during_the_search_is_not_left_getting(make, downloads):
    class EndsWhenAsked(FakeDownloads):
        # Waiting when first asked, and ended - with no mark yet to clear - before asked again.
        def is_waiting_for(self, title, artist):
            waiting = super().is_waiting_for(title, artist)
            self.waiting.discard((title, artist))
            return waiting

    ending = EndsWhenAsked()
    ending.waiting.add(("Song One", "Artist One"))
    search = MusicSearch(lambda: FakeSoulSync([_track(1)]), ending, marks=FakeMarks(), fetch_cover=FakeCover())

    found = search.find("Song One")

    assert search.state_of("1") == (GET, None)
    assert search.shown(found.rows)[0].state == GET


def test_get_of_a_song_already_being_got_shows_getting(make, downloads):
    # Voice started fetching after the search: the tap asks nothing new, but visibly shows Getting.
    changes, board_changes = Changes(), Changes()
    search = make(FakeSoulSync([_track(1)]), on_change=changes)
    board = Board(search, on_change=board_changes)
    board.search("Song One")
    _settle()
    assert board.view().slots[0].state == GET
    downloads.waiting.add(("Song One", "Artist One"))
    downloads.start_answer = False
    told = changes.count

    board.get_slot(1)

    assert len(downloads.started) == 1
    assert board.view().slots[0].state == GETTING
    assert search.state_of("1") == (GETTING, None)
    assert changes.count == told + 1

    # Pressed again, Downloads is asked again and says the same; it ends as voice's watch ends.
    assert search.get("1").state == GETTING
    downloads.had.add(("Song One", "Artist One"))
    downloads.end("Song One", "Artist One")
    assert board.view().slots[0].state == IN_LIBRARY


def test_get_refused_with_nothing_waiting_is_a_get(make, downloads):
    # Already waiting when Downloads was asked, but ended before the mark: nothing is left Getting.
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")
    downloads.start_answer = False

    assert search.get("1").state == GET
    assert search.state_of("1") == (GET, None)


def test_a_get_which_fails_to_start_is_not_left_getting(make, downloads):
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")
    downloads.start = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("made up"))

    with pytest.raises(RuntimeError):
        search.get("1")

    assert search.state_of("1") == (GET, None)


def test_done_sets_in_library_or_failed(make, downloads):
    changes = Changes()
    search = make(FakeSoulSync([_track(1), _track(2, name="Song Two")]), on_change=changes)
    search.find("Song One")
    search.get("1")
    search.get("2")

    downloads.had.add(("Song One", "Artist One"))
    downloads.finish(0, "Song One by Artist One has been downloaded.")
    downloads.finish(1, "I couldn't download Song Two by Artist One. SoulSync couldn't find it.")

    assert search.state_of("1") == (IN_LIBRARY, None)
    assert search.state_of("2") == (FAILED, "I couldn't download Song Two by Artist One. SoulSync couldn't find it.")
    assert changes.count == 4  # each Get, and each end
    # A Couldn't get can be got again.
    assert search.get("2").state == GETTING
    assert len(downloads.started) == 3


def test_done_when_nova_stopped_is_failed_without_reason(make, downloads):
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")
    search.get("1")

    downloads.finish(0, "")

    assert search.state_of("1") == (FAILED, None)


def test_getting_survives_a_new_search(make, downloads):
    search = make(FakeSoulSync([_track(1), _track(2, name="Song Two")]))
    search.find("Song One")
    search.get("2")

    found = search.find("Song")

    assert {row.id: row.state for row in search.shown(found.rows)} == {"1": GET, "2": GETTING}
    search.look_up(found.rows)
    assert downloads.asked == [("Song One", "Artist One")]


def test_a_new_search_shows_a_failed_song_afresh(make, downloads):
    search = make(FakeSoulSync([_track(1)]))
    search.find("Song One")
    search.get("1")
    downloads.finish(0, "I couldn't download Song One by Artist One.")

    found = search.find("Song One")

    assert search.shown(found.rows)[0].state == GET
    assert search.state_of("1") == (GET, None)


def test_remembers_at_most_200_tracks(make, downloads):
    soulsync = FakeSoulSync()
    search = make(soulsync)
    for page in range(9):  # 216 songs
        soulsync.tracks = _many(24, start=page * 24 + 1)
        search.find("Song")

    with pytest.raises(KeyError):
        search.get("1")
    with pytest.raises(KeyError):
        search.get("16")
    assert search.get("17").state == GETTING
    assert search.get("216").state == GETTING
    assert search.cover_of("1") is None


def test_a_song_being_got_is_still_told_after_it_is_forgotten(make, downloads):
    soulsync = FakeSoulSync([_track(1)])
    search = make(soulsync)
    search.find("Song One")
    search.get("1")
    for page in range(9):
        soulsync.tracks = _many(24, start=page * 24 + 2)
        search.find("Song")

    assert search.state_of("1") == (GETTING, None)
    downloads.finish(0, "I couldn't download Song One by Artist One.")
    with pytest.raises(KeyError):
        search.state_of("1")


# Covers

def test_cover_cached_and_capped(make):
    soulsync = FakeSoulSync()
    fetch = FakeCover()
    search = make(soulsync, fetch_cover=fetch)
    for page in range(3):  # 72 songs
        soulsync.tracks = _many(24, start=page * 24 + 1)
        search.find("Song")

    assert search.cover_of("1") == (b"made-up-picture", "image/jpeg")
    assert search.cover_of("1") == (b"made-up-picture", "image/jpeg")
    assert len(fetch.fetched) == 1
    assert fetch.fetched == [COVER_URL]

    for number in range(2, 66):  # 64 more
        search.cover_of(str(number))
    assert len(fetch.fetched) == 65
    # The first was the oldest, so it's no longer kept, and is fetched again.
    search.cover_of("1")
    assert len(fetch.fetched) == 66
    search.cover_of("65")
    assert len(fetch.fetched) == 66


def test_cover_none_without_url(make):
    fetch = FakeCover()
    search = make(FakeSoulSync([_track(1, image=None), _track(2, name="Song Two", image="")]), fetch_cover=fetch)
    search.find("Song One")

    assert search.cover_of("1") is None
    assert search.cover_of("2") is None
    assert search.cover_of("99") is None
    assert fetch.fetched == []


def test_cover_which_fails_is_none_and_tried_again(make):
    fetch = FakeCover(error=DeezerError("the cover isn't on a Deezer address"))
    search = make(FakeSoulSync([_track(1)]), fetch_cover=fetch)
    search.find("Song One")

    assert search.cover_of("1") is None
    assert search.cover_of("1") is None
    assert len(fetch.fetched) == 2


# Telling of a change

def test_on_change_called_when_states_change(make, downloads):
    changes = Changes()
    search = make(FakeSoulSync([_track(1)]), on_change=changes)

    found = search.find("Song One")
    search.look_up(found.rows)
    assert changes.count == 0  # a search is the caller's to show

    search.get("1")
    assert changes.count == 1
    downloads.finish(0, "Song One by Artist One has been downloaded.")
    assert changes.count == 2


def test_an_on_change_which_raises_is_logged(make, downloads, caplog):
    def broken():
        raise RuntimeError("made up")

    search = make(FakeSoulSync([_track(1)]), on_change=broken)
    search.find("Song One")

    assert search.get("1").state == GETTING
    downloads.finish(0, "")
    assert search.state_of("1") == (FAILED, None)
    assert "made up" in caplog.text


# Home Assistant's Board

def test_board_gives_a_shown_songs_cover(make):
    search = make(FakeSoulSync(_many(3)), fetch_cover=FakeCover())
    board = Board(search)
    search.find("Song")
    assert board.cover_of("1") == (b"made-up-picture", "image/jpeg")
    assert board.cover_of("nope") is None


def test_board_pages_of_8_and_wraps(make, downloads):
    changes = Changes()
    board = Board(make(FakeSoulSync(_many(19))), on_change=changes)

    board.search("Song")
    _settle()

    view = board.view()
    assert view.query == "Song"
    assert [slot.id for slot in view.slots] == [str(number) for number in range(1, 9)]
    # Only the eight on show are looked up.
    assert downloads.asked == [(f"Song {number}", "Artist One") for number in range(1, 9)]

    board.more()
    _settle()
    assert [slot.id for slot in board.view().slots] == [str(number) for number in range(9, 17)]
    assert downloads.asked[8:] == [(f"Song {number}", "Artist One") for number in range(9, 17)]

    board.more()
    _settle()
    slots = board.view().slots
    assert [slot.id for slot in slots[:3]] == ["17", "18", "19"] and slots[3:] == [None] * 5

    board.more()
    _settle()
    assert [slot.id for slot in board.view().slots] == [str(number) for number in range(1, 9)]
    # Each song is looked up once a search.
    assert len(downloads.asked) == 19


def test_board_status_words(make):
    hold = threading.Event()
    changes = Changes()
    soulsync = FakeSoulSync(_many(19), hold={"Song": hold})
    board = Board(make(soulsync), on_change=changes)
    assert board.view().status == ""
    assert board.view().slots == [None] * 8

    board.search("Song")
    changes.wait_for(1)
    assert board.view().status == "Searching"
    assert board.view().slots == [None] * 8
    hold.set()
    _settle()
    assert board.view().status == "1 to 8 of 19"
    board.more()
    assert board.view().status == "9 to 16 of 19"
    board.more()
    assert board.view().status == "17 to 19 of 19"
    _settle()

    soulsync.error = SoulSyncError(NOT_ANSWERING)
    board.search("Song")
    _settle()
    assert board.view().status == "Nova can't reach SoulSync right now."
    assert board.view().slots == [None] * 8

    soulsync.error = None
    soulsync.tracks = []
    board.search("Song")
    _settle()
    assert board.view().status == "No songs found."


def test_board_on_change_after_rows_and_look_up(make, downloads):
    changes = Changes()
    board = Board(make(FakeSoulSync(_many(3))), on_change=changes)

    board.search("Song")
    _settle()

    # Searching, the rows, then the ticks.
    assert changes.count == 3
    board.more()
    _settle()
    assert changes.count == 4  # nothing new to look up on a single page
    board.clear()
    assert changes.count == 5


def test_board_shows_in_library_after_look_up(make, downloads):
    downloads.had.add(("Song 2", "Artist One"))
    board = Board(make(FakeSoulSync(_many(3))))

    board.search("Song")
    _settle()

    assert [slot.state for slot in board.view().slots[:3]] == [GET, IN_LIBRARY, GET]


def test_board_clear_empties(make):
    changes = Changes()
    board = Board(make(FakeSoulSync(_many(19))), on_change=changes)
    board.search("Song")
    _settle()

    board.clear()

    view = board.view()
    assert (view.query, view.status, view.slots) == ("", "", [None] * 8)
    board.more()
    assert board.view().slots == [None] * 8


def test_board_clear_drops_a_search_still_running(make):
    hold = threading.Event()
    board = Board(make(FakeSoulSync(_many(3), hold={"Song": hold})))
    board.search("Song")

    board.clear()
    hold.set()
    _settle()

    assert board.view().slots == [None] * 8 and board.view().status == ""


def test_board_blank_search_clears(make):
    board = Board(make(FakeSoulSync(_many(3))))
    board.search("Song")
    _settle()

    board.search("   ")

    assert board.view().query == "" and board.view().slots == [None] * 8


def test_board_newer_search_wins(make):
    first = threading.Event()
    soulsync = FakeSoulSync(lambda query: [_track(1)] if query == "Song One" else [_track(2, name="Song Two")],
                            hold={"Song One": first})
    changes = Changes()
    board = Board(make(soulsync), on_change=changes)

    board.search("Song One")
    board.search("Song Two")
    # Searching twice, then the second's rows and its look-up.
    changes.wait_for(4)
    assert [slot.id for slot in board.view().slots[:1]] == ["2"]

    first.set()
    _settle()

    view = board.view()
    assert view.query == "Song Two"
    assert [slot.id for slot in view.slots if slot] == ["2"]
    assert view.status == "1 to 1 of 1"


def test_board_get_slot_empty_does_nothing(make, downloads):
    board = Board(make(FakeSoulSync(_many(3))))
    board.get_slot(1)  # nothing searched
    board.search("Song")
    _settle()

    for empty in (0, 4, 8, 9, -1):
        board.get_slot(empty)
    assert downloads.started == []

    board.get_slot(2)
    assert [started.chosen.track["id"] for started in downloads.started] == ["2"]
    assert board.view().slots[1].state == GETTING


def test_board_get_slot_on_a_later_page(make, downloads):
    board = Board(make(FakeSoulSync(_many(19))))
    board.search("Song")
    _settle()
    board.more()

    board.get_slot(1)

    assert downloads.started[0].chosen.track["id"] == "9"


def test_board_get_slot_of_a_forgotten_song_does_nothing(make, downloads):
    soulsync = FakeSoulSync(_many(3))
    search = make(soulsync)
    board = Board(search)
    board.search("Song")
    _settle()
    for page in range(9):
        soulsync.tracks = _many(24, start=page * 24 + 10)
        search.find("Song")

    board.get_slot(1)

    assert downloads.started == []


def test_board_view_is_a_copy(make):
    board = Board(make(FakeSoulSync(_many(3))))
    board.search("Song")
    _settle()

    board.view().slots[0].state = FAILED
    board.view().slots[0].artists.append("Artist Two")

    assert board.view().slots[0].state == GET
    assert board.view().slots[0].artists == ["Artist One"]


def test_board_shows_done(make, downloads):
    board = Board(make(FakeSoulSync(_many(3))))
    board.search("Song")
    _settle()
    board.get_slot(1)

    downloads.finish(0, "I couldn't download Song 1 by Artist One.")

    slot = board.view().slots[0]
    assert (slot.state, slot.reason) == (FAILED, "I couldn't download Song 1 by Artist One.")


def test_board_on_change_which_raises_is_logged(make, caplog):
    def broken():
        raise RuntimeError("made up")

    board = Board(make(FakeSoulSync(_many(3))), on_change=broken)
    board.search("Song")
    _settle()

    assert board.view().status == "1 to 3 of 3"
    assert "made up" in caplog.text


def test_row_as_dict_is_plain():
    row = Row("1", "Song One", ["Artist One"], "Album One", "Live", False, True, GETTING, None)
    assert row.as_dict()["artists"] == ["Artist One"] and row.as_dict()["state"] == "getting"
    assert (GET, GETTING, IN_LIBRARY, FAILED) == ("get", "getting", "in_library", "failed")
