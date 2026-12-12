"""
Feishin Remote Module.

The satellite app's link to Feishin, the music app on the same computer, through Feishin's
own remote control - see docs/decisions/0046. On a PC or Mac set to play its music in
Feishin, the brain asks the satellite to play songs, pause, skip and so on, and the
satellite does it here; what Feishin is doing comes back the same way, reduced to what
the brain needs.

Feishin's remote (1.16 and later: Settings, General, Remote control) is a WebSocket,
here only ever reached at 127.0.0.1. Nothing is answered until a client has sent
{"event": "authenticate", "header": "Basic <base64 of user:password>"}; a wrong password
is closed with code 4004. Once in, Feishin pushes its state, the whole queue and each
change to them, and takes commands. It only toggles shuffle and repeat, so they are
pressed as many times as it takes to reach the wanted state. It takes one song per
play-track, so a list of songs is the first played "now" and the rest added "last",
each waited for in turn: Feishin answers a play-track carrying a requestId with an
operation-ack once the song is in its queue, and fetches each song from its server
before adding it, so sent all at once they could land out of order. That answer is
also the one place its remote says it isn't signed in to a server.

The shapes relied on are Feishin's at version 1.17.0: src/main/features/core/remote/index.ts
(the server), src/shared/types/remote-types.ts (its messages), src/shared/types/types.ts
(play types, repeat and playback names) and the renderer's remote hooks (what a song and
the queue carry - a song's duration in milliseconds, positions in seconds).

The remote's username and password come from the satellite's own .env and are never
logged, nor the header made from them.
"""

import base64
import itertools
import json
import logging
import math
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from voice_assistant import protocol

logger = logging.getLogger(__name__)

# Feishin's remote's own port unless it is changed there.
PORT = 4333

# How long to wait for Feishin to open and its remote to answer, in seconds, once asked to
# open it. Feishin takes a few seconds to start, and its remote only once its window is up.
OPEN_WAIT = 20.0

# How often to try Feishin's remote again while it isn't answering, in seconds - and how often
# while waiting for it to open, when it's wanted now.
RETRY = 5.0
HURRY = 1.0

# The longest the connection itself may take, in seconds; it's on the same computer.
CONNECT_WAIT = 5.0

# Feishin pings every client every 10 seconds (index.ts:133, 774-788), so this long without
# a word means it has gone without closing the connection.
SILENT = 30.0

# How long to wait for Feishin to say a song is in its queue, in seconds. Feishin's server
# gives up on its own renderer after 15 (index.ts:188-202).
ACK_WAIT = 16.0

# The longest a play_songs or add_songs may take, in seconds, after which the rest of its songs
# aren't sent and it answers "failed": under the 90 the brain waits, so one stuck request can't
# keep every command after it waiting.
REQUEST_DEADLINE = 75.0

# How long to wait for the queue Feishin pushes after songs are added (it waits 250 ms for
# more changes first) and for a jumped-to song to become the current one, in seconds.
SETTLE_WAIT = 5.0

# How long to wait for Feishin to say shuffle or repeat has changed, in seconds.
CONFIRM_WAIT = 2.0

# A change of position alone is said at most this often, in seconds: Feishin pushes it twice
# a second while it plays. A position further than SEEK_SLACK seconds from where playing on
# would have put it is a seek, and is said at once.
POSITION_EVERY = 5.0
SEEK_SLACK = 2.0

# The most characters of a title, artist or album the state carries, so a state always fits a
# line - JSON writes a character outside ASCII as six.
MOST_TEXT = 150

# The close code Feishin turns a client away with: a wrong password, or none in 10 seconds.
REFUSED = 4004

# What Feishin's operation-ack says when it isn't signed in to a server
# (use-remote-library.tsx:314-318).
NO_SERVER = "No server connected"

