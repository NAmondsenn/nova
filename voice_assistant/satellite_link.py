"""
Satellite Link Module.

The satellite's connection to its brain - see docs/decisions/0006. It connects,
proves the password, and keeps itself connected: reconnecting when the connection
goes, pinging so a silent brain is noticed, noticing that the computer slept, and
logging why it can't connect once rather than on every try.
"""

import logging
import socket
import threading
import time
from time import monotonic
from typing import Callable, Dict, Optional, Tuple

from voice_assistant import paths
from voice_assistant.config import ConfigError
from voice_assistant.protocol import (ProtocolError, Refused, UnknownSatellite, WrongPassword, greet, receive,
                                      send)

logger = logging.getLogger(__name__)

# How long any one connect, send or wait for more of a message may take. A send never
# blocks for longer, and the reading thread wakes this often to ping and check.
SOCKET_TIMEOUT = 2.0

# The wait before trying again, which doubles with each failure up to the longest.
RETRY_FIRST = 2.0
RETRY_LONGEST = 30.0

# How long a connection has to last to have held, in seconds. One which goes sooner counts as
# a failure for the wait, though the brain let it in: two computers set up under one satellite
# name each push the other out as they connect. Longer than the longest wait, so that those
# two, each back as soon as its wait is over, never count as holding.
HELD_AFTER = 60.0

# How often to ping, and how long hearing nothing at all means the connection has gone.
PING_EVERY = 5.0
SILENT_FOR = 15.0

# How much longer a wait has to take than it could have taken awake before the computer is
# taken to have slept through it, in seconds. The brain gives up on a satellite it hasn't heard
# for SILENT_FOR, so a nap shorter than this may leave the connection as it was.
SLEPT_AT_LEAST = 10.0

# How often a wait to try again looks at whether the computer slept through some of it.
WAKE_LOOK = 2.0

# How long the computer has to have been awake after a sleep before the link tries the brain
# by itself, in seconds. A sleeping laptop wakes on its own many times a day with nobody at it,
# and half of those wakes on the Mac this was counted on were over within two seconds: tried
# in each, the brain was given a connection to make and then give up on. Three clears that
# half with a second to spare. Longer would clear more of them - nine in ten were over within
# eight - but it is also how long the icon stays grey once a lid is opened and nothing is
# pressed. What the user does never waits on it - see SatelliteLink.hurry.
WAKE_SETTLE = 3.0

# For how long after the link is hurried somebody is taken to be there, in seconds: as long as
# a press waits for the brain. Until then a try which fails is followed by another after
# RETRY_FIRST, where the wait would double - or the tries would soon be further apart than
# the press waits, and a network back a few seconds after a lid opens would go untried.
HURRIED_FOR = 10.0

# For how long after a sleep a try to connect which fails is only the network coming back, in
# seconds, and is logged as that. One which still fails after that is a fault like any other.
WAKING_FOR = 30.0

# Linux's clock which counts the time asleep, where there is one: nowhere but on Linux.
_BOOTTIME = getattr(time, "CLOCK_BOOTTIME", None)


def _through_sleep() -> float:
    """
    A clock which goes on counting while the computer sleeps, in seconds: the wall clock,
    which a Mac and Windows put right as they wake - or, where there is one, Linux's own for
    it, which nothing sets, so a Pi with no battery having its clock put right by hours as it
    starts is not taken for a sleep.
    """
    if _BOOTTIME is not None:
        return time.clock_gettime(_BOOTTIME)
    return time.time()


