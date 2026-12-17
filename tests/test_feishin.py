"""
Feishin Player Test
Checks the brain's Feishin player: what it sends a satellite for each thing Nova asks of a music
player, and what it reads back from the state the satellite reports - with a fake satellite in
place of the link and a fake Navidrome in place of its API, so nothing is sent or played.
"""

import copy
import threading
from types import SimpleNamespace

import pytest

from voice_assistant import network
from voice_assistant.actions import PLAY_WHEN_DONE, ActionExecutor
from voice_assistant.feishin import FRESH, FeishinPlayer
from voice_assistant.protocol import FEISHIN_CHUNK, parse_feishin_state

LINES = {
    "closed": "I couldn't open Feishin.",
    "remote_off": "Feishin's remote control is off. Turn it on in Feishin's settings, under Window.",
    "refused": "Feishin turned me down. Check the remote control's user and password in Nova's .env on this computer.",
    "signed_out": "Feishin isn't signed in to Navidrome.",
    "failed": "Feishin didn't answer.",
}
NO_ANSWER = "Feishin didn't answer."

# The keys NavidromePlayer.now_playing gives, which the page, the displays and Home Assistant read.
NOW_PLAYING_KEYS = {"track", "artist", "album", "playing", "position", "duration", "cover"}


class FakeResponse:
    def __init__(self, body, headers=None, content=b""):
        self.body = body
        self.headers = headers or {"Content-Type": "application/json"}
        self.content = content

    def json(self):
        return self.body

    def raise_for_status(self):
        pass


class FakeNavidrome:
    """Navidrome's Subsonic API: getSong answered from the library, the rest from a dict."""

    def __init__(self, library, answers=None):
        self.library = {song["id"]: song for song in library}
        self.answers = answers or {}
        self.requests = []

    def get(self, url, params=None, timeout=None, stream=False):
        endpoint = url.rsplit("/rest/", 1)[1]
        params = dict(params or {})
        self.requests.append((endpoint, params))
        if endpoint == "getSong":
            song = self.library.get(params.get("id"))
            if song is None:
                return FakeResponse({"subsonic-response": {"status": "failed",
                                                           "error": {"code": 70, "message": "data not found"}}})
            return FakeResponse({"subsonic-response": {"status": "ok", "song": copy.deepcopy(song)}})
        if endpoint == "getCoverArt":
            return FakeResponse(None, {"Content-Type": "image/jpeg"}, b"a cover")
        answer = self.answers.get(endpoint, {})
        body = copy.deepcopy(answer(params) if callable(answer) else answer)
        return FakeResponse({"subsonic-response": {"status": "ok", **body}})


class FakeSatellite:
    """A RemoteSatellite as the player sees it: ask_feishin answered by the test, state pushed by it."""

    def __init__(self, state=None):
        self.name = "pc"
        self.connected = True
        self.feishin = True
        self.feishin_state = state
        self.on_feishin_state = None
        self.asked = []
        self.waits = []
        self.answer = {"ok": True}
        # The player's lock, which must never be held while Feishin is asked anything.
        self.lock = None

    def ask_feishin(self, action, wait=10.0, **fields):
        assert self.lock is None or not self.lock.locked(), f"asked to {action} with the player's lock held"
        self.asked.append((action, fields))
        self.waits.append(wait)
        answer = self.answer(action, fields) if callable(self.answer) else self.answer
        if isinstance(answer, Exception):
            raise answer
        return answer

    def push(self, state):
        """As the link does: the state kept, then the listener told."""
        self.feishin_state = state
        if self.on_feishin_state is not None:
            self.on_feishin_state(state)

    def actions(self):
        return [action for action, _ in self.asked]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def song(n):
    return {"id": f"s{n}", "title": f"Song {n}", "artist": "Band", "album": "Album", "duration": 200,
            "coverArt": f"al-{n}"}


LIBRARY = [song(n) for n in range(1, 301)]


def state(ids=("s1", "s2", "s3"), index=0, playing=True, position=0.0, current=None, volume=30, shuffle=False,
          repeat="off", start=0, length=None):
    """A Feishin state as the satellite reports it, checked as the link checks it."""
    ids = list(ids)
    current = current if current is not None else (ids[index] if ids else None)
    raw = {"song": None if current is None else {"id": current, "title": f"Title of {current}", "artist": "Feishin's",
                                                 "album": "Feishin's album", "duration": 180.0},
           "playing": playing, "position": position, "volume": volume, "shuffle": shuffle, "repeat": repeat,
           "queue": ids, "index": index, "start": start, "length": start + len(ids) if length is None else length}
    parsed = parse_feishin_state(raw)
    assert parsed is not None
    return parsed


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.setattr(network, "online", lambda: True)


