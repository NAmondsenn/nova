"""
Music on the phone, and moving it there and back: a made-up Navidrome, a phone with Symfonium, a PC with Feishin and a Pi
with Nova's own player, by the real rules, actions, players and moves. Time is made up as well, so that what a move takes
is known to the second.
"""

import copy
import logging
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import requests

from voice_assistant import brain as brain_module
from voice_assistant import feishin, network, phone_moves, phone_music
from voice_assistant.actions import Action, ActionExecutor
from voice_assistant.brain import Brain
from voice_assistant.feishin import FeishinPlayer
from voice_assistant.intents import LocalIntents
from voice_assistant.music import MUSIC_MOVED, PHONE_MUSIC, MusicHold, make_player
from voice_assistant.navidrome import FOR_THE_PHONE, NavidromePlayer
from voice_assistant.phone_moves import LOST_PHONE, ONCE_ON
from voice_assistant.phone_music import (ANY_SONG, CANT_SEE, FROM_NOVA, LIKE_IT, NO_SYMFONIUM, NO_VOLUME, NOT_IN_LIBRARY,
                                         NOT_TAKEN, NOTHING_AFTER, STILL_CANT_SEE, FromNova, PhonePlayer)
from voice_assistant.protocol import parse_feishin_state
from voice_assistant.satellite_rooms import SatelliteRooms

NAVIDROME = "http://navidrome.local:4533"
OPEN_IT = "Open Nova on your phone and I'll move it."
MOVING = "Moving it to your phone."


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.setattr(network, "online", lambda: True)


def song(n, artist="The Examples", album=None):
    """A song three minutes and n seconds long, so that each has a length of its own."""
    return {"id": f"s{n}", "title": f"Example {n}", "artist": artist, "album": album or f"Album {n}",
            "albumId": f"al-{album or n}", "duration": 180 + n % 60, "coverArt": f"al-{n}"}


def ids(*numbers):
    return [f"s{n}" for n in numbers]


class Answer:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


class PretendNavidrome:
    """Navidrome by both its APIs, as a session of requests has it: songs, playlists, what was played and what plays."""

    def __init__(self, songs, now):
        self.songs = {each["id"]: each for each in songs}
        self.now = now
        self.playlists, self.liked, self.similar = {}, [], []
        # The players it has seen - see _phones_in_navidrome - and what happens as it's asked for them.
        self.players, self.answers_players = [], lambda: None
        # The queue Feishin keeps there.
        self.kept = []
        # What was played, the last one first, as (id, seconds ago), and what Symfonium said that it plays.
        self.played, self.playing = [], []
        self.asked, self.down = [], False
        # What it gives by chance, and how many it was asked for.
        self.by_chance, self.sizes = [], []
        # What happens while a playlist is filled.
        self.filling = lambda: None
        self.writes = []

    def playlist(self, name, song_ids, owner="nova", **more):
        playlist = {"id": f"p{len(self.playlists) + 1}", "name": name, "owner": owner, "public": False, "comment": "",
                    "changed": "1", "songs": list(song_ids), **more}
        self.playlists[playlist["id"]] = playlist
        return playlist

    def named(self, name):
        return next((each for each in self.playlists.values() if each["name"] == name), None)

    def play(self, *song_ids, every=200):
        """These were played one after another up to now, in this order."""
        for place, song_id in enumerate(song_ids):
            self.played.insert(0, (song_id, self.now() - (len(song_ids) - place) * every))

    def post(self, url, json=None, timeout=None):
        return Answer({"token": "tok"})

    def get(self, url, params=None, timeout=None, headers=None, stream=False):
        if self.down:
            raise requests.ConnectionError("down")
        params = dict(params or {})
        if url.endswith("/api/player"):
            self.asked.append("player")
            self.answers_players()
            return Answer([{**each, "lastSeen": datetime.fromtimestamp(self.now() - each["seen"], timezone.utc).isoformat()}
                           for each in self.players])
        if "/api/" in url:
            assert url.endswith("/api/song") and (params.get("_sort"), params.get("_order")) in (
                ("play_date", "DESC"), (None, None))
            self.asked.append("song")
            seen, found = set(), []
            for song_id, at in self.played:
                if song_id not in seen:
                    seen.add(song_id)
                    found.append({**self.songs[song_id], "playDate": datetime.fromtimestamp(at, timezone.utc).isoformat()})
            return Answer((found + [{"id": "never", "title": "Never Played"}])[:params["_end"]],
                          headers={"X-Total-Count": str(len(self.songs))})
        endpoint = url.rsplit("/rest/", 1)[1]
        self.asked.append(endpoint)
        body = getattr(self, f"_{endpoint}")(params)
        return Answer({"subsonic-response": copy.deepcopy({"status": "ok", **(body or {})})})

    def _entries(self, song_ids):
        return [self.songs[song_id] for song_id in song_ids]

    def _getPlaylists(self, params):
        return {"playlists": {"playlist": [{**{key: value for key, value in each.items() if key != "songs"},
                                            "songCount": len(each["songs"])} for each in self.playlists.values()]}}

    def _getPlaylist(self, params):
        return {"playlist": {"entry": self._entries(self.playlists[params["id"]]["songs"])}}

    def _createPlaylist(self, params):
        if "playlistId" not in params:
            made = self.playlist(params["name"], [])
            self.writes.append(("made", made["id"]))
            return {"playlist": {"id": made["id"]}}
        self.writes.append(("filled", params["playlistId"]))
        self.filling()
        self.playlists[params["playlistId"]]["songs"] = list(params["songId"])

    def _updatePlaylist(self, params):
        playlist = self.playlists[params["playlistId"]]
        self.writes.append(("changed", playlist["id"]))
        playlist["songs"] += params.get("songIdToAdd") or []
        if "comment" in params:
            playlist["comment"] = params["comment"]
        if "public" in params:
            playlist["public"] = params["public"] == "true"

    def _getStarred2(self, params):
        return {"starred2": {"song": self._entries(self.liked)}}

    def _getSimilarSongs(self, params):
        return {"similarSongs": {"song": self._entries(self.similar)}}

    def _getNowPlaying(self, params):
        return {"nowPlaying": {"entry": [{**self.songs[song_id], "username": user, "playerName": client}
                                         for song_id, user, client in self.playing]}}

    def _getPlayQueue(self, params):
        return {"playQueue": {"entry": self._entries(self.kept), "changedBy": "Feishin"}}

    def _getSong(self, params):
        return {"song": self.songs[params["id"]]}

    def _getAlbum(self, params):
        return {"album": {"song": [each for each in self.songs.values() if each["albumId"] == params["id"]]}}

    def _getRandomSongs(self, params):
        self.sizes.append(params["size"])
        return {"randomSongs": {"song": self._entries(self.by_chance)}}

    def _search3(self, params):
        words = set(params["query"].lower().split())
        found = [each for each in self.songs.values()
                 if words <= set(f"{each['title']} {each['artist']}".lower().split())]
        return {"searchResult3": {"song": found if params["songCount"] else [], "album": [], "artist": []}}


class PretendPhone:
    """A phone's link and its Symfonium. A playlist takes some seconds to begin."""

    name, machine = "phone", "phone"
    knows_player, connected = True, True

    def __init__(self, navidrome, clock, access=True):
        self.navidrome, self.clock, self.access = navidrome, clock, access
        self.player, self.on_player = None, None
        self.asked, self.told, self.sent = [], [], []
        self.queue, self.index, self.at, self.since = [], 0, 0.0, clock.now
        self.playing = self.hushed = False
        # When it was paused, which an older app doesn't tell.
        self.paused_at, self.tells = clock.now, True
        self.app = None
        # What comes of a playlist, how long it takes, and what happens meanwhile.
        self.problem, self.takes, self.meanwhile = None, 5.0, None
        self.answers = True
        # Set while a playlist begins, for a pause to drop it.
        self.beginning = self.dropped = False

    def place(self):
        return self.at + (self.clock.now - self.since if self.playing and not self.hushed else 0)

    def set(self, playing=None, index=None, at=None, hushed=None):
        self.at, self.since = self.place() if at is None else at, self.clock.now
        if self.playing and playing is False:
            self.paused_at = self.clock.now
        self.playing = self.playing if playing is None else playing
        self.index = self.index if index is None else index
        self.hushed = self.hushed if hushed is None else hushed
        if self.player is not None:
            self.say()

    def plays(self, song_ids, index=0, at=0.0, playing=True):
        """The user plays these himself."""
        self.app, self.queue = "app.symfonik.music.player", list(song_ids)
        self.set(playing, index, at)

    @property
    def song(self):
        return self.queue[self.index] if self.app else None

    def shown(self):
        if not self.access:
            return {"access": False}
        if self.app is None:
            return {"access": True, "app": None}
        song = self.navidrome.songs[self.song]
        return {"access": True, "app": self.app, "symfonium": self.app.startswith("app.symfonik"), "title": song["title"],
                "artist": song["artist"], "album": song["album"], "duration": song["duration"] * 1000 + 400,
                "position": int(self.place() * 1000), "playing": self.playing, "hushed": self.hushed and self.playing,
                **({} if self.playing or not self.tells else {"paused_for": int((self.clock.now - self.paused_at) * 1000)})}

    def say(self):
        self.player = {**self.shown(), "said": self.clock.now}
        if self.on_player is not None:
            self.on_player(self.name, self.player)

    def ask_player(self, wanted=False):
        self.asked.append(wanted)
        if not self.answers:
            return None
        self.say()
        return self.player

    def tell_player(self, action, to=None):
        self.told.append(action if to is None else (action, to))
        if not self.answers:
            return None
        if self.beginning:
            self.dropped = True
        elif self.app is None:
            return {"ok": False, "problem": "no_player"}
        if self.app is not None:
            if action in ("next", "previous"):
                self.set(index=self.index + (1 if action == "next" else -1), at=0.0)
            elif action == "seek":
                self.set(at=to / 1000)
            else:
                self.set(playing=action == "play")
        return {"ok": True}

    def play_playlist(self, playlist, song, at=None, age=0, still=False):
        self.sent.append((playlist, song, at, still))
        self.beginning, self.dropped = True, False
        self.clock.now += self.takes
        if self.meanwhile is not None:
            self.meanwhile()
        self.beginning = False
        if self.dropped:
            return {"ok": False, "problem": "dropped"}
        if not self.answers:
            return None
        if self.problem:
            return {"ok": False, "problem": self.problem}
        there = self.navidrome.named(playlist)
        assert not there["public"] and self.navidrome.songs[there["songs"][0]]["title"] == song["title"]
        length = song["duration"] / 1000
        place = 0.0 if at is None else at / 1000 + (0 if still else self.takes)
        self.plays(there["songs"], at=min(place, length - 0.5))
        return {"ok": True, "position": int(self.at * 1000)}


class PretendFeishin:
    """A PC's link and its Feishin. Putting songs in takes some seconds."""

    name, machine = "pc", "pc"
    connected, knows_player = True, False

    def __init__(self, clock):
        self.clock = clock
        self.feishin_state, self.on_feishin_state = None, None
        self.queue, self.index, self.at, self.since, self.playing = [], 0, 0.0, clock.now, False
        self.takes, self.meanwhile, self.refuses, self.ignores = 4.0, None, (), ()
        # Whether it starts with no answer in time: "at once", or "later", as it is told the next thing.
        self.slow, self.late = None, False
        self.asked = []

    def place(self):
        return self.at + (self.clock.now - self.since if self.playing else 0)

    def set(self, playing=None, index=None, at=None):
        self.at, self.since = self.place() if at is None else at, self.clock.now
        self.playing = self.playing if playing is None else playing
        self.index = self.index if index is None else index
        # As much of it as the satellite reports.
        first = max(0, min(self.index - 25, len(self.queue) - 100))
        window = self.queue[first:first + 100]
        self.feishin_state = parse_feishin_state({
            "song": {"id": self.queue[self.index], "title": "As Feishin has it", "artist": "", "album": "", "duration": 200.0},
            "playing": self.playing, "position": self.at, "volume": 30, "shuffle": False, "repeat": "off", "queue": window,
            "index": self.index - first, "start": first, "length": len(self.queue)})
        assert self.feishin_state is not None
        if self.on_feishin_state is not None:
            self.on_feishin_state(self.feishin_state)

    def plays(self, song_ids, index=0, at=0.0, playing=True):
        self.queue = list(song_ids)
        self.set(playing, index, at)

    @property
    def song(self):
        return self.queue[self.index] if self.queue else None

    def ask_feishin(self, action, wait=None, **fields):
        self.asked.append(action)
        if action in self.refuses:
            return {"ok": False, "problem": "failed"}
        if action in self.ignores:
            # Passed on, which is all it answers.
            return {"ok": True}
        if action == "pause" and self.late:
            # What it was slow to do comes first.
            self.late = False
            self.set(True)
        if action == "resume" and self.slow:
            self.late = self.slow == "later"
            if not self.late:
                self.set(True)
            return None
        if action == "play_songs":
            self.queue = list(fields["ids"])
            self.set(False, 0, 0.0)
            self.clock.now += self.takes
            if self.meanwhile is not None:
                self.meanwhile()
            self.set(not fields.get("paused"), fields["index"], fields["position"])
        elif action == "add_songs":
            self.queue += fields["ids"]
        elif action == "jump":
            self.set(True, fields["index"], 0.0)
        elif action == "next":
            self.set(index=self.index + 1, at=0.0)
        elif action == "seek":
            self.set(at=fields["position"])
        elif action in ("pause", "resume"):
            if self.queue:
                self.set(action == "resume")
        return {"ok": True}


