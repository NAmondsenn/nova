"""
Feishin Remote Test
Checks the satellite's client for Feishin's remote control (voice_assistant/feishin_remote.py)
against a fake Feishin, which takes and answers what the real one does at version 1.17.0 -
the message names and shapes below are Feishin's own, from its source:
src/main/features/core/remote/index.ts (the server), src/shared/types/remote-types.ts and
types.ts (the shapes), and the renderer's remote hooks (what a song and the queue carry).
"""

import base64
import json
import logging
import queue
import threading
import time

import pytest

from voice_assistant import feishin_remote, protocol
from voice_assistant.feishin_remote import FeishinRemote

USER = "nova"
PASSWORD = "a long remote password"

# What Feishin's queue-state carries for each entry (RemoteQueueItem, remote-types.ts:177-185,
# built in use-remote-queue-push.tsx:17-33): the duration is in milliseconds, as every song's
# is in Feishin (navidrome-normalize.ts:260).
LIBRARY = {
    "song-a": {"name": "First Song", "artistName": "Some Band", "album": "Some Album", "duration": 200000},
    "song-b": {"name": "Second Song", "artistName": "Some Band", "album": "Some Album", "duration": 185500},
    "song-c": {"name": "Third Song", "artistName": "Another Band", "album": None, "duration": 240000},
    "song-d": {"name": "Fourth Song", "artistName": "Another Band", "album": "Later", "duration": 90000},
}

TEXT, CLOSE = 1, 8


def until(condition, seconds=5.0):
    """Waits for something to come true, failing the test if it doesn't."""
    for _ in range(int(seconds / 0.01)):
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("It never happened")


class FakeSocket:
    """One connection to the fake Feishin: websocket-client's send, recv_data and close."""

    def __init__(self, app):
        self.app = app
        self.inbox = queue.Queue()
        self.authed = False
        self.closed = False

    def send(self, text):
        self.app.handle(self, json.loads(text))

    def recv_data(self):
        item = self.inbox.get(timeout=10)
        if isinstance(item, int):
            return CLOSE, item.to_bytes(2, "big") + b"closed"
        return TEXT, item.encode()

    def close(self):
        if not self.closed:
            self.closed = True
            self.inbox.put(1000)

    def push(self, event, data):
        self.inbox.put(json.dumps({"data": data, "event": event}))

    def close_with(self, code):
        # The server closing: the close frame reaches the reader, and the socket is done.
        self.closed = True
        self.inbox.put(code)