class SleepWatch:
    """
    Notices that the computer slept, from the waits of whoever uses it: one which could only
    have taken so long awake, and took far longer by a clock which counts the time asleep, was
    slept through.

    That is all it rests on, and not on what time.monotonic does through a sleep, which
    differs: it stops on a Mac and on Linux, and counts on on Windows. Where it stops it says
    how long the wait took awake, so the sleep's length is exact, and a sleep shows even in a
    wait nobody can put a length to; where it counts on, the wait's own length stands in.

    Any thread may ask, and a sleep is given to the first which does and to no other.
    """

    def __init__(self):
        self._lock = threading.Lock()
        # The longest the wait under way can take awake - None when there's no telling - and
        # when it began, by the clock which counts sleep and by the steady one.
        self._most: Optional[float] = None
        self._began = (_through_sleep(), monotonic())
        # A sleep found as a wait ended, in seconds, which nobody has been given yet.
        self._ungiven = 0.0

    def _so_far(self, now: Tuple[float, float]) -> float:
        """
        How long the computer has slept in the wait under way, as of now by both clocks -
        0.0 unless SLEPT_AT_LEAST or more. Called with the lock held.
        """
        awake = now[1] - self._began[1]
        if self._most is not None:
            awake = min(awake, self._most)
        asleep = now[0] - self._began[0] - awake
        return asleep if asleep >= SLEPT_AT_LEAST else 0.0

    def waiting(self, most: Optional[float] = None):
        """
        Says a wait starts now. A sleep in the one it ends, which nobody has asked about, is
        kept for whoever asks next - so the moment between asking and saying this can't
        lose one.

        Args:
            most: The longest it can take awake, in seconds - or None when there's no telling,
                as while a name is looked up or a handler runs.
        """
        with self._lock:
            now = (_through_sleep(), monotonic())
            self._ungiven += self._so_far(now)
            self._most = most
            self._began = now

    def slept(self) -> float:
        """
        Returns:
            How many seconds the computer has slept which nobody has been given yet, if
            SLEPT_AT_LEAST or more - once, as the wait under way then counts from now - and
            otherwise 0.0.
        """
        with self._lock:
            now = (_through_sleep(), monotonic())
            asleep = self._ungiven + self._so_far(now)
            if asleep:
                self._ungiven = 0.0
                self._began = now
            return asleep


def _how_long(seconds: float) -> str:
    """A length of time in words, in the largest unit it fills: "12 seconds", "42 minutes", "8 hours"."""
    for size, unit in ((1, "second"), (60, "minute"), (3600, "hour")):
        count = round(seconds / size)
        if count < 60 or unit == "hour":
            return f"{count} {unit}{'' if count == 1 else 's'}"


def _kind_of(error: Exception) -> str:
    """
    Sorts a failed try to connect by what would mend it.

    Args:
        error: What the try raised.

    Returns:
        "password" for a password the brain turned away, "unknown" for a name it doesn't
        know, "no_name" when the brain's own name wasn't found, and "no_answer" for the
        rest: no answer in time, a connection refused, or one which ended part way.
    """
    if isinstance(error, WrongPassword):
        return "password"
    if isinstance(error, UnknownSatellite):
        return "unknown"
    if isinstance(error, socket.gaierror):
        return "no_name"
    return "no_answer"


def _cant_connect(host: str, error: Exception, machine: Optional[str]) -> str:
    """
    The log's line for a failed try to connect: why, and what to do where there is
    something to do.

    Args:
        host: The brain's name or address.
        error: What the try raised.
        machine: The kind of computer this is, one of machine.MACHINES, or None.

    Returns:
        The line.
    """
    kind = _kind_of(error)
    # A name which isn't found comes with a number and words which differ on every system.
    why = "no computer of that name was found" if kind == "no_name" else error
    line = f"Can't connect to the brain at {host} ({why}), and will keep trying"
    if kind == "password":
        # setup.sh is the Pi's; a PC or a Mac has only the file.
        if machine in ("pc", "mac"):
            give = f"put it after NOVA_BACKEND_TOKEN= in {paths.SECRETS_FILE} and restart Nova"
        else:
            give = "run 'bash setup.sh --new-password' here"
        return f"{line}. Press New password beside this satellite on the settings page, then {give}"
    if kind == "unknown":
        return (f"{line}. Add it on the settings page, under Satellites, or set backend.satellite in "
                f"{paths.CONFIG_FILE} to the name it was added as")
    if kind == "no_name":
        return f"{line}. Check Tailscale is on here, and backend.address in {paths.CONFIG_FILE}"
    return line


def _host_and_port(address: str) -> Tuple[str, int]:
    """
    The brain's address, as socket.create_connection takes it.

    Args:
        address: backend.address - "name:port", e.g. "nova:10400", or an IPv6 address
            in brackets and the port, e.g. "[2001:db8::1]:10400".

    Returns:
        The name or address, and the port.

    Raises:
        ConfigError: It's neither, so the satellite could never connect.
    """
    if address.startswith("["):
        host, between, port = address[1:].partition("]:")
        if not between:
            host = ""
    else:
        # The port is after the last colon, as it always was, so an IPv6 address
        # written without brackets still works as it did.
        host, _, port = address.rpartition(":")
    try:
        number = int(port)
    except ValueError:
        number = 0
    if not host or not 1 <= number <= 65535:
        raise ConfigError(f"backend.address in config.yaml has to be the brain's name and port, e.g. \"nova:10400\", "
                          f"or an IPv6 address in brackets and the port, e.g. \"[2001:db8::1]:10400\" - "
                          f"not {address!r}")
    return host, number