@pytest.fixture
def make_player():
    def factory(feishin_state=None, answers=None, clock=None):
        satellite = FakeSatellite(feishin_state)
        player = FeishinPlayer("http://navidrome.local:4533/", "nova", "secret", satellite, clock=clock or Clock())
        player._session = FakeNavidrome(LIBRARY, answers)
        satellite.lock = player._lock
        return player, satellite

    return factory


# What it is

def test_no_set_share_or_asked_for(make_player):
    player, _ = make_player()
    # Without them, an open conversation keeps it paused to the end rather than letting it play quietly.
    assert not hasattr(player, "set_share") and not hasattr(player, "asked_for")
    for needed in ("hold_for_speech", "hand_over", "take_over", "pause_for_speech", "resume_after_speech",
                   "cancel_resume", "was_playing"):
        assert callable(getattr(player, needed))
    assert player.name == "Feishin" and player.needs_internet is False and player.plays_on_its_own is True


def test_it_is_made_from_navidromes_settings():
    config = SimpleNamespace(section=lambda name: {"url": "http://navidrome.local:4533", "username": "nova"})
    satellite = FakeSatellite()
    player = FeishinPlayer.from_config(config, "secret", satellite)
    assert isinstance(player, FeishinPlayer) and player.satellite is satellite
    assert FeishinPlayer.from_config(config, None, satellite) is None
    empty = SimpleNamespace(section=lambda name: {})
    assert FeishinPlayer.from_config(empty, "secret", satellite) is None


# Playing

def test_play_query_sends_play_songs(make_player):
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(answers=answers)
    result = player.play("Song 1 by Band")
    assert result == {"success": True, "message": "Playing Song 1 by Band"}
    assert satellite.asked == [("play_songs", {"ids": ["s1"], "index": 0, "position": 0.0})]
    # Feishin may have to be opened first, and takes each song one at a time.
    assert satellite.waits == [90]


def test_nothing_found_says_so_as_navidrome_does(make_player):
    player, satellite = make_player(answers={"search3": {"searchResult3": {}}})
    assert player.play("Nothing by Nobody") == {"success": False,
                                                "message": "I couldn't find Nothing by Nobody on Navidrome.",
                                                "missing": True}
    assert player.play_playlist("Nope") == {"success": False, "message": "You don't have a playlist called Nope.",
                                            "missing": True}
    assert satellite.asked == []


def test_liked_songs_with_none_liked_say_so_as_navidrome_does(make_player):
    player, satellite = make_player(answers={"getStarred2": {"starred2": {}}})
    assert player.play_playlist("liked songs")["message"].startswith(
        "The Navidrome user I sign in as hasn't liked any songs.")
    assert satellite.asked == []


def test_a_playlist_plays_in_feishin(make_player):
    answers = {"getPlaylists": {"playlists": {"playlist": [{"id": "p1", "name": "Gym"}]}},
               "getPlaylist": {"playlist": {"entry": [song(1), song(2)]}}}
    player, satellite = make_player(answers=answers)
    assert player.play_playlist("gym") == {"success": True, "message": "Playing Gym"}
    assert satellite.asked[0][0] == "play_songs" and sorted(satellite.asked[0][1]["ids"]) == ["s1", "s2"]


def test_a_long_queue_goes_in_chunks(make_player):
    entries = LIBRARY[:200]
    answers = {"getPlaylists": {"playlists": {"playlist": [{"id": "p1", "name": "Big"}]}},
               "getPlaylist": {"playlist": {"entry": entries}}}
    player, satellite = make_player(answers=answers)
    assert player.play_playlist("Big")["success"]
    (first, fields), (then, more) = satellite.asked
    assert first == "play_songs" and len(fields["ids"]) == FEISHIN_CHUNK
    assert fields["index"] == 0 and fields["position"] == 0.0
    assert then == "add_songs" and len(more["ids"]) == 200 - FEISHIN_CHUNK
    assert sorted(fields["ids"] + more["ids"]) == sorted(entry["id"] for entry in entries)
    assert satellite.waits == [90, 90]