class PretendSpeaker:
    """What the Pi plays, a song at a time, each a playback of its own."""

    sample_rate = 48000

    def __init__(self):
        self.started = []

    def play_stream(self, song, volume=1.0, kind="reply", paused=False, most_ahead=None):
        done = threading.Event()
        self.started.append(SimpleNamespace(song=song, volume=volume, paused=paused, position=0, sample_rate=48000,
                                            duration=200.0, wait=done.wait, stop=done.set))
        return self.started[-1]


class House:
    """The brain, as far as music goes, with the satellites a test connects, and the user speaking at each of them."""

    move_music, find_satellite, names_satellite = Brain.move_music, Brain.find_satellite, Brain.names_satellite
    music_asked_for, _with_its_room = Brain.music_asked_for, Brain._with_its_room
    move_on_its_way, leave_move = Brain.move_on_its_way, Brain.leave_move
    spoken_name, not_connected, _named_satellites = Brain.spoken_name, Brain.not_connected, Brain._named_satellites

    def __init__(self, folder):
        # On the real clock, as what was played is by that one.
        self.now = SimpleNamespace(now=time.time())
        self.navidrome = PretendNavidrome([song(n) for n in range(1, 601)], lambda: self.now.now)
        self.rooms = SatelliteRooms(str(folder / "rooms.json"))
        for name, push_to_talk, machine in (("bedroom", False, "pi"), ("pc", True, "pc"), ("mac", True, "mac"),
                                            ("phone", True, "phone")):
            self.rooms.seen(name, push_to_talk, machine)
        self.sessions, self.said = {}, []
        # How often music which waited for the access has begun.
        self.begun = []
        self.from_nova = FromNova(str(folder / "from_nova.json"))
        self.music_came_from = None
        # The app the phone last had, as the brain keeps it while it is away.
        self.app = 8
        self.updates = SimpleNamespace(app_of=lambda name: self.app if name == "phone" else None)
        self.phone_moves = phone_moves.PhoneMoves(self.session_for, self.spoken_name,
                                                  lambda name, message, *_: self.said.append((name, message)),
                                                  lambda name: setattr(self, "music_came_from", name),
                                                  lambda name, text, asked_at: self.noted.append((name, text, asked_at)))
        # What Claude was told with nothing said.
        self.noted = []

    def satellites(self):
        return ["bedroom", "pc", "mac", "phone"]

    def session_for(self, name):
        session = self.sessions.get(name)
        return session if session is not None and session.satellite.connected else None

    def connected_sessions(self):
        return list(self.sessions.values())

    def room_sessions(self, name):
        return [session for session in [self.session_for(name)] if session is not None]

    def _connect(self, satellite, player):
        player._session = self.navidrome
        actions = ActionExecutor(music=player, volume=SimpleNamespace(step=10), satellite=satellite.name, spoken_name=self.spoken_name,
                                 mover=lambda *said: self.move_music(satellite.name, *said), elsewhere=self._elsewhere,
                                 music_asked=lambda pause: self.music_asked_for(satellite.name, pause),
                                 move_left=lambda: self.leave_move(satellite.name))
        rules = LocalIntents(names_satellite=self.names_satellite, satellite=satellite.name,
                             at_phone=lambda: satellite.machine == "phone", music_playing=actions.music_playing,
                             music_waits=actions.music_waits, on_its_way=lambda: self.move_on_its_way(satellite.name))
        rules.moves_back = lambda: Brain.could_move_back(self)
        self.sessions[satellite.name] = SimpleNamespace(satellite=satellite, music_player=player, music=MusicHold(player),
                                                        actions=actions, rules=rules)
        return satellite

    def _elsewhere(self, said):
        session = self.session_for(self.find_satellite(said)[0])
        return (session.actions, None) if session else (None, "It isn't connected.")

    def pc(self):
        satellite = PretendFeishin(self.now)
        return self._connect(satellite, FeishinPlayer(NAVIDROME, "nova", "secret", satellite, clock=lambda: self.now.now))

    def phone(self, having=None, **how):
        """having: the songs it has as it connects, paused, how far into the first, and how many seconds ago he paused."""
        satellite = PretendPhone(self.navidrome, self.now, **how)
        if having is not None:
            satellite.plays(having[0], at=having[1], playing=False)
            satellite.paused_at -= having[2]
        player = PhonePlayer(NAVIDROME, "nova", "secret", satellite, self.from_nova, clock=lambda: self.now.now)
        player.on_stopped = lambda message: self.said.append(("phone", message))
        player.on_begun = lambda: self.begun.append(True)
        self._connect(satellite, player)
        satellite.ask_player()
        satellite.asked.clear()
        return satellite

    def pi(self, monkeypatch):
        speaker = PretendSpeaker()
        player = NavidromePlayer(NAVIDROME, "nova", "secret", speaker,
                                 SimpleNamespace(get=lambda category: 0.5, percent=lambda category: 50))
        player._decode = lambda song, start=0.0: (song, start)
        player._clock = lambda: self.now.now
        self._connect(SimpleNamespace(name="bedroom", machine="pi", connected=True, knows_player=False), player)
        return speaker

    def player(self, name):
        return self.sessions[name].music_player

    def says(self, name, *turns, over=None):
        """
        The user says each of these to Nova there, and hears her out - or says something else over her reply.

        Returns:
            What Nova replied to the last, "" for nothing but the music.
        """
        session, question, reply = self.sessions[name], None, None
        phone = session.satellite if session.satellite.machine == "phone" else None
        for text in turns:
            session.music.hold()
            if phone is not None and phone.app and phone.playing:
                phone.set(hushed=True)
            session.music.wait()
            action = question.chosen(text.lower().rstrip(".")) if question is not None else None
            if action is None:
                matched = session.rules.match(text)
                assert matched is not None and len(matched["actions"]) == 1, f"left to Claude: {text}"
                [action] = matched["actions"]
            result = session.actions.execute(action)
            question = result.ask_first
            # What is said on the phone while a playlist begins there would be cut off by it.
            reply = "" if result.ok and result.confirm in ("music", "chime") else result.say
            if result.after_said is not None and over is None:
                result.after_said()
            if phone is not None and phone.app:
                phone.set(hushed=False)
            session.music.release()
            session.music.wait()
        self.settle()
        return reply

    def settle(self):
        """Waits until whatever is on its way to the phone has come to something."""
        for thread in threading.enumerate():
            if thread.name in ("to-the-phone", "phone-music", "music-phone", "give-back", "came-back", "phone-waited"):
                thread.join(10)
                assert not thread.is_alive(), "a move which goes on for ever"

    def sounding(self):
        """The satellites music is heard on now."""
        return [name for name, session in self.sessions.items() if session.music_player.now_at()
                and session.music_player.now_at()[2]]


@pytest.fixture
def house(tmp_path, monkeypatch):
    made = House(tmp_path)
    monkeypatch.setattr(feishin, "STARTS_WITHIN", 0.3)
    monkeypatch.setattr(feishin, "QUIET_WITHIN", 0.3)
    monkeypatch.setattr(phone_moves, "COMES_BACK_WITHIN", 0.3)
    monkeypatch.setattr(phone_moves, "STILL_LINKED_FOR", 0.1)
    monkeypatch.setattr(phone_moves, "ASKS_EVERY", 0.02)
    monkeypatch.setattr(phone_music, "_sleep", lambda seconds: setattr(made.now, "now", made.now.now + seconds))
    yield made
    for session in made.sessions.values():
        session.music_player.close()


@pytest.fixture
def gym(house):
    """He plays his Gym playlist on the phone, shuffled, and has heard thirty of its sixty songs."""
    house.navidrome.playlist("Gym", ids(*range(1, 61)))
    house.navidrome.playlist("Everything", ids(*range(1, 400)))
    house.navidrome.playlist("Slow", ids(*range(100, 140)))
    house.navidrome.play(*ids(*range(1, 31)))
    phone = house.phone()
    phone.plays(ids(31, 45, 2), at=60.0)
    return phone


# From the phone

def test_his_playlist_goes_on_at_the_pc_at_the_same_second_without_what_he_has_just_heard(house, gym):
    pc = house.pc()
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    assert pc.song == "s31" and pc.playing and pc.place() == pytest.approx(60.0, abs=0.5)
    # The rest of Gym, not of Everything, and last the 25 he has just heard, the longest ago of them first: 6 to 30.
    fresh, heard = pc.queue[1:-25], pc.queue[-25:]
    assert sorted(fresh) == sorted(ids(*range(1, 6), *range(32, 61))) and heard == ids(*range(6, 31))
    assert fresh != ids(*range(1, 6), *range(32, 61))
    assert house.sounding() == ["pc"] and not gym.playing


def test_asked_at_the_pc_the_phone_plays_on_until_the_pc_has_it_and_the_place_goes_on_with_it(house, gym):
    pc = house.pc()
    heard = []
    pc.meanwhile = lambda: heard.append(gym.playing)
    assert house.says("pc", "Move it here.") == "Moved to the PC."
    # It took the PC four seconds, in which the phone went on.
    assert heard == [True] and pc.song == "s31"
    assert pc.place() == pytest.approx(64.0, abs=0.5)
    assert house.sounding() == ["pc"]


def test_to_the_pi_as_well(house, gym, monkeypatch):
    speaker = house.pi(monkeypatch)
    assert house.says("bedroom", "Bring the music here.") == "Moved to the Pi."
    deadline = time.monotonic() + 2
    while not speaker.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert speaker.started[0].song[0]["id"] == "s31" and speaker.started[0].song[1] == pytest.approx(60.0, abs=0.5)
    assert not gym.playing


def test_paused_music_starts_to_play_where_it_was_paused(house, gym):
    pc = house.pc()
    gym.set(playing=False)
    house.now.now += 600
    assert house.says("phone", "Move it to the PC.") == "Moved to the PC."
    assert pc.playing and pc.place() == pytest.approx(60.0, abs=0.1)


def test_the_pc_which_cant_take_it_leaves_it_on_the_phone(house, gym):
    pc = house.pc()
    pc.refuses = ("play_songs",)
    assert house.says("phone", "Move this to my PC.") == "I couldn't move the music to the PC, so it's staying on your phone."
    assert house.sounding() == ["phone"] and gym.told == []


def test_a_pc_which_isnt_there_leaves_it_on_the_phone(house, gym):
    assert house.says("phone", "Move this to my PC.") == "The PC isn't connected, so the music's staying on your phone."
    assert house.sounding() == ["phone"]


def test_the_phone_is_right_where_navidrome_says_another_song(house, gym):
    pc = house.pc()
    house.navidrome.playing = [("s7", "nova", "Symfonium [android]"), ("s8", "nova", "Feishin"), ("s9", "else", "Symfonium")]
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    assert pc.song == "s31"


def test_of_two_recordings_of_a_song_it_is_the_one_which_plays(house, gym):
    pc = house.pc()
    house.navidrome.songs["live"] = {**song(31), "id": "live", "duration": 400}
    house.navidrome.songs = {"live": house.navidrome.songs.pop("live"), **house.navidrome.songs}
    house.says("phone", "Move this to my PC.")
    assert pc.song == "s31"


def _shows_a_strange_song(house, phone):
    """The phone plays one the library hasn't got."""
    house.navidrome.songs["pod"] = {**song(700), "id": "pod", "title": "Episode 9"}
    phone.plays(["pod"])
    phone.shown = lambda said={key: value for key, value in phone.player.items() if key != "said"}: said
    del house.navidrome.songs["pod"]


def test_a_song_which_isnt_in_the_library_stays_and_says_why(house, gym):
    pc = house.pc()
    _shows_a_strange_song(house, gym)
    assert house.says("phone", "Move this to my PC.") == NOT_IN_LIBRARY
    assert pc.queue == [] and gym.playing


def test_what_another_app_plays_is_no_music_to_move(house, gym):
    pc = house.pc()
    pc.plays(ids(200, 201))
    gym.app = "com.example.podcasts"
    gym.say()
    # The PC's is the only music, so nothing is asked, and it's the PC's which comes.
    assert house.says("phone", "Move the music here.") == MOVING
    assert house.sounding() == ["phone"] and gym.queue == ids(200, 201)
    gym.app = "com.example.podcasts"
    gym.say()
    assert house.says("phone", "Move this to my PC.") == "There's no music to move."


def test_a_song_whose_length_is_said_late_is_still_the_song(house, gym):
    pc = house.pc()
    shown = gym.shown
    gym.shown = lambda: {**shown(), "duration": None, "album": None}

    def later():
        gym.shown = shown
        gym.say()

    pc.meanwhile = later
    house.says("pc", "Move it here.")
    assert pc.song == "s31" and pc.place() == pytest.approx(64.0, abs=0.5)


def test_titles_in_another_script_are_told_apart(house):
    songs = house.navidrome.songs
    songs["one"] = {**song(1), "id": "one", "title": "\u611b"}
    songs["two"] = {**song(1), "id": "two", "title": "\u5922"}
    phone, pc = house.phone(), house.pc()
    phone.plays(["two"])
    house.says("phone", "Move this to my PC.")
    assert pc.song == "two"