class Stream:
    """
    A socket as the file protocol.send and receive expect - the satellite's link to
    its brain, and the brain's to each satellite (see brain.py).

    socket.makefile won't do: a read which times out leaves it unusable and may drop
    the half of a message it had, whereas here the half stays buffered and reading
    carries on once whoever is reading has had a look at the clock.

    The socket's timeout is left to whoever makes it - SOCKET_TIMEOUT at both ends. It
    is the longest a send can block, and how often a quiet read wakes for when_idle.
    """

    def __init__(self, sock: socket.socket):
        self._socket = sock
        self._buffer = bytearray()
        # Called whenever waiting for the other end times out. Raises if the wait is to end.
        self.when_idle: Callable[[], None] = self._give_up
        # Called as bytes arrive, so a big message coming slowly isn't mistaken for silence.
        self.when_heard: Callable[[], None] = lambda: None

    @staticmethod
    def _give_up():
        raise TimeoutError("The other end didn't answer in time")

    def write(self, data: bytes):
        self._socket.sendall(data)

    def flush(self):
        pass

    def hung_up(self) -> bool:
        """
        Whether the other end has hung up and there's nothing of its left to read -
        found out without waiting. Bytes still to read, buffered here or on the socket,
        mean no, whatever comes after them.

        Returns:
            True if the next read would find the connection closed.

        Raises:
            OSError: Looking failed some other way than finding it closed or reset.
        """
        if self._buffer:
            return False
        timeout = self._socket.gettimeout()
        # Not MSG_DONTWAIT: on a socket with a timeout Python waits for it to be readable first.
        self._socket.settimeout(0)
        try:
            return self._socket.recv(1, socket.MSG_PEEK) == b""
        except BlockingIOError:
            return False
        except ConnectionError:
            # Reset rather than closed - hung up all the same.
            return True
        finally:
            self._socket.settimeout(timeout)

    def _fill(self):
        while True:
            try:
                data = self._socket.recv(65536)
            except socket.timeout:
                self.when_idle()
                continue
            if not data:
                raise ConnectionError("The connection was closed")
            self._buffer += data
            self.when_heard()
            return

    def readline(self, limit: int = -1) -> bytes:
        searched = 0
        while True:
            end = self._buffer.find(b"\n", searched)
            if end >= 0:
                end += 1
            elif 0 <= limit <= len(self._buffer):
                end = limit
            if end >= 0:
                if 0 <= limit < end:
                    end = limit
                line = bytes(self._buffer[:end])
                del self._buffer[:end]
                return line
            searched = len(self._buffer)
            try:
                self._fill()
            except ConnectionError:
                # A cut-off line is for receive to call too short, as makefile's is.
                line = bytes(self._buffer)
                self._buffer.clear()
                return line

    def read(self, size: int) -> bytes:
        while len(self._buffer) < size:
            try:
                self._fill()
            except ConnectionError:
                break
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data