def test_a_long_queue_taken_over_jumps_and_seeks(make_player):
    player, satellite = make_player()
    handed = {"queue": LIBRARY[:250], "unshuffled": LIBRARY[:250], "index": 150, "position": 42.0,
              "repeat": "off", "shuffle": False}
    assert player.take_over(handed) == {"success": True, "message": "Playing"}
    # Kept paused from the first song in until the jump and seek, so the first song never plays meanwhile.
    assert satellite.asked[:6] == [
        ("play_songs", {"ids": [s["id"] for s in LIBRARY[:100]], "index": 0, "position": 0.0, "paused": True}),
        ("add_songs", {"ids": [s["id"] for s in LIBRARY[100:200]]}),
        ("add_songs", {"ids": [s["id"] for s in LIBRARY[200:250]]}),
        ("jump", {"index": 150}),
        ("seek", {"position": 42.0}),
        ("resume", {}),
    ]
    assert satellite.waits[:6] == [90, 90, 90, 10.0, 10.0, 10.0]


def test_a_long_take_over_feishin_cant_finish_is_paused(make_player):
    handed = {"queue": LIBRARY[:250], "unshuffled": LIBRARY[:250], "index": 150, "position": 42.0,
              "repeat": "off", "shuffle": False}

    def failing(which):
        added = []

        def answer(action, fields):
            if action == "add_songs":
                added.append(fields)
                if len(added) == which:
                    return {"ok": False, "problem": "failed"}
            return {"ok": True}

        return answer

    # The chunk with song 150 in it not taken: Feishin has the first chunk, not the song moved, so it's
    # left paused, as it was kept - the music going back where it came from never leaves two players sounding.
    player, satellite = make_player()
    satellite.answer = failing(1)
    assert player.take_over(handed) == {"success": False, "message": NO_ANSWER}
    assert satellite.actions() == ["play_songs", "add_songs"]
    assert satellite.asked[0][1]["paused"] is True

    # A later chunk not taken: song 150 is there, so it plays from it.
    player, satellite = make_player()
    satellite.answer = failing(2)
    assert player.take_over(handed) == {"success": True, "message": "Playing"}
    assert satellite.actions() == ["play_songs", "add_songs", "add_songs", "jump", "seek", "resume", "repeat",
                                   "shuffle"]


def test_bare_play_resumes_any_feishin_queue(make_player):
    clock = Clock()
    player, satellite = make_player(state(playing=False), clock=clock)
    # A day old, and so not room-wide music, but "play" said here carries it on.
    clock.now += 86400
    assert not player.has_music()
    assert player.play() == {"success": True, "message": "Resumed playback", "silent": True}
    assert satellite.asked == [("resume", {})]


def test_bare_play_opens_a_closed_feishin_and_carries_on(make_player):
    player, satellite = make_player(None)
    assert player.play() == {"success": True, "message": "Resumed playback", "silent": True}
    # Feishin's own queue, not the liked songs in place of it - with time to open Feishin.
    assert satellite.asked == [("resume", {})] and satellite.waits == [90]


def test_bare_play_opening_feishin_with_nothing_queued_plays_the_liked_songs(make_player):
    answers = {"getStarred2": {"starred2": {"song": [song(7)]}}}
    player, satellite = make_player(None, answers=answers)

    def opened(action, fields):
        if action == "resume":
            satellite.push(state(ids=(), playing=False))
        return {"ok": True}

    satellite.answer = opened
    assert player.play() == {"success": True, "message": "Playing your liked songs"}
    assert satellite.asked == [("resume", {}), ("play_songs", {"ids": ["s7"], "index": 0, "position": 0.0})]

    # The same once Nova has finished talking.
    player, satellite = make_player(None, answers=answers)
    satellite.answer = opened
    player.pause_for_speech()
    assert player.play() == {"success": True, "message": "Resumed playback", "silent": True}
    assert satellite.asked == []
    player.resume_after_speech()
    assert satellite.actions() == ["resume", "play_songs"]


def test_bare_play_with_no_queue_plays_the_liked_songs(make_player):
    answers = {"getStarred2": {"starred2": {"song": [song(7)]}}}
    player, satellite = make_player(state(ids=(), playing=False), answers=answers)
    assert player.play() == {"success": True, "message": "Playing your liked songs"}
    assert satellite.asked == [("play_songs", {"ids": ["s7"], "index": 0, "position": 0.0})]


def test_pause_skip_previous_restart(make_player):
    player, satellite = make_player(state(index=1, position=10.0))
    assert player.pause() == {"success": True, "message": "Paused", "chime": True}
    assert player.skip() == {"success": True, "message": "Skipped", "silent": True}
    # Ten seconds in, going back starts it again, as Nova's own player does.
    assert player.previous() == {"success": True, "message": "Starting it again", "silent": True}
    assert player.restart() == {"success": True, "message": "Starting it again", "silent": True}
    assert satellite.asked == [("pause", {}), ("next", {}), ("seek", {"position": 0.0}), ("seek", {"position": 0.0})]

    satellite.asked.clear()
    satellite.push(state(index=1, position=1.0))
    assert player.previous() == {"success": True, "message": "Previous song", "silent": True}
    satellite.push(state(index=0, position=1.0))
    assert player.previous() == {"success": True, "message": "Starting it again", "silent": True}
    assert satellite.asked == [("previous", {}), ("seek", {"position": 0.0})]