def test_navidrome_down_isnt_asked_for_the_song_at_every_look_but_is_as_he_asks(house, gym):
    house.pc()
    house.navidrome.down = True
    player, looked = house.player("phone"), []
    player.playing_on = lambda client: looked.append(client) or (_ for _ in ()).throw(requests.ConnectionError())
    for _ in range(5):
        assert player.now_playing()["cover"] is None
    assert len(looked) == 1
    # Not that it isn't in his library.
    assert house.says("phone", "Move this to my PC.") == "I can't reach Navidrome right now." and len(looked) == 2
    house.now.now += 61
    player.now_playing()
    assert len(looked) == 3


def test_an_album_heard_in_its_order_goes_on_in_its_order(house):
    for n in range(500, 512):
        house.navidrome.songs[f"s{n}"] = song(n, album="Long Player")
    house.navidrome.playlist("Everything", ids(*range(1, 601)))
    house.navidrome.play(*ids(*range(1, 20), 500, 501, 502))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(503))
    house.says("phone", "Move this to my PC.")
    assert pc.queue == ids(*range(503, 512))


def test_songs_of_one_album_heard_out_of_order_are_a_playlists(house):
    for n in range(500, 512):
        house.navidrome.songs[f"s{n}"] = song(n, album="Long Player")
    house.navidrome.playlist("Mixed", ids(*range(490, 530)))
    house.navidrome.play(*ids(490, 520, 505, 491, 500, 510))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(503))
    house.says("phone", "Move this to my PC.")
    assert set(pc.queue) == set(ids(*range(490, 530))) and pc.queue[-6:] == ids(490, 520, 505, 491, 500, 510)


@pytest.mark.parametrize("heard, known", [
    # Six of Gym before it, then eight, one of which is from elsewhere, and then too few to say.
    ([200, 201, 202, 203, 204, 1, 2, 3, 4, 5, 6], True), ([1, 2, 3, 4, 201, 5, 6, 7], True),
    ([200, 201, 202, 203, 204, 205, 1, 2, 3], False), ([1], False),
    # The first songs of it, all of which have to be on it.
    ([1, 2, 3], True), ([1, 2], True), ([1, 2, 200], False)])
def test_the_playlist_is_told_by_the_last_songs_but_for_one(house, heard, known):
    house.navidrome.playlist("Gym", ids(*range(1, 61)))
    house.navidrome.liked = ids(300, 301)
    house.navidrome.play(*ids(*heard))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(31))
    reply = house.says("phone", "Move this to my PC.")
    if known:
        assert reply == "Moved to the PC." and set(pc.queue) <= set(ids(*range(1, 61)))
    else:
        # Never silence after this song: songs like it, and it is said that they are.
        assert reply == f"Moved to the PC. {LIKE_IT}" and sorted(pc.queue) == ids(300, 301, 31)


def test_his_liked_songs_are_as_good_as_a_playlist(house):
    house.navidrome.liked = ids(*range(1, 50))
    house.navidrome.play(*ids(*range(1, 11)))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(20))
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    assert set(pc.queue) == set(ids(*range(1, 50))) and pc.queue[-10:] == ids(*range(1, 11))


def test_a_small_playlist_goes_on_after_what_he_hasnt_heard(house):
    house.navidrome.playlist("Small", ids(*range(1, 16)))
    house.navidrome.play(*ids(*range(1, 11)))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(11))
    house.says("phone", "Move this to my PC.")
    assert sorted(pc.queue[1:5]) == ids(12, 13, 14, 15) and pc.queue[5:] == ids(*range(1, 11))


def test_a_playlist_he_has_heard_all_of_begins_again_with_the_longest_ago(house):
    house.navidrome.playlist("Short", ids(*range(1, 8)))
    house.navidrome.play(*ids(*range(1, 7)))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(7))
    house.says("phone", "Move this to my PC.")
    assert pc.queue == ids(7, 1, 2, 3, 4, 5, 6)


def test_with_navidromes_history_out_of_reach_it_is_songs_like_it(house, gym, monkeypatch):
    pc = house.pc()
    house.navidrome.similar = ids(301, 302)
    monkeypatch.setattr(PhonePlayer, "last_played", lambda self, most: (_ for _ in ()).throw(requests.Timeout()))
    assert house.says("phone", "Move this to my PC.") == f"Moved to the PC. {LIKE_IT}"
    assert pc.queue[:3] == ids(31, 301, 302)


def test_with_a_navidrome_which_takes_too_long_it_is_anything_from_the_library(house, gym, monkeypatch):
    pc, slow = house.pc(), threading.Event()
    monkeypatch.setattr(phone_music, "LONGEST_LOOK", 0.2)
    monkeypatch.setattr(PhonePlayer, "_his_playlists", lambda self: slow.wait(20) and [])
    house.navidrome.by_chance = ids(500, 31, 501)
    assert house.says("phone", "Move this to my PC.") == f"Moved to the PC. {ANY_SONG}"
    assert pc.queue == ids(31, 500, 501)
    slow.set()


def test_with_no_songs_to_be_had_either_it_isnt_said_that_there_are(house, gym, monkeypatch):
    pc, slow = house.pc(), threading.Event()
    monkeypatch.setattr(phone_music, "LONGEST_LOOK", 0.2)
    monkeypatch.setattr(PhonePlayer, "_his_playlists", lambda self: slow.wait(20) and [])
    assert house.says("phone", "Move this to my PC.") == f"Moved to the PC. {NOTHING_AFTER}"
    assert pc.queue == ids(31)
    slow.set()


def test_finding_the_song_is_given_no_longer_than_the_rest(house, gym, monkeypatch):
    house.pc()
    slow = threading.Event()
    monkeypatch.setattr(phone_music, "LONGEST_LOOK", 0.2)
    monkeypatch.setattr(PhonePlayer, "playing_on", lambda self, client: slow.wait(20) and [])
    began = time.monotonic()
    assert house.says("phone", "Move this to my PC.") == "I can't reach Navidrome right now."
    assert time.monotonic() - began < 5 and gym.playing
    slow.set()


def _everything_shuffled(house, heard=range(1, 61), artists=60):
    """He shuffles his whole library, of which some songs are on his playlists: as many artists as that among those heard."""
    songs = house.navidrome.songs
    for n in range(1, 601):
        songs[f"s{n}"] = song(n, artist=f"Artist {n % artists}")
    house.navidrome.liked = ids(*range(1, 601, 3))
    house.navidrome.play(*ids(*heard))
    songs["clean"] = {**song(590, artist="Somebody"), "id": "clean", "title": "Example 590 (Clean)"}
    songs["again"] = {**songs["s502"], "id": "again", "album": "The Best Of"}
    songs["heard again"] = {**songs["s60"], "id": "heard again", "album": "The Best Of"}
    house.navidrome.by_chance = ids(500, 60, 501, 80, 502) + ["clean", "again", "heard again"] + ids(503)


def test_his_whole_library_shuffled_goes_on_as_that_and_nothing_is_said_of_it(house):
    _everything_shuffled(house)
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(80))
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    # None he has just heard or which plays, no clean one, and no song twice.
    assert pc.queue == ids(80, 500, 501, 502, 503) and house.navidrome.sizes == [500]


def test_songs_by_few_artists_on_no_playlist_are_no_shuffle_of_everything(house):
    _everything_shuffled(house, artists=4)
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(80))
    assert house.says("phone", "Move this to my PC.") == f"Moved to the PC. {LIKE_IT}"
    assert "s500" not in pc.queue and len(pc.queue) > 1


@pytest.mark.parametrize("before, usual", [(range(1, 61), True), (range(1, 16), False)])
def test_just_begun_it_is_the_whole_library_if_he_usually_shuffles_that(house, before, usual):
    _everything_shuffled(house, before)
    # That was yesterday. Now he has heard one song, which is on no playlist, nor is this one.
    house.navidrome.played = [(song_id, at - 80_000) for song_id, at in house.navidrome.played]
    house.navidrome.play("s200")
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(80), at=10.0)
    reply = house.says("phone", "Move this to my PC.")
    assert reply == ("Moved to the PC." if usual else f"Moved to the PC. {LIKE_IT}")
    assert ("s500" in pc.queue) is usual


def test_three_songs_into_a_playlist_it_is_told_from_the_library_he_usually_shuffles(house):
    _everything_shuffled(house)
    house.navidrome.playlist("Gym", ids(200, 203, 206, 209, 212))
    house.navidrome.played = [(song_id, at - 80_000) for song_id, at in house.navidrome.played]
    house.navidrome.play(*ids(200, 206))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(209), at=10.0)
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    assert sorted(pc.queue[:3]) == ids(203, 209, 212) and pc.queue[3:] == ids(200, 206)


def test_a_playlist_which_cant_be_read_isnt_taken_for_the_whole_library(house, monkeypatch):
    _everything_shuffled(house)
    monkeypatch.setattr(PhonePlayer, "playlist_entries", lambda self, playlist_id: (_ for _ in ()).throw(requests.Timeout()))
    house.navidrome.playlist("Gym", ids(1, 2, 3, 4))
    phone = house.phone()
    house.pc()
    phone.plays(ids(80))
    assert house.says("phone", "Move this to my PC.") == f"Moved to the PC. {LIKE_IT}"


def test_playlists_are_read_once_until_they_change(house, gym):
    house.pc()
    house.says("phone", "Move this to my PC.")
    gym.plays(ids(32))
    house.navidrome.named("Slow")["changed"] = "2"
    house.navidrome.asked.clear()
    house.sessions["pc"].music_player.pause()
    house.says("phone", "Move this to my PC.")
    assert house.navidrome.asked.count("getPlaylist") == 1


# To the phone

def test_the_pc_pauses_as_she_answers_and_its_queue_goes_on_on_the_phone_from_that_very_place(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(*range(1, 51)), index=9, at=60.0)
    heard = []
    phone.meanwhile = lambda: heard.append(pc.playing)
    assert house.says("pc", "Move this to my phone.") == MOVING
    # In its order, from the song which played, and where that was as he asked: he is out of the room, and misses nothing.
    assert phone.queue == ids(*range(10, 51)) and phone.song == "s10"
    assert phone.place() == pytest.approx(60.0, abs=0.1) and phone.sent[0][3] is True
    assert heard == [False] and house.sounding() == ["phone"] and house.said == []
    # The PC's queue is still there, only paused.
    assert pc.queue == ids(*range(1, 51)) and pc.song == "s10"


@pytest.mark.parametrize("asked", ["Bring it to my phone.", "Move the music here.", "Bring it here.", "Play it on my phone."])
def test_asked_at_the_phone_it_comes(house, asked):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    assert house.says("phone", asked) == MOVING
    assert house.sounding() == ["phone"] and phone.place() == pytest.approx(30.0, abs=0.1)


@pytest.mark.parametrize("linked", [True, False])
def test_asked_at_the_phone_or_the_pi_the_pcs_music_is_quiet_before_she_has_said_a_word(house, monkeypatch, linked):
    pc = house.pc()
    if linked:
        house.phone()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    # Without what is left until her reply has been said.
    said = house.move_music("bedroom", "my phone")
    assert said["message"] == (MOVING if linked else OPEN_IT) and not pc.playing
    assert house.player("pc").has_music()


def test_from_the_pi_whose_queue_is_kept(house, monkeypatch):
    speaker, phone = house.pi(monkeypatch), house.phone()
    songs = [song(n) for n in range(1, 5)]
    house.player("bedroom")._start(songs, 1)
    while not speaker.started:
        time.sleep(0.01)
    speaker.started[0].position = 48000 * 20
    assert house.says("bedroom", "Move it to my phone.") == MOVING
    assert phone.queue == ids(2, 3, 4) and speaker.started[0].paused
    # Its queue is there for a "play", but it's no longer the music of the house.
    assert not house.player("bedroom").has_music() and house.sounding() == ["phone"]
    assert house.player("bedroom").play()["success"] and house.player("bedroom").now_at()[0] == "s2"


def test_a_queue_of_five_hundred_goes_as_two_hundred_and_all_of_it_comes_back(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(*range(1, 501)), index=100)
    house.navidrome.kept = list(pc.queue)
    house.says("pc", "Move this to my phone.")
    assert phone.queue == ids(*range(101, 301))
    phone.set(index=3, at=10.0)
    house.navidrome.play(*ids(101, 102, 103), every=60)
    assert house.says("phone", "Move it back.") == "Moved to the PC."
    # What the PC had given, not only the two hundred, and in the same order.
    assert pc.song == "s104" and pc.queue[pc.index:pc.index + 300] == ids(*range(104, 404))
    assert pc.place() == pytest.approx(10.0, abs=0.5)


@pytest.mark.parametrize("kept", [[], ids(*range(2, 501)), ids(*range(1, 50))])
def test_a_long_queue_navidrome_has_otherwise_goes_as_far_as_the_pc_reports_it(house, kept):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(*range(1, 501)), index=100)
    house.navidrome.kept = kept
    house.says("pc", "Move this to my phone.")
    assert phone.queue == ids(*range(101, 176))