class FakeFeishin:
    """
    Feishin's remote, as far as Nova uses it. While running with its remote on it takes
    connections; it answers authenticate as index.ts:503-523 does, play-track as the renderer
    does (use-remote-library.tsx:313-346: an operation-ack, with 'No server connected' when
    signed out), and pushes the state as index.ts and the renderer's hooks do.
    """

    def __init__(self, running=True, remote_on=True, user=USER, password=PASSWORD, signed_in=True):
        self.running = running
        self.remote_on = remote_on
        self.user = user
        self.password = password
        self.signed_in = signed_in
        self.sockets = []
        self.urls = []
        self.sent = []
        # Whether it was playing as each of those came, so a test can see when the music sounded.
        self.status_when_sent = []
        self.lock = threading.Lock()
        self.queue = []
        self.current = None
        self.status = "paused"
        self.position = 0
        self.volume = 40
        self.shuffle = False
        self.repeat = "none"
        self.unique = 0
        # Set by a test to an Event: each song asked for is taken only once it's set, as a slow server's is.
        self.slow = None

    def connect(self, url):
        self.urls.append(url)
        if not (self.running and self.remote_on):
            raise ConnectionRefusedError("Nothing is listening")
        sock = FakeSocket(self)
        self.sockets.append(sock)
        return sock

    @property
    def socket(self):
        return self.sockets[-1]

    def events(self):
        """What Nova sent once connected, by event, leaving out the authentication."""
        return [message for message in self.sent if message["event"] != "authenticate"]

    def song(self):
        for item in self.queue:
            if item["uniqueId"] == self.current:
                return {"id": item["id"], "name": item["name"], "artistName": item["artistName"],
                        "album": item["album"], "duration": item["duration"], "_uniqueId": item["uniqueId"],
                        "artists": [], "imageUrl": None}
        return None

    def state(self):
        # The SongState of index.ts:145 and types.ts:278-286, as sendInitialState sends it.
        state = {"position": self.position, "repeat": self.repeat, "shuffle": self.shuffle, "status": self.status}
        # The server knows the volume only once the player has pushed one, which it does as it changes.
        if self.volume is not None:
            state["volume"] = self.volume
        if self.song() is not None:
            state["song"] = self.song()
        return state

    def queue_state(self):
        return {"currentUniqueId": self.current, "items": list(self.queue)}

    def broadcast(self, event, data):
        for sock in self.sockets:
            if sock.authed and not sock.closed:
                sock.push(event, data)

    def handle(self, sock, message):
        with self.lock:
            self.sent.append(message)
            self.status_when_sent.append(self.status)
            event = message.get("event")
            if not sock.authed:
                if event != "authenticate":
                    return
                login, _, password = base64.b64decode(message["header"].split(" ")[1]).decode().partition(":")
                if login == self.user and password == self.password:
                    sock.authed = True
                    sock.push("state", self.state())
                    sock.push("queue-state", self.queue_state())
                    sock.push("radio-status", {"isActive": False})
                    sock.push("confirm-queue-changes-setting", True)
                else:
                    sock.close_with(4004)
                return
            before = self.current
            if event == "play-track" and self.slow is not None:
                threading.Thread(target=self.play_track_later, args=(sock, message), daemon=True).start()
            elif event == "play-track":
                self.play_track(sock, message)
            elif event == "queue-jump":
                if any(item["uniqueId"] == message["uniqueId"] for item in self.queue):
                    self.current = message["uniqueId"]
                    self.status = "playing"
                    self.position = 0
                    self.broadcast("playback", "playing")
            elif event == "position":
                self.position = message["position"]
                self.broadcast("position", self.position)
            elif event in ("pause", "play"):
                self.status = "paused" if event == "pause" else "playing"
                self.broadcast("playback", self.status)
            elif event in ("next", "previous"):
                ids = [item["uniqueId"] for item in self.queue]
                if self.current in ids:
                    at = ids.index(self.current) + (1 if event == "next" else -1)
                    if 0 <= at < len(ids):
                        self.current = ids[at]
            elif event == "shuffle":
                self.shuffle = not self.shuffle
                self.broadcast("shuffle", self.shuffle)
            elif event == "repeat":
                # player.store.ts:1666-1675: none, then one, then all, then none again.
                self.repeat = {"none": "one", "one": "all", "all": "none"}[self.repeat]
                self.broadcast("repeat", self.repeat)
            elif event == "volume":
                self.volume = max(0, min(100, message["volume"]))
                self.broadcast("volume", self.volume)
            if self.current != before:
                # index.ts:899-909: the song is pushed when it changes, and the queue with it.
                self.broadcast("song", self.song())
                self.broadcast("queue-state", self.queue_state())

    def play_track_later(self, sock, message):
        self.slow.wait(10)
        with self.lock:
            self.play_track(sock, message)

    def play_track(self, sock, message):
        def ack(error=None):
            data = {"requestId": message["requestId"]}
            if error:
                data["error"] = error
            sock.push("operation-ack", data)
        if not self.signed_in:
            ack("No server connected")
            return
        song = LIBRARY.get(message["id"])
        if song is None:
            ack("Track not found")
            return
        self.unique += 1
        item = {"id": message["id"], "uniqueId": f"u{self.unique}", "imageUrl": None, **song}
        if message["playType"] == "now":
            self.queue = [item]
            self.current = item["uniqueId"]
            self.status = "playing"
            self.position = 0
            ack()
            self.broadcast("song", self.song())
            self.broadcast("playback", "playing")
        else:
            self.queue.append(item)
            ack()
        # The queue comes after the ack: the renderer pushes it 250 ms later (use-remote-queue-push.tsx:49).
        self.broadcast("queue-state", self.queue_state())


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Every wait short, so a test which waits for one to run out doesn't take long."""
    monkeypatch.setattr(feishin_remote, "RETRY", 0.05)
    monkeypatch.setattr(feishin_remote, "HURRY", 0.02)
    monkeypatch.setattr(feishin_remote, "OPEN_WAIT", 1.0)
    monkeypatch.setattr(feishin_remote, "ACK_WAIT", 1.0)
    monkeypatch.setattr(feishin_remote, "SETTLE_WAIT", 1.0)
    monkeypatch.setattr(feishin_remote, "CONFIRM_WAIT", 0.5)