def test_pausing_paused_music_asks_nothing(make_player):
    player, satellite = make_player(state(playing=False))
    assert player.pause() == {"success": True, "message": "Paused", "chime": True}
    assert satellite.asked == []


def test_controls_with_nothing_playing_say_so(make_player):
    player, satellite = make_player(state(ids=(), playing=False))
    assert player.skip() == {"success": False, "message": "There's nothing playing to skip."}
    assert player.previous() == {"success": False, "message": "There's nothing to go back to."}
    assert player.restart() == {"success": False, "message": "There's nothing playing to start again."}
    assert player.current_track() == {"success": False, "message": "Nothing's playing."}
    assert satellite.asked == []


def test_shuffle_and_repeat_reply_as_navidrome(make_player):
    player, satellite = make_player(state())
    assert player.repeat("context") == {"success": True, "message": "Repeating everything", "chime": True}
    assert player.repeat("track") == {"success": True, "message": "Repeating this song", "chime": True}
    assert player.repeat("off") == {"success": True, "message": "Repeat off", "chime": True}
    assert player.repeat("sideways") == {"success": False, "message": "I don't know how to repeat 'sideways'."}
    assert player.shuffle(True) == {"success": True, "message": "Shuffle on", "chime": True}
    assert player.shuffle(False) == {"success": True, "message": "Shuffle off", "chime": True}
    assert satellite.asked == [("repeat", {"mode": "all"}), ("repeat", {"mode": "track"}), ("repeat", {"mode": "off"}),
                               ("shuffle", {"on": True}), ("shuffle", {"on": False})]


def test_volume_unknown_until_feishin_says_one(make_player):
    # Feishin says its volume only once it changes, so until then it isn't known rather than taken for a level.
    player, satellite = make_player(state(volume=None))
    assert player.get_volume() is None
    # Setting it still works, and is known from then on - even from a state which hasn't caught up yet.
    assert player.set_volume(40)["success"] is True
    satellite.push(state(volume=None, position=1.0))
    assert player.get_volume() == 40
    satellite.push(state(volume=45))
    assert player.get_volume() == 45


def test_volume_is_feishins(make_player):
    player, satellite = make_player(state(volume=30))
    assert player.get_volume() == 30
    assert player.set_volume(55) == {"success": True, "message": "Music volume 55 percent."}
    assert satellite.asked == [("volume", {"percent": 55})]
    assert player.get_volume() == 55
    # A change made in Feishin shows in Nova.
    satellite.push(state(volume=12))
    assert player.get_volume() == 12
    assert player.set_volume(150)["message"] == "Music volume 100 percent."
    assert player.set_volume("loud") == {"success": False, "message": "I didn't catch what to set it to."}


# Reading what plays

def test_now_playing_shape_matches_navidrome(make_player):
    clock = Clock()
    player, satellite = make_player(state(index=1, position=20.0), clock=clock)
    clock.now += 3
    now = player.now_playing()
    assert set(now) == NOW_PLAYING_KEYS
    # The library's song, by Feishin's id, with its cover - and where Feishin has got to since it last said.
    assert now == {"track": "Song 2", "artist": "Band", "album": "Album", "playing": True, "position": 23.0,
                   "duration": 200, "cover": "al-2"}
    assert player.current_track() == {"success": True, "track": "Title of s2", "artist": "Feishin's"}
    assert player.song_at("this")["id"] == "s2" and player.song_at("last")["id"] == "s1"
    assert player.cover() == (b"a cover", "image/jpeg")


def test_song_not_in_library_gives_none(make_player):
    # Feishin signed in elsewhere plays a song Nova's library hasn't got.
    player, satellite = make_player(state(ids=("s1", "elsewhere"), index=1))
    assert player.song_at("this") is None
    assert player.song_at("last")["id"] == "s1"
    with pytest.raises(ValueError):
        player.song_at("next")
    now = player.now_playing()
    assert now["track"] == "Title of elsewhere" and now["cover"] is None
    assert player.cover() is None


def test_a_song_looked_up_once_is_kept(make_player):
    player, _ = make_player(state())
    player.song_at("this")
    player.song_at("this")
    player.now_playing()
    assert [endpoint for endpoint, _ in player._session.requests].count("getSong") == 1