@pytest.mark.parametrize("how", ["refused", "not_seen", "no answer"])
def test_a_phone_which_doesnt_take_it_leaves_the_music_paused_and_it_is_said_at_the_phone(house, how):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.takes = 12.0
    if how == "no answer":
        phone.meanwhile = lambda: setattr(phone, "answers", False)
    else:
        phone.problem = how
    assert house.says("pc", "Move this to my phone.") == MOVING
    # He has left the room, so it's said where he is, and nothing goes on where he isn't. One with no answer is lost.
    assert house.said == [("pc", LOST_PHONE) if how == "no answer" else ("phone", NOT_TAKEN)] and house.sounding() == []
    # "Play" at the PC goes on from there, or he asks again.
    phone.meanwhile, phone.problem, phone.answers = None, None, True
    if how == "refused":
        assert house.player("pc").play()["success"]
        assert house.sounding() == ["pc"] and pc.song == "s1" and pc.place() == pytest.approx(30.0, abs=0.1)
    else:
        assert house.says("phone", "Move it to my phone.") == MOVING
        assert house.sounding() == ["phone"] and phone.place() == pytest.approx(30.0, abs=0.1)


def test_with_no_symfonium_it_is_said_which_player_is_missing(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3))
    phone.problem = "no_player"
    house.says("pc", "Move this to my phone.")
    assert house.said == [("phone", NO_SYMFONIUM)] and house.sounding() == []


def test_what_is_said_of_a_phone_which_may_not_see_what_plays_names_the_way_on():
    # Whether he has said "Not now" to Nova's own question or not, and after a restart of the brain too.
    for sentence in (CANT_SEE, STILL_CANT_SEE):
        assert "otification access" in sentence and "settings" in sentence and "asks you" not in sentence


def test_a_phone_which_may_not_see_what_plays_is_told_how_once(house):
    pc, phone = house.pc(), house.phone(access=False)
    pc.plays(ids(1, 2, 3))
    assert house.says("pc", "Move this to my phone.") == f"{CANT_SEE} {ONCE_ON}"
    assert house.sounding() == []
    assert house.says("pc", "Move this to my phone.") == f"{STILL_CANT_SEE} {ONCE_ON}"
    # The app is told that he wants it, for it to ask him. He is leaving all the same, so it's quiet here.
    assert phone.asked and all(phone.asked) and phone.sent == []
    assert house.sounding() == []
    assert house.says("phone", "Move the music from my phone to the PC.") == STILL_CANT_SEE


def test_navidrome_out_of_reach_leaves_it_paused_where_it_is(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3))
    house.player("pc").handing_over()
    house.navidrome.down = True
    house.says("pc", "Move this to my phone.")
    assert house.said == [("phone", "I can't reach Navidrome right now.")]
    assert house.sounding() == [] and phone.sent == [] and house.player("pc").has_music()


def test_a_skip_while_it_is_on_its_way_is_made_there_too(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3, 4), at=30.0)
    phone.meanwhile = lambda: pc.set(index=1, at=0.0)
    house.says("pc", "Move this to my phone.")
    assert phone.song == "s2" and house.sounding() == ["phone"]


def test_the_time_the_playlist_takes_to_fill_doesnt_count(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    house.navidrome.filling = lambda: setattr(house.now, "now", house.now.now + 3)
    house.says("pc", "Move this to my phone.")
    assert phone.place() == pytest.approx(30.0, abs=0.1)


def test_another_song_which_begins_while_the_playlist_is_filled_is_the_one_it_begins_with(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3, 4), at=30.0)

    def goes_on():
        house.navidrome.filling = lambda: None
        pc.set(index=1, at=0.0)

    house.navidrome.filling = goes_on
    house.says("pc", "Move this to my phone.")
    assert phone.queue == ids(2, 3, 4) and phone.place() == pytest.approx(0.0, abs=0.1)
    assert house.sounding() == ["phone"]


def test_a_song_which_is_all_but_over_isnt_skipped_twice(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3, 4), at=song(1)["duration"] - 1.0)
    phone.meanwhile = lambda: pc.set(index=1, at=0.0)
    house.says("pc", "Move this to my phone.")
    # It has a second of the first left there, and then the second comes by itself.
    assert phone.song == "s1" and phone.told == [] and house.sounding() == ["phone"]


def test_paused_music_goes_to_the_phone_from_where_it_was_paused(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    pc.set(playing=False)
    house.now.now += 300
    assert house.says("phone", "Move the music here.") == MOVING
    assert phone.playing and phone.place() == pytest.approx(30.0, abs=0.1) and phone.sent[0][3] is True


def test_no_over_the_reply_leaves_it(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3))
    house.says("pc", "Move this to my phone.", over="No, leave it.")
    assert phone.sent == [] and house.sounding() == ["pc"]


def test_another_place_while_it_is_on_its_way_wins(house, monkeypatch):
    pc, phone = house.pc(), house.phone()
    speaker = house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    replies = []
    phone.meanwhile = lambda: replies.append(house.move_music("pc", "the Pi"))
    house.says("pc", "Move this to my phone.")
    assert replies == [{"success": True, "message": "Moved to the Pi."}]
    # What was on its way to the phone was dropped, and nothing is said of it.
    assert "pause" in phone.told and not phone.playing and house.said == []
    while not speaker.started:
        time.sleep(0.01)
    assert house.sounding() == ["bedroom"]


def test_he_plays_it_at_the_pc_again_while_it_is_on_its_way(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.meanwhile = lambda: pc.set(playing=True)
    house.says("pc", "Move this to my phone.")
    # He has changed his mind, so the phone is the one to be quiet.
    assert house.sounding() == ["pc"] and not phone.playing and house.said == []


def test_he_starts_it_at_the_pc_himself_while_nova_still_talks_there(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    hold = house.sessions["pc"].music
    phone.meanwhile = lambda: (hold.hold(), hold.wait(), pc.set(playing=True))
    house.says("pc", "Move this to my phone.")
    assert pc.playing and not phone.playing and house.said == []


def test_told_to_leave_it_while_it_is_on_its_way(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3))
    phone.meanwhile = lambda: house.move_music("pc", "the PC")
    house.says("pc", "Move this to my phone.")
    assert house.sounding() == ["pc"] and house.said == []


def test_pause_at_the_phone_while_it_is_on_its_way_stops_the_move(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    pause = Action("control_playback", {"action": "pause"})
    phone.meanwhile = lambda: house.sessions["phone"].actions.execute(pause)
    house.says("pc", "Move this to my phone.")
    assert house.sounding() == [] and house.said == []
    assert pc.song == "s1" and house.player("pc").has_music()


def test_there_and_back_and_there_within_seconds_waits_until_the_first_is_over(house):
    pc, phone = house.pc(), house.phone()
    pc.takes = 0.5
    pc.plays(ids(1, 2, 3), at=30.0)
    house.says("pc", "Move this to my phone.")
    over = house.now.now + phone_music.LANDS
    assert house.says("pc", "Move it here.") == "Moved to the PC."
    begun = []
    phone.meanwhile = lambda: begun.append(house.now.now - phone.takes)
    assert house.says("pc", "Move this to my phone.") == MOVING
    # And the time it waited isn't in the place: he had thirty seconds of the song, the PC half a second, the phone none.
    assert begun[0] >= over - 0.01 and house.sounding() == ["phone"] and phone.place() == pytest.approx(30.5, abs=0.6)


def test_a_phone_which_isnt_there_has_the_music_as_nova_is_opened_on_it(house):
    pc = house.pc()
    pc.plays(ids(1, 2, 3), at=30.0)
    assert house.says("pc", "Move this to my phone.") == OPEN_IT
    # He is on his way, so it's quiet from now on.
    assert house.sounding() == []
    house.now.now += 20
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert house.sounding() == ["phone"] and phone.place() == pytest.approx(30.0, abs=0.1)
    # Once.
    pc.set(playing=True)
    phone.set(playing=False)
    house.phone_moves.linked(house.sessions["phone"])
    assert house.sounding() == ["pc"]


def test_music_which_was_paused_as_it_was_asked_for_waits_for_the_phone_as_well(house):
    pc = house.pc()
    pc.plays(ids(1, 2, 3), at=30.0)
    pc.set(playing=False)
    assert house.says("pc", "Move this to my phone.") == OPEN_IT
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.playing and phone.place() == pytest.approx(30.0, abs=0.1)


@pytest.mark.parametrize("since", ["played there again", "too long"])
def test_a_phone_opened_later_has_nothing_begin_on_it(house, monkeypatch, since):
    pc = house.pc()
    pc.plays(ids(1, 2, 3))
    if since == "too long":
        monkeypatch.setattr(phone_moves, "WAITS_FOR", -1)
    house.says("pc", "Move this to my phone.")
    if since == "played there again":
        house.player("pc").play()
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.sent == []


def test_with_no_music_there_is_nothing_to_open_nova_for(house):
    house.pc()
    assert house.says("pc", "Move this to my phone.") == "There's no music to move."


def test_an_older_app_says_that_it_cant_yet(house):
    pc, phone = house.pc(), house.phone()
    phone.knows_player = False
    pc.plays(ids(1, 2, 3))
    assert house.says("pc", "Move this to my phone.") == PHONE_MUSIC
    assert house.sounding() == []


@pytest.mark.parametrize("how", ["refuses", "ignores"])
def test_a_pc_which_wont_be_stopped_is_said(house, monkeypatch, how):
    pc, phone = house.pc(), house.phone()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3))
    setattr(pc, how, ("pause",))
    # Asked at the Pi, as Nova quietens what plays where she is spoken to.
    house.says("bedroom", "Move this to my phone.")
    # It isn't his doing that it plays on there, so the phone does as well.
    assert phone.playing
    if how == "refuses":
        assert house.said == [("phone", "It's on your phone now, but I couldn't stop it on the PC.")]


# Asked again, called off, and out of reach

@pytest.mark.parametrize("asked_at", ["phone", "bedroom"])
@pytest.mark.parametrize("his", [None, 600])
def test_asked_again_after_a_failure_it_is_the_pcs_music_and_not_what_the_phone_tried(house, monkeypatch, asked_at, his):
    pc, phone = house.pc(), house.phone(having=None if his is None else (ids(200, 201), 50.0, his))
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    # The app wakes its player, which begins what it had last, and pauses that.
    phone.meanwhile = lambda: (phone.plays(ids(300, 301), at=5.0), phone.set(playing=False))
    phone.problem = "not_seen"
    assert house.says("pc", "Move this to my phone.") == MOVING
    assert house.said == [("phone", NOT_TAKEN)] and house.sounding() == []
    phone.meanwhile = phone.problem = None
    house.now.now += 40
    assert house.says(asked_at, "Move it to my phone.") == MOVING
    assert phone.song == "s1" and phone.place() == pytest.approx(30.0, abs=0.1) and house.sounding() == ["phone"]


def test_after_a_failure_it_is_the_phones_music_again_once_he_has_played_some_there(house, monkeypatch):
    pc, phone = house.pc(), house.phone()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.problem = "not_seen"
    house.says("pc", "Move this to my phone.")
    house.now.now += 60
    house.navidrome.playlist("Gym", ids(*range(200, 210)))
    phone.plays(ids(200, 201), at=5.0)
    house.now.now += 60
    phone.set(playing=False)
    assert house.says("bedroom", "Move it to the Pi.").startswith("Moved to the Pi.")
    assert house.player("bedroom").now_at()[0] == "s200"


@pytest.mark.parametrize("came_to_nothing", ["it failed", "he called it off"])
@pytest.mark.parametrize("asked", ["Move it to the Pi.", "Move it to my phone."])
def test_what_he_played_on_the_phone_himself_since_with_nova_closed_goes_before_an_old_move(house, monkeypatch, asked,
                                                                                          came_to_nothing):
    _on_the_pi(house, monkeypatch, 401, 402)
    pc = house.pc()
    house.says("bedroom", "Pause.")
    house.now.now += 24 * 3600
    pc.plays(ids(1, 2, 3), at=30.0)
    if came_to_nothing == "it failed":
        phone = house.phone()
        phone.problem = "not_seen"
        house.says("pc", "Move this to my phone.")
        house.sessions.pop("phone").music_player.close()
    else:
        house.says("pc", "Move this to my phone.")
        house.says("pc", "Pause.")
    # He is out for forty minutes, plays by hand, comes home, pauses, and only then opens Nova.
    house.navidrome.playlist("Gym", ids(*range(200, 210)))
    house.now.now += 2400
    phone = house.phone(having=(ids(200, 201), 50.0, 60))
    house.phone_moves.linked(house.sessions["phone"])
    house.says("bedroom", asked)
    if "Pi" in asked:
        assert house.player("bedroom").now_at()[0] == "s200" and house.sounding() == ["bedroom"]
    else:
        assert phone.song == "s200" and house.sounding() == ["phone"]


def test_a_failed_move_counts_for_an_hour_and_for_that_phone_alone(house, monkeypatch):
    _on_the_pi(house, monkeypatch, 1, 2, 3)
    phone = house.phone()
    phone.problem = "not_seen"
    house.says("bedroom", "Move this to my phone.")
    giver, everyone = house.phone_moves.giver, house.connected_sessions()
    assert giver("phone", everyone) is house.sessions["bedroom"] and giver("pc", everyone) is None
    house.now.now += 3601
    assert giver("phone", everyone) is None