class SatelliteLink:
    """
    Keeps the satellite connected to its brain.

    on_message is called on the link's own reading thread, so a handler which is slow
    delays reading. pong is dealt with here and never reaches it.
    """

    def __init__(self, address: str, name: str, hostname: str, password: str, sample_rate: int,
                 unclean: bool, on_message: Callable[[Dict, bytes], None],
                 on_connected: Callable[[bool], None], speaker: Optional[str] = None,
                 push_to_talk: bool = False, machine: Optional[str] = None, saves_notes: bool = False,
                 media_controls: bool = False, opens: bool = False, system_volume: bool = False,
                 approves: bool = False, conversations: bool = False, version: Optional[str] = None,
                 update_format: Optional[str] = None, feishin: bool = False,
                 wake_word: Optional[str] = None, wake_stand_in: bool = False,
                 checks_voice: Optional[bool] = None,
                 on_failure: Optional[Callable[[], None]] = None):
        """
        Args:
            address: The brain's "name:port" on the tailnet, or "[address]:port" for an
                IPv6 address - backend.address in config.yaml.
            name: This satellite's name, e.g. "bedroom".
            hostname: The machine it runs on.
            password: Its password.
            sample_rate: What its speaker plays at.
            unclean: Whether the last run stopped without being asked to. Only the first
                hello says so - the brain has heard it by the time of any reconnect.
            on_message: Called with each message from the brain and its audio, if any.
            on_connected: Called with True or False each time the connection changes.
            speaker: The Spotify Connect speaker this satellite plays Spotify on, e.g.
                "Bedroom Pi", said in every hello - or None, for the brain's own.
            push_to_talk: Whether this satellite records on a press, not a wake word,
                said in every hello.
            machine: What kind of computer it runs on, e.g. "pc" - said in every hello,
                or left out if None.
            saves_notes: Whether it saves notes in a Downloads folder, said in every hello.
            media_controls: Whether this satellite shows its music in Windows' media
                controls, said in every hello.
            opens: Whether it opens and closes things on its computer, said in every hello.
            system_volume: Whether it can set its computer's own volume, said in every hello.
            approves: Whether it can ask the user's OK to a big action, said in every hello.
            conversations: Whether it knows a conversation's messages, said in every hello.
            version: The commit its code is, said in every hello with update_format - or
                left out if None.
            update_format: How it can be updated, "zip" or "bundle", or None for not.
            feishin: Whether it can drive Feishin on its computer, said in every hello.
            wake_word: What it is listening for, e.g. "Hey Jarvis", said in every hello - None
                for one pressed to talk, which says none.
            wake_stand_in: Whether that is openWakeWord's stand-in, said in every hello.
            checks_voice: Whether it has a trained voice check, said in every hello - None
                for one pressed to talk, which says nothing of one.
            on_failure: Called, on the link's own thread, each time failure becomes another
                kind - not when it clears, which on_connected(True) says.

        Raises:
            ConfigError: The address can't be one.
        """
        self.address = _host_and_port(address)
        self.name = name
        self.hostname = hostname
        self.password = password
        self.sample_rate = sample_rate
        self.speaker = speaker
        self.push_to_talk = push_to_talk
        self.machine = machine
        self.saves_notes = saves_notes
        self.media_controls = media_controls
        self.opens = opens
        self.system_volume = system_volume
        self.approves = approves
        self.conversations = conversations
        self.version = version
        self.update_format = update_format
        self.feishin = feishin
        self.wake_word = wake_word
        self.wake_stand_in = wake_stand_in
        self.checks_voice = checks_voice
        self._nonces: Optional[Tuple[str, str]] = None
        self._unclean = unclean
        # Whether the next hello is the first since this process started, which the brain plays
        # the ready sound for. Cleared by the first connection which is let in, like _unclean.
        self._fresh = True
        # Whether the computer has slept since the brain last let this in, said in each hello
        # until one is let in, like the two above.
        self._slept = False
        self._on_message = on_message
        self._on_connected = on_connected
        self._on_failure = on_failure
        # Why the last try to connect failed - see failure.
        self._failure: Optional[str] = None
        self._connected = False
        # What on_connected was last told, as _connected can change under it.
        self._announced = False
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # Guards the socket and what's written to it, so messages can't be interleaved.
        self._lock = threading.Lock()
        self._socket: Optional[socket.socket] = None
        self._stream: Optional[Stream] = None
        self._last_heard = 0.0
        self._last_ping = 0.0
        # What the brain has to send on this connection, and by when - see expect.
        self._expected: Optional[Tuple[str, float]] = None
        # Whether the computer slept through one of this thread's waits, and when by
        # time.monotonic that was last noticed - see slept_since.
        self._sleep = SleepWatch()
        self._woke_at: Optional[float] = None
        # When the link was last hurried, by time.monotonic - see hurry - and what ends its wait
        # after a sleep early, for that or for a stop.
        self._hurried_at: Optional[float] = None
        self._nudge = threading.Event()
        # Held while a look for a sleep is made and acted on, so a second thread which looks
        # finds the first's sleep noted and the connection closed, never one without the other.
        self._looking = threading.Lock()
        # Whether the link closed this connection itself, and logged why as it did: the
        # reading thread, which then finds its socket closed, has nothing to add.
        self._told = False

    @property
    def connected(self) -> bool:
        """Whether the brain has accepted the satellite and not been lost since."""
        return self._connected

    @property
    def failure(self) -> Optional[str]:
        """
        Why the last try to connect failed, for whoever shows it: "password" (the brain turned
        this satellite's password away), "unknown" (it knows no satellite of this name),
        "no_name" (the brain's name wasn't found) or "no_answer" (anything else) - or None
        while connected, and after a connection is lost until a try has failed.
        """
        return self._failure

    @property
    def nonces(self) -> Optional[Tuple[str, str]]:
        """This connection's handshake nonces (satellite's, brain's), or None while not connected."""
        return self._nonces if self._connected else None

    def slept_since(self, moment: float) -> bool:
        """
        Whether the computer has slept since a moment, as far as the link can tell - looking
        now, from any thread, so a sleep its own thread hasn't met yet counts, and the
        connection which that sleep left dead is closed.

        Args:
            moment: A time.monotonic() value.

        Returns:
            True if a sleep has been noticed since then.
        """
        self._look_for_sleep()
        woke_at = self._woke_at
        return woke_at is not None and woke_at >= moment

    def _look_for_sleep(self) -> bool:
        """
        Looks at whether the computer slept through the link's last wait, from any thread. A
        sleep is noted for slept_since, and the connection is closed: the brain gave up on it
        while the computer slept, though nothing here has said so yet, and until something
        did it was shown as ready and sent into. The link's own thread then makes it again,
        once the computer has been awake for WAKE_SETTLE seconds, or at once if hurried.

        Returns:
            True if this look found one.
        """
        with self._looking:
            asleep = self._sleep.slept()
            if not asleep:
                return False
            self._woke_at = monotonic()
            self._slept = True
            with self._lock:
                self._close_locked(told=True)
            # All a sleep gets, and no warning: for a laptop it is every day's business.
            logger.info(f"The computer slept for about {_how_long(asleep)}, so its connection to the "
                        f"brain is made again")
            return True

    def hurry(self):
        """
        Has the link try the brain now, where it would let the first seconds after a sleep
        go by - see WAKE_SETTLE - and go on trying it every RETRY_FIRST for the next
        HURRIED_FOR seconds, where it would back off. For what the user does, from any
        thread: that wait is for the wakes nobody is at, and a press is somebody there.
        """
        self._hurried_at = monotonic()
        self._nudge.set()

    def start(self):
        """Starts connecting, and keeps at it until stop."""
        self._thread = threading.Thread(target=self._run, name="satellite-link", daemon=True)
        self._thread.start()

    def stop(self):
        """Disconnects, and stops trying."""
        self._stopping.set()
        self._nudge.set()
        self._close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join()

    def send(self, kind: str, payload: bytes = b"", /, **fields) -> bool:
        """
        Sends the brain a message. Safe from any thread, and never blocks for longer
        than SOCKET_TIMEOUT.

        Args:
            kind: What it is, e.g. "wake".
            payload: Audio to go with it.
            fields: Anything else it carries - even a "kind", as the arguments above
                are positional only.

        Returns:
            False if it wasn't sent, because the satellite isn't connected or the
            connection failed just now.
        """
        # Nothing is sent into a connection the computer slept with: it would seem to go.
        self._look_for_sleep()
        with self._lock:
            if not self._connected or self._stream is None:
                return False
            try:
                send(self._stream, kind, payload, **fields)
                return True
            except OSError as e:
                logger.warning(f"Couldn't send '{kind}' to the brain ({e}), so the connection is closed")
                self._close_locked(told=True)
                return False

    def expect(self, kind: str, within: float):
        """
        Gives up on this connection, as on a brain which has gone silent, unless the
        brain sends a message of a kind in time. For an answer the satellite can't go
        on without, which a brain stuck part way through never sends - while it still
        answers pings, so is never silent. A new connection expects nothing.

        Args:
            kind: The message, e.g. "away_settled".
            within: How long the brain has, in seconds.
        """
        self._expected = (kind, monotonic() + within)

    def _close(self):
        with self._lock:
            self._close_locked()

    def _close_locked(self, told: bool = False):
        """
        Closes the socket, which ends the reading thread's wait if it is in one.

        Args:
            told: Whether why has just been logged, so nothing more is said of this
                connection's end.
        """
        if told:
            self._told = True
        if self._socket is not None:
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._socket.close()
            except OSError:
                pass
        self._connected = False

    def _run(self):
        delay = RETRY_FIRST
        # Why the last try failed, and the level it was logged at.
        last_failure = None
        logged_at = logging.WARNING
        while not self._stopping.is_set():
            # Finding the brain's name takes as long as it takes, so nothing says how long.
            self._sleep.waiting()
            began = monotonic()
            try:
                self._connect()
            except (OSError, ProtocolError, Refused) as e:
                if self._stopping.is_set():
                    break
                # Say why once, however long the brain stays away - and without a warning
                # while the computer is still waking, when it is the network coming back. Once
                # more, as the fault it then is, if it goes on after that.
                failure = f"{type(e).__name__}: {e}"
                level = logging.INFO if self.slept_since(monotonic() - WAKING_FOR) else logging.WARNING
                if failure != last_failure or level > logged_at:
                    logger.log(level, _cant_connect(self.address[0], e, self.machine))
                    last_failure, logged_at = failure, level
                self._set_failure(_kind_of(e))
                # A computer which slept may have woken somewhere the brain answers, so its
                # tries start again from the first - once it has been awake a moment.
                if self._wait(delay, began):
                    self._settle()
                    delay = RETRY_FIRST
                elif self._somebody_there():
                    # No backing off while a press is waiting on the next try.
                    delay = RETRY_FIRST
                else:
                    delay = min(delay * 2, RETRY_LONGEST)
                continue
            last_failure = None
            self._failure = None
            connected_at = monotonic()
            logger.info(f"Connected to the brain at {self.address[0]}")
            # connected has been True since _connect, a moment before on_connected(True)
            # runs, so a handler may send as it's told. A stop() in that moment has
            # already made it False, and then nothing is told: True, then False at once,
            # would be news of a connection the satellite never had.
            if self._connected:
                self._set_connected(True)
            try:
                self._serve()
            except (OSError, ProtocolError) as e:
                # With a look first: a connection which ended as the computer woke went with
                # the sleep, which the look says. And one the link closed itself, having said
                # why, ends here as a closed socket of one kind or another: nothing more.
                self._look_for_sleep()
                if not self._stopping.is_set() and not self._told:
                    logger.warning(f"Lost the brain at {self.address[0]} ({e})")
            finally:
                self._close()
                # Before whoever is told takes as long as it takes, and with a last look, as
                # saying a new wait starts forgets the one before.
                self._look_for_sleep()
                self._sleep.waiting()
                self._set_connected(False)
            # One which held starts the waits again from the first, as it always did. One which
            # didn't is waited for longer each time, like a try which failed - see HELD_AFTER.
            held = monotonic() - connected_at >= HELD_AFTER
            if held:
                delay = RETRY_FIRST
            # Not after a sleep: the connection went with it, and is made again as soon as
            # the computer has been awake a moment.
            if self._wait(delay, began):
                self._settle()
                delay = RETRY_FIRST
            elif not held:
                delay = min(delay * 2, RETRY_LONGEST)

    def _somebody_there(self) -> bool:
        """Whether the link was hurried within the last HURRIED_FOR seconds - see hurry."""
        hurried_at = self._hurried_at
        return hurried_at is not None and monotonic() - hurried_at < HURRIED_FOR

    def _wait(self, seconds: float, since: float) -> bool:
        """
        Waits before the next try, unless the link is stopped first - or the computer has
        slept, which is looked at before the wait and every WAKE_LOOK seconds of it, as a wait
        on a steady clock which stops for a sleep would go on for what was left of it.

        Args:
            seconds: How long to wait.
            since: The time.monotonic() value from which a sleep ends the wait.

        Returns:
            True if the computer slept, so the next try is due now.
        """
        left = seconds
        while not self._stopping.is_set():
            if self.slept_since(since):
                return True
            if left <= 0:
                break
            step = min(left, WAKE_LOOK)
            self._sleep.waiting(step)
            self._stopping.wait(step)
            left -= step
        return False

    def _settle(self):
        """
        Lets the computer be awake for WAKE_SETTLE seconds after a sleep before the brain is
        tried - unless the link is stopped, or has been hurried since the sleep was noticed. A
        sleep noticed during the wait starts it again, so a wake shorter than the wait makes
        no try at all, however many of them there are.
        """
        left = WAKE_SETTLE
        while left > 0:
            # Cleared before the two are looked at, so one which comes after is not lost.
            self._nudge.clear()
            woke_at, hurried_at = self._woke_at, self._hurried_at
            if self._stopping.is_set() or (hurried_at is not None and woke_at is not None and hurried_at >= woke_at):
                return
            step = min(left, WAKE_LOOK)
            self._sleep.waiting(step)
            self._nudge.wait(step)
            self._look_for_sleep()
            left = WAKE_SETTLE if self._woke_at != woke_at else left - step

    def _connect(self):
        """Connects and proves the password, leaving the socket and stream ready, and connected True."""
        sock = socket.create_connection(self.address, timeout=SOCKET_TIMEOUT)
        stream = Stream(sock)
        # As it is now: a sleep noticed while this hello is on its way is the next one's to say.
        slept = self._slept
        try:
            nonces = greet(stream, self.name, self.hostname, self.password, self.sample_rate, self._unclean,
                  self.speaker, self.push_to_talk, self.machine, self.saves_notes, self.media_controls,
                  opens=self.opens, system_volume=self.system_volume, approves=self.approves,
                  conversations=self.conversations, version=self.version,
                  update_format=self.update_format, fresh=self._fresh, feishin=self.feishin,
                  slept=slept, wake_word=self.wake_word, wake_stand_in=self.wake_stand_in,
                  checks_voice=self.checks_voice)
        except BaseException:
            sock.close()
            raise
        self._unclean = False
        self._fresh = False
        if slept:
            self._slept = False
        with self._lock:
            if self._stopping.is_set():
                sock.close()
                raise ConnectionError("Stopped")
            self._socket = sock
            self._stream = stream
            self._nonces = nonces
            # Under the same lock as the check, so a stop() from here on finds it True,
            # and its close leaves it False.
            self._connected = True
            self._told = False
        self._last_heard = self._last_ping = monotonic()
        self._expected = None
        stream.when_idle = self._check_in
        stream.when_heard = self._heard

    def _set_connected(self, connected: bool):
        if connected != self._announced:
            self._announced = connected
            try:
                self._on_connected(connected)
            except Exception:
                logger.exception("on_connected failed")

    def _set_failure(self, kind: str):
        """Keeps why a try to connect failed, and says so if it's another reason than the last."""
        if kind != self._failure:
            self._failure = kind
            if self._on_failure is not None:
                try:
                    self._on_failure()
                except Exception:
                    logger.exception("on_failure failed")

    def _heard(self):
        self._last_heard = monotonic()
        # More of the message may follow, each piece within SOCKET_TIMEOUT of the last.
        self._look_for_sleep()
        self._sleep.waiting(SOCKET_TIMEOUT)

    def _check_in(self):
        """
        Run on every pass of _serve, and whenever the brain has been quiet for a moment: gives
        up on a connection the computer slept through, or on a brain gone silent, and pings.
        """
        if self._look_for_sleep():
            # Which the look has just done, and said why.
            raise ConnectionError("The connection was closed")
        now = monotonic()
        # Neither of these is a ConnectionError, which the stream takes for the socket
        # closing, and says so instead.
        if now - self._last_heard >= SILENT_FOR:
            raise TimeoutError(f"Nothing heard from the brain for {SILENT_FOR:.0f} seconds")
        expected = self._expected
        if expected is not None and now >= expected[1]:
            raise TimeoutError(f"The brain didn't send '{expected[0]}' in time")
        if now - self._last_ping >= PING_EVERY:
            self._last_ping = now
            self.send("ping")
        # What follows is a read, which is over within SOCKET_TIMEOUT whether anything comes or not.
        self._sleep.waiting(SOCKET_TIMEOUT)

    def _serve(self):
        """Reads what the brain sends until the connection ends."""
        while not self._stopping.is_set():
            # Every pass, as well as when the brain is quiet: while it streams music in
            # small pieces, reads never time out, but it still wants its pings.
            self._check_in()
            message, payload = receive(self._stream)
            # A handler takes as long as it takes.
            self._sleep.waiting()
            if self._expected is not None and message["type"] == self._expected[0]:
                self._expected = None
            if message["type"] == "pong":
                continue
            try:
                self._on_message(message, payload)
            except Exception:
                logger.exception(f"Handling '{message['type']}' from the brain failed")