# Making way for Nova

def test_request_while_talking_goes_in_paused_and_starts_after(make_player):
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(), answers=answers)
    player.pause_for_speech()
    assert satellite.asked == [("pause", {})] and player.was_playing()
    satellite.push(state(playing=False))
    # Sent now, so the reply is what Feishin did, but left paused: not under the reply.
    assert player.play("Song 1 by Band") == {"success": True, "message": "Playing Song 1 by Band"}
    assert satellite.asked == [("pause", {}),
                               ("play_songs", {"ids": ["s1"], "index": 0, "position": 0.0, "paused": True})]
    player.resume_after_speech()
    # The song asked for, started once Nova has finished.
    assert satellite.actions() == ["pause", "play_songs", "resume"]

    # The liked songs, for "play" with Feishin open and nothing queued, go in the same way.
    player, satellite = make_player(state(ids=(), playing=False),
                                    answers={"getStarred2": {"starred2": {"song": [song(7)]}}})
    player.pause_for_speech()
    assert player.play() == {"success": True, "message": "Playing your liked songs"}
    assert satellite.asked == [("play_songs", {"ids": ["s7"], "index": 0, "position": 0.0, "paused": True})]
    player.resume_after_speech()
    assert satellite.actions() == ["play_songs", "resume"]


def test_request_while_talking_feishin_couldnt_take_says_so(make_player):
    # Nova says what went wrong rather than "Playing ...", and nothing starts after.
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(), answers=answers)
    player.pause_for_speech()
    satellite.answer = lambda action, fields: {"ok": action != "play_songs", "problem": "failed"}
    assert player.play("Song 1 by Band") == {"success": False, "message": NO_ANSWER}
    player.resume_after_speech()
    assert satellite.actions() == ["pause", "play_songs"]


LONG = {"queue": LIBRARY[:250], "unshuffled": LIBRARY[:250], "index": 150, "position": 42.0, "repeat": "off",
        "shuffle": False}


def test_a_long_queue_while_talking_goes_in_paused(make_player):
    player, satellite = make_player(state(playing=False))
    player.pause_for_speech()
    assert player.take_over(LONG) == {"success": True, "message": "Playing"}
    assert satellite.asked[:5] == [
        ("play_songs", {"ids": [s["id"] for s in LIBRARY[:100]], "index": 0, "position": 0.0, "paused": True}),
        ("add_songs", {"ids": [s["id"] for s in LIBRARY[100:200]]}),
        ("add_songs", {"ids": [s["id"] for s in LIBRARY[200:250]]}),
        ("jump", {"index": 150}),
        ("seek", {"position": 42.0}),
    ]
    assert "resume" not in satellite.actions()
    player.resume_after_speech()
    assert satellite.actions()[-1] == "resume" and satellite.actions().count("resume") == 1


def test_nova_finishing_while_songs_go_in_paused_starts_them_once_in(make_player):
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(playing=False), answers=answers)
    player.pause_for_speech()

    def answer(action, fields):
        if action == "play_songs":
            player.resume_after_speech()
            # Not started under the songs still going in.
            assert "resume" not in satellite.actions()
        return {"ok": True}

    satellite.answer = answer
    assert player.play("Song 1 by Band") == {"success": True, "message": "Playing Song 1 by Band"}
    # Nothing else will start them, so they're started as soon as they're in.
    assert satellite.actions() == ["play_songs", "resume"]
    assert player.hold_for_speech() is False


def test_nova_finishing_after_the_songs_are_in_but_before_the_send_is_done_starts_them(make_player):
    # Something else held the music while Feishin was idle, and the music moved here: the hold ends while
    # Feishin's repeat is set, after the songs are in.
    handed = {"queue": [song(1), song(2)], "unshuffled": [song(1), song(2)], "index": 1, "position": 3.0,
              "repeat": "off", "shuffle": False}
    player, satellite = make_player(state(ids=(), playing=False))
    player.pause_for_speech()

    def answer(action, fields):
        if action == "repeat":
            player.resume_after_speech()
        return {"ok": True}

    satellite.answer = answer
    assert player.take_over(handed) == {"success": True, "message": "Playing"}
    assert satellite.actions() == ["play_songs", "repeat", "shuffle", "resume"]

    # Asked to pause as well before the send was done: left paused.
    player, satellite = make_player(state(ids=(), playing=False))
    player.pause_for_speech()

    def paused(action, fields):
        if action == "repeat":
            player.cancel_resume()
            player.resume_after_speech()
        return {"ok": True}

    satellite.answer = paused
    assert player.take_over(handed)["success"]
    assert "resume" not in satellite.actions()