# Feishin's repeat names (types.ts:137-141) as Nova's, and the order a press of repeat moves
# them in (player.store.ts:1666-1675): none, one, all, none.
REPEATS = {"none": "off", "one": "track", "all": "all"}
REPEAT_ORDER = ("off", "track", "all")

# Feishin's play types for play-track (types.ts:122-130).
NOW, LAST = "now", "last"

# What's sent to Feishin at once while it's connected, without waiting for a list of songs going in
# first, which can take 5 to 20 seconds: "pause" said then, or Nova pausing it to listen, must stop
# the music now, not once the songs are in.
QUICK = ("pause", "resume", "next", "previous", "volume", "seek")

# What a play-track Feishin never answered is taken as having said.
TIMED_OUT = "timed out"

# websocket-client's opcodes for a text frame and a close frame.
_TEXT, _CLOSE = 1, 8

# What an operation-ack not yet arrived is, and what a state not yet said is.
_WAITING = object()
_UNSAID = object()


class _Closed(Exception):
    """Feishin closed the connection, with this code (None if it gave none)."""

    def __init__(self, code: Optional[int]):
        super().__init__(f"Closed with {code}")
        self.code = code


class _Gone(Exception):
    """The connection went while a command was being carried out."""


def _open_socket(url: str):
    """websocket-client's connection, imported here so a machine without it can still load this module."""
    import websocket
    sock = websocket.create_connection(url, timeout=CONNECT_WAIT)
    sock.settimeout(SILENT)
    return sock


def _receive(sock) -> Optional[str]:
    """
    Waits for Feishin's next message.

    Returns:
        A text message, or None for anything else (which is skipped).

    Raises:
        _Closed: Feishin closed the connection.
        Exception: Anything the connection raises - it has gone.
    """
    opcode, data = sock.recv_data()
    if opcode == _CLOSE:
        code = int.from_bytes(data[:2], "big") if data and len(data) >= 2 else None
        raise _Closed(code)
    if opcode != _TEXT:
        return None
    return data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else data


def _number(value) -> bool:
    """Whether this is a finite number which isn't negative - not a bool."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def _text(value) -> str:
    """A title, artist or album as the state carries it - "" for none."""
    return value[:MOST_TEXT] if isinstance(value, str) else ""


def _song(raw) -> Optional[Dict]:
    """
    The state's song from Feishin's: a QueueSong (domain-types.ts:75-78, 394-435), whose title
    is its name, artist its artistName and duration in milliseconds. None for no song, or one
    without an id.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not raw["id"]:
        return None
    duration = raw.get("duration")
    return {"id": raw["id"], "title": _text(raw.get("name")), "artist": _text(raw.get("artistName")),
            "album": _text(raw.get("album")), "duration": duration / 1000 if _number(duration) else 0}