def test_asked_twice_the_second_isnt_about_what_the_phone_plays_as_it_tries(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    replies = []

    def again():
        phone.meanwhile = None
        phone.plays(ids(300, 301), at=5.0)
        replies.append(house.move_music("pc", "my phone"))

    phone.meanwhile = again
    house.says("pc", "Move this to my phone.")
    replies[0]["after_said"]()
    house.settle()
    assert replies[0]["message"] == MOVING and house.said == []
    assert phone.song == "s1" and phone.place() == pytest.approx(30.0, abs=0.1) and house.sounding() == ["phone"]


@pytest.mark.parametrize("at", ["pc", "bedroom", "phone"])
@pytest.mark.parametrize("words", ["Pause.", "Stop."])
def test_pause_while_it_is_on_its_way_calls_the_move_off(house, monkeypatch, at, words):
    pc, phone = house.pc(), house.phone()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    # He asks at the Pi, for the music on the PC.
    phone.meanwhile = lambda: house.sessions[at].actions.execute(house.sessions[at].rules.match(words)["actions"][0])
    house.says("bedroom", "Move this to my phone.")
    assert house.sounding() == [] and house.said == [] and "pause" in phone.told
    # It's still there, at its place.
    phone.meanwhile = None
    assert house.says("bedroom", "Move it to my phone.") == MOVING
    assert phone.place() == pytest.approx(30.0, abs=0.1)


@pytest.mark.parametrize("at, words", [("phone", "Pause my PC."), ("bedroom", "Pause my PC."), ("pc", "Pause my PC."), ("pc", "Pause my phone."),
                                       ("phone", "Pause my phone.")])
def test_pause_with_either_of_them_named_calls_the_move_off_as_well(house, monkeypatch, at, words):
    pc, phone = house.pc(), house.phone()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.meanwhile = lambda: house.sessions[at].actions.execute(house.sessions[at].rules.match(words)["actions"][0])
    house.says("pc", "Move this to my phone.")
    assert house.sounding() == [] and house.said == [] and "pause" in phone.told


@pytest.mark.parametrize("words, called_off", [("Pause my PC.", True), ("Pause the Pi.", False)])
def test_pause_with_a_satellite_named_calls_off_a_move_which_waits_only_if_it_is_in_it(house, monkeypatch, words, called_off):
    pc = house.pc()
    _on_the_pi(house, monkeypatch, 4, 5)
    pc.plays(ids(1, 2, 3), at=30.0)
    assert house.says("pc", "Move this to my phone.") == OPEN_IT
    house.says("pc", words)
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    house.settle()
    assert (phone.sent == []) is called_off


NEVER_MIND = ["Never mind.", "Leave it.", "Cancel that.", "Forget it.", "Actually, never mind.", "No, leave it."]


@pytest.mark.parametrize("at", ["pc", "bedroom", "phone"])
@pytest.mark.parametrize("words", NEVER_MIND)
def test_never_mind_while_it_is_on_its_way_calls_the_move_off(house, monkeypatch, at, words):
    pc, phone = house.pc(), house.phone()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    replies = []
    rules, actions = house.sessions[at].rules, house.sessions[at].actions
    # Before there is a move, and once it is over, it is Claude's, as it always was.
    assert rules.match(words) is None
    phone.meanwhile = lambda: replies.append(actions.execute(rules.match(words)["actions"][0]).say)
    house.says("bedroom", "Move this to my phone.")
    assert replies == ["Okay, I won't move the music."]
    assert house.sounding() == [] and house.said == [] and "pause" in phone.told
    assert rules.match(words) is None


def test_never_mind_calls_off_a_move_which_waits_and_no_other_time(house, monkeypatch):
    pc = house.pc()
    house.pi(monkeypatch)
    pc.plays(ids(1, 2, 3), at=30.0)
    house.says("pc", "Move this to my phone.")
    # Said at the Pi, in another room, it is about something else.
    assert house.sessions["bedroom"].rules.match("Never mind.") is None
    assert house.says("pc", "Never mind.") == "Okay, I won't move the music."
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.sent == [] and house.sounding() == []
    # Nor once the time it waits is over.
    house.sessions.pop("phone").music_player.close()
    monkeypatch.setattr(phone_moves, "WAITS_FOR", -1)
    house.says("pc", "Move this to my phone.")
    assert house.sessions["pc"].rules.match("Never mind.") is None


@pytest.mark.parametrize("since", ["pause at the PC", "pause at the Pi", "no", "music at the PC", "his own music"])
def test_a_move_which_waits_for_the_closed_phone_is_called_off(house, monkeypatch, since):
    pc = house.pc()
    house.pi(monkeypatch)
    house.navidrome.playlist("Gym", ids(11, 12))
    pc.plays(ids(1, 2, 3), at=30.0)
    assert house.says("bedroom", "Move this to my phone.", over="No, leave it." if since == "no" else None) == OPEN_IT
    if since.startswith("pause"):
        house.says("pc" if since.endswith("PC") else "bedroom", "Pause.")
    elif since == "music at the PC":
        house.sessions["pc"].actions.execute(Action("play_playlist", {"name": "Gym"}))
        pc.set(playing=False)
    phone = house.phone()
    if since == "his own music":
        phone.plays(ids(200, 201))
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.sent == [] and house.said == []


def test_nova_talking_meanwhile_calls_nothing_off(house):
    pc = house.pc()
    pc.plays(ids(1, 2, 3), at=30.0)
    assert house.says("pc", "Move this to my phone.") == OPEN_IT
    # A timer goes off there, say.
    house.sessions["pc"].music.hold()
    house.sessions["pc"].music.wait()
    house.sessions["pc"].music.release()
    house.sessions["pc"].music.wait()
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.playing and house.sounding() == ["phone"]


def test_a_phone_in_a_dead_spot_is_lost_and_the_music_goes_on_as_it_links_again(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    # Its link still counts as there, as the brain takes fifteen seconds to notice.
    phone.meanwhile = lambda: setattr(phone, "answers", False)
    house.says("pc", "Move this to my phone.")
    assert house.said == [("pc", LOST_PHONE)] and house.sounding() == [] and house.noted == []
    phone.connected = False
    house.now.now += 30
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.place() == pytest.approx(30.0, abs=0.1) and house.sounding() == ["phone"]
    # All that Claude has otherwise is that the phone was lost.
    assert house.noted == [("phone", MUSIC_MOVED, "pc")] and len(house.said) == 1


def test_a_phone_which_answers_again_on_the_link_it_has_gets_the_music_as_well(house, monkeypatch):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    monkeypatch.setattr(phone_moves, "STILL_LINKED_FOR", 5)

    def silent():
        phone.meanwhile, phone.answers = None, False
        threading.Timer(0.2, lambda: setattr(phone, "answers", True)).start()

    phone.meanwhile = silent
    house.says("pc", "Move this to my phone.")
    assert house.said == [("pc", LOST_PHONE)]
    assert phone.place() == pytest.approx(30.0, abs=0.1) and house.sounding() == ["phone"]


def test_a_phone_which_answers_all_but_the_playlist_is_tried_there_once_more_and_no_longer(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    # The answer to each playlist is too late, and it answers what plays at once.
    phone.play_playlist = lambda playlist, song, at=None, age=0, still=False: phone.sent.append(playlist)
    house.says("pc", "Move this to my phone.")
    assert len(phone.sent) == 2 and house.said == [("pc", LOST_PHONE), ("phone", NOT_TAKEN)] and house.sounding() == []


def test_a_move_whose_time_is_over_isnt_tried_again(house, monkeypatch):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)

    def late():
        phone.meanwhile, phone.answers = None, False
        monkeypatch.setattr(phone_moves, "WAITS_FOR", -1)

    phone.meanwhile = late
    house.says("pc", "Move this to my phone.")
    phone.answers = True
    house.phone_moves.linked(house.sessions["phone"])
    assert len(phone.sent) == 1 and house.sounding() == []


def test_a_phone_which_doesnt_say_what_plays_is_waited_for_and_that_is_said(house):
    pc, phone = house.pc(), house.phone(access=False)
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.player, phone.answers = None, False
    assert house.says("pc", "Move this to my phone.") == "Your phone didn't answer. I'll move it once it does."
    assert house.sounding() == []
    phone.answers = phone.access = True
    house.phone_moves.linked(house.sessions["phone"])
    assert house.sounding() == ["phone"] and phone.place() == pytest.approx(30.0, abs=0.1)


def test_a_phone_which_had_begun_and_only_its_answer_was_lost_plays_on_from_where_it_is(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)

    def begins():
        phone.plays(ids(1, 2, 3), at=30.0)
        phone.connected = phone.answers = False

    phone.meanwhile = begins
    house.says("pc", "Move this to my phone.")
    house.now.now += 40
    phone.connected = phone.answers = True
    house.phone_moves.linked(house.sessions["phone"])
    assert len(phone.sent) == 1 and phone.place() == pytest.approx(70.0, abs=0.5) and house.sounding() == ["phone"]
    # It has moved: the PC's isn't "it" any more, and back is where it came from.
    assert not house.player("pc").has_music() and house.music_came_from == "pc" and len(house.noted) == 1


def test_a_move_refused_for_want_of_the_access_goes_on_as_he_gives_it(house):
    pc, phone = house.pc(), house.phone(access=False)
    pc.plays(ids(1, 2, 3), at=30.0)
    house.says("pc", "Move this to my phone.")
    # He goes to the phone's settings, by when the link is gone, and comes back.
    house.sessions.pop("phone").music_player.close()
    house.now.now += 60
    phone = house.phone(access=False)
    house.phone_moves.linked(house.sessions["phone"])
    assert house.said == [] and phone.sent == []
    phone.access = True
    phone.say()
    house.settle()
    assert phone.place() == pytest.approx(30.0, abs=0.1) and house.sounding() == ["phone"]
    assert house.said == [] and len(house.noted) == 1


@pytest.mark.parametrize("since", ["too long", "pause", "music at the Pi", "played at the PC again"])
def test_a_move_which_waits_for_the_access_doesnt_begin_out_of_the_blue(house, monkeypatch, since):
    pc, phone = house.pc(), house.phone(access=False)
    house.pi(monkeypatch)
    house.navidrome.playlist("Gym", ids(11, 12))
    pc.plays(ids(1, 2, 3), at=30.0)
    house.says("pc", "Move this to my phone.")
    if since == "too long":
        house.now.now += 121
    elif since == "pause":
        house.says("pc", "Pause.")
    elif since == "music at the Pi":
        house.sessions["bedroom"].actions.execute(Action("play_playlist", {"name": "Gym"}))
    else:
        pc.set(playing=True)
    phone.access = True
    phone.say()
    house.settle()
    assert phone.sent == []


def test_opened_with_no_access_he_is_told_there_and_it_goes_on_as_he_gives_it(house):
    pc = house.pc()
    pc.plays(ids(1, 2, 3), at=30.0)
    assert house.says("pc", "Move this to my phone.") == OPEN_IT
    phone = house.phone(access=False)
    house.phone_moves.linked(house.sessions["phone"])
    assert house.said == [("phone", f"{CANT_SEE} {ONCE_ON}")]
    phone.access = True
    phone.say()
    house.settle()
    assert house.sounding() == ["phone"]


# There and back

def test_there_and_back_and_there_again_in_his_words(house, gym):
    pc = house.pc()
    assert house.says("phone", "Hey, move this to my PC.".replace("Hey, ", "")) == "Moved to the PC."
    order = list(pc.queue)
    pc.set(index=2, at=20.0)
    assert house.says("pc", "Send the music to my phone.") == MOVING
    assert gym.queue == order[2:] and house.sounding() == ["phone"]
    house.navidrome.play(order[2], every=60)
    gym.set(index=1, at=5.0)
    assert house.says("phone", "Can you move it back to the PC, please?") == "Moved to the PC."
    # The same order goes on, with nothing worked out.
    assert pc.song == order[3] and pc.queue == order and pc.index == 3


def test_what_nova_sent_counts_only_while_it_is_what_plays(house, gym):
    pc = house.pc()
    pc.plays(ids(200, 31, 201, 202))
    gym.set(playing=False)
    house.says("pc", "Move this to my phone.")
    # Then he shuffles Gym himself, and one of the songs is one she sent.
    gym.plays(ids(40))
    house.navidrome.play(*ids(1, 2, 3, 4, 5, 6))
    gym.plays(ids(31))
    house.says("phone", "Move this to my PC.")
    assert not set(pc.queue) & set(ids(201, 202)) and set(pc.queue) <= set(ids(*range(1, 61)))


def test_what_nova_sent_doesnt_count_if_other_songs_were_played_while_nobody_looked(house, gym):
    pc = house.pc()
    pc.plays(ids(31, 201, 202))
    gym.set(playing=False)
    house.says("pc", "Move this to my phone.")
    house.navidrome.play(*ids(1, 2, 3, 4, 5, 6), every=1)
    house.says("phone", "Move this to my PC.")
    assert not set(pc.queue) & set(ids(201, 202))


# Paused music, and which of it is meant

def _on_the_pi(house, monkeypatch, *numbers):
    """The Pi plays these, each as long as a test wants."""
    speaker = house.pi(monkeypatch)
    house.player("bedroom")._start([song(n) for n in numbers])
    _until(lambda: speaker.started)
    return speaker


def _until(check):
    deadline = time.monotonic() + 3
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.mark.parametrize("linked_again", [False, True])
def test_home_again_the_phones_paused_music_comes_to_the_pi_which_had_it_before(house, monkeypatch, linked_again):
    speaker = _on_the_pi(house, monkeypatch, *range(1, 11))
    phone = house.phone()
    assert house.says("bedroom", "Move this to my phone.") == MOVING
    # Six songs on, on his walk, he pauses it, and comes home.
    for _ in range(6):
        phone.set(index=phone.index + 1, at=0.0)
        house.navidrome.play(phone.queue[phone.index - 1], every=1)
    phone.set(playing=False, at=70.0)
    if linked_again:
        # The phone leaves the mobile network for the one at home.
        queue, index = phone.queue, phone.index
        house.sessions["phone"].music_player.close()
        phone = house.phone()
        phone.plays(queue, index, 70.0, playing=False)
    before = len(speaker.started)
    assert house.says("bedroom", "Move it to the Pi.") == "Moved to the Pi."
    _until(lambda: len(speaker.started) > before)
    assert speaker.started[-1].song == (song(7), pytest.approx(70.0, abs=0.5)) and not speaker.started[-1].paused


def test_the_pis_own_queue_is_still_there_for_a_bare_play(house, monkeypatch):
    speaker = _on_the_pi(house, monkeypatch, 1, 2, 3)
    phone = house.phone()
    house.says("bedroom", "Move this to my phone.")
    phone.set(playing=False)
    assert house.player("bedroom").play()["success"] and not speaker.started[-1].paused
    # Playing again it's the Pi's music, to move as any.
    pc = house.pc()
    assert house.says("bedroom", "Move it to the PC.") == "Moved to the PC."
    assert pc.queue == ids(1, 2, 3)


def test_the_pcs_paused_music_comes_to_the_phone_and_not_the_phones_own_old_one(house):
    pc, phone = house.pc(), house.phone()
    phone.plays(ids(200, 201), at=12.0)
    phone.set(playing=False)
    house.now.now += 60
    pc.plays(ids(1, 2, 3), at=30.0)
    pc.set(playing=False)
    assert house.says("phone", "Move it to my phone.") == MOVING
    assert phone.queue == ids(1, 2, 3) and phone.playing and phone.place() == pytest.approx(30.0, abs=0.1)


def test_music_which_went_from_the_phone_to_the_pc_isnt_moved_from_the_phone_again(house, gym):
    pc = house.pc()
    house.says("phone", "Move this to my PC.")
    first = list(pc.queue)
    pc.set(index=3, at=5.0)
    pc.set(playing=False)
    # It is on the PC, paused, wherever the phone was left.
    assert house.says("phone", "Move it to my phone.") == MOVING
    assert gym.queue == first[3:] and gym.place() == pytest.approx(5.0, abs=0.1)


def test_feishin_which_doesnt_start_after_the_reply_gives_the_music_back_and_says_so(house, gym):
    pc = house.pc()
    pc.refuses = ("resume",)
    assert house.says("pc", "Move it here.") == "Moved to the PC."
    _until(lambda: house.said)
    assert house.said == [("pc", "The PC didn't start it, so it's back on your phone.")]
    assert gym.playing and gym.song == "s31" and house.sounding() == ["phone"]


@pytest.mark.parametrize("asked_at", ["pc", "phone"])
def test_feishin_which_only_says_that_it_was_told_gives_the_music_back_too(house, gym, asked_at):
    pc = house.pc()
    pc.ignores = ("resume",)
    assert house.says(asked_at, "Move it to the PC.") == "Moved to the PC."
    _until(lambda: house.said)
    assert house.said == [("pc", "The PC didn't start it, so it's back on your phone.")] and house.sounding() == ["phone"]


@pytest.mark.parametrize("slow, where", [("at once", "pc"), ("later", "phone")])
def test_feishin_which_is_only_slow_never_plays_beside_the_phone(house, gym, slow, where):
    pc = house.pc()
    pc.slow = slow
    house.says("pc", "Move it here.")
    house.settle()
    assert house.sounding() == [where]


def test_the_music_isnt_given_back_long_after_and_that_is_said(house, gym, monkeypatch):
    pc = house.pc()
    pc.refuses = ("resume",)
    monkeypatch.setattr(phone_moves, "GIVES_BACK_WITHIN", -1)
    house.says("pc", "Move it here.")
    _until(lambda: house.said)
    assert house.said == [("pc", "The PC didn't start it.")] and house.sounding() == []


@pytest.mark.parametrize("does", ["pauses", "plays"])
def test_the_music_isnt_given_back_to_a_phone_which_was_used_since(house, gym, does):
    pc = house.pc()
    session = house.sessions["pc"]
    session.music.hold()
    session.music.wait()
    session.actions.execute(Action("move_music", {"to": "here"}))
    if does == "pauses":
        house.player("phone").pause()
    else:
        gym.plays(ids(200, 201))
    pc.refuses = ("resume",)
    session.music.release()
    session.music.wait()
    house.settle()
    assert house.said == [] and gym.song == ("s31" if does == "pauses" else "s200") and gym.playing is (does == "plays")


@pytest.mark.parametrize("meanwhile", ["pause", "plays"])
def test_the_music_isnt_given_back_once_the_pc_has_played_it_or_he_has_said_pause(house, gym, meanwhile):
    pc = house.pc()
    session = house.sessions["pc"]
    if meanwhile == "plays":
        house.says("pc", "Move it here.")
    session.music.hold()
    session.music.wait()
    if meanwhile == "pause":
        session.actions.execute(Action("move_music", {"to": "here"}))
        session.actions.execute(Action("control_playback", {"action": "pause"}))
    pc.refuses = ("resume",)
    session.music.release()
    session.music.wait()
    house.settle()
    assert not gym.playing and house.said == []


@pytest.mark.parametrize("name, said, words", [
    ("pc", "Send this to my phone.", True), ("pc", "Put this on my phone.", True), ("bedroom", "Send this to my Mac.", True),
    ("pc", "Send the music to my phone.", False), ("pc", "Put this song on my phone.", False),
    ("pc", "Move this to my phone.", False), ("phone", "Send this to my Mac.", False), ("phone", "Send this to my phone.", True)])
def test_send_this_is_the_words_she_said_but_at_a_phone(house, gym, monkeypatch, name, said, words):
    house.pc().plays(ids(1, 2))
    _on_the_pi(house, monkeypatch, 3)
    house.player(name).pause_for_speech()
    house.sessions[name].rules.ntfy = house.sessions[name].rules.home = object()
    [action] = house.sessions[name].rules.match(said)["actions"]
    assert action.tool == ("send_to_phone" if words else "move_music")


def _closes_nova(house):
    """He closes Nova on the phone, so nothing more is heard of it."""
    house.sessions.pop("phone").music_player.close()


@pytest.mark.parametrize("songs, at, there", [(ids(200, 201), 80.0, True), (ids(31, 45), 150.0, True), (ids(31, 45), 60.0, False)])
def test_what_he_plays_by_hand_after_a_move_is_the_phones_music_again(house, gym, monkeypatch, songs, at, there):
    house.pc()
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    _closes_nova(house)
    del house.sessions["pc"]
    house.now.now += 1200
    # Nova is opened again only once he has paused: other songs, the same one further on, or just what was left there.
    phone = house.phone(having=(songs, at, 5))
    speaker = house.pi(monkeypatch)
    reply = house.says("phone", "Move this to the Pi.")
    if there:
        assert reply == "Moved to the Pi."
        _until(lambda: speaker.started)
        assert speaker.started[0].song == (house.navidrome.songs[songs[0]], pytest.approx(at, abs=0.5))
    else:
        assert reply == "There's no music to move."
    assert not phone.playing


@pytest.mark.parametrize("giver", ["pc", "bedroom"])
def test_the_laptop_is_shut_while_the_music_is_on_its_way(house, monkeypatch, giver):
    pc = house.pc()
    if giver == "pc":
        pc.plays(ids(1, 2, 3), at=30.0)
    else:
        _on_the_pi(house, monkeypatch, 1, 2, 3)
    phone = house.phone()

    def goes():
        house.sessions[giver].satellite.connected = False
        if giver == "bedroom":
            # Its session ends, and what it had with it.
            house.player(giver).close()

    phone.meanwhile = goes
    assert house.says(giver, "Move it to my phone.") == MOVING
    assert phone.playing and phone.song == "s1" and house.said == []


def test_the_phones_link_goes_in_the_middle_of_a_move_and_it_goes_on_as_that_is_back(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)

    def goes():
        phone.connected = phone.answers = False

    phone.meanwhile = goes
    house.says("pc", "Move this to my phone.")
    # Not that its player didn't take it: nobody knows. It can only be said where he asked.
    assert house.said == [("pc", LOST_PHONE)] and house.sounding() == []
    house.said.clear()
    house.now.now += 30
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert house.sounding() == ["phone"] and phone.place() == pytest.approx(30.0, abs=0.1) and house.said == []


def test_a_link_which_is_back_before_the_loss_is_noticed_has_the_music_at_once(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)

    def goes():
        phone.connected = phone.answers = False
        house.phone()

    phone.meanwhile = goes
    house.says("pc", "Move this to my phone.")
    assert house.said == [] and house.sounding() == ["phone"]


def test_opened_on_the_phone_with_the_pc_gone_it_is_said_that_the_music_cant_come(house):
    pc = house.pc()
    pc.plays(ids(1, 2, 3), at=30.0)
    house.says("pc", "Move this to my phone.")
    pc.connected = False
    phone = house.phone()
    house.phone_moves.linked(house.sessions["phone"])
    assert phone.sent == [] and house.said == [("phone", "I can't reach the PC any more, so I can't move its music.")]


def _wants(house, tool, **asked):
    """He asks for music at the phone, and hears her out. Gives what she said."""
    session = house.sessions["phone"]
    session.music.hold()
    session.music.wait()
    result = session.actions.execute(Action(tool, asked))
    session.music.release()
    session.music.wait()
    house.settle()
    return result.ok, result.say


@pytest.mark.parametrize("tool, asked", [("play_playlist", {"name": "liked songs"}), ("play_music", {"query": "Example 7"})])
def test_with_no_access_she_says_so_at_once_and_it_begins_as_he_gives_it(house, tool, asked):
    house.navidrome.liked = ids(1, 2, 3)
    phone = house.phone(access=False)
    # Not "Playing your liked songs.", with nothing to follow.
    assert _wants(house, tool, **asked) == (False, f"{CANT_SEE} Once it's on, I'll play it.")
    assert phone.sent == [] and house.said == []
    # He goes to the phone's settings, by when the link is gone, and comes back.
    house.sessions.pop("phone").music_player.close()
    house.now.now += 60
    phone = house.phone()
    house.settle()
    assert phone.playing and phone.song in ids(1, 2, 3, 7) and house.said == [] and len(house.begun) == 1
    # Once.
    phone.set(playing=False)
    phone.say()
    house.settle()
    assert not phone.playing


@pytest.mark.parametrize("since", ["too long", "other music", "his own", "pause", "music at the PC"])
def test_music_which_waited_for_the_access_doesnt_begin_out_of_the_blue(house, since):
    house.navidrome.liked = ids(1, 2, 3)
    house.navidrome.playlist("Gym", ids(11, 12))
    house.pc()
    phone = house.phone(access=False)
    _wants(house, "play_playlist", name="liked songs")
    if since == "music at the PC":
        house.sessions["pc"].actions.execute(Action("play_playlist", {"name": "Gym"}))
    if since == "too long":
        house.now.now += 121
    elif since == "other music":
        _wants(house, "play_playlist", name="Gym")
    elif since == "pause":
        _wants(house, "control_playback", action="pause")
    phone.access = True
    if since == "his own":
        phone.plays(ids(200))
    else:
        phone.say()
    house.settle()
    assert phone.song == {"other music": phone.queue[0] if phone.queue else "none", "his own": "s200"}.get(since)
    assert len(phone.sent) == (1 if since == "other music" else 0)
    if since == "other music":
        assert set(phone.queue) == {"s11", "s12"}


def test_claude_isnt_told_that_it_has_begun_while_nova_still_talks(house):
    house.navidrome.liked = ids(1, 2, 3)
    phone = house.phone(access=False)
    _wants(house, "play_playlist", name="liked songs")
    music = house.sessions["phone"].music
    music.hold()
    music.wait()
    phone.access = True
    phone.say()
    house.settle()
    assert phone.sent == [] and house.begun == []
    # And it may not begin.
    phone.problem = "not_seen"
    music.release()
    music.wait()
    house.settle()
    assert house.begun == [] and house.said == [("phone", NOT_TAKEN)]


def test_the_access_taken_back_just_before_it_begins_is_as_good(house):
    house.navidrome.liked = ids(1, 2, 3)
    phone = house.phone()
    phone.problem = "not_allowed"
    assert _wants(house, "play_playlist", name="liked songs") == (True, "Playing your liked songs")
    assert house.said == [("phone", f"{CANT_SEE} Once it's on, I'll play it.")]
    phone.problem = None
    phone.say()
    house.settle()
    assert phone.playing


@pytest.mark.parametrize("said", ["Move it back.", "Switch it back.", "Move that back."])
def test_move_it_back_is_claudes_unless_music_which_moved_plays(house, said):
    pc = house.pc()
    rules = house.sessions["pc"].rules
    pc.plays(ids(1, 2, 3))
    # After a light, or the calendar: no music has moved.
    assert rules.match(said) is None
    house.phone()
    house.says("pc", "Move this to my phone.")
    assert rules.match(said)["actions"] == [Action("move_music", {"to": "back"})]
    # And none plays any more.
    house.says("phone", "Pause.")
    assert rules.match(said) is None
    assert rules.match("Move the music back.")["actions"] == [Action("move_music", {"to": "back"})]


def _many_artists(house):
    for n in range(1, 601):
        house.navidrome.songs[f"s{n}"] = song(n, artist=f"Artist {n % 60}")


@pytest.mark.parametrize("since, known", [(3, True), (2, True), (1, False), (0, False)])
def test_a_second_playlist_in_one_sitting_is_no_shuffle_of_everything(house, since, known):
    _many_artists(house)
    house.navidrome.playlist("Gym", ids(*range(1, 61)))
    house.navidrome.playlist("Slow", ids(*range(100, 140)))
    house.navidrome.by_chance = ids(500, 501)
    house.navidrome.liked = ids(300, 301)
    house.navidrome.play(*ids(*range(100, 112)), *ids(*range(1, 1 + since)))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(31))
    reply = house.says("phone", "Move this to my PC.")
    if known:
        assert reply == "Moved to the PC." and set(pc.queue) == set(ids(*range(1, 61)))
    else:
        # Of two songs she can't tell which it is, and says so.
        assert reply == f"Moved to the PC. {LIKE_IT}" and "s500" not in pc.queue


def test_a_much_smaller_playlist_with_the_newest_songs_goes_before_his_liked_ones(house):
    _many_artists(house)
    house.navidrome.liked = ids(*range(1, 400))
    house.navidrome.playlist("Gym", ids(*range(1, 61)))
    house.navidrome.play(*ids(*range(100, 110)), *ids(1, 2, 3))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(31))
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    assert set(pc.queue) == set(ids(*range(1, 61)))