def test_songs_asked_for_while_others_go_in_wait_for_them(make_player):
    # A short play arriving (from the settings page, say) while a long queue goes in goes after it, not among it.
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(playing=False), answers=answers)
    player.pause_for_speech()
    replies = []
    second = threading.Thread(target=lambda: replies.append(player.play("Song 1 by Band")))

    def answer(action, fields):
        if action == "add_songs" and not second.is_alive() and not replies:
            second.start()
            # Long enough for it to go in, were it not waiting.
            second.join(0.3)
        return {"ok": True}

    satellite.answer = answer
    assert player.take_over(LONG)["success"]
    second.join(5)
    assert replies == [{"success": True, "message": "Playing Song 1 by Band"}]
    assert satellite.actions() == ["play_songs", "add_songs", "add_songs", "jump", "seek", "pause", "repeat",
                                   "shuffle", "play_songs"]
    assert satellite.asked[-1][1]["ids"] == ["s1"] and satellite.asked[-1][1]["paused"] is True
    player.resume_after_speech()
    assert satellite.actions()[-1] == "resume" and satellite.actions().count("resume") == 1


def test_a_pause_while_a_long_queue_goes_in_keeps_it_paused(make_player):
    # Kept paused while the songs go in, the state says paused: "pause" is still sent, and once they're in it isn't
    # carried on - said paused again, as the jump may have started it.
    player, satellite = make_player(state(playing=False))

    def answer(action, fields):
        if action == "add_songs" and "pause" not in satellite.actions():
            assert player.pause()["success"]
        return {"ok": True}

    satellite.answer = answer
    assert player.take_over(LONG)["success"]
    assert satellite.actions() == ["play_songs", "add_songs", "pause", "add_songs", "jump", "seek", "pause",
                                   "repeat", "shuffle"]


def test_nova_talking_while_a_long_queue_goes_in_carries_it_on_after(make_player):
    # Paused for Nova to talk while the songs go in: carried on once Nova has finished, not under the reply.
    player, satellite = make_player(state(playing=False))

    def answer(action, fields):
        if action == "add_songs" and "pause" not in satellite.actions():
            player.pause_for_speech()
        return {"ok": True}

    satellite.answer = answer
    assert player.take_over(LONG)["success"]
    assert "resume" not in satellite.actions() and satellite.actions()[-3] == "pause"
    assert player.was_playing()
    player.resume_after_speech()
    assert satellite.actions()[-1] == "resume"

    # Nova finished before they're all in: carried on once they are, from the song moved, not before.
    player, satellite = make_player(state(playing=False))

    def answer(action, fields):
        if action == "add_songs" and "pause" not in satellite.actions():
            player.pause_for_speech()
            player.resume_after_speech()
        return {"ok": True}

    satellite.answer = answer
    assert player.take_over(LONG)["success"]
    assert satellite.actions() == ["play_songs", "add_songs", "pause", "add_songs", "jump", "seek", "resume",
                                   "repeat", "shuffle"]


def test_skip_and_previous_while_talking_wait_for_the_hold(make_player):
    # As a play is: not under the reply, which skipping would start in Feishin, but once it has finished.
    player, satellite = make_player(state(index=1, position=1.0))
    player.pause_for_speech()
    assert player.skip() == {"success": True, "message": "Skipped", "silent": True}
    assert player.previous() == {"success": True, "message": "Previous song", "silent": True}
    assert satellite.actions() == ["pause"]
    player.resume_after_speech()
    # In the order said, then carried on, as it was playing.
    assert satellite.actions() == ["pause", "next", "previous", "resume"]

    # Paused by the user before Nova talked: skipped, and left paused.
    player, satellite = make_player(state(index=1, playing=False))
    player.pause_for_speech()
    player.skip()
    player.resume_after_speech()
    assert satellite.actions() == ["next"]

    # A song asked for after it is what plays, so a skip before it is dropped; and "pause" drops them all.
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(), answers=answers)
    player.pause_for_speech()
    player.skip()
    player.play("Song 1 by Band")
    player.resume_after_speech()
    assert satellite.actions() == ["pause", "play_songs", "resume"]
    player, satellite = make_player(state())
    player.pause_for_speech()
    player.skip()
    player.cancel_resume()
    player.resume_after_speech()
    assert satellite.actions() == ["pause"]


def test_carrying_on_while_talking_waits_for_the_hold(make_player):
    player, satellite = make_player(state(playing=False))
    player.pause_for_speech()
    assert player.play() == {"success": True, "message": "Resumed playback", "silent": True}
    assert satellite.asked == []
    player.resume_after_speech()
    assert satellite.asked == [("resume", {})]