@pytest.fixture
def made():
    """Makes FeishinRemotes on a fake Feishin, noting each state they report, and stops them after."""
    remotes = []

    def make(app, open_app=None, user=USER, password=PASSWORD, port=4333):
        states = []
        remote = FeishinRemote(user, password, port=port, connect=app.connect, open_app=open_app,
                               on_state=states.append)
        remote.states = states
        remotes.append(remote)
        return remote
    yield make
    for remote in remotes:
        remote.stop()


def started(make, app, **kwargs):
    remote = make(app, **kwargs)
    remote.start()
    until(lambda: remote.states and remote.states[-1] is not None)
    return remote


def test_authenticates_first(made):
    app = FakeFeishin()
    remote = started(made, app, port=4444)
    assert app.urls == ["ws://127.0.0.1:4444"]
    first = app.sent[0]
    # index.ts:504-508: the header is "Basic " and base64 of user:password.
    assert first == {"event": "authenticate",
                     "header": "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()}
    assert remote.do("pause") == (True, None)
    assert app.events() == [{"event": "pause"}]


def test_play_songs_sends_now_then_last_then_jump_and_seek(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["song-a", "song-b", "song-c"], index=1, position=42.5) == (True, None)
    sent = [each for each in app.events() if each["event"] != "pause"]
    assert [(each["event"], each.get("id"), each.get("playType")) for each in sent[:3]] == [
        ("play-track", "song-a", "now"), ("play-track", "song-b", "last"), ("play-track", "song-c", "last")]
    # Each asks for Feishin's operation-ack (remote-types.ts:11-17, 94-99), so the songs land in order.
    assert len({each["requestId"] for each in sent[:3]}) == 3
    assert sent[3:] == [{"event": "queue-jump", "uniqueId": "u2"}, {"event": "position", "position": 42.5},
                        {"event": "play"}]
    until(lambda: remote.states[-1]["song"]["id"] == "song-b" and remote.states[-1]["position"] == 42.5
          and remote.states[-1]["playing"])


def test_play_songs_from_further_on_keeps_the_first_song_from_playing(made):
    # Feishin plays the first song it takes at once: paused as soon as it's in, so it doesn't play while the rest
    # go in, and played again only from the song and the place asked for.
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["song-a", "song-b", "song-c", "song-d"], index=2, position=30) == (True, None)
    sent = [each["event"] if each["event"] != "play-track" else each["playType"] for each in app.events()]
    assert sent == ["now", "pause", "last", "last", "last", "queue-jump", "position", "play"]
    # Paused for every song after the first and up to the jump - which plays the song jumped to, as Feishin's does,
    # with the seek straight after it.
    statuses = app.status_when_sent[-len(sent):]
    assert statuses[2:6] == ["paused"] * 4
    until(lambda: remote.states[-1]["song"]["id"] == "song-c" and remote.states[-1]["playing"])


def test_a_pause_during_a_slow_play_songs_reaches_feishin_at_once(made, monkeypatch):
    # A long queue takes Feishin a while to take in: "pause", or Nova pausing it to listen, doesn't wait for it,
    # and the queue going in isn't started again once it's in.
    monkeypatch.setattr(feishin_remote, "ACK_WAIT", 5.0)
    app = FakeFeishin()
    remote = started(made, app)
    app.slow = threading.Event()
    done = []
    loading = threading.Thread(target=lambda: done.append(remote.do(
        "play_songs", ids=["song-a", "song-b", "song-c", "song-d"], index=2, position=30)))
    loading.start()
    until(lambda: any(each["event"] == "play-track" for each in app.events()))
    begun = time.monotonic()
    assert remote.do("pause") == (True, None)
    assert time.monotonic() - begun < 0.5
    assert app.events()[-1] == {"event": "pause"}
    app.slow.set()
    loading.join(10)
    assert done == [(True, None)]
    # Jumped and sought, then left paused rather than played.
    assert [each["event"] for each in app.events()][-3:] == ["queue-jump", "position", "pause"]
    assert app.status == "paused"