def _spoken_to(house, name):
    """He asks something there which has nothing to do with music."""
    session = house.sessions[name]
    session.music.hold()
    session.music.wait()
    session.music.release()
    session.music.wait()


def test_coming_home_the_music_he_heard_last_comes_and_not_the_pis_own_old_queue(house, monkeypatch):
    speaker = _on_the_pi(house, monkeypatch, 1, 2, 3)
    assert house.says("bedroom", "Pause.") == ""
    house.now.now += 3 * 24 * 3600
    phone = house.phone(having=(ids(200, 201), 50.0, 60))
    # A word spoken to the Pi since doesn't make its old queue new.
    _spoken_to(house, "bedroom")
    assert house.says("bedroom", "Move it to the Pi.").startswith("Moved to the Pi.")
    _until(lambda: len(speaker.started) > 1)
    assert speaker.started[-1].song == (song(200), pytest.approx(50.0, abs=0.5)) and not phone.playing


def test_the_pis_own_music_goes_on_there_if_it_was_heard_last(house, monkeypatch):
    house.phone(having=(ids(200, 201), 50.0, 1800))
    speaker = _on_the_pi(house, monkeypatch, 1, 2, 3)
    house.says("bedroom", "Pause.")
    assert house.says("bedroom", "Move it to the Pi.") == ""
    assert len(speaker.started) == 1 and not speaker.started[0].paused