def test_hold_for_speech_keeps_it_to_the_end(make_player):
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(playing=False), answers=answers)
    executor = SimpleNamespace(conversation=SimpleNamespace(on_at=lambda name: True), satellite=satellite)
    player.pause_for_speech()
    reply = ActionExecutor._until_the_conversation_ends(executor, player, player.play("Song 1 by Band"))
    # In Feishin, but paused for the conversation's end, not played quietly under it.
    assert reply == {"success": True, "message": PLAY_WHEN_DONE}
    assert satellite.asked == [("play_songs", {"ids": ["s1"], "index": 0, "position": 0.0, "paused": True})]
    player.resume_after_speech()
    assert satellite.actions() == ["play_songs", "resume"]


def test_hold_for_speech_pauses_feishin_playing_outside_a_hold(make_player):
    player, satellite = make_player(state(playing=True))
    assert player.hold_for_speech() is True
    assert satellite.asked == [("pause", {})]
    satellite.push(state(playing=False))
    player.resume_after_speech()
    assert satellite.actions() == ["pause", "resume"]

    quiet, nothing = make_player(state(playing=False))
    assert quiet.hold_for_speech() is False and nothing.asked == []


def test_cancel_resume_drops_what_was_kept(make_player):
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    player, satellite = make_player(state(), answers=answers)
    player.pause_for_speech()
    player.play("Song 1 by Band")
    player.cancel_resume()
    player.resume_after_speech()
    # In Feishin, as said, but left paused.
    assert satellite.actions() == ["pause", "play_songs"]


def test_pause_for_speech_leaves_paused_music_paused(make_player):
    player, satellite = make_player(state(playing=False))
    player.pause_for_speech()
    assert not player.was_playing() and not player.is_playing()
    player.resume_after_speech()
    assert satellite.asked == []


def test_music_held_for_speech_counts_as_playing(make_player):
    player, satellite = make_player(state(playing=True))
    player.pause_for_speech()
    satellite.push(state(playing=False))
    assert player.is_playing() and player.now_playing()["playing"]


# Whose music it is

def test_has_music_false_when_stale_or_moved_away(make_player):
    clock = Clock()
    player, satellite = make_player(state(playing=True), clock=clock)
    assert player.has_music() and player.is_playing()
    clock.now += 100
    satellite.push(state(playing=False))
    clock.now += FRESH - 1
    assert player.has_music() and not player.is_playing()
    clock.now += 2
    assert not player.has_music()

    satellite.push(state(playing=True))
    assert player.has_music()
    assert player.hand_over() is not None
    satellite.push(state(playing=False))
    # Moved away, so not picked up again, however fresh...
    assert not player.has_music()
    # ...until Feishin plays again.
    satellite.push(state(playing=True))
    assert player.has_music()

    satellite.push(state(ids=(), playing=False))
    assert not player.has_music()


def test_a_paused_queue_already_there_isnt_fresh(make_player):
    # Nothing says when Feishin last played a queue found paused, so it is old.
    player, _ = make_player(state(playing=False))
    assert not player.has_music()


def test_hand_over_then_take_over_round_trip(make_player):
    clock = Clock()
    player, satellite = make_player(state(ids=("s1", "s2", "s3"), index=1, position=30.0, shuffle=True,
                                          repeat="all", start=4, length=10), clock=clock)
    clock.now += 4
    handed = player.hand_over()
    assert satellite.asked == [("pause", {})]
    assert [s["id"] for s in handed["queue"]] == ["s1", "s2", "s3"] and handed["queue"][1]["title"] == "Song 2"
    assert handed["unshuffled"] == handed["queue"] and handed["unshuffled"] is not handed["queue"]
    assert handed["index"] == 1 and handed["position"] == 34.0
    assert handed["repeat"] == "all" and handed["shuffle"] is True
    # Nothing comes back after the reply: it's been moved.
    player.resume_after_speech()
    assert satellite.asked == [("pause", {})]

    other, there = make_player()
    assert other.take_over(handed) == {"success": True, "message": "Playing"}
    assert there.asked == [("play_songs", {"ids": ["s1", "s2", "s3"], "index": 1, "position": 34.0}),
                           ("repeat", {"mode": "all"}), ("shuffle", {"on": True})]