def window(state: Dict, ids: List[str], current: Optional[int]) -> Dict:
    """
    Puts the queue in a state, as a window on the whole of it which fits a line - see
    protocol.py's feishin_state.

    Args:
        state: The rest of the state: song, playing, position, volume, shuffle and repeat.
        ids: The whole queue's song ids, in Feishin's order.
        current: The current song's place in it, or None if none is.

    Returns:
        A copy of the state with queue, index, start and length: at most protocol.FEISHIN_WINDOW
        ids, a quarter of them before the current song where there are that many, fewer and
        fewer until the feishin_state message fits protocol.MAX_LINE. If it doesn't with none,
        the song's title, artist and album are cut shorter and shorter, to nothing: a character
        outside the Basic Multilingual Plane, an emoji say, is twelve characters of JSON, so
        names of MOST_TEXT can be too long between them. A song id too long for a line is left
        to the satellite, which never sends such a state.
    """
    length = len(ids)
    at = current if current is not None and 0 <= current < length else 0
    size = min(protocol.FEISHIN_WINDOW, length)
    while True:
        start = max(0, min(at - size // 4, length - size))
        shown = {**state, "queue": ids[start:start + size], "index": at - start if size else 0,
                 "start": start, "length": length}
        if _fits(shown):
            return shown
        if size == 0:
            break
        size -= 1
    song = shown.get("song")
    if not isinstance(song, dict):
        return shown
    most = MOST_TEXT
    while most:
        most //= 2
        cut = {**shown, "song": {**song, **{key: song[key][:most] for key in ("title", "artist", "album")}}}
        if _fits(cut):
            return cut
    return cut


def _fits(state: Dict) -> bool:
    """Whether the feishin_state message of this state fits a line."""
    # The line is the JSON and its newline; json.dumps writes only ASCII, so its length is its size.
    return len(json.dumps({"type": "feishin_state", "state": state})) + 1 <= protocol.MAX_LINE


class FeishinRemote:
    """
    One connection to Feishin's remote on this computer, kept open while started: made
    again every RETRY seconds while Feishin isn't there, and read for its state, which is
    said through on_state whenever it changes.
    """

    def __init__(self, user: str, password: str, port: int = PORT, connect=None,
                 open_app: Callable[[], bool] = None, on_state: Callable[[Optional[Dict]], None] = None):
        """
        Args:
            user: The remote's username, from the satellite's .env.
            password: Its password, likewise. Neither is ever logged.
            port: The port Feishin's remote listens on.
            connect: Makes a connection to a ws:// address: something with send(text),
                recv_data() -> (opcode, data) and close(), as websocket-client's is - its
                create_connection by default. Tests pass a fake.
            open_app: Opens Feishin, returning whether it could. Called once when a command
                comes while there's no connection.
            on_state: Called with each new state (see protocol.py's feishin_state), and with
                None when the connection to Feishin goes. Called from the reading thread.
        """
        self._header = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self._url = f"ws://127.0.0.1:{port}"
        self._connect = connect or _open_socket
        self._open_app = open_app
        self._on_state = on_state
        self._clock = time.monotonic
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        # One command at a time, so a list of songs isn't mixed with another - but for QUICK ones while
        # connected. Whether play_songs is putting songs in, and whether a QUICK pause (True) or resume
        # (False) came meanwhile, which has the last word over what it was to leave playing.
        self._doing = threading.Lock()
        self._loading = False
        self._paused_meanwhile: Optional[bool] = None
        self._wake = threading.Event()
        self._halt: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None
        self._hurry_until = 0.0
        self._requests = itertools.count(1)
        self._sock = None
        # Counted up with each connection, so a command can tell its connection went.
        self._generation = 0
        self._connected = False
        self._refused = False
        # Each play-track's requestId waiting for its operation-ack, with the answer once it comes:
        # the error (None for none) and how many queues Feishin had pushed by then.
        self._acks: Dict[str, object] = {}
        self._queue_pushes = 0
        # What Feishin last said: the queue as (song id, Feishin's uniqueId) pairs.
        self._song: Optional[Dict] = None
        self._playing = False
        self._position = 0
        # None until Feishin says one: it only pushes its volume when it changes (use-remote-push.tsx),
        # so at first nothing says what it is.
        self._volume: Optional[int] = None
        self._shuffle = False
        self._repeat = "off"
        self._items: List[Tuple[str, str]] = []
        self._current: Optional[str] = None
        self._reported = _UNSAID
        self._reported_at = 0.0

    def start(self):
        """Starts keeping the connection to Feishin, in the background. Does nothing if started."""
        with self._lock:
            if self._halt is not None:
                return
            self._halt = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._halt,), name="feishin-remote",
                                            daemon=True)
            self._thread.start()

    def stop(self):
        """Closes the connection to Feishin and stops making it again. on_state is told None."""
        with self._lock:
            halt, thread, sock = self._halt, self._thread, self._sock
            if halt is None:
                return
            # Set with the lock held, so the thread can't take up a new connection after this.
            halt.set()
            self._halt = self._thread = None
            self._changed.notify_all()
        self._wake.set()
        if sock is not None:
            self._close(sock, abort=True)
        # Not waited for when stopped from on_state, which the thread itself calls.
        if thread is not threading.current_thread():
            thread.join(CONNECT_WAIT + 1)

    def do(self, action: str, **fields) -> Tuple[bool, Optional[str]]:
        """
        Carries out one of protocol.FEISHIN_ACTIONS in Feishin, opening it first if it isn't
        connected.

        Args:
            action: What to do.
            **fields: What it needs, as protocol.py's feishin message carries it: ids, index and
                position with play_songs, ids with add_songs, index with jump (a place in the
                whole queue), position with seek, percent with volume, on with shuffle, mode with repeat.

        Returns:
            Whether it was done, and if not why, as one of protocol.FEISHIN_PROBLEMS.
        """
        if action in QUICK:
            with self._lock:
                connected = self._connected
                if connected and self._loading and action in ("pause", "resume"):
                    self._paused_meanwhile = action == "pause"
            # Not connected, it may need Feishin opened, which is one at a time like the rest.
            if connected:
                try:
                    return self._carry_out(action, fields)
                except _Gone:
                    logger.info("Feishin's remote went part way through a request")
                    return False, "closed"
        with self._doing:
            problem = self._ready()
            if problem:
                return False, problem
            try:
                return self._carry_out(action, fields)
            except _Gone:
                logger.info("Feishin's remote went part way through a request")
                return False, "closed"

    def _ready(self) -> Optional[str]:
        """Whether there's a connection to Feishin, opening it if there isn't: None if there is, else why not."""
        with self._lock:
            if self._halt is None:
                return "failed"
            if self._connected:
                return None
            if self._refused:
                return "refused"
        try:
            opened = bool(self._open_app and self._open_app())
        except Exception as error:
            logger.warning(f"Couldn't open Feishin: {error}")
            opened = False
        if not opened:
            return "closed"
        # Feishin is opening: try its remote every HURRY seconds until it answers.
        self._hurry_until = time.monotonic() + OPEN_WAIT
        self._wake.set()
        with self._lock:
            self._changed.wait_for(lambda: self._connected or self._refused or self._halt is None, OPEN_WAIT)
            if self._connected:
                return None
            if self._refused:
                return "refused"
            if self._halt is None:
                return "failed"
        logger.warning(f"Feishin was opened but its remote didn't answer in {OPEN_WAIT:.0f} seconds")
        return "remote_off"

    def _carry_out(self, action: str, fields: Dict) -> Tuple[bool, Optional[str]]:
        """Does an action once connected. Raises _Gone if the connection goes."""
        if action == "play_songs":
            return self._play_songs(fields.get("ids"), fields.get("index", 0), fields.get("position", 0),
                                    fields.get("paused", False))
        if action == "add_songs":
            return self._add_songs(fields.get("ids"))
        if action in ("pause", "resume", "next", "previous"):
            self._send({"event": {"resume": "play"}.get(action, action)})
            return True, None
        if action == "jump":
            return self._jump(fields.get("index"))
        if action == "seek":
            position = fields.get("position")
            if not _number(position):
                return False, "failed"
            self._send({"event": "position", "position": position})
            return True, None
        if action == "volume":
            percent = fields.get("percent")
            if not _number(percent) or percent > 100:
                return False, "failed"
            self._send({"event": "volume", "volume": int(round(percent))})
            return True, None
        if action == "shuffle":
            on = fields.get("on")
            if not isinstance(on, bool):
                return False, "failed"
            with self._lock:
                presses = 0 if self._shuffle == on else 1
            return self._press("shuffle", presses, lambda: self._shuffle == on)
        if action == "repeat":
            mode = fields.get("mode")
            if mode not in REPEAT_ORDER:
                return False, "failed"
            with self._lock:
                presses = (REPEAT_ORDER.index(mode) - REPEAT_ORDER.index(self._repeat)) % len(REPEAT_ORDER)
            return self._press("repeat", presses, lambda: self._repeat == mode)
        logger.warning(f"Not something Feishin is asked to do: {action!r}")
        return False, "failed"

    def _play_songs(self, ids, index, position, paused=False) -> Tuple[bool, Optional[str]]:
        """
        Replaces Feishin's queue with these songs, starts at the index and seeks to the position.

        Feishin plays the first song it takes at once. Starting further on, or with paused, it's
        paused as soon as that song is in, so it doesn't play while the rest go in (a second each,
        or more), and played again only once it has jumped and sought - or, with paused, left
        paused, for the brain to add more songs, jump and seek first. Feishin left part way, for
        a problem, is left paused.
        """
        if (not isinstance(ids, list) or not ids or not all(isinstance(each, str) and each for each in ids)
                or not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(ids)
                or not _number(position) or not isinstance(paused, bool)):
            return False, "failed"
        hold = paused or index > 0 or position > 0
        with self._lock:
            self._loading, self._paused_meanwhile = True, None
        try:
            return self._load(ids, index, position, paused, hold)
        finally:
            with self._lock:
                self._loading, self._paused_meanwhile = False, None

    def _load(self, ids: List[str], index: int, position, paused: bool, hold: bool) -> Tuple[bool, Optional[str]]:
        """play_songs, once checked, with hold its pausing as soon as the first song is in."""
        problem, landed, mark = self._add_each(ids, replace=True, pause_first=hold)
        if problem:
            return False, problem
        if not landed:
            return False, "failed"
        items = self._settle(mark)
        target = self._unique_for(ids, landed, items, index)
        if target is None:
            # The position was into that song, so it isn't sought to in another.
            logger.info("Feishin didn't take the song to start from, so it plays from the first it took")
        else:
            if target != self._current_unique():
                self._send({"event": "queue-jump", "uniqueId": target})
            self._wait_until(lambda: self._current == target, SETTLE_WAIT)
            if position:
                self._send({"event": "position", "position": position})
        with self._lock:
            meanwhile = self._paused_meanwhile
        # A pause asked for meanwhile stands, and is said again, as the jump may have started it playing; a
        # resume asked for meanwhile plays it - unless it's to be left paused for the brain.
        if meanwhile is True:
            self._send({"event": "pause"})
        elif not paused and (hold or meanwhile is False):
            self._send({"event": "play"})
        return True, None

    def _add_songs(self, ids) -> Tuple[bool, Optional[str]]:
        """Adds these songs to the end of Feishin's queue."""
        if not isinstance(ids, list) or not ids or not all(isinstance(each, str) and each for each in ids):
            return False, "failed"
        problem, landed, mark = self._add_each(ids, replace=False)
        if problem:
            return False, problem
        if not landed:
            return False, "failed"
        # So a jump which follows finds these songs in the queue.
        self._settle(mark)
        return True, None

    def _add_each(self, ids: List[str], replace: bool, pause_first: bool = False) -> Tuple[Optional[str], List[int], int]:
        """
        Has Feishin add these songs one by one, each answered before the next is sent.

        A play-track Feishin doesn't answer is most likely its renderer not hearing it - on the Mac,
        Feishin's window closed (index.ts:191-202 says as much) - so Feishin is opened, which brings
        the window back, and that song tried once more; a second unanswered one ends the request.
        So does REQUEST_DEADLINE, so one stuck request can't hold up every command after it.

        Args:
            ids: The song ids.
            replace: Whether the first song Feishin takes replaces its queue (play_songs) rather
                than going on the end of it (add_songs).
            pause_first: Whether Feishin is paused as soon as it has taken that first song, which
                it starts playing.

        Returns:
            Why it stopped part way, as one of protocol.FEISHIN_PROBLEMS, or None; the places in
            ids of the songs Feishin took; and how many queues it had pushed when it answered the last.
        """
        deadline = time.monotonic() + REQUEST_DEADLINE
        landed: List[int] = []
        mark = 0
        reopened = False
        for place, id in enumerate(ids):
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    logger.warning(f"Feishin took over {REQUEST_DEADLINE:.0f} seconds over the songs, so the rest "
                                   f"weren't sent")
                    return "failed", landed, mark
                error, mark = self._play_track(id, NOW if replace and not landed else LAST, min(ACK_WAIT, left))
                if error != TIMED_OUT:
                    break
                if reopened:
                    logger.warning("Feishin still isn't answering, so the rest of the songs weren't sent")
                    return "failed", landed, mark
                reopened = True
                self._reopen()
            if error == NO_SERVER:
                return "signed_out", landed, mark
            if error is None:
                landed.append(place)
                if replace and len(landed) == 1:
                    with self._lock:
                        # Paused before Feishin had it, it started playing all the same.
                        pause = pause_first or self._paused_meanwhile is True
                    if pause:
                        self._send({"event": "pause"})
        return None, landed, mark

    def _reopen(self):
        """Opens Feishin, which is already running, to bring its window back so it hears its remote again."""
        try:
            if self._open_app is not None:
                self._open_app()
        except Exception as error:
            logger.warning(f"Couldn't open Feishin: {error}")

    def _jump(self, index) -> Tuple[bool, Optional[str]]:
        """Plays the song at this place in Feishin's whole queue."""
        with self._lock:
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self._items):
                return False, "failed"
            target = self._items[index][1]
        self._send({"event": "queue-jump", "uniqueId": target})
        # So a seek which follows is to this song, not the one before it.
        self._wait_until(lambda: self._current == target, SETTLE_WAIT)
        return True, None

    def _press(self, event: str, presses: int, reached: Callable[[], bool]) -> Tuple[bool, Optional[str]]:
        """Presses Feishin's shuffle or repeat this many times, and waits for it to say it's reached the state."""
        for _ in range(presses):
            self._send({"event": event})
        if presses:
            self._wait_until(reached, CONFIRM_WAIT)
        return True, None

    def _play_track(self, id: str, play_type: str, wait: float) -> Tuple[Optional[str], int]:
        """
        Has Feishin add one song, and waits for it to say it has.

        Args:
            id: The song's id.
            play_type: NOW or LAST.
            wait: The longest to wait for its answer, in seconds.

        Returns:
            Feishin's error (None if it took the song, TIMED_OUT if it didn't answer), and how
            many queues it had pushed when it answered.
        """
        request = f"nova-{next(self._requests)}"
        with self._lock:
            self._acks[request] = _WAITING
            generation = self._generation
        try:
            self._send({"event": "play-track", "id": id, "playType": play_type, "requestId": request})
            with self._lock:
                self._changed.wait_for(lambda: self._acks[request] is not _WAITING
                                       or self._generation != generation or not self._connected, wait)
                answer = self._acks[request]
        finally:
            with self._lock:
                self._acks.pop(request, None)
        if answer is _WAITING:
            with self._lock:
                if self._generation != generation or not self._connected:
                    raise _Gone()
                pushes = self._queue_pushes
            logger.warning("Feishin didn't say whether it took a song")
            return TIMED_OUT, pushes
        error, pushes = answer
        if error is not None and error != NO_SERVER:
            logger.info(f"Feishin couldn't add a song: {str(error)[:100]}")
        return error, pushes

    def _settle(self, mark: int) -> List[Tuple[str, str]]:
        """
        Waits for the queue Feishin pushes after the last song it took, which has them all in it:
        it answers a play-track as soon as the song is in, and pushes the queue after.

        Args:
            mark: How many queues it had pushed when it answered the last.

        Returns:
            The queue, as it is then - or after SETTLE_WAIT seconds if none comes.
        """
        self._wait_until(lambda: self._queue_pushes > mark, SETTLE_WAIT)
        with self._lock:
            return list(self._items)

    def _unique_for(self, ids: List[str], landed: List[int], items: List[Tuple[str, str]],
                    index: int) -> Optional[str]:
        """Feishin's uniqueId for ids[index] in its new queue, or None if it isn't there."""
        if index not in landed:
            return None
        # Feishin's queue is the songs it took, in order - unless shuffled, or its filters left one out.
        if [id for id, _ in items] == [ids[place] for place in landed]:
            return items[landed.index(index)][1]
        return next((unique for id, unique in items if id == ids[index]), None)

    def _current_unique(self) -> Optional[str]:
        with self._lock:
            return self._current

    def _wait_until(self, condition: Callable[[], bool], seconds: float):
        """Waits for what Feishin says to make the condition true, for at most this long. Raises _Gone if it goes."""
        with self._lock:
            generation = self._generation
            self._changed.wait_for(lambda: condition() or self._generation != generation or not self._connected,
                                   seconds)
            if self._generation != generation or not self._connected:
                raise _Gone()

    def _send(self, message: Dict):
        """Sends Feishin one message. Raises _Gone if there's no connection."""
        with self._lock:
            sock = self._sock if self._connected else None
        if sock is None:
            raise _Gone()
        try:
            sock.send(json.dumps(message))
        except Exception as error:
            logger.info(f"Couldn't send to Feishin's remote: {type(error).__name__}")
            raise _Gone() from error

    def _run(self, halt: threading.Event):
        """Keeps the connection to Feishin until halted."""
        while not halt.is_set():
            try:
                sock = self._connect(self._url)
            except Exception as error:
                with self._lock:
                    # Said once, not every RETRY seconds: the first time, and after a connection.
                    was = self._reported is not None
                    self._refused = False
                if was:
                    logger.info(f"Feishin's remote isn't answering ({type(error).__name__})")
            else:
                self._serve(sock, halt)
            self._lost()
            if halt.is_set():
                break
            self._wake.wait(HURRY if time.monotonic() < self._hurry_until else RETRY)
            self._wake.clear()

    def _serve(self, sock, halt: threading.Event):
        """Authenticates on a new connection and reads it until it goes."""
        with self._lock:
            if halt.is_set():
                self._close(sock)
                return
            self._sock = sock
            self._generation += 1
        try:
            sock.send(json.dumps({"event": "authenticate", "header": self._header}))
            while not halt.is_set():
                text = _receive(sock)
                if text is None:
                    continue
                try:
                    message = json.loads(text)
                except ValueError:
                    logger.debug("Feishin's remote sent something which isn't JSON")
                    continue
                if isinstance(message, dict):
                    self._take(message.get("event"), message.get("data"))
        except _Closed as closed:
            if closed.code == REFUSED:
                with self._lock:
                    first = not self._refused
                    self._refused = True
                if first:
                    logger.warning("Feishin's remote turned Nova away: FEISHIN_REMOTE_USER and "
                                   "FEISHIN_REMOTE_PASSWORD in .env must be the remote's username and password")
            else:
                logger.info(f"Feishin's remote closed the connection ({closed.code})")
        except Exception as error:
            if not halt.is_set():
                logger.info(f"Lost Feishin's remote ({type(error).__name__})")
        finally:
            with self._lock:
                if self._sock is sock:
                    self._sock = None
                self._connected = False
                self._changed.notify_all()
            self._close(sock)

    def _take(self, event, data):
        """Takes in one of Feishin's pushes, and says the state if that changes it."""
        with self._lock:
            if not self._connected:
                # Feishin sends nothing to a client until it's in (index.ts:72-92, 165-181).
                logger.info("Connected to Feishin's remote")
                self._connected = True
                self._refused = False
            if event == "state" and isinstance(data, dict):
                # The SongState it sends first (index.ts:169-181, types.ts:278-286).
                self._song = _song(data.get("song"))
                self._playing = data.get("status") == "playing"
                self._position = data.get("position") if _number(data.get("position")) else 0
                self._take_volume(data.get("volume"))
                self._shuffle = data.get("shuffle") is True
                self._repeat = REPEATS.get(data.get("repeat"), "off")
            elif event == "queue-state" and isinstance(data, dict):
                # remote-types.ts:177-185, 283-286. An entry without an id is left out.
                items = data.get("items")
                self._items = [(item["id"], item["uniqueId"]) for item in (items if isinstance(items, list) else [])
                               if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
                               and isinstance(item.get("uniqueId"), str)]
                current = data.get("currentUniqueId")
                self._current = current if isinstance(current, str) else None
                self._queue_pushes += 1
            elif event == "song":
                self._song = _song(data)
            elif event == "playback":
                self._playing = data == "playing"
            elif event == "position" and _number(data):
                self._position = data
            elif event == "volume":
                self._take_volume(data)
            elif event == "shuffle" and isinstance(data, bool):
                self._shuffle = data
            elif event == "repeat" and data in REPEATS:
                self._repeat = REPEATS[data]
            elif event == "operation-ack" and isinstance(data, dict):
                request = data.get("requestId")
                if request in self._acks:
                    error = data.get("error")
                    self._acks[request] = (str(error) if error else None, self._queue_pushes)
            elif event == "error":
                logger.debug(f"Feishin's remote said: {str(data)[:100]}")
            state = self._state()
            say = self._should_say(state)
            self._changed.notify_all()
        if say:
            self._say(state)

    def _take_volume(self, volume):
        """Feishin's volume, 0 to 100 (types.ts:284) - kept as it was if this isn't one."""
        if _number(volume):
            self._volume = min(100, int(round(volume)))

    def _state(self) -> Dict:
        """The state as the brain is told it, from what Feishin last said. Called with the lock held."""
        ids = [id for id, _ in self._items]
        uniques = [unique for _, unique in self._items]
        if self._current in uniques:
            current = uniques.index(self._current)
        elif self._song is not None and self._song["id"] in ids:
            current = ids.index(self._song["id"])
        else:
            current = None
        return window({"song": self._song, "playing": self._playing, "position": self._position,
                       "volume": self._volume, "shuffle": self._shuffle, "repeat": self._repeat}, ids, current)

    def _should_say(self, state: Dict) -> bool:
        """
        Whether a new state is worth saying: any change but the song playing on is, and that is
        every POSITION_EVERY seconds. Called with the lock held; notes it as said if it is.
        """
        said = self._reported
        if state == said:
            return False
        if isinstance(said, dict) and {**state, "position": 0} == {**said, "position": 0}:
            since = self._clock() - self._reported_at
            expected = said["position"] + (since if said["playing"] else 0)
            if since < POSITION_EVERY and abs(state["position"] - expected) <= SEEK_SLACK:
                return False
        self._reported = state
        self._reported_at = self._clock()
        return True

    def _lost(self):
        """The connection has gone, or couldn't be made: forgets Feishin's state, and says there's none."""
        with self._lock:
            self._connected = False
            self._song = None
            self._playing = False
            self._items = []
            self._current = None
            say = self._reported is not None
            self._reported = None
            self._changed.notify_all()
        if say:
            self._say(None)

    def _say(self, state: Optional[Dict]):
        if self._on_state is None:
            return
        try:
            self._on_state(state)
        except Exception:
            logger.exception("Couldn't pass on what Feishin is doing")

    @staticmethod
    def _close(sock, abort: bool = False):
        """Closes a connection, quietly: from another thread, websocket-client's abort wakes its reader first."""
        try:
            if abort and hasattr(sock, "abort"):
                sock.abort()
            sock.close()
        except Exception:
            pass