def test_at_the_phone_its_own_just_paused_music_goes_on_and_not_the_pis_of_days_ago(house, monkeypatch):
    _on_the_pi(house, monkeypatch, 1, 2, 3)
    house.says("bedroom", "Pause.")
    house.now.now += 3 * 24 * 3600
    phone = house.phone()
    phone.plays(ids(200, 201), at=50.0)
    house.says("phone", "Pause.")
    assert house.says("phone", "Continue on my phone.") == ""
    assert phone.playing and phone.song == "s200" and phone.sent == []


@pytest.mark.parametrize("ago, whose", [(1200, "pc"), (3000, "phone")])
@pytest.mark.parametrize("linked_before", [False, True])
def test_a_phone_paused_before_nova_was_opened_has_its_real_time(house, monkeypatch, ago, whose, linked_before):
    pc = house.pc()
    pc.plays(ids(1, 2, 3), at=30.0)
    if linked_before:
        # As its link went it still played.
        house.phone().plays(ids(200, 201))
        _closes_nova(house)
    house.now.now += 3000 - ago
    pc.set(playing=False)
    house.now.now += ago
    house.phone(having=(ids(200, 201), 50.0, 2400))
    speaker = house.pi(monkeypatch)
    # The phone was paused forty minutes ago, and the PC twenty or fifty.
    if whose == "phone":
        house.player("pc")._last_played = house.now.now - ago
    assert house.says("bedroom", "Move the music here.").startswith("Moved to the Pi.")
    _until(lambda: speaker.started)
    assert speaker.started[0].song[0]["id"] == ("s1" if whose == "pc" else "s200")


def _linked_again(house, plays=True):
    """The PC's link has dropped and is back. Its Feishin has played on meanwhile, or is paused."""
    old = house.sessions["pc"].satellite
    house.sessions["pc"].music_player.close()
    old.connected = False
    pc = house.pc()
    pc.plays(old.queue, old.index, old.place(), playing=plays)
    return pc


def test_the_pcs_link_drops_and_is_back_before_the_phone_begins(house):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.meanwhile = lambda: _linked_again(house)
    house.says("pc", "Move this to my phone.")
    assert house.sounding() == ["phone"] and phone.playing and house.said == []


@pytest.mark.parametrize("does, there", [
    ("goes on by itself", ["phone"]), ("other music", ["pc", "phone"]), ("too late", ["pc", "phone"]), ("he asked", ["pc", "phone"])])
def test_a_laptop_opened_again_which_goes_on_with_the_music_that_moved_is_paused(house, monkeypatch, does, there):
    pc, phone = house.pc(), house.phone()
    pc.plays(ids(1, 2, 3), at=30.0)
    phone.meanwhile = lambda: setattr(pc, "connected", False)
    house.says("pc", "Move this to my phone.")
    house.now.now += 60
    if does == "too late":
        monkeypatch.setattr(phone_moves, "REMEMBERED_FOR", -1)
        house.phone_moves.remember("pc", ids(1, 2, 3))
    back = _linked_again(house)
    if does == "other music":
        back.plays(ids(200, 201))
    if does == "he asked":
        back.set(playing=False)
    house.phone_moves.came_back(house.sessions["pc"])
    if does == "he asked":
        house.player("pc").play()
    house.settle()
    assert sorted(house.sounding()) == there and phone.playing


def _phones_in_navidrome(house, seen):
    """The players Navidrome has seen, by the app and how many minutes ago."""
    house.navidrome.players = [{"client": client, "name": f"{client} [somewhere]", "username": "nova", "seen": ago * 60}
                               for client, ago in seen]


@pytest.mark.parametrize("seen, played, paused, waits", [
    # He has listened on the phone on his way, and the Pi's queue is of three days ago. The PC was on in the morning.
    ([("Symfonium", 5), ("nova", 0), ("Feishin", 400)], 10, 3 * 24 * 60, True),
    # There is none on the Pi at all.
    ([("Symfonium", 5)], 10, None, True),
    # What asks Navidrome something all day and plays nothing doesn't hide it.
    ([("Symfonium", 5), ("homeassistant", 0), ("SoulSync", 0), ("homepage", 1)], 10, 3 * 24 * 60, True),
    # It was a computer which played last, or it can't be told, or it's hours ago, or the Pi had just played.
    ([("Symfonium", 500), ("Feishin", 5)], 10, 3 * 24 * 60, False), ([("Symfonium", 5), ("Feishin", 5)], 10, 3 * 24 * 60, False),
    ([("Symfonium", 5), ("NavidromeUI", 5)], 10, 3 * 24 * 60, False),
    ([("Symfonium", 190)], 200, 3 * 24 * 60, False), ([("Symfonium", 5)], 10, 30, False)])
def test_home_with_nova_closed_on_the_phone_the_old_queue_isnt_started(house, monkeypatch, seen, played, paused, waits):
    if paused is None:
        speaker = house.pi(monkeypatch)
    else:
        speaker = _on_the_pi(house, monkeypatch, 1, 2, 3)
        house.says("bedroom", "Pause.")
        house.now.now += paused * 60
    house.navidrome.played = [("s200", house.now.now - played * 60)]
    _phones_in_navidrome(house, seen)
    monkeypatch.setattr(brain_module, "time", SimpleNamespace(time=lambda: house.now.now))
    reply = house.says("bedroom", "Move it to the Pi.")
    assert reply == ("Open Nova on your phone first, then ask me again." if waits else "")
    if speaker.started:
        assert speaker.started[0].paused is waits
        # "Play" there is the Pi's own queue, as ever.
        assert house.player("bedroom").play()["success"] and not speaker.started[0].paused


UPDATE_FIRST = "I can't play music there until you've updated Nova on your phone."


def test_a_closed_phone_with_an_older_app_isnt_waited_for(house):
    pc = house.pc()
    pc.plays(ids(1, 2, 3))
    house.app = 7
    assert house.says("pc", "Move this to my phone.") == UPDATE_FIRST
    house.app = None
    # Not known, it is asked for, and what comes tells.
    assert house.says("pc", "Move this to my phone.") == OPEN_IT
    phone = house.phone()
    phone.knows_player = False
    house.sessions["phone"].music_player = None
    for _ in range(2):
        house.phone_moves.linked(house.sessions["phone"])
    del house.sessions["phone"]
    # Once, and at the phone, as that is where he is by now.
    assert house.said == [("phone", UPDATE_FIRST)] and house.sounding() == []


@pytest.mark.parametrize("app, promised", [(8, True), (7, False), (None, False)])
def test_he_isnt_sent_to_open_an_app_which_couldnt_help(house, monkeypatch, app, promised):
    house.pi(monkeypatch)
    house.app = app
    monkeypatch.setattr(brain_module, "time", SimpleNamespace(time=lambda: house.now.now))
    house.navidrome.played = [("s200", house.now.now - 600)]
    _phones_in_navidrome(house, [("Symfonium", 5)])
    assert house.says("bedroom", "Move it to the Pi.") == (
        "Open Nova on your phone first, then ask me again." if promised else "There's no music to move.")


def test_a_navidrome_which_doesnt_say_who_played_leaves_it_as_it_was(house, monkeypatch):
    speaker = _on_the_pi(house, monkeypatch, 1, 2, 3)
    house.says("bedroom", "Pause.")
    house.now.now += 3 * 24 * 3600
    house.navidrome.played = [("s200", house.now.now - 600)]
    slow = threading.Event()
    monkeypatch.setattr(brain_module, "WHO_PLAYED_WITHIN", 0.2)
    house.navidrome.answers_players = lambda: slow.wait(20)
    began = time.monotonic()
    assert house.says("bedroom", "Move it to the Pi.") == "" and not speaker.started[0].paused
    assert time.monotonic() - began < 5
    slow.set()


def test_with_a_phone_linked_or_the_source_named_navidrome_isnt_asked_who_played(house, monkeypatch):
    _on_the_pi(house, monkeypatch, 1, 2, 3)
    house.says("bedroom", "Pause.")
    house.now.now += 3 * 24 * 3600
    house.navidrome.played = [("s200", house.now.now - 600)]
    _phones_in_navidrome(house, [("Symfonium", 5)])
    pc = house.pc()
    assert house.says("bedroom", "Move the music from the Pi to the PC.") == "Moved to the PC."
    assert pc.playing and "player" not in house.navidrome.asked


@pytest.mark.parametrize("size, known", [(60, True), (120, False)])
def test_a_small_playlist_begun_after_a_shuffle_of_everything_is_told_from_it(house, size, known):
    _many_artists(house)
    house.navidrome.by_chance = ids(500, 501)
    house.navidrome.liked = ids(*range(1, 400, 3))
    house.navidrome.playlist("Gym", ids(*range(1, 1 + size)))
    # Seven from all over the library, and then three of Gym before this one.
    house.navidrome.play(*ids(*range(400, 420), 7, 12, 30))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(31))
    assert house.says("phone", "Move this to my PC.") == "Moved to the PC."
    assert (set(pc.queue) == set(ids(*range(1, 1 + size)))) is known and ("s500" in pc.queue) is not known


# Which music

def test_the_one_where_he_speaks_is_moved_if_it_plays(house, gym, monkeypatch):
    pc = house.pc()
    house.pi(monkeypatch)
    pc.plays(ids(200, 201))
    assert house.says("phone", "Move it to the Pi.") == "Moved to the Pi."
    assert not gym.playing and pc.playing


def test_with_music_at_two_other_places_she_asks_and_does_as_he_says(house, gym, monkeypatch):
    pc = house.pc()
    house.pi(monkeypatch)
    pc.plays(ids(200, 201))
    assert house.says("bedroom", "Move the music here.") == "Which music, your phone's or the PC's?"
    assert pc.playing and gym.playing
    assert house.says("bedroom", "Move the music here.", "The PC's.") == "Moved to the Pi."
    assert gym.playing and not pc.playing


@pytest.mark.parametrize("answer", ["My phone's.", "The one on my phone.", "The phone.", "My phone"])
def test_the_question_which_music_is_answered_in_his_words(house, gym, monkeypatch, answer):
    pc = house.pc()
    house.pi(monkeypatch)
    pc.plays(ids(200, 201))
    assert house.says("bedroom", "Bring it here.", answer) == "Moved to the Pi."
    assert pc.playing and not gym.playing


def test_where_from_can_be_said(house, gym, monkeypatch):
    pc = house.pc()
    pc.plays(ids(200, 201))
    # Both play, and he is at the PC, whose own it would be.
    assert house.says("pc", "Move the music from my phone to the PC.") == "Moved to the PC."
    assert pc.song == "s31" and house.sounding() == ["pc"]