def test_a_pause_before_the_first_song_lands_still_pauses_it(made, monkeypatch):
    # Feishin plays the first song it takes whatever came before, so a pause sent first is said again then.
    monkeypatch.setattr(feishin_remote, "ACK_WAIT", 5.0)
    app = FakeFeishin()
    remote = started(made, app)
    app.slow = threading.Event()
    loading = threading.Thread(target=remote.do, args=("play_songs",),
                               kwargs={"ids": ["song-a", "song-b"], "index": 0, "position": 0})
    loading.start()
    until(lambda: any(each["event"] == "play-track" for each in app.events()))
    assert remote.do("pause") == (True, None)
    app.slow.set()
    loading.join(10)
    assert [each["event"] for each in app.events()] == ["play-track", "pause", "pause", "play-track", "pause"]
    assert app.status == "paused"


def test_play_songs_asked_to_stay_paused_is_left_paused(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["song-a", "song-b"], index=0, position=0, paused=True) == (True, None)
    assert [each["event"] for each in app.events()] == ["play-track", "pause", "play-track"]
    assert app.status == "paused"
    assert remote.do("play_songs", ids=["song-a"], index=0, position=0, paused="yes") == (False, "failed")


def test_play_songs_without_the_song_to_start_from_doesnt_seek_into_another(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["song-a", "missing"], index=1, position=30) == (True, None)
    sent = [each["event"] for each in app.events()]
    # The place was into the song Feishin hasn't got, so the first it took plays from its start.
    assert sent == ["play-track", "pause", "play-track", "play"]
    assert app.position == 0 and app.status == "playing"


def test_play_songs_from_the_start_needs_no_jump_or_seek(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["song-a", "song-b"], index=0, position=0) == (True, None)
    assert [each["event"] for each in app.events()] == ["play-track", "play-track"]


def test_play_songs_starts_from_the_next_song_feishin_has(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["missing", "song-b", "song-c"], index=2, position=0) == (True, None)
    sent = app.events()
    assert [(each.get("id"), each.get("playType"), each["event"]) for each in sent[:4]] == [
        ("missing", "now", "play-track"), ("song-b", "now", "play-track"), (None, None, "pause"),
        ("song-c", "last", "play-track")]
    assert sent[4] == {"event": "queue-jump", "uniqueId": "u2"}