def test_hand_over_leaves_out_songs_not_in_the_library(make_player):
    player, _ = make_player(state(ids=("elsewhere", "s2", "s3"), index=1, position=5.0))
    handed = player.hand_over()
    assert [s["id"] for s in handed["queue"]] == ["s2", "s3"]
    assert handed["index"] == 0 and handed["position"] == 5.0

    # The song playing not in it: the one after it, from its start.
    player, _ = make_player(state(ids=("s1", "elsewhere", "s3"), index=1, position=5.0))
    handed = player.hand_over()
    assert [s["id"] for s in handed["queue"]] == ["s1", "s3"]
    assert handed["index"] == 1 and handed["position"] == 0.0

    # None of it in the library: nothing to move, and Feishin left playing.
    player, satellite = make_player(state(ids=("elsewhere",)))
    assert player.hand_over() is None and satellite.asked == []


def test_hand_over_that_cant_pause_feishin_moves_nothing(make_player):
    player, satellite = make_player(state(playing=True))
    satellite.answer = {"ok": False, "problem": "failed"}
    with pytest.raises(RuntimeError):
        player.hand_over()
    assert player.has_music()


def test_take_over_while_talking_starts_after_the_hold(make_player):
    player, satellite = make_player(state(ids=(), playing=False))
    player.pause_for_speech()
    handed = {"queue": [song(1), song(2)], "unshuffled": [song(1), song(2)], "index": 1, "position": 3.0,
              "repeat": "off", "shuffle": False}
    assert player.take_over(handed) == {"success": True, "message": "Playing"}
    assert satellite.asked == [("play_songs", {"ids": ["s1", "s2"], "index": 1, "position": 3.0, "paused": True}),
                               ("repeat", {"mode": "off"}), ("shuffle", {"on": False})]
    player.resume_after_speech()
    assert satellite.actions() == ["play_songs", "repeat", "shuffle", "resume"]


# Feishin gone, and failing

def test_feishin_gone_reports_no_music(make_player):
    player, satellite = make_player(state())
    satellite.push(None)
    assert not player.has_music() and not player.is_playing()
    assert player.now_playing() is None and player.song_at("this") is None and player.cover() is None
    assert player.current_track() == {"success": False, "message": "Nothing's playing."}
    # Nothing is playing, and Nova didn't try to open Feishin, so it doesn't say it couldn't.
    assert player.skip() == {"success": False, "message": "There's nothing playing to skip."}
    assert player.previous() == {"success": False, "message": "There's nothing to go back to."}
    assert player.restart() == {"success": False, "message": "There's nothing playing to start again."}
    assert player.repeat("all") == {"success": False, "message": "Feishin isn't open."}
    assert player.shuffle(True) == {"success": False, "message": "Feishin isn't open."}
    assert player.set_volume(40) == {"success": False, "message": "Feishin isn't open."}
    player.pause_for_speech()
    player.resume_after_speech()
    assert satellite.asked == []

    # Back again: read again.
    satellite.push(state())
    assert player.has_music() and player.now_playing()["track"] == "Song 1"


def test_a_satellite_gone_is_no_music(make_player):
    player, satellite = make_player(state())
    satellite.connected = False
    assert not player.has_music() and not player.is_playing() and player.now_playing() is None
    assert player.skip() == {"success": False, "message": NO_ANSWER}
    assert player.set_volume(40) == {"success": False, "message": NO_ANSWER}
    assert player.pause() == {"success": True, "message": "Paused", "chime": True}
    assert satellite.asked == []


def test_each_problem_has_its_line(make_player):
    answers = {"search3": {"searchResult3": {"song": [song(1)]}}}
    for problem, line in LINES.items():
        player, satellite = make_player(state(), answers=answers)
        satellite.answer = {"ok": False, "problem": problem}
        assert player.play("Song 1 by Band") == {"success": False, "message": line}
        assert player.skip() == {"success": False, "message": line}
    player, satellite = make_player(state(), answers=answers)
    satellite.answer = None
    assert player.play("Song 1 by Band") == {"success": False, "message": NO_ANSWER}
    satellite.answer = ValueError("too long")
    assert player.play("Song 1 by Band") == {"success": False, "message": NO_ANSWER}


def test_close_leaves_feishin_playing(make_player):
    player, satellite = make_player(state())
    assert satellite.on_feishin_state is not None
    player.close()
    assert satellite.asked == []
    # No longer listening, so a closed player isn't kept by the satellite.
    assert satellite.on_feishin_state is None


def test_states_heard_on_the_links_thread(make_player):
    player, satellite = make_player(state(playing=False))
    pushed = threading.Thread(target=lambda: [satellite.push(state(playing=n % 2 == 0)) for n in range(200)])
    pushed.start()
    for _ in range(200):
        player.has_music()
        player.now_playing()
    pushed.join()
    assert player.has_music()