def test_music_which_plays_where_it_is_to_go_isnt_what_is_meant(house, gym):
    pc = house.pc()
    pc.plays(ids(200, 201))
    assert house.says("phone", "Move it to the PC.") == "Moved to the PC."
    assert pc.song == "s31"


@pytest.mark.parametrize("player, said", [
    (None, "There's no music on the Mac to move."), (SimpleNamespace(name="Spotify"), "Moving music only works with Navidrome.")])
def test_music_from_a_place_which_has_none_to_give_is_answered(house, gym, player, said):
    house.pc()
    house.sessions["mac"] = SimpleNamespace(satellite=SimpleNamespace(name="mac", machine="mac", connected=True),
                                            music_player=player, music=MusicHold(None))
    assert house.move_music("phone", "the PC", "the Mac") == {"success": False, "message": said}
    del house.sessions["mac"]


def test_move_it_back_goes_where_it_came_from_between_computers_too(house, monkeypatch):
    speaker = _on_the_pi(house, monkeypatch, 1, 2, 3)
    pc = house.pc()
    assert house.says("bedroom", "Move this to the PC.") == "Moved to the PC."
    assert house.says("pc", "Move it back.") == "Moved to the Pi."
    _until(lambda: len(speaker.started) > 1)
    assert not pc.playing and house.sounding() == ["bedroom"]


def test_already_there(house, gym):
    assert house.says("phone", "Move it to my phone.") == "It's already on your phone."


# At the phone

def test_his_playlist_plays_there_once_nova_has_finished(house):
    house.navidrome.playlist("Gym", ids(*range(1, 61)))
    phone = house.phone()
    session = house.sessions["phone"]
    session.music.hold()
    session.music.wait()
    result = session.actions.execute(Action("play_playlist", {"name": "my gym playlist"}))
    assert (result.ok, result.say) == (True, "Playing Gym")
    # The songs are there already, and nothing is told to play under her words.
    assert phone.sent == [] and sorted(house.navidrome.named(FROM_NOVA)["songs"]) == sorted(ids(*range(1, 61)))
    session.music.release()
    session.music.wait()
    house.settle()
    assert phone.playing and phone.place() == 0.0 and phone.sent[0][2] is None
    # And moved on it goes on in that order.
    pc = house.pc()
    order = list(phone.queue)
    phone.set(index=1, at=3.0)
    house.says("phone", "Move it to my PC.")
    assert pc.queue == order and pc.index == 1


def test_a_song_there_goes_on_into_more_as_anywhere_else(house):
    phone = house.phone()
    house.navidrome.liked = ids(300, 301)
    result = house.sessions["phone"].actions.execute(Action("play_music", {"query": "Example 7", "search_type": "track"}))
    assert (result.ok, result.say) == (True, "Playing Example 7 by The Examples")
    assert phone.song == "s7" and len(phone.queue) > 1


def test_asked_for_from_the_pc_it_is_said_once_it_plays(house):
    house.navidrome.playlist("Gym", ids(1, 2, 3))
    phone = house.phone()
    house.pc()

    def ask():
        return house.sessions["pc"].actions.execute(Action("play_playlist", {"name": "Gym", "on": "my phone"}))

    result = ask()
    assert (result.ok, result.say) == (True, "Playing Gym on your phone.") and phone.playing
    phone.problem = "refused"
    result = ask()
    assert (result.ok, result.say) == (False, NOT_TAKEN)


def test_a_playlist_the_phone_doesnt_take_is_said_there(house):
    house.navidrome.playlist("Gym", ids(1, 2, 3))
    phone = house.phone()
    phone.problem = "not_seen"
    session = house.sessions["phone"]
    session.music.hold()
    session.music.wait()
    session.actions.execute(Action("play_playlist", {"name": "Gym"}))
    session.music.release()
    session.music.wait()
    house.settle()
    assert house.said == [("phone", NOT_TAKEN)]


def test_pause_said_before_it_begins_keeps_it_from_beginning(house):
    house.navidrome.playlist("Gym", ids(1, 2, 3))
    phone = house.phone()
    session = house.sessions["phone"]
    session.music.hold()
    session.music.wait()
    session.actions.execute(Action("play_playlist", {"name": "Gym"}))
    session.actions.execute(Action("control_playback", {"action": "pause"}))
    session.music.release()
    session.music.wait()
    house.settle()
    assert phone.sent == []


def test_what_he_says_of_the_music_at_the_phone_is_of_the_phones(house, gym):
    assert house.says("phone", "Skip.") == "" and gym.song == "s45"
    assert house.says("phone", "What's this?") == "This is Example 45 by The Examples"
    gym.set(at=1.0)
    assert house.says("phone", "Go back.") == "" and gym.song == "s31"
    gym.set(at=30.0)
    assert house.says("phone", "Go back.") == "" and gym.song == "s31" and gym.place() == 0.0
    assert house.says("phone", "Louder.") == NO_VOLUME
    assert house.says("phone", "Pause.") == "" and not gym.playing
    assert house.says("phone", "Carry on.") == "" and gym.playing


def test_carry_on_and_whats_this_are_claudes_with_no_music(house):
    house.phone()
    rules = house.sessions["phone"].rules
    assert rules.match("Carry on.") is None and rules.match("What's this?") is None


def test_pause_works_without_seeing_what_plays(house):
    phone = house.phone(access=False)
    assert house.says("phone", "Pause.") == "" and phone.told == ["pause"]


def test_skip_with_nothing_there_says_so_and_a_phone_which_doesnt_answer_too(house):
    phone = house.phone()
    assert house.says("phone", "Skip.") == "There's nothing playing to skip."
    phone.answers = False
    assert house.says("phone", "Skip.") == "Your phone didn't answer."


def test_like_this_and_the_last_song_are_the_librarys(house, gym):
    player = house.player("phone")
    assert player.song_at("this")["id"] == "s31" and player.song_at("last")["id"] == "s30"
    with pytest.raises(ValueError):
        player.song_at("next")


@pytest.mark.parametrize("said, to, source", [
    ("Movie to my PC.", "my pc", None), ("Move it to my P C.", "pc", None), ("Move it to my piece.", "pc", None),
    ("Bring this over to the Mack.", "mac", None), ("Move my phone's music to the PC.", "the pc", "phone"),
    ("Carry on on the PC.", "the pc", None), ("Continue this on my Mac.", "my mac", None),
    ("Carry on playing on the PC.", "the pc", None), ("Send this to the Mac.", "the mac", None),
    ("Put this song on the PC.", "the pc", None), ("Take what's playing on my phone to the Mac.", "the mac", "my phone"),
    ("Move it from here to the PC.", "the pc", "here"), ("Move this back.", "back", None)])
def test_the_ways_he_may_say_a_move_at_the_phone(house, gym, said, to, source):
    house.player("phone").pause_for_speech()
    house.music_came_from = "pc"
    [action] = house.sessions["phone"].rules.match(said)["actions"]
    assert action == Action("move_music", {"to": to, **({"source": source} if source else {})})


@pytest.mark.parametrize("said", ["Move on.", "Bring it up.", "Switch to the max.", "Take me to the PC shop.",
                                  "Send it to my phone.", "Bring this to my mum.", "Move the meeting to Monday."])
def test_words_like_a_moves_are_no_move(house, said):
    house.pc().plays(ids(1))
    house.player("pc").pause_for_speech()
    matched = house.sessions["pc"].rules.match(said)
    assert matched is None or all(action.tool != "move_music" for action in matched["actions"])


# From Nova, the playlist

def test_from_nova_is_made_once_changed_after_and_is_the_only_one_which_ever_is(house, gym):
    pc = house.pc()
    his = house.navidrome.playlist(FROM_NOVA, ids(1, 2))
    before = copy.deepcopy([each for each in house.navidrome.playlists.values()])
    for n in (100, 200):
        pc.plays(ids(n, n + 1))
        gym.set(playing=False)
        # His own of that name is the first by it, which only a phone would mind.
        gym.play_playlist = lambda *args, **kwargs: {"ok": True, "position": 0}
        house.says("pc", "Move this to my phone.")
    assert [each for each in house.navidrome.playlists.values()][:len(before)] == before
    made = {playlist_id for what, playlist_id in house.navidrome.writes}
    assert len(made) == 1 and his["id"] not in made
    [playlist] = [house.navidrome.playlists[each] for each in made]
    assert playlist["name"] == FROM_NOVA and playlist["public"] is False and playlist["songs"] == ids(200, 201)
    assert [what for what, _ in house.navidrome.writes].count("made") == 1


def test_it_is_marked_before_it_has_a_song_so_it_is_never_seen_among_his(house, gym):
    pc = house.pc()
    pc.plays(ids(1, 2, 3))
    gym.set(playing=False)
    house.says("pc", "Move this to my phone.")
    assert [what for what, _ in house.navidrome.writes[:3]] == ["made", "changed", "filled"]
    assert house.navidrome.named(FROM_NOVA)["comment"] == FOR_THE_PHONE
    player = house.player("pc")
    assert FROM_NOVA not in player.playlists()
    assert FROM_NOVA not in [each["name"] for each in player.all_playlists() + player.others_playlists()]
    assert player.play_playlist("From Nova")["missing"] is True
    assert player.play_playlist("From Nova", exact=True)["missing"] is True


def test_the_phones_playlist_is_never_taken_for_from_nova_itself(house):
    house.navidrome.playlist("Gym", ids(*range(1, 61)))
    # Smaller than Gym, and it has all of what was played.
    house.navidrome.playlist(FROM_NOVA, ids(*range(1, 20)), comment=FOR_THE_PHONE)
    house.navidrome.play(*ids(*range(1, 11)))
    phone, pc = house.phone(), house.pc()
    phone.plays(ids(12))
    house.says("phone", "Move this to my PC.")
    assert set(pc.queue) == set(ids(*range(1, 61)))


def test_one_which_was_deleted_is_made_again(house, gym):
    pc = house.pc()
    pc.plays(ids(1, 2, 3))
    gym.set(playing=False)
    house.says("pc", "Move this to my phone.")
    del house.navidrome.playlists[house.navidrome.named(FROM_NOVA)["id"]]
    pc.set(playing=True)
    gym.set(playing=False)
    house.says("pc", "Move this to my phone.")
    assert house.navidrome.named(FROM_NOVA)["songs"] == ids(1, 2, 3)


# The rest of it

def test_nothing_he_listens_to_is_logged(house, gym, caplog):
    pc = house.pc()
    with caplog.at_level(logging.DEBUG):
        house.says("phone", "Move this to my PC.")
        house.says("pc", "Move this to my phone.")
        gym.problem = "not_seen"
        gym.set(playing=False)
        pc.set(playing=True)
        house.says("pc", "Move this to my phone.")
    for name in ("Example", "Album", "Gym", "Everything"):
        assert name not in caplog.text


def test_what_the_page_and_home_assistant_show(house, gym):
    player = house.player("phone")
    assert player.now_playing() == {"track": "Example 31", "artist": "The Examples", "album": "Album 31", "playing": True,
                                    "position": 60.0, "duration": 211.4, "cover": "al-31"}
    assert player.get_volume() is None and player.playlists() == ["Everything", "Gym", "Slow"]
    gym.set(hushed=True)
    assert player.now_playing()["playing"] is True and player.is_playing()
    # Another app's is only said to him, when he asks.
    gym.app = "com.example.podcasts"
    gym.say()
    assert player.now_playing() is None and player.cover() is None and player.current_track()["track"] == "Example 31"


def test_a_phone_paused_long_ago_isnt_music_for_the_rest_of_the_house(house, gym):
    player = house.player("phone")
    gym.set(playing=False)
    assert player.has_music()
    house.now.now += 3601
    assert not player.has_music()


def test_a_phone_has_a_player_only_with_an_app_which_knows_how_and_navidrome(make_config, monkeypatch, tmp_path):
    monkeypatch.setenv("NAVIDROME_PASSWORD", "secret")
    settings = {"url": "http://nd:4533", "username": "nova"}
    phone = SimpleNamespace(name="phone", player=None, on_player=None)

    def make(player, given):
        return make_player(make_config(music={"player": player}, navidrome=settings), None, None, satellite=phone,
                           machine="phone", from_nova=given)

    given = FromNova(str(tmp_path / "from_nova.json"))
    assert isinstance(make("navidrome", given), PhonePlayer)
    assert make("navidrome", None) is None and make("spotify", given) is None and make("", given) is None


# The music on another satellite, controlled by its name

def test_at_the_phone_the_pcs_music_is_controlled_by_its_name_and_the_phones_is_left_alone(house, gym):
    pc = house.pc()
    pc.plays(ids(7, 8, 9))
    assert house.says("phone", "Next song on my PC.") == "" and pc.song == "s8"
    assert house.says("phone", "Pause my PC.") == "" and not pc.playing
    assert gym.playing and gym.song == "s31"
    # With none named it is the phone's own.
    assert house.says("phone", "Skip.") == "" and (gym.song, pc.song) == ("s45", "s8")


def test_at_the_pc_the_phones_music_is_controlled_by_its_name_and_the_pcs_is_left_alone(house, gym):
    pc = house.pc()
    pc.plays(ids(7, 8, 9))
    assert house.says("pc", "Skip the track on my phone.") == "" and gym.song == "s45"
    assert house.says("pc", "Pause my phone.") == "" and not gym.playing
    assert pc.playing and pc.song == "s7"