def test_play_songs_none_of_which_feishin_has_fails(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("play_songs", ids=["missing", "gone"], index=0, position=0) == (False, "failed")


def test_add_songs_go_on_the_end(made):
    app = FakeFeishin()
    remote = started(made, app)
    remote.do("play_songs", ids=["song-a"], index=0, position=0)
    assert remote.do("add_songs", ids=["song-b", "song-c"]) == (True, None)
    added = app.events()[1:]
    assert [(each["event"], each["id"], each["playType"]) for each in added] == [
        ("play-track", "song-b", "last"), ("play-track", "song-c", "last")]
    until(lambda: remote.states[-1]["queue"] == ["song-a", "song-b", "song-c"])


def test_jump_takes_a_place_in_the_whole_queue(made):
    app = FakeFeishin()
    remote = started(made, app)
    remote.do("play_songs", ids=["song-a", "song-b", "song-c", "song-d"], index=0, position=0)
    until(lambda: len(remote.states[-1]["queue"]) == 4)
    assert remote.do("jump", index=3) == (True, None)
    assert app.events()[-1] == {"event": "queue-jump", "uniqueId": "u4"}
    assert remote.do("jump", index=4) == (False, "failed")


def test_simple_actions_are_feishins_own(made):
    app = FakeFeishin()
    remote = started(made, app)
    for action, fields in (("pause", {}), ("resume", {}), ("next", {}), ("previous", {}), ("seek", {"position": 12}),
                           ("volume", {"percent": 55})):
        assert remote.do(action, **fields) == (True, None)
    # index.ts:566-577, 631-634, 732-761, remote-types.ts:108-111, 140-150.
    assert app.events() == [{"event": "pause"}, {"event": "play"}, {"event": "next"}, {"event": "previous"},
                            {"event": "position", "position": 12}, {"event": "volume", "volume": 55}]


def test_shuffle_toggles_only_when_needed(made):
    app = FakeFeishin()
    remote = started(made, app)
    assert remote.do("shuffle", on=False) == (True, None)
    assert app.events() == []
    assert remote.do("shuffle", on=True) == (True, None)
    assert app.events() == [{"event": "shuffle"}]
    until(lambda: remote.states[-1]["shuffle"] is True)
    assert remote.do("shuffle", on=True) == (True, None)
    assert app.events() == [{"event": "shuffle"}]


@pytest.mark.parametrize("start, mode, presses", [
    ("none", "off", 0), ("none", "track", 1), ("none", "all", 2),
    ("one", "all", 1), ("one", "off", 2), ("all", "off", 1), ("all", "track", 2)])
def test_repeat_reaches_each_mode(made, start, mode, presses):
    # Feishin's repeat goes none, one, all and round again (player.store.ts:1666-1675), and its
    # names are none, one and all (types.ts:137-141) for Nova's off, track and all.
    app = FakeFeishin()
    app.repeat = start
    remote = started(made, app)
    assert remote.do("repeat", mode=mode) == (True, None)
    assert app.events() == [{"event": "repeat"}] * presses
    until(lambda: remote.states[-1]["repeat"] == mode)


def test_state_reduced_from_pushes(made):
    app = FakeFeishin()
    remote = started(made, app)
    sock = app.socket
    # Feishin's own shapes: a QueueSong (domain-types.ts:75-78, 394-435: name, artistName, album,
    # duration in ms), queue-state's items and currentUniqueId (remote-types.ts:177-185, 283-286),
    # playback a PlayerStatus (types.ts:149-153), position in seconds (use-remote-push.tsx:56).
    song = {"id": "song-b", "name": "Second Song", "artistName": "Some Band", "album": "Some Album",
            "duration": 185500, "_uniqueId": "x2", "artists": [{"id": "1", "name": "Some Band"}],
            "imageUrl": None, "userFavorite": False}
    sock.push("queue-state", {"currentUniqueId": "x2", "items": [
        {"id": "song-a", "uniqueId": "x1", "name": "First Song", "artistName": "Some Band", "album": "Some Album",
         "duration": 200000, "imageUrl": None},
        {"id": "song-b", "uniqueId": "x2", "name": "Second Song", "artistName": "Some Band", "album": "Some Album",
         "duration": 185500, "imageUrl": None}]})
    sock.push("song", song)
    sock.push("playback", "playing")
    sock.push("volume", 63)
    sock.push("shuffle", True)
    sock.push("repeat", "all")
    sock.push("position", 17.25)
    expected = {"song": {"id": "song-b", "title": "Second Song", "artist": "Some Band", "album": "Some Album",
                         "duration": 185.5},
                "playing": True, "position": 17.25, "volume": 63, "shuffle": True, "repeat": "all",
                "queue": ["song-a", "song-b"], "index": 1, "start": 0, "length": 2}
    until(lambda: remote.states[-1] == expected)
    assert protocol.parse_feishin_state(remote.states[-1]) == expected


def test_state_from_the_first_push_alone(made):
    # The SongState sendInitialState sends first (index.ts:169-181), with no queue yet.
    app = FakeFeishin()
    app.queue = [{"id": "song-c", "uniqueId": "u9", "imageUrl": None, **LIBRARY["song-c"]}]
    app.current = "u9"
    app.position = 3
    remote = started(made, app)
    state = remote.states[-1]
    assert state["song"] == {"id": "song-c", "title": "Third Song", "artist": "Another Band", "album": "",
                             "duration": 240.0}
    assert protocol.parse_feishin_state(state) == state


def test_a_state_feishin_hasnt_filled_in_is_still_one(made):
    # Before its player has said anything the server's SongState is {} (index.ts:145), and a song
    # may come without a duration: the state still parses, the duration 0.
    app = FakeFeishin()
    app.volume = None
    remote = started(made, app)
    sock = app.socket
    sock.push("state", {})
    sock.push("queue-state", {"currentUniqueId": None, "items": [
        {"id": "", "uniqueId": "x1", "name": "No Id", "artistName": "", "album": None, "duration": 1000},
        {"id": "song-a", "uniqueId": "x2", "name": "First Song", "artistName": "Some Band", "album": None,
         "duration": None}]})
    sock.push("song", {"id": "song-a", "name": "First Song", "artistName": "Some Band", "album": None,
                       "duration": None, "_uniqueId": "x2"})
    until(lambda: remote.states[-1]["song"] is not None and remote.states[-1]["queue"] == ["song-a"])
    state = remote.states[-1]
    assert state["song"]["duration"] == 0
    assert state["index"] == 0
    # Its volume isn't known until it says one, which it does only once it changes - not taken for any level.
    assert state["volume"] is None
    assert protocol.parse_feishin_state(state) == state
    sock.push("volume", 35)
    until(lambda: remote.states[-1]["volume"] == 35)
    sock.push("queue-state", {"currentUniqueId": None, "items": []})
    until(lambda: remote.states[-1]["queue"] == [])
    assert remote.states[-1]["index"] == 0 and remote.states[-1]["length"] == 0
    assert protocol.parse_feishin_state(remote.states[-1]) is not None


def test_position_alone_is_said_at_most_every_five_seconds(made):
    app = FakeFeishin()
    remote = started(made, app)
    now = [1000.0]
    remote._clock = lambda: now[0]
    sock = app.socket
    sock.push("playback", "playing")
    until(lambda: remote.states[-1]["playing"])
    count = len(remote.states)
    for second in range(1, 5):
        now[0] += 1
        sock.push("position", second)
        # Each taken at its own second, as Feishin's come.
        until(lambda: remote._position == second)
    sock.push("volume", 41)
    until(lambda: remote.states[-1]["volume"] == 41)
    # The volume changed, and the position with it, in one state; the positions before it weren't said.
    assert len(remote.states) == count + 1 and remote.states[-1]["position"] == 4
    now[0] += 4
    sock.push("position", 8)
    until(lambda: remote._position == 8)
    now[0] += 1.5
    sock.push("position", 9.5)
    until(lambda: remote.states[-1]["position"] == 9.5)
    assert len(remote.states) == count + 2
    # A seek isn't the song playing on, so it's said at once.
    now[0] += 0.5
    sock.push("position", 100)
    until(lambda: remote.states[-1]["position"] == 100)


def test_a_long_queue_is_a_window_round_the_current_song():
    ids = [f"id-{n:03d}" for n in range(250)]
    state = feishin_remote.window({"song": None, "playing": False, "position": 0, "volume": 50, "shuffle": False,
                                   "repeat": "off"}, ids, 180)
    assert len(state["queue"]) == protocol.FEISHIN_WINDOW
    assert state["length"] == 250
    assert state["queue"][state["index"]] == "id-180" and state["start"] + state["index"] == 180
    assert state["queue"] == ids[state["start"]:state["start"] + len(state["queue"])]
    assert protocol.parse_feishin_state(state) is not None
    # Near the end the window ends with the queue.
    end = feishin_remote.window(dict(state), ids, 249)
    assert end["start"] + len(end["queue"]) == 250 and end["queue"][end["index"]] == "id-249"


def test_a_window_is_trimmed_to_fit_a_line():
    ids = [f"{n:03d}-" + "x" * 60 for n in range(150)]
    state = feishin_remote.window({"song": {"id": ids[70], "title": "T", "artist": "A", "album": "B", "duration": 1},
                                   "playing": True, "position": 1, "volume": 50, "shuffle": False, "repeat": "off"},
                                  ids, 70)
    line = json.dumps({"type": "feishin_state", "state": state}) + "\n"
    assert len(line.encode()) <= protocol.MAX_LINE
    assert len(state["queue"]) < protocol.FEISHIN_WINDOW
    assert state["queue"][state["index"]] == ids[70]
    assert protocol.parse_feishin_state(state) is not None


def test_names_too_long_for_a_line_even_with_no_queue_are_cut_to_fit():
    # A character outside the Basic Multilingual Plane, as an emoji is, is twelve characters of JSON: names
    # of the longest kept can't all fit even with the queue gone, so they're cut, the queue kept as it can be.
    emoji = "\U0001F3B5" * feishin_remote.MOST_TEXT
    song = {"id": "song-a", "title": emoji, "artist": emoji, "album": emoji, "duration": 1}
    state = feishin_remote.window({"song": song, "playing": True, "position": 1, "volume": 50, "shuffle": False,
                                   "repeat": "off"}, ["song-a", "song-b"], 0)
    line = json.dumps({"type": "feishin_state", "state": state}) + "\n"
    assert len(line.encode()) <= protocol.MAX_LINE
    assert protocol.parse_feishin_state(state) is not None
    assert state["song"]["id"] == "song-a" and state["song"]["title"].startswith("\U0001F3B5")
    assert len(state["song"]["title"]) < feishin_remote.MOST_TEXT
    # Said from what Feishin pushes, as well.
    assert feishin_remote._song({"id": "song-a", "name": emoji, "artistName": emoji, "album": emoji})["title"] == emoji


def test_drop_reports_no_state_and_reconnects(made):
    app = FakeFeishin()
    remote = started(made, app)
    # Feishin quits: the server closes every client (index.ts:109-118), then nothing listens.
    app.running = False
    app.socket.close_with(4000)
    until(lambda: remote.states[-1] is None)
    until(lambda: len(app.urls) >= 3)
    app.running = True
    until(lambda: remote.states[-1] is not None)
    assert len(app.sockets) == 2
    assert app.sent[-1]["event"] == "authenticate"


def test_a_settings_change_is_reconnected_after(made):
    # A changed username or password closes every client with 4002 (index.ts:824-827, 851-854).
    app = FakeFeishin()
    remote = started(made, app)
    app.socket.close_with(4002)
    until(lambda: len(app.sockets) == 2 and remote.states[-1] is not None)
    assert remote.do("pause") == (True, None)


def test_closed_feishin_is_opened_once_then_played(made):
    app = FakeFeishin(running=False)
    opened = []

    def open_app():
        opened.append(True)
        threading.Timer(0.1, lambda: setattr(app, "running", True)).start()
        return True
    remote = made(app, open_app=open_app)
    remote.start()
    until(lambda: remote.states == [None])
    assert remote.do("play_songs", ids=["song-a"], index=0, position=0) == (True, None)
    assert opened == [True]
    assert [each["event"] for each in app.events()] == ["play-track"]


def test_never_opens_answers_closed(made):
    app = FakeFeishin(running=False)
    opened = []
    remote = made(app, open_app=lambda: opened.append(True) or False)
    remote.start()
    until(lambda: remote.states == [None])
    assert remote.do("pause") == (False, "closed")
    assert opened == [True]


def test_open_but_not_answering_is_the_remote_off(made):
    app = FakeFeishin(running=False, remote_on=False)
    opened = []
    remote = made(app, open_app=lambda: opened.append(True) or True)
    remote.start()
    until(lambda: remote.states == [None])
    began = time.monotonic()
    assert remote.do("pause") == (False, "remote_off")
    assert opened == [True]
    assert time.monotonic() - began >= feishin_remote.OPEN_WAIT


def test_refused_auth_answers_refused(made):
    # A wrong password is closed with 4004 (index.ts:514-517); Feishin is open, so it isn't opened.
    app = FakeFeishin(password="another password")
    opened = []
    remote = made(app, open_app=lambda: opened.append(True) or True)
    remote.start()
    until(lambda: remote.states == [None] and len(app.urls) >= 2)
    assert remote.do("pause") == (False, "refused")
    assert opened == []


def test_signed_out_feishin_answers_signed_out(made):
    # Ruling C: Feishin's renderer acks a play-track with 'No server connected' when it isn't
    # signed in to a server (use-remote-library.tsx:314-318) - the one place its remote says so.
    app = FakeFeishin(signed_in=False)
    remote = started(made, app)
    assert remote.do("play_songs", ids=["song-a", "song-b"], index=0, position=0) == (False, "signed_out")
    assert remote.do("add_songs", ids=["song-a"]) == (False, "signed_out")
    # The other actions have no answer in Feishin, so they can't tell.
    assert remote.do("pause") == (True, None)


def test_feishin_quitting_mid_request_answers_closed(made):
    app = FakeFeishin()
    remote = started(made, app)

    def quit_instead(sock, message):
        app.running = False
        sock.close_with(4000)
    app.play_track = quit_instead
    assert remote.do("play_songs", ids=["song-a"], index=0, position=0) == (False, "closed")
    until(lambda: remote.states[-1] is None)


def test_an_unanswered_song_opens_feishin_once_then_fails(made, monkeypatch):
    # Feishin's server drops a request its renderer never answers (index.ts:191-202), as when its
    # window is closed on the Mac: Nova opens Feishin once, tries the song again, then gives up,
    # rather than waiting on every song with every later command queued behind it.
    monkeypatch.setattr(feishin_remote, "ACK_WAIT", 0.2)
    app = FakeFeishin()
    opened = []
    remote = started(made, app, open_app=lambda: opened.append(True) or True)
    app.play_track = lambda sock, message: None
    began = time.monotonic()
    assert remote.do("play_songs", ids=[f"song-{n}" for n in range(100)], index=0, position=0) == (False, "failed")
    assert time.monotonic() - began < 1.5
    assert opened == [True]
    assert [each["id"] for each in app.events()] == ["song-0", "song-0"]
    began = time.monotonic()
    assert remote.do("pause") == (True, None)
    assert time.monotonic() - began < 0.2
    assert app.events()[-1] == {"event": "pause"}


def test_a_song_answered_after_feishin_is_opened_plays(made, monkeypatch):
    monkeypatch.setattr(feishin_remote, "ACK_WAIT", 0.2)
    app = FakeFeishin()
    answering = FakeFeishin.play_track.__get__(app)
    app.play_track = lambda sock, message: None
    remote = started(made, app, open_app=lambda: setattr(app, "play_track", answering) or True)
    assert remote.do("play_songs", ids=["song-a", "song-b"], index=0, position=0) == (True, None)
    assert [(each["id"], each["playType"]) for each in app.events()] == [
        ("song-a", "now"), ("song-a", "now"), ("song-b", "last")]
    until(lambda: remote.states[-1]["queue"] == ["song-a", "song-b"])


def test_adding_songs_has_a_deadline(made, monkeypatch):
    monkeypatch.setattr(feishin_remote, "REQUEST_DEADLINE", 0.3)
    app = FakeFeishin()
    remote = started(made, app)
    answering = FakeFeishin.play_track.__get__(app)

    def slowly(sock, message):
        threading.Timer(0.1, lambda: answering(sock, message)).start()
    app.play_track = slowly
    began = time.monotonic()
    assert remote.do("add_songs", ids=["song-a"] * 20) == (False, "failed")
    assert time.monotonic() - began < 0.6
    assert 2 <= len(app.events()) < 20


def test_stopping_stops_and_says_none(made):
    app = FakeFeishin()
    remote = started(made, app)
    remote.stop()
    assert remote.states[-1] is None and app.socket.closed
    tries = len(app.urls)
    time.sleep(0.2)
    assert len(app.urls) == tries
    assert remote.do("pause") == (False, "failed")


def test_stopping_from_on_state_doesnt_hang(made):
    app = FakeFeishin()
    remote = made(app)
    remote._on_state = lambda state: state is not None and remote.stop()
    remote.start()
    until(lambda: app.sockets and app.socket.closed)
    assert remote.do("pause") == (False, "failed")


def test_not_started_answers_failed(made):
    remote = made(FakeFeishin())
    assert remote.do("pause") == (False, "failed")


def test_password_never_logged(made, caplog):
    secret = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    with caplog.at_level(logging.DEBUG):
        app = FakeFeishin(password="wrong")
        remote = made(app, open_app=lambda: True)
        remote.start()
        until(lambda: len(app.urls) >= 2)
        app.password = PASSWORD
        until(lambda: remote.states[-1] is not None)
        remote.do("play_songs", ids=["song-a", "song-b"], index=1, position=3)
        app.running = False
        app.socket.close_with(4000)
        until(lambda: remote.states[-1] is None)
        remote.stop()
    assert caplog.records
    everything = caplog.text + "".join(repr(record.args) for record in caplog.records)
    assert PASSWORD not in everything and secret not in everything
