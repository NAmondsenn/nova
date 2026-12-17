"""
Satellite.

What runs on each Pi now that Nova's brain is on PVE2 - see docs/decisions/0006. The
satellite hears the wake word, sends the brain what the user says, and plays, pauses
and stops whatever the brain sends - speech, chimes and music - as the one owner of
its speaker. Everything from the words to the answer is worked out on the brain.

Stopping stays here, so it stays instant: the moment the wake word is heard, a reply
stops, what rings goes quiet and the music pauses, before the brain has even been
told. While the brain can't be reached, the satellite rings the alarms from its copy,
and answers the wake word with the recorded "I can't reach the server".
"""

import collections
import ipaddress
import itertools
import json
import logging
import math
import os
import queue
import signal
import socket
import sys
import threading
import time
from typing import Callable, Dict, Iterator, List, Optional, Tuple, Union

import numpy as np

from voice_assistant import (code_version, mac_apps, mac_main, mac_power, mac_windows, paths, pc_apps, pc_windows,
                             protocol, shortcut, storage, watchdog, whereabouts)
from voice_assistant.app_menu import AppState, first_reason
from voice_assistant.computers import MIC_MUTE_MINUTES, NOT_A_WEB_ADDRESS, safe_url, url_host
from voice_assistant.config import Config, ConfigError
from voice_assistant.echo import make_echo_canceller
from voice_assistant.fallback import AlarmCopy, FallbackRinger, Phrase, StateCopy
from voice_assistant.feishin_remote import PORT as FEISHIN_PORT
from voice_assistant.feishin_remote import FeishinRemote
from voice_assistant.logging_setup import OLD_LOGS_KEPT, setup_logging
from voice_assistant.mac_auth import TouchID
from voice_assistant.mac_media import MacMedia
from voice_assistant.machine import downloads_folder, machine_kind
from voice_assistant.microphone import RATE, Microphone, ask_mac_permission, mac_permission
from voice_assistant.notes import NoteRefused, save_note
from voice_assistant.orb_drawing import SIZES
from voice_assistant.pc_volume import CantBeMuted, SystemVolume
from voice_assistant.press import PressListener
from voice_assistant.satellite_link import SILENT_FOR, SatelliteLink
from voice_assistant.screen_orb import PLACES, OrbStates, ScreenOrb
from voice_assistant.speaker import BLOCK_SECONDS, Playback, Speaker
from voice_assistant.timeline import Timeline
from voice_assistant.tray import MAC_ICON_FILES, Tray
from voice_assistant.update_install import (ELEVATED_TASK, NOVA_AGENTS, InstallRefused, agent_standing,
                                           install_bundle, install_mac_zip, install_zip, installer_running,
                                           update_task_elevated)
from voice_assistant.update_receive import WRONG_FORMAT, UpdateReceiver, UpdateRefused, Verified
from voice_assistant.update_state import UpdateState, clean_result
from voice_assistant.wake_clips import WakeClips, clip_start
from voice_assistant.wake_word import WakeWordDetector
from voice_assistant.windows_hello import WindowsHello
from voice_assistant.windows_media import UNCHANGED, WindowsMedia

logger = logging.getLogger(__name__)

# Left while the satellite runs, and taken away when it stops properly - so finding it
# when starting means the last run didn't, which the brain is told as it connects. The
# same mark the Pi left before it was a satellite.
RUNNING_MARK = os.path.join(paths.DATA_DIR, "running")

# When the computer's own microphone, muted by Nova, comes back on by itself, and the name of
# each microphone Nova muted for it - {"until": epoch seconds, "devices": [names]} - kept so a
# restart of the satellite keeps the hour, and turns back on what was muted whichever
# microphone is the default by then. With no "until", the names are of microphones which
# weren't there when the mute ended, still to be turned back on, with when it ended as
# "since". See pc_volume.py for the names, and
# docs/superpowers/specs/2026-11-20-mute-means-the-microphone-design.md.
MIC_MUTE_FILE = os.path.join(paths.DATA_DIR, "mic_muted_until.json")

# Whose presence says Nova isn't to start when he signs in. The app's menu makes and removes it,
# and the launcher which starts Nova at logon looks for it - see scripts/windows/launcher.pyw.
NO_LOGON_MARK = os.path.join(paths.DATA_DIR, "no_logon_start")

# Where a satellite keeps what it knows of its updates (see update_state.py), and where the
# installers put what they install from - the same folder, as their helpers look for the
# confirmed file in it. On the PC it is %LOCALAPPDATA%\nova\data\update, as the launcher
# sets NOVA_DATA to %LOCALAPPDATA%\nova\data, which is where install.ps1 puts update_pc.ps1.
UPDATE_FOLDER = os.path.join(paths.DATA_DIR, "update")

# The seconds between looks at whether the satellite is free to install an update it has
# been sent, and then at whether it is busy while the installer gets ready to stop it. A
# constant so the tests can shorten it.
UPDATE_LOOK = 2.0

# Kept in the update folder, holding what the satellite is doing, while it is busy after
# an installer has taken an update over, so the installer waits before stopping it - see
# update.sh's wait_for_hold and update_pc.ps1.
HOLD_FILE = "hold"

# The longest an installer has, in seconds from the hand-off, to restart the satellite, when
# update_install.installer_running can't tell whether it still runs. A
# backstop for an installer which died - its helper broke before stopping the satellite, say -
# never for a slow one, so it is far longer than any install: the Pi's packages and models
# are installed before its 600 second wait for the hold, and giving up on a good install
# still going would clear what it confirms against, so it would be taken back and its
# version refused. Once past, the update is given up and reported, rather than this
# satellite holding every later update off for ever. A constant so the tests can shorten it.
HANDOFF_LONGEST = 2 * 60 * 60

# How long, in seconds, the installer may have been seen to have ended while this satellite is
# still running before the update is given up. It covers the task not yet reading Running just
# after it is started, and the satellite's own shutdown taking a while once the installer has
# stopped it; neither installer has a gap with nothing running. A constant so the tests can
# shorten it; HANDOFF_LONGEST stays for when the installer can't be looked at.
HANDOFF_ENDED_GRACE = 60

# What the brain is told when that happens and the installer left no result of its own.
HANDOFF_LAPSED = "The installer didn't restart the satellite, so the update didn't happen."

# The seconds between looks at Windows' microphone while there's a tray, so a mute by hand
# reaches its icon. A constant so the tests can shorten it.
MIC_WATCH = 2.0

# Where the tray's icons are: next to this file, as the app is installed from the repository -
# the PC's .ico files, and the Mac's PNGs for its menu bar.
ICONS_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "windows", "icons")
MAC_ICONS_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "mac", "icons")

# The seconds in each of the minutes a mute of the PC's microphone lasts - computer.mic_mute_minutes,
# or computers.MIC_MUTE_MINUTES when the brain doesn't say - a constant so the tests can shorten it.
MINUTE = 60

# The longest the wait for a mute to run out goes without looking at the clock again: Windows
# counts a wait's time only while the PC is awake, so one long wait would end late by however
# long the PC slept.
MIC_LOOK_EVERY = 30

# The seconds a microphone which wasn't there when Nova's mute ended goes on being looked
# for, to be turned back on: seven days. After that it is forgotten, so a headset which never
# comes back isn't looked for for ever, and a microphone he mutes by hand long afterwards is
# never turned on by Nova. A constant so the tests can shorten it.
MIC_OWED_FOR = 7 * 24 * 60 * 60

# Played when the PC's microphone comes back on by itself, or is turned on from the tray's menu.
MIC_ON_SOUND = "mic_on.wav"

# Played as the tray's menu mutes the PC's microphone. (By voice the sound is MUTE_SOUND, played
# before Windows is muted: the microphone's own mute silences nothing which is heard.)
MIC_OFF_SOUND = "mic_off.wav"

# What the app exits with when he chooses Quit or Restart in the tray's menu - the launcher, which
# runs it, has the same two numbers. (1 is the brain's restart, which systemd answers on a Pi.)
QUIT_CODE = 10
RESTART_CODE = 11

# What's logged as a microphone found on during Nova's mute is muted with the rest.
MIC_MUTED_TOO = "A different microphone became the computer's default during Nova's mute, so it's muted too"
MIC_FOR_CALLS_MUTED_TOO = "The computer's default microphone for calls is another one, so it's muted too"
MIC_MUTED_AGAIN = "A microphone Nova muted was on when it was next the default, so it's muted again"

# What's logged, once for each microphone in each mute, when one which has become a default
# during Nova's mute can't be muted. The icon and its menu say the same for as long as it is
# so, in app_menu.REASONS' "mic_live", which is the sentence for his ear - and which Nova
# says aloud then too, with "I" before it (session.SATELLITE_SAYS).
MIC_LIVE = "A microphone which became the computer's default during Nova's mute can't be muted, so it's live"

# What's logged when macOS is found not to let Nova have the microphone, as Nova starts and
# each time it changes to that - a warning, as Nova can't hear until he allows it.
MIC_REFUSED = ("macOS isn't letting Nova use the microphone, so a press can't be heard: allow Nova in "
               "System Settings, Privacy and Security, Microphone")

# What's logged when a recording is given up because its microphone gave nothing at all.
MIC_SILENT = ("The microphone gave nothing for {seconds:.0f} seconds, so the recording was given up: check one is "
              "connected and switched on")

# Played, and heard to the end, before Windows is muted by voice, which would silence it; the longest
# the wait for it goes on, in seconds (his ruling, 20 Nov: muting the sound sounds as the mic does).
MUTE_SOUND = "mic_off.wav"
MUTE_SOUND_WAIT = 1.5

# The pieces a recording is sent in, in seconds of it - small, so the brain hears the
# user as they speak, and can tell the moment they've stopped.
PIECE_SECONDS = 0.1

# The most of one recording which is sent, in seconds, until the brain says how long
# one may be - so a brain which never says the user has stopped can't keep the
# microphone open.
LIMIT_SECONDS = 10

# The most of one recording which is sent, in seconds, whatever the brain says - so a
# setting of 90 on the brain can't keep the microphone open for a minute and a half.
MOST_SECONDS = 30

# How many seconds of nothing at all from the microphone end a recording, as its microphone
# isn't there or has died: a headset unplugged, the wrong default device. One second more than
# the 2 the microphone itself waits before it opens its stream afresh (Microphone's
# stall_timeout), so that one fresh stream has had its chance.
NO_AUDIO_SECONDS = 3.0

# How often the alarm copy is checked for what's due while the brain is away, and how
# often the brain is told how far the music has got, in seconds.
FALLBACK_CHECK = 1.0
PROGRESS_EVERY = 1.0

# The longest a push-to-talk satellite waits for a press, a follow-up the brain asks for
# or a stop before looking again, in seconds. A press, a follow-up and a stop each wake it
# at once, so this is only how often it tells the watchdog it's still working while
# nothing happens - the microphone is closed then, and is no other sign of it.
PRESS_WAIT = 1.0

# For how long after the computer wakes a press with no brain waits for it, and for how long
# it then waits, in seconds, before saying the brain can't be reached. The connection the
# computer slept with is dead, and the new one is usually 2 to 10 seconds coming. At any other
# time a press with no brain is told so at once.
WOKE_FOR = 30.0
PRESS_HOLDS = 10.0

# While Nova speaks on another satellite, this one ignores the wake word - see
# docs/decisions/0029. Never for longer than QUIET_MOST seconds without being told again,
# so a brain which goes before saying it has stopped can't leave it deaf, and for
# QUIET_AFTER seconds after it's told the other has stopped, for the last words still
# leaving that satellite's speakers.
QUIET_MOST = 60
QUIET_AFTER = 0.5

# The sound a press plays, from the satellite itself and straight away, whatever the
# brain's setting for its own listening sound.
PRESS_SOUND = "listening.wav"

# How far past an unmute a clip has to start, in seconds. Sound heard while muted can
# still be on its way to the microphone's buffer when the unmute is noted: up to about
# 0.25 s between ALSA, the stream's blocks, the resampler and the echo canceller, since
# any more than that overflows and is lost.
IN_FLIGHT_SECONDS = 0.3

# How long the brain has to say it has what the satellite told it on connecting
# (away_settled), in seconds, before the satellite gives up on the connection as it
# would on a silent brain. Until then the satellite rings on from its copy, though
# connected, so the wake word only dismisses what rings - and the brain only hears of
# that once the satellite next connects.
#
# A healthy brain says so within milliseconds of starting the satellite's session.
# Even with every wait in its catch-up run to its limit, it's 12 seconds: brain.AWAY_WAIT,
# 2 seconds, for the report, and just under satellite_link.SOCKET_TIMEOUT, 2 seconds,
# for each message around it - the state, the copy and the phrase, the copy again
# once apply_away has changed it, and away_settled itself. Starting the session comes
# first, and isn't in that, so the brain logs how long it all took from the
# satellite's hello. A brain which hasn't said so by then is stuck part way through -
# while still answering pings, so SILENT_FOR never notices. (One whose AWAY_WAIT ran
# out hangs up by itself.) So it's SILENT_FOR: clear of the 12, and no longer than the
# satellite already waits on a brain which says nothing at all.
SETTLE_WAIT = SILENT_FOR

# How long the satellite's own sound counts as still being heard once it has stopped,
# in seconds. The voice check judges about the last 2 seconds - 16 of openWakeWord's
# 80ms frames, each made from 775ms of audio - so "Hey Nova" said in the 3-second gap
# between a timer's rings still has the ring in it. The rest is the microphone's own
# delay, and the echo canceller's.
OWN_SOUND_LINGERS = 2.5

# How often a satellite which opens things builds its list of them again, and how often
# it looks at which programs have a window open, in seconds - each sent to the brain
# only when it has changed, or the brain is new.
APPS_EVERY = 600
WINDOWS_EVERY = 3

# How often, in seconds, the Mac looks at whether it is on the home network - and at once on each
# connection - so the brain hears it has gone to a café within one look, though Tailscale keeps the
# connection up throughout. See whereabouts.py.
WHEREABOUTS_EVERY = 30

# How often, in seconds, a Mac is asked how it stands on what it must allow Nova - the
# microphone, and running in the background - so its icon and menu mend themselves once he has
# allowed it. A press asks about the microphone there and then.
ALLOWED_EVERY = 30

# Nova's three LaunchAgents on a Mac, which macOS lists under Login Items and can be told not to
# run, and what each is for, as the log says it.
LOGON_AGENT, START_AGENT, UPDATE_AGENT = NOVA_AGENTS
AGENT_DOES = {LOGON_AGENT: "what starts it at login", START_AGENT: "what a deploy or an update starts it with",
              UPDATE_AGENT: "what installs its updates"}

# The most apps and window names sent, as many as the brain takes (remote.MOST_APPS and
# MOST_WINDOWS): more than a person has, so only a guard.
MOST_APPS = 3000
MOST_WINDOWS = 200

# How many approval ids are remembered, so one the brain sends again is never asked twice.
APPROVALS_KEPT = 50

# What of a feishin message is passed on to Feishin's remote with its action - see protocol.py.
FEISHIN_FIELDS = ("ids", "index", "position", "paused", "percent", "on", "mode")

# Said back when something asked of the computer can't be done.
NOT_HERE = "That's not on this computer any more."
COULDNT_OPEN = "That couldn't be opened."
NOTHING_TO_CLOSE = "There's nothing to close."
# What Nova says when macOS hasn't allowed it something, each in one shape: what it isn't
# allowed to do yet, then the whole path to where it is allowed (the microphone's is the
# brain's own to say - session.SATELLITE_SAYS - as nothing was asked of this computer then).
# "Close this" on a Mac, which presses the window's close button only once Nova is allowed
# the Accessibility API - see mac_windows.
NEEDS_ACCESS = ("I'm not allowed to close windows yet. Allow Nova in System Settings, Privacy and Security, "
                "Accessibility.")
# Shutting down or restarting a Mac which hasn't let Nova tell System Events what to do - see
# mac_power - with what it was asked to do, by its power word.
NEEDS_AUTOMATION = "I'm not allowed to {doing} yet. Allow Nova in System Settings, Privacy and Security, Automation."
POWER_DOING = {"off": "shut the Mac down", "restart": "restart the Mac"}
# And when the look at whether it may got no answer in time: macOS's own prompt for that
# permission is up, which he can answer there and then, or System Events is only slow.
MAC_DIDNT_ANSWER = ("The Mac didn't answer. If it is asking whether Nova may control System Events, allow it, then "
                    "say that again.")
NOTHING_TO_HIDE = "There's nothing to hide."
NO_VOLUME = "This computer's volume can't be changed."
NO_MICROPHONE = "This computer's microphone can't be changed."
CANT_DO = "I can't do that on this computer."


class _FromBrain:
    """One of the brain's playbacks, which it knows by its id."""

    def __init__(self, playback: Playback, kind: str, channels: int = 1,
                 pieces: Optional[queue.Queue] = None):
        """
        Args:
            playback: Where it's playing.
            kind: What sort of sound it is, e.g. "reply" or "music".
            channels: How many channels a stream's audio has.
            pieces: Where a stream's audio waits for the speaker, or None for a sound.
        """
        self.playback = playback
        self.kind = kind
        self.channels = channels
        self.pieces = pieces
        # Whether the orb was told Nova started speaking with it, so its end is told only
        # then - see Satellite._follow.
        self.counted = False

    @property
    def spoken(self) -> bool:
        """Whether it is Nova's own voice - a streamed reply or announcement, not a chime or music."""
        return self.kind in ("reply", "announcement") and self.pieces is not None

    def let_go(self):
        """Ends a stream's pieces, which would otherwise wait for more for good."""
        if self.pieces is not None:
            self.pieces.put(None)


class _Recording(threading.Event):
    """One recording being sent to the brain - set once the brain says the user has stopped."""

    def __init__(self, recording_id: Optional[str], open: bool = False, uncapped: bool = False):
        """
        Args:
            recording_id: What the brain knows it by: "wake-3", say, for one the wake word
                started, or the number the brain gave an answer it asked for, e.g.
                "listen-3" - None for an answer to a brain which doesn't number them.
            open: Whether it is a conversation's, which has no limit on its length and
                ends only when the brain stops it, the brain is lost or the satellite exits.
            uncapped: Whether it has no limit on its length though it isn't open - a turn of
                a conversation begun by the wake word or a press, which the brain gives the
                conversation's longest turn, and which otherwise ends as any wake's does.
        """
        super().__init__()
        self.open = open
        self.uncapped = uncapped
        # Every number the brain may stop it by. A listen which comes while it's being
        # sent adds its own, as this recording is that answer - see Satellite._begin.
        self.ids = set() if recording_id is None else {recording_id}
        # The one the brain last asked for it by, which is what it's told a cut-in by.
        self.latest = recording_id
        # Whether it was a press, rather than the brain, which said the user has stopped.
        self.pressed = False
        # Whether a press started it, rather than the wake word or the brain's listen.
        self.from_press = False


def _pieces(waiting: queue.Queue) -> Iterator[np.ndarray]:
    """A stream's audio as it arrives from the brain, until None says that's all."""
    while True:
        piece = waiting.get()
        if piece is None:
            return
        yield piece


def _speaker(device_name) -> Optional[str]:
    """
    The Spotify speaker to say in the hello, if the brain can take it.

    Args:
        device_name: spotify.device_name from the settings, which a hand edit can make
            anything - an unquoted 2026-10-26 is a date to YAML.

    Returns:
        It, if it's text of 1 to protocol.MAX_SPEAKER characters, else None - so the
        brain falls back to its own speaker name. A date can't be sent at all, and
        would stop the satellite ever connecting.
    """
    if not device_name:
        return None
    if isinstance(device_name, str) and len(device_name) <= protocol.MAX_SPEAKER:
        return device_name
    logger.warning(f"spotify.device_name isn't text of up to {protocol.MAX_SPEAKER} characters, "
                   f"so the brain plays Spotify on its own speaker name: {ascii(device_name)[:80]}")
    return None


def _on_windows() -> bool:
    """Whether the satellite runs on Windows, one of the two systems it opens things and sets the volume on."""
    return sys.platform == "win32"


def _on_mac() -> bool:
    """Whether the satellite runs on a Mac, the other system it opens things and sets the volume on."""
    return sys.platform == "darwin"


def _on_a_computer() -> bool:
    """Whether the satellite runs on a computer - Windows or a Mac - rather than a Pi."""
    return _on_windows() or _on_mac()


def _whole(value) -> bool:
    """Whether a value from the brain is a whole number - JSON's true and false aren't."""
    return isinstance(value, int) and not isinstance(value, bool)


def _with_mic(devices: List[str], device: str) -> List[str]:
    """
    The microphones Nova has muted, with this one added - in place of the unnamed one, "",
    when this one has a name: it is then the one "" stood for.
    """
    return [other for other in devices if other != device and (other != "" or device == "")] + [device]


def _commit_or_none(value) -> Optional[str]:
    """A commit id the brain sent, or None for anything else."""
    return value if isinstance(value, str) and protocol.COMMIT.fullmatch(value) else None


def _feishin_login(machine: Optional[str]) -> Optional[Tuple[str, str, int]]:
    """
    The username, password and port of Feishin's remote control on this computer, from the
    satellite's own .env - see docs/decisions/0046. Never logged.

    Args:
        machine: What kind of computer this is: only a PC or a Mac has Feishin for Nova.

    Returns:
        FEISHIN_REMOTE_USER, FEISHIN_REMOTE_PASSWORD and FEISHIN_REMOTE_PORT (Feishin's own port
        unless set, or set to something which isn't one) - or None where there's no password, or
        this isn't a PC or a Mac, when the hello says this satellite can't drive Feishin.
    """
    password = os.getenv("FEISHIN_REMOTE_PASSWORD", "")
    if machine not in ("pc", "mac") or not password:
        return None
    if ":" in password:
        # Feishin's remote never lets one in, and can only say the password is wrong - so said here.
        logger.warning("FEISHIN_REMOTE_PASSWORD has a \":\" in it, which Feishin's remote never lets in: "
                       "give the remote a password without one")
    port_text = os.getenv("FEISHIN_REMOTE_PORT", "").strip()
    port = FEISHIN_PORT
    if port_text:
        if port_text.isdigit() and 0 < int(port_text) < 65536:
            port = int(port_text)
        else:
            logger.warning(f"FEISHIN_REMOTE_PORT isn't a port, so Feishin's remote is looked for on {FEISHIN_PORT}")
    return os.getenv("FEISHIN_REMOTE_USER", ""), password, port


def _machine_and_notes() -> Tuple[Optional[str], bool]:
    """
    What to say in the hello of this machine, and whether it saves notes.

    Neither lookup may stop the satellite. The Windows one in particular has only ever
    been written, never run on real Windows, and a satellite which can't start over it
    would be one with no voice at all - so what it raises is logged, and this machine
    is taken as unknown and as saving no notes.

    Returns:
        Its kind, one of machine.MACHINES - or None if that couldn't be told - and
        whether it has a Downloads folder to save notes in.
    """
    try:
        machine = machine_kind()
    except Exception as e:
        logger.warning(f"Couldn't tell what kind of machine this is, so the brain isn't told "
                       f"({type(e).__name__}: {e})")
        machine = None
    try:
        saves_notes = downloads_folder() is not None
    except Exception as e:
        logger.warning(f"Couldn't look for a Downloads folder, so this satellite saves no notes "
                       f"({type(e).__name__}: {e})")
        saves_notes = False
    return machine, saves_notes


class Satellite:
    """One Pi's microphone and speaker, for a brain elsewhere."""

    def __init__(self, config: Config, tray: Optional[Callable[..., Tray]] = None):
        """
        Args:
            config: The settings.
            tray: Makes the tray icon, given Tray's own arguments - read_state, on_choice,
                on_shortcut, on_taken and icons. Left out, it's Tray, and only a push-to-talk
                satellite on Windows or a Mac makes one; given, a push-to-talk satellite makes
                one on any system, which is how the tests give a fake. A wake word satellite
                never does.

        Raises:
            NotSetUp: There's no brain to connect to, as backend.address or the
                password, NOVA_BACKEND_TOKEN, isn't set - a ConfigError.
        """
        audio_config = config.section("audio")
        backend_config = config.section("backend")
        self.address = backend_config.get("address", "")
        self.password = os.getenv("NOVA_BACKEND_TOKEN", "")
        # Only what is missing, each with the file this install keeps it in - a PC's and a
        # Mac's aren't the Pi's - and each again in the few words a computer's icon has room for.
        missing = []
        if not self.address:
            missing.append((f"its brain's address, as backend.address in {paths.CONFIG_FILE}",
                            "No brain address", paths.CONFIG_FILE))
        if not self.password:
            missing.append((f"its password, as NOVA_BACKEND_TOKEN in {paths.SECRETS_FILE}",
                            "No password", paths.SECRETS_FILE))
        if missing:
            raise NotSetUp("A satellite needs " + ", and ".join(said for said, _, _ in missing), *missing[0][1:])
        self.hostname = socket.gethostname()
        self.name = backend_config.get("satellite") or self.hostname
        self.sample_rate = audio_config.get("sample_rate", 48000)
        # The name its setup gave raspotify, said to the brain as it connects so the
        # brain plays this satellite's Spotify here - changed with the setup, on the Pi.
        self.spotify_speaker = _speaker(config.section("spotify").get("device_name"))
        # Seconds of audio from just before the wake word was detected which are sent
        # first, so "Hey Nova what time is it", said in one breath, isn't cut short. The
        # brain is told how much with each wake, so this is the only setting for it.
        self.pre_roll = audio_config.get("pre_roll", 0.3)
        self.sounds_folder = paths.SOUNDS_DIR
        # Where a push-to-talk satellite is pressed from, on this machine - see press.py.
        self.press_port = config.section("satellite").get("press_port", 10401)
        self.latency_file = os.path.join(paths.LOGS_DIR, "latency.jsonl")

        # A push-to-talk satellite, such as the PC, starts a recording from a key press
        # and so has no wake word to load - nor any clips of it. Its mute is then kept in
        # the state copy alone.
        self.push_to_talk = config.section("satellite").get("trigger", "wake_word") == "push_to_talk"
        # Said in every hello, so the brain can name this satellite by its machine and
        # offer a notes tool only where there's a Downloads folder to save one in.
        self.machine, self.saves_notes = _machine_and_notes()

        # The one speaker and the one microphone, with what's played taken back out of
        # what's heard - see echo.py. Push-to-talk, each is open only when needed, so
        # the PC can go to sleep and its microphone light is off between presses - or held
        # open, for as long as a conversation lasts.
        # At the PC it takes nothing out until a conversation holds both open - see
        # echo.EchoCanceller.engaged - so between presses the microphone is as it always was.
        self.echo = make_echo_canceller(config, self.sample_rate, engaged=not self.push_to_talk)
        self.speaker = Speaker(sample_rate=self.sample_rate, echo_reference=self.echo.played if self.echo else None,
                               always_open=not self.push_to_talk)
        self.microphone = Microphone(sample_rate=self.sample_rate, echo=self.echo,
                                     always_open=not self.push_to_talk)
        self.wake: Optional[WakeWordDetector] = None
        self.clips: Optional[WakeClips] = None
        if not self.push_to_talk:
            self.wake = WakeWordDetector(config=config, microphone=self.microphone, playing=self._making_sound)
            # Only made when switched on, as it keeps the user's voice - see wake_clips.py.
            clips_config = config.section("wake_clips")
            self.clips = (WakeClips(self.microphone, self._muted_since, most=clips_config.get("most", 400))
                          if clips_config.get("keep") else None)
        # Just past the microphone position of the last unmute, so a clip can tell it
        # doesn't reach back into what was said while muted. The audio flows on through
        # a mute. See IN_FLIGHT_SECONDS.
        self._unmuted_at = 0

        # What the brain last sent, for while it can't be reached - see fallback.py.
        self.alarms = AlarmCopy()
        self.state = StateCopy()
        # The most seconds one recording may last - 10 until the brain says,
        # as it does whenever it connects. Not saved, as the brain owns it.
        self.longest_request: float = LIMIT_SECONDS
        # The last longest_request from the brain which made no sense, as it was logged.
        self._refused_longest: Optional[str] = None
        self.phrase = Phrase()
        self.ringer = FallbackRinger(self.speaker, self.sounds_folder, self.alarms, self.state)
        # The brain owns the mute, but a satellite which was muted when the brain went
        # down stays muted until it's back to say otherwise. The same goes for how sure
        # the voice check must be.
        if self.wake is not None:
            self.wake.set_muted(self.state.muted)
        self._check_voice_at(self.state.voice_check)

        # Nova's music in Windows' media controls, or the Mac's Now Playing, whose buttons go
        # to the brain - only on a push-to-talk satellite, which only a computer is, and only
        # where winrt (or PyObjC's MediaPlayer) can be had, else None and the hello says there
        # are none. See docs/decisions/0031. On a Mac this is the satellite's own thread,
        # never the main one, which MacMedia hands its work to.
        self.media: Optional[Union[WindowsMedia, MacMedia]] = None
        if self.push_to_talk:
            media = (MacMedia if _on_mac() else WindowsMedia)(self._media_pressed)
            self.media = media if media.available else None

        # Opening and closing things, and the computer's own volume - only on Windows or a Mac,
        # and only where the parts of each can be had, else the hello says neither. The
        # windows and apps modules are the PC's or the Mac's, which have the same functions.
        self._windows_api = pc_windows if _on_windows() else mac_windows if _on_mac() else None
        self._apps_api = pc_apps if _on_windows() else mac_apps if _on_mac() else None
        self.opens = False
        self.system_volume: Optional[SystemVolume] = None
        if self._windows_api is not None:
            self.opens = self._windows_api.load()
            volume = SystemVolume()
            self.system_volume = volume if volume.available else None
        # Feishin, the music app on this computer, driven through its remote control while the
        # brain says this satellite plays its music there - see docs/decisions/0046. Only on a PC
        # or a Mac with the remote's password in .env, else None and the hello says it can't.
        # The remote is made when the brain says so and stopped when it says otherwise, and
        # while there is one, Nova's music is never shown here nor takes the media keys. What
        # Feishin last said is kept, for a brain reached again. All three under _feishin_lock,
        # held while the brain is told, so a state of a remote just stopped never follows the
        # null said as it stopped.
        self._feishin_login = _feishin_login(self.machine)
        self._feishin: Optional[FeishinRemote] = None
        self._feishin_said: Optional[Dict] = None
        self._feishin_lock = threading.Lock()
        # Whether the last state Feishin said was too long for a line, so one which keeps being is said once.
        self._feishin_too_long = False
        # Windows Hello or Touch ID, for the user's OK to a big action - only on Windows or a
        # Mac, and only where it can be had and is set up, else None and the hello says it
        # doesn't approve. The ids of the approvals asked, so one the brain sends twice is
        # never asked or answered twice.
        self.hello: Optional[Union[WindowsHello, TouchID]] = None
        if _on_a_computer():
            hello = TouchID() if _on_mac() else WindowsHello()
            if hello.available:
                self.hello = hello
            else:
                hello.close()
        self._approvals_asked: "collections.deque[str]" = collections.deque(maxlen=APPROVALS_KEPT)
        self._approvals_lock = threading.Lock()
        # How many approvals are being asked of Hello right now, under _approvals_lock - an
        # update waits for none, as restarting would take the prompt away from under him.
        self._approving = 0
        # Windows' microphone, muted by Nova until a time, when it comes back on by itself - or
        # None. Held open says a press has unmuted it for its recording, to be muted again when
        # the recording ends. Both under _mic_lock, held while Windows is asked, so the press,
        # the brain and the time running out never cross. _mic_changed wakes the thread
        # which waits for the time.
        self._mic_lock = threading.Lock()
        self._mic_until: Optional[float] = None
        # The name of each microphone Nova has muted and not yet turned back on (see
        # pc_volume.py): during the hour, those it muted for it - the default one when asked,
        # and any which became the default since - and after it, any which weren't there to be
        # turned back on, which the same thread goes on looking for. Under _mic_lock.
        self._mic_devices: List[str] = []
        self._mic_left_open: Optional[str] = None
        # When the mute ended which left microphones in _mic_devices still to be turned back
        # on, from which MIC_OWED_FOR runs - None while a mute runs, or nothing is owed.
        self._mic_owed_since: Optional[float] = None
        said_live: List[str] = []
        if self.system_volume is not None:
            self._mic_until, self._mic_devices, left_open, said_live, self._mic_owed_since = self._load_mic_mute()
            self._mic_left_open = left_open if self._mic_until is not None else None
        # _mic_left_open: the microphone a press's turn had open when the satellite stopped in
        # the middle of it, or None - read with the hour, and acted on before the link starts.
        self._mic_held_open = False
        # The name of the microphone the press opened, which is the one muted again.
        self._mic_opened = ""
        # Each default microphone which was muted at the last look of the hour - so that only
        # one seen muted and then on, a default all the while, is taken for his hand.
        self._mic_looked: List[str] = []
        # Whether muting a microphone which became the default has failed, so it's logged the once.
        self._mic_new_failed = False
        # The default microphones which were on and couldn't be muted at the last look of the
        # hour - live, though he asked not to be heard - and those of them he has been told of
        # in this mute, kept with the hour so each is said once however often Nova restarts.
        # Both are replaced, never changed, as the tray's thread reads them without the lock.
        self._mic_live: List[str] = []
        self._mic_said_live: List[str] = said_live if self.system_volume is not None else []
        self._mic_changed = threading.Event()
        # Whether the stop under way is the user's Quit - the menu's, or macOS ending the app -
        # which ends a mute by Nova as it goes: see quitting().
        self._quit = False
        # Whether looking at Windows' microphone has failed, so it's only logged the once.
        self._mic_look_failed = False
        # Whether Windows' microphone was muted when last looked at - None if it couldn't be -
        # so the tray's state never has to wait on Windows, and what the tray was last told
        # of it. Both written under _mic_lock; the tray's thread reads _mic_seen and
        # _mic_held_open without it, as the lock is held while Windows is asked.
        self._mic_seen: Optional[bool] = None
        self._mic_told: Optional[Tuple[Optional[bool], bool]] = None
        # Nova's orb on the computer's screen, while it listens, thinks and speaks there -
        # only on a push-to-talk satellite on Windows or a Mac, and only where its window
        # can be made, else None and nothing is shown. On a Mac it's made here, on the
        # satellite's own thread, and hands its window's work to the main one. What it
        # shows is worked out by _orb_states from what the satellite tells it as each thing
        # happens, and nothing the satellite does waits on the orb or fails because of it.
        self.orb: Optional[ScreenOrb] = None
        if self.push_to_talk and _on_a_computer():
            orb = ScreenOrb()
            self.orb = orb if orb.available else None
        self._orb_states = OrbStates(self._show_orb)
        # The last screen_orb from the brain which made no sense, as it was logged.
        self._refused_orb: Optional[str] = None
        # The things this computer can open, by id, with what launches each - which never
        # leaves it. Built on a thread of its own, and read by the computer requests'.
        self._apps: Dict[str, Dict] = {}
        self._apps_lock = threading.Lock()
        # Counted up each time the brain is reached, so a list sent to the last one is
        # sent again to the next - and what was last sent of each list, with the count it
        # was sent at. Set wakes each list's thread to send it.
        self._connection = 0
        self._sent: Dict[str, Tuple[int, bytes]] = {}
        self._apps_wanted = threading.Event()
        self._windows_wanted = threading.Event()
        # The home network the brain sent - only a Mac takes it, the computer which goes out of the
        # house - empty until it does, which says nothing of where it is. Set wakes the thread which
        # tells the brain whether it's away, at once.
        self._home_networks: List[ipaddress.IPv4Network] = []
        self._whereabouts_wanted = threading.Event()
        # Whether this computer is away from home, as it last worked out - with or without
        # a brain to tell - for the tray to show. False until it knows.
        self._away = False
        # How macOS stands on Nova using the microphone, as it last said: "allowed", "refused",
        # "unasked" - or None anywhere but a Mac, and where it can't be asked, which is never
        # taken for a refusal (see microphone.mac_permission). Looked at here, before the icon
        # is made, so its first state says it; then at each press and every ALLOWED_EVERY
        # seconds. And what is wrong with the microphone as the brain was last told on this
        # connection, for its settings page - None for nothing, which is where each connection
        # starts - under _allowed_lock, held while the brain is told, so two threads' tells
        # reach it in order.
        self._allowed_lock = threading.Lock()
        self._mic_permission: Optional[str] = mac_permission() if _on_mac() else None
        self._mic_problem_told: Optional[str] = None
        # Whether the last recording was given up because its microphone gave nothing at all
        # (see NO_AUDIO_SECONDS) - shown and told as a refusal is, until one gets audio again.
        self._mic_silent = False
        # How macOS stands on running each of Nova's LaunchAgents in the background, by its
        # label - "on", "off", "missing", or None where it can't be asked (see
        # update_install.agent_standing) - and nothing anywhere but a Mac. Replaced, never
        # changed, as the tray's thread reads it. Nothing until the first look, which is never
        # made here: it is three calls into macOS with nothing to bound them, and one which
        # didn't come back would be a Nova which never showed its icon. It is made on the
        # thread which looks again every ALLOWED_EVERY seconds, as that starts, so the tick
        # and the line come a moment after the icon - see _watch_what_mac_allows.
        self._background: Dict[str, Optional[str]] = {}
        if self._mic_permission == "refused":
            logger.warning(MIC_REFUSED)
        elif _on_mac() and self._mic_permission is None:
            # Once, here: it is asked again at every press, and would say this each time.
            logger.warning("macOS couldn't be asked whether Nova may use the microphone, so Nova can't tell if it "
                           "has been refused")

        # Made in run(), once it's known whether the last run stopped properly.
        self.link: Optional[SatelliteLink] = None
        # Made there too, if this satellite is pressed.
        self.press_listener: Optional[PressListener] = None
        # Guards what the link's thread and the main loop share, below. Also held while
        # the brain is told of a wake.
        self._lock = threading.Lock()
        # Held by the wake word from stopping what plays until the brain has been told
        # of it, so the brain hears of the wake before the end of a reply it stopped -
        # see _report. The stops come before the lock above is taken, as it's held
        # while the brain is sent to.
        self._waking = threading.Lock()
        self._playing: Dict[str, _FromBrain] = {}
        # Where the follow-up the brain asked to hear starts, until the main loop sends it.
        self._listen_from: Optional[int] = None
        # The number the brain gave that follow-up, if it gave one, and whether it asked for
        # an open one. Set with _listen_from, and only read with it.
        self._listen_recording: Optional[str] = None
        self._listen_open = False
        # Set by the brain's stop_listening - one for each recording, while it's sent.
        self._recording: Optional[_Recording] = None
        # Numbers for the recordings the wake word starts, said with each wake so the
        # brain can say which one it's stopping. Never "listen-", as the brain's are.
        self._wake_ids = itertools.count(1)
        # Whether the brain has had all of a recording and not yet answered it - from
        # the recording's end until its allow, at the end of the turn. Losing the brain
        # then says the phrase, as losing it part way through a recording does.
        self._turn_open = False
        # When the recording of the turn under way began, by time.monotonic: a turn the
        # computer has slept since is lost without the phrase - see _tell_of_the_lost_turn.
        self._turn_from = 0.0
        # The last wake's timing, until its reply starts to play or its turn ends.
        self._timeline: Optional[Timeline] = None
        # The report of what happened while the brain was away, and what was still
        # ringing, as they were sent on connecting - until the brain says it has them,
        # or is lost. See _on_connected.
        self._handing_over: Optional[Dict[str, List[str]]] = None

        # A press waiting for the main loop, which owns the microphone and so starts the
        # recording - set, with the lock held, by a press while nothing is recording.
        self._press_pending = False
        # Until when, by time.monotonic(), the wake word is ignored - 0 for not at all.
        self._quiet_until = 0.0
        # Set to wake the main loop from waiting for a press: by a press, by the brain
        # asking to hear a follow-up, and by stop().
        self._nudged = threading.Event()

        # Whether the brain says a conversation is on here - under _conversation_lock, held
        # while a push-to-talk satellite opens and closes its microphone and speaker for it,
        # and never with _lock or _mic_lock. A wake word satellite only notes it.
        self._conversation_lock = threading.Lock()
        self._conversing = False
        # What the brain was last told of the echo canceller - see _tell_echo_ready - under a lock
        # of its own, held across the tell, so two threads' tells reach the brain in order.
        self._echo_lock = threading.Lock()
        self._echo_told: Optional[Tuple[bool, bool]] = None

        # The commit this code is and how it can be updated, said in every hello so the
        # brain can tell whether this satellite is behind it and offer it the update.
        self.version = code_version.running_version()
        self.update_format = code_version.update_format()
        self.update_state = UpdateState(UPDATE_FOLDER)
        # The transfer being received, made afresh for each offer on the connection it came
        # on, with the version it offers - or None. Only the link's thread changes them,
        # and the chunk handler reads them without a lock, so a chunk never waits.
        self._receiver: Optional[UpdateReceiver] = None
        self._receiving: Optional[str] = None
        # Whether an update is being installed - from waiting for the satellite to be free
        # on - under _update_lock, so only one ever is. It stays True once the installer has
        # taken the update over, as the installer then stops this process, and a second
        # install meanwhile would undo the first; a new process starts it False, and so does
        # an installer which has ended without stopping it (after HANDOFF_ENDED_GRACE), or
        # which can't be looked at and hasn't by HANDOFF_LONGEST - two hours - so only one
        # which died, never one which is slow.
        self._update_lock = threading.Lock()
        self._installing = False
        # Held across noting or reading a result and sending it, so the install thread and
        # the link's thread never send one result twice or forget one unsent.
        self._result_lock = threading.Lock()

        # What to exit with, once the main loop has been asked to stop - see stop().
        self._exit_code: Optional[int] = None
        # Set once shutting down, so a second signal can't cut the cleanup short.
        self._stopping = False
        self._finished = threading.Event()

        self._handlers: Dict[str, Callable[[Dict, bytes], None]] = {
            "listen": self._listen,
            "stop_listening": self._stop_listening,
            "play_sound": self._play_sound,
            "play_stream": self._play_stream,
            "stream_audio": self._stream_audio,
            "stream_end": self._stream_end,
            "set_playback": self._set_playback,
            "stop": self._stop,
            "silence": lambda message, payload: self.speaker.silence(message["kind"]),
            "allow": self._allow,
            "state": self._take_state,
            "quiet": self._take_quiet,
            "now_playing": self._take_now_playing,
            "alarms": lambda message, payload: self.alarms.replace(message["entries"]),
            "phrase": lambda message, payload: self.phrase.replace(payload, message["rate"]),
            "away_settled": self._away_settled,
            "save_note": self._save_note,
            "computer": self._computer,
            "feishin": self._feishin_asked,
            "approval": self._approval,
            "approval_withdraw": self._approval_withdraw,
            "restart": self._restart,
            "conversation": self._take_conversation,
            "update_offer": self._guard_update(self._update_offer),
            "update_chunk": self._guard_update(self._update_chunk),
            "update_end": self._guard_update(self._update_end),
        }

        # What the app's tray shows and its menu works from, besides the microphone above and
        # the brain's connection: the shortcut which makes Nova listen - the default until
        # the brain says otherwise, or none - and whether another program has it; the address
        # of the settings page, if the brain gave one; how long a mute of the microphone lasts
        # (Task 8's menu uses it); and whether music is playing, None until the brain says.
        self._shortcut: Optional[shortcut.Shortcut] = shortcut.read(shortcut.DEFAULT)
        self._shortcut_taken = False
        # Held across reading _shortcut_taken and sending it to the brain, and only then - never
        # with _lock or _mic_lock - so two threads' tells reach the brain in order.
        self._taken_lock = threading.Lock()
        self._page: Optional[str] = None
        self._mic_minutes = MIC_MUTE_MINUTES
        self._music_playing: Optional[bool] = None
        # What of the brain's app settings made no sense, by field, as it was logged.
        self._refused_app: Dict[str, str] = {}
        # Nova's icon in the PC's tray or the Mac's menu bar, with its menu and shortcut - only
        # on a push-to-talk satellite (on a computer, unless a test gives one), and only where
        # the icon can be made, else None and nothing is shown. Made last, as it reads the
        # state above from its own thread as soon as it exists; and nothing the satellite
        # does waits on it.
        self.tray: Optional[Tray] = None
        if self.push_to_talk and (tray is not None or _on_a_computer()):
            if self.system_volume is not None:
                with self._mic_lock:
                    self._mic_seen = self._look_at_microphone()
                    self._mic_told = (self._mic_shown(), self._mic_live_said())
            make_tray = tray if tray is not None else Tray
            if _on_mac():
                made = make_tray(self._app_state, self._menu_chosen, self._pressed, self._shortcut_is_taken,
                                 MAC_ICONS_FOLDER, icon_files=MAC_ICON_FILES)
            else:
                made = make_tray(self._app_state, self._menu_chosen, self._pressed, self._shortcut_is_taken,
                                 ICONS_FOLDER)
            self.tray = made if made.available else None
        if self.tray is not None:
            # At the start, so the shortcut works before the brain has said a word.
            self.tray.set_shortcut(self._shortcut)

    def run(self):
        """
        Connects to the brain, and listens for the wake word, until stopped.

        Raises:
            SystemExit: Once stopped - with 1 when the brain asked for a restart, QUIT_CODE (10)
                when Quit was chosen in the tray's menu and RESTART_CODE (11) for its Restart
                Nova, which the launcher reads.
        """
        # Tells systemd it has started, and from here on that it's still working.
        watchdog.start()
        # However the loop ends, everything is closed down here, once.
        try:
            # Before the brain is reached, so it's told what still rings, and takes it over.
            self.ringer.resume(time.time())
            if self.push_to_talk:
                # Before the link, so one which can't have its port stops before the brain
                # hears of it. A press meanwhile waits for the main loop, after the link.
                # Only a PC's can be asked to end Nova: a Mac's update and deploy stop it with a signal,
                # which it ends cleanly on.
                self.press_listener = PressListener(self.press_port, self._pressed, on_open=self._open_page,
                                                    on_quit=self._end_as_asked if _on_windows() else None,
                                                    on_removal=self._end_for_removal if _on_windows() else None)
                self.press_listener.start()
            self.link = SatelliteLink(self.address, self.name, self.hostname, self.password, self.sample_rate,
                                      self._note_start(), self._on_message, self._on_connected,
                                      speaker=self.spotify_speaker, push_to_talk=self.push_to_talk,
                                      machine=self.machine, saves_notes=self.saves_notes,
                                      media_controls=self.media is not None, opens=self.opens,
                                      system_volume=self.system_volume is not None,
                                      approves=self.hello is not None, conversations=True,
                                      version=self.version, update_format=self.update_format,
                                      feishin=self._feishin_login is not None,
                                      # What it really listens for, which may not be what the brain would guess.
                                      wake_word=self.wake.wake_word_phrase if self.wake is not None else None,
                                      wake_stand_in=self.wake is not None and self.wake.stand_in,
                                      # Whether a voice check is trained here, for the page to say when none is.
                                      checks_voice=self.wake.voice_check is not None if self.wake is not None else None,
                                      # Why it can't connect is the tray's to show.
                                      on_failure=self._tray_changed)
            # Before the link, so a press can't have opened the microphone for a turn first.
            if self.system_volume is not None:
                self._mute_mic_left_open()
            self.link.start()
            threading.Thread(target=self._ring_when_due, daemon=True, name="fallback").start()
            if self.system_volume is not None:
                threading.Thread(target=self._unmute_mic_when_due, daemon=True, name="microphone").start()
                if self.tray is not None:
                    threading.Thread(target=self._watch_mic, daemon=True, name="tray-mic").start()
            if self.opens:
                threading.Thread(target=self._keep_apps, daemon=True, name="apps").start()
                threading.Thread(target=self._keep_windows, daemon=True, name="windows").start()
            if self.machine == "mac":
                threading.Thread(target=self._keep_whereabouts, daemon=True, name="whereabouts").start()
            if _on_mac():
                # As Nova first starts, not at the first press, whose recording would be silence
                # for as long as macOS's prompt went unanswered.
                self._ask_for_the_microphone()
                threading.Thread(target=self._watch_what_mac_allows, daemon=True, name="mac-allows").start()
            logger.info(f"Satellite '{self.name}' ready, for its brain at {self.address}")
            self._listen_forever()
        finally:
            self._clean_up()

    def stop(self, code: int = 0):
        """
        Has the main loop stop, from any thread, once it's next between pieces of audio.

        Args:
            code: What the program exits with. 1 has systemd start it again - see
                nova-satellite.service. Only the first stop's code counts, so a SIGTERM
                after a Quit (mac_main.run stops with its terminate_code) leaves the Quit's code, which has
                the launcher end, rather than one which has it start the satellite again.
                A Quit's code wins over any earlier one too, so a Quit chosen just after the
                brain's restart still ends Nova.
        """
        if self._exit_code is None or code == QUIT_CODE:
            self._exit_code = code
        self._nudged.set()

    def quitting(self):
        """
        Says the stop which follows is the user's Quit: the menu's, or macOS ending the app (a
        log out, a shut down), which mac_main tells apart from a signal alone. Only then is a
        mute of the microphone by Nova ended as the satellite goes (see _end_mic_mute_as_quit),
        as nothing would turn it back on. Never read from the exit code: an update's or a
        deploy's stop on a Mac ends with QUIT_CODE too, and those keep the hour, as a restart does.
        The brain is told too, as the link is closed (see _clean_up).
        """
        self._quit = True

    def shutdown(self, *args):
        """
        Ctrl+C or systemd's stop: raises SystemExit in whatever the main loop was doing,
        and run() cleans up once that has unwound. A second signal while it's shutting
        down is ignored, so it can't cut the cleanup short.
        """
        if self._stopping:
            return
        self._stopping = True
        logger.info("Shutting down...")
        raise SystemExit(0)

    def _interrupted(self) -> bool:
        """Whether listening for the wake word has to stop - for a follow-up, or to stop altogether."""
        return self._listen_from is not None or self._exit_code is not None

    def _exit_if_asked(self):
        if self._exit_code is not None:
            raise SystemExit(self._exit_code)

    def _listen_forever(self):
        """
        Listens for the wake word - or, push-to-talk, waits for a press - and sends each
        follow-up the brain asks to hear. The one loop owns the microphone, so while a
        recording is being sent, the wake word can't start another.
        """
        while True:
            try:
                # First, as well as once listening returns, since listening which keeps
                # going wrong never returns - which is when the brain's Restart, from
                # Home Assistant, is needed most.
                self._exit_if_asked()
                if self.wake is None:
                    pressed = self._wait_for_presses()
                    self._exit_if_asked()
                    if pressed:
                        # From where the microphone has got to now, as there's no wake
                        # word a moment before it, and nothing is kept from before.
                        position = self.microphone.position
                        self._begin(position, position, pressed=True)
                    else:
                        self._send_follow_up()
                    continue
                heard = self.wake.listen_once(until=self._interrupted)
                self._exit_if_asked()
                if heard is not None and time.monotonic() < self._quiet_until:
                    # Most likely Nova's own voice, from another satellite's speakers.
                    logger.info("Heard the wake word while Nova speaks on another satellite, so it's ignored")
                    continue
                if heard is not None:
                    self._keep_clip(heard)
                    heard_at = self.wake.heard_at
                    # The recording starts a moment before the wake word was heard - see pre_roll.
                    self._begin(heard_at, max(0, heard_at - round(self.pre_roll * RATE)))
                else:
                    self._send_follow_up()
            # One thing going wrong mustn't stop the satellite for good - but it waits a
            # moment, in case it would only go wrong again straight away.
            except Exception as e:
                logger.error(f"Error: {e}", exc_info=True)
                time.sleep(1)

    def _wait_for_presses(self) -> bool:
        """
        What a push-to-talk satellite does in the wake word's place: waits until it's
        pressed, the brain asks to hear a follow-up, or the satellite is to stop. Tells
        the watchdog it's still working as it waits, which nothing else does while the
        microphone is closed.

        Returns:
            True for a press, which the caller starts a recording for - False when
            interrupted, as the wake word's listening returns None.
        """
        while True:
            watchdog.beat()
            with self._lock:
                interrupted = self._interrupted()
                pressed, self._press_pending = self._press_pending and not interrupted, False
            if interrupted or pressed:
                # A press which came as the brain asked to hear an answer is that answer
                # starting, which the follow-up is sent for - not a recording of its own.
                return pressed
            self._nudged.wait(PRESS_WAIT)
            # Before looking again, so a nudge during that look isn't lost.
            self._nudged.clear()

    def _pressed(self):
        """
        Acts on a press of the key, from the press listener's thread. While a recording is
        being sent it ends it, as the brain's saying the user has stopped does, and the
        recording loop tells the brain - except an open recording with a reply playing over
        it, which the press cuts in on instead (see _cut_in). Otherwise it hands the press
        to the main loop, which owns the microphone and starts the recording - see _begin.
        Mute makes no difference: a press is deliberate.
        """
        cutting_in = None
        with self._lock:
            recording = self._recording
            if recording is not None and not recording.is_set():
                if not (recording.open and self._replying(list(self._playing.values()))):
                    recording.pressed = True
                    # Before it is set, so the orb is thinking before the main loop sends the
                    # recording's end, and so before the brain can answer it.
                    self._orb_states.listening_ended(True)
                    recording.set()
                    # As _stop_listening does, so losing the brain now says it can't be reached.
                    self._turn_open = True
                    logger.info("Pressed: the recording ends")
                    return
                cutting_in = recording
            else:
                self._press_pending = True
        if cutting_in is not None:
            self._cut_in(cutting_in)
            return
        logger.info("Pressed: listening")
        self._nudged.set()

    @staticmethod
    def _replying(playing: List[_FromBrain]) -> bool:
        """Whether any of the brain's playbacks is a reply which hasn't finished - what a wake word or a press talks over."""
        return any(each.kind == "reply" and not each.playback.done for each in playing)

    def _cut_in(self, recording: _Recording):
        """
        A press over a reply while an open recording is being sent: stops the reply at once,
        as a press over one always does, tells the brain, unmutes Windows and plays the press's
        sound as any press does, and leaves the recording going - it
        is his next turn, and what he says now is its start. In a conversation a press over a
        reply cuts in, where otherwise it would end the recording.

        Args:
            recording: The open recording, which carries on.
        """
        # Held from stopping the reply until the brain has been told, as _begin does for a
        # wake, so the brain hears of the cut-in before the end of the reply it stopped.
        with self._waking:
            self.speaker.stop(["reply"])
            logger.info("Pressed over a reply: it's cut in on")
            self.link.send("cut_in", recording=recording.latest)
        # As any press does, before its sound: Windows muted by hand since the conversation began
        # is unmuted, so the sound and what Nova says next are heard.
        self._unmute_windows()
        # After the reply was stopped, which would have stopped this with it, as it's the
        # same kind of sound.
        self.speaker.play_file(os.path.join(self.sounds_folder, PRESS_SOUND), volume=self.state.volume("general"))

    def _unmute_windows(self):
        """
        Unmutes Windows as a press starts listening, so its sound and Nova's reply are
        heard - and its microphone, for this turn only, so Nova hears him and his answer to
        any question she asks (see _mute_mic_again). Before the sound and the recording, and
        never in their way: a failure is logged and the press goes on.
        """
        if self.system_volume is None:
            return
        try:
            if self.system_volume.unmute_if_muted():
                logger.info("The computer was muted, so it's unmuted for the press")
        except Exception as e:
            logger.warning(f"Couldn't check whether the computer is muted ({type(e).__name__})")
            if isinstance(e, TimeoutError):
                # Its thread is stuck, so the microphone would only wait as long again.
                return
        # Muted by Nova or by hand, it's the same: on for the turn, and muted again after. Only
        # ever set here, never cleared: a second press in the same turn finds it on, and the
        # turn's end still owes it the mute.
        with self._mic_lock:
            try:
                device, opened = self.system_volume.unmute_microphone_if_muted()
            except Exception as e:
                logger.warning(f"Couldn't check whether the computer's microphone is muted ({type(e).__name__})")
                return
            if opened:
                self._mic_held_open = True
                self._mic_opened = device
                self._keep_mic_held_open(True)
                changed = self._note_mic(False)
        if opened:
            logger.info("The computer's microphone was muted, so it's unmuted for this turn")
            if changed:
                self._tray_changed()

    def _mute_mic_again(self):
        """
        Mutes Windows' microphone again once a press's turn is over - when the brain lets
        announcements back (allow), after any question and its answer, or when the brain is
        lost or the satellite stops - if the press unmuted it, the hour of a mute by Nova
        carrying on as it was. Not if the hour ran out meanwhile, or the brain has since been
        told to mute or unmute it, which have each let it go. The microphone the press opened
        is the one muted, by its name, whichever is the default by now.
        """
        if self.system_volume is None:
            return
        with self._mic_lock:
            if not self._mic_held_open:
                return
            # Still held open while Windows is asked, so the tray's state, read without the
            # lock meanwhile, goes on saying muted; let go only once Windows has answered.
            try:
                self.system_volume.mute_microphone(True, device=self._mic_opened)
                muted = True
            except Exception as e:
                logger.warning(f"Couldn't mute the computer's microphone again after the recording ({type(e).__name__})")
                muted = False
                # It is on, and not by his hand: no longer counted as one Nova muted, so that
                # finding it on doesn't end the hour, and it is muted as a new one would be if
                # it's the default when next looked at.
                self._mic_devices = [device for device in self._mic_devices if device != self._mic_opened]
            self._mic_held_open = False
            self._keep_mic_held_open(False)
            # One which failed is left on, as last seen, and the tray is told it isn't muted.
            changed = self._note_mic(True if muted else self._mic_seen)
        if muted:
            logger.info("The computer's microphone is muted again, as it was before the press")
        if changed:
            self._tray_changed()

    def _keep_clip(self, score: float):
        """
        Hands the wake over to be kept, if that's switched on. A problem with a clip
        mustn't cost the wake itself, which would wait a second and hear nothing.

        Args:
            score: How sure the wake word detector was.
        """
        if self.clips is None or self.wake is None:
            return
        try:
            heard_at = self.wake.heard_at
            if self._muted_since(clip_start(heard_at)):
                logger.info("Wake clip not kept, muted")
                return
            self.clips.keep(heard_at, score)
        except Exception as e:
            logger.error(f"Couldn't keep a clip of a wake: {e}")

    def _making_sound(self) -> bool:
        """
        Whether the satellite is making a sound of its own, or just was - for the wake
        word, which then counts without the voice check. Called on the listening thread,
        so it never takes the satellite's lock, which is held while the brain is sent to
        and while an alarm starts ringing. The speaker's answer takes no lock, and the
        ringer's only one held for a moment.

        Returns:
            True while anything plays - an alarm, a reply, music, a chime, from the brain
            or from the copy - or did within OWN_SOUND_LINGERS, or the copy is ringing
            an alarm, as it is right through its ring.
        """
        return self.speaker.sounded_within(OWN_SOUND_LINGERS) or self.ringer.ringing

    def _muted_since(self, position: int) -> bool:
        """
        Whether any of the audio from a position on was heard muted, or may have been -
        muted now, or unmuted after it or too soon after it to be sure (see
        IN_FLIGHT_SECONDS). The second covers a mute and an unmute which both came and
        went since then, as long as _take_state notes the position first.

        Args:
            position: A microphone position.

        Returns:
            True if a clip from there would take in some of a mute, or might.
        """
        muted = self.wake.muted if self.wake is not None else self.state.muted
        return muted or position < self._unmuted_at

    def _begin(self, heard_at: int, start: int, pressed: bool = False):
        """
        Acts on the wake word, or a press, at once - stopping, pausing and dismissing, as
        Nova always has - then tells the brain, and sends it what the user says.

        Args:
            heard_at: The microphone position it was heard or pressed at.
            start: Where the recording starts, a moment earlier for the wake word - see
                pre_roll - and the same for a press.
            pressed: Whether it was a press, which also plays the satellite's own sound
                for it, and says so to the brain - and which, made just after the computer
                woke, waits for the brain first (see _wait_out_a_wake). One on a Mac which
                macOS isn't letting use the microphone does all of this but record and
                play that sound - see _send_nothing.
        """
        recording = None
        unheard = None
        if pressed:
            self._wait_out_a_wake()
            # Asked there and then, as he may have allowed it since the last look. Refused, the
            # press still does all a press does - a reply cut short, the music paused, what
            # rings quietened - but is told to the brain as one which can't be heard, and
            # nothing is recorded: macOS would only hand over silence.
            if self._look_at_mic_permission() == "refused":
                unheard = "mic_refused"
        # After that wait: the sleep it waited out isn't one this turn was lost to.
        began = time.monotonic()
        with self._waking:
            # Without waiting for the lock, which is held while the brain is sent to - up
            # to 2 seconds on a full socket, with the reply, what rings and the music
            # going on all that while. What the brain is playing is copied in one go, so
            # the link's thread starting or ending one meanwhile can't upset it.
            playing = list(self._playing.values())
            talked_over = self._replying(playing)
            self.speaker.stop(["reply"])
            self.speaker.silence("announcement")
            for each in playing:
                if each.kind == "music":
                    each.playback.paused = True
            with self._lock:
                self._start_timeline()
                self._turn_from = began
                dismissing = self.ringer.ringing
                if dismissing:
                    # While the brain is away, the wake word dismisses what rings, and that's all.
                    self.ringer.dismiss()
                    self._save_timeline(outcome="dismissed")
                else:
                    # Made before the brain hears of the wake, which it could answer with
                    # stop_listening straight away.
                    recording_id = f"wake-{next(self._wake_ids)}"
                    # In a conversation here it's a turn of it - begun over a reply, say - which the
                    # brain gives the conversation's longest turn, so it has no cap, or the cap would
                    # cut it off first. It isn't open, though: a second press ends it, and a reply
                    # starting over a press's is stopped, as at any other press.
                    recording = self._recording = _Recording(recording_id, uncapped=self._conversing)
                    recording.from_press = pressed
                    self._turn_open = False
                    # Any press which came while this was being set up is this one's, so
                    # it doesn't go on to end the recording just begun, or start another.
                    self._press_pending = False
                    # Saying how much of the recording is from before the wake word, so the
                    # brain knows without a setting of its own, which could differ. Saying
                    # it was a press only when it was, so a wake word's message is as it was.
                    fields = {"pressed": True} if pressed else {}
                    if unheard is not None:
                        fields["unheard"] = unheard
                    if not self.link.send("wake", talked_over=talked_over, pre_roll=heard_at - start,
                                          recording=recording_id, **fields):
                        recording = self._recording = None
        if dismissing:
            self.speaker.allow("announcement")
            return
        if pressed and recording is not None and unheard is None:
            # After the reply was stopped, which would have stopped this with it, as it's
            # the same kind of sound. Not when the brain can't be reached, which is told
            # the phrase and nothing else.
            self._unmute_windows()
            self.speaker.play_file(os.path.join(self.sounds_folder, PRESS_SOUND),
                                   volume=self.state.volume("general"))
        if recording is None:
            ended = "dropped"
        elif unheard is not None:
            ended = self._send_nothing(recording)
        else:
            ended = self._send_recording(start, heard_at - start, recording)
        # Only a recording which was under way: a press with no brain to begin with is told so.
        slept = ended == "dropped" and recording is not None and self.link.slept_since(began)
        with self._lock:
            # The brain asked to hear an answer while this was being sent, having
            # finished a question just as the wake word was said - and this recording,
            # which it has had, is what came next. Sent again as a follow-up, it was
            # ten seconds of nobody talking, with the wake word going unheard.
            self._listen_from = None
            if ended == "dropped":
                self._save_timeline(outcome="slept" if slept else "no_brain")
        if ended == "dropped":
            # No turn follows, nor perhaps a disconnect, if the brain went just as this began.
            self._mute_mic_again()
            self._tell_of_the_lost_turn(slept)

    def _wait_out_a_wake(self):
        """
        Holds a press made just after the computer woke until the brain is reached again, for
        up to PRESS_HOLDS seconds - opening the lid to ask something is the usual case, and the
        press got "can't reach" with the brain fine. Not one which only dismisses what rings,
        which needs no brain. Either way the link is hurried: left to itself it lets a moment
        go by after a sleep before it tries the brain.
        """
        link = self.link
        # Asked first, as asking is also what drops a connection the computer slept with,
        # if the link's own thread hasn't met the sleep yet.
        if not link.slept_since(time.monotonic() - WOKE_FOR) or link.connected:
            return
        # The link lets a moment go by after a sleep before it tries, for wakes nobody is at.
        link.hurry()
        with self._lock:
            if self.ringer.ringing:
                return
        logger.info("Pressed just after the computer woke, so the press waits for the brain")
        watchdog.beat()
        until = time.monotonic() + PRESS_HOLDS
        while not link.connected and time.monotonic() < until and self._exit_code is None:
            time.sleep(0.05)

    def _send_nothing(self, recording: _Recording) -> str:
        """
        Ends the recording of a press which can't be heard, as macOS isn't letting Nova have
        the microphone, before any of it is made: the brain, which was told as much with the
        press, is told it is over, and says why as its reply. No sound for the press, no orb
        listening and no microphone opened. The Mac is unmuted first if it is muted, as for any
        press, so that reply is heard - but not its microphone, which nothing is to use.

        Args:
            recording: The press's recording, as _begin made it.

        Returns:
            "unheard", as _send_recording says why one ended.
        """
        if self.system_volume is not None:
            try:
                if self.system_volume.unmute_if_muted():
                    logger.info("The computer was muted, so it's unmuted for the press")
            except Exception as e:
                logger.warning(f"Couldn't check whether the computer is muted ({type(e).__name__})")
        logger.info("Pressed, but macOS isn't letting Nova use the microphone, so nothing is recorded and Nova says so")
        with self._lock:
            if self._recording is recording:
                self._recording = None
            # The brain has all there is, and its answer is to come: losing it now says the phrase.
            self._turn_open = True
        self.link.send("audio_end", reason="cancelled")
        return "unheard"

    def _send_follow_up(self):
        """Sends the brain the user's answer to its question, from the moment it asked to hear it."""
        began = time.monotonic()
        with self._lock:
            start, self._listen_from = self._listen_from, None
            if start is None:
                return
            recording = self._recording = _Recording(self._listen_recording, open=self._listen_open)
            self._turn_open = False
            self._turn_from = began
        if self._send_recording(start, 0, recording) == "dropped":
            self._tell_of_the_lost_turn(self.link.slept_since(began))

    def _send_recording(self, start: int, pre_roll: int, stopped: _Recording) -> str:
        """
        Sends the brain what the microphone hears, until it says the user has stopped.

        Args:
            start: The microphone position to send from.
            pre_roll: How many samples from there were heard before the wake word,
                which go first, as a piece of their own - 0 for a follow-up.
            stopped: Set once the brain says the user has stopped.

        Returns:
            Why it ended: "stopped" by the brain, "pressed" by the key, at the "limit",
            "dropped" with the connection, or "silent" - the microphone gave nothing at all
            for NO_AUDIO_SECONDS, which is said and shown (see _mic_gave_nothing). An open or
            uncapped recording has no limit.
        """
        # Opened for the recording, push-to-talk, and closed again once it's over.
        self.microphone.hold()
        limit = round(self.longest_request * RATE)
        sizes = itertools.chain([pre_roll] if pre_roll else [], itertools.repeat(round(PIECE_SECONDS * RATE)))
        sent = 0
        try:
            self._orb_states.listening_started()
            if self.push_to_talk:
                # Nothing from before the microphone opened: what it still holds from
                # then is the last recording's.
                start = max(start, self.microphone.position)
            reader = self.microphone.listen(start=start)

            def given_up() -> bool:
                # Looked at while a read waits on a microphone which is giving nothing, where
                # the loop below never came round to look: Quit, Restart Nova and the brain's
                # restart, a second press, and the microphone having given nothing for too
                # long. Not the brain's own stop, which with audio arriving is seen within a
                # piece of it - and with none would only end this as if nothing were wrong.
                return (self._exit_code is not None or (stopped.is_set() and stopped.pressed)
                        or self.microphone.silent_for >= NO_AUDIO_SECONDS)

            for size in sizes:
                # An open or uncapped recording has no limit, which the brain may lift part way
                # through - see _listen - so it's looked at each time.
                uncapped = stopped.open or stopped.uncapped
                audio = reader.read(size if uncapped else min(size, limit - sent), until=given_up)
                self._exit_if_asked()
                if audio is None and not (stopped.is_set() and stopped.pressed):
                    if self.link.slept_since(self._turn_from):
                        # It gave nothing because the computer was asleep: a lid shut part way
                        # through, which is no fault and is said to nobody when it is opened.
                        logger.info("The computer slept part way through a recording, so it is given up")
                        return "dropped"
                    # The microphone gave nothing. A brain which hasn't stopped the recording
                    # itself - its own wait for audio is shorter - is told it is over.
                    if not stopped.is_set():
                        self.link.send("audio_end", reason="cancelled")
                    # One numbered here ("wake-3") is one he began, with a press or the wake
                    # word: the brain's own listens have its numbers, or none.
                    self._mic_gave_nothing(his=any(id.startswith("wake-") for id in stopped.ids))
                    return "silent"
                if audio is not None and self._mic_silent:
                    self._mic_gives_sound_again()
                if stopped.is_set():
                    if not stopped.pressed:
                        return "stopped"
                    # Told from here, with the pieces, so no piece reaches the brain after it.
                    self.link.send("audio_end", reason="pressed")
                    return "pressed"
                if not self.link.send("audio", audio.tobytes()):
                    # No fault if the computer slept through it, which the link has said.
                    slept = self.link.slept_since(self._turn_from)
                    logger.log(logging.INFO if slept else logging.WARNING,
                               "Lost the brain part way through a recording")
                    return "dropped"
                sent += len(audio)
                if sent >= limit and not uncapped:
                    with self._lock:
                        # Unless the brain said the user had stopped while this last
                        # piece was being sent - when it opened the turn itself, and
                        # may have ended it since, with nothing to say.
                        if not stopped.is_set():
                            self._turn_open = True
                            self._orb_states.listening_ended(True)
                    self.link.send("audio_end", reason="limit")
                    return "limit"
        except BaseException:
            # Given up on part way, as the satellite stops, so the brain isn't left
            # waiting for the rest.
            self.link.send("audio_end", reason="cancelled")
            raise
        finally:
            # A recording which ended as it should - the brain's stop, a second press or the
            # limit - was told to the orb where it was ended, so this changes nothing for
            # it. It ends one which was dropped or given up on, which leaves Nova nothing
            # to work on. First, so whatever fails below, the orb isn't left listening.
            self._orb_states.listening_ended(False)
            self.microphone.release()
            with self._lock:
                if self._recording is stopped:
                    self._recording = None

    def _mic_gave_nothing(self, his: bool):
        """
        A recording was given up because its microphone gave nothing at all: a warning in the
        log, the icon and its menu say so, the brain is told for its settings page, and Nova
        is asked to say it in its own voice (the brain's say) - which with the brain away
        nothing can, so then the icon and the log are all there is.

        Args:
            his: Whether he began the recording, with a press or the wake word, each of
                which is told. One the brain asked to hear is only told if the microphone
                wasn't already known to give nothing: a conversation listens again as soon
                as a turn ends, and would say it every few seconds for as long as it went on.
        """
        again, self._mic_silent = self._mic_silent, True
        if again and not his:
            return
        logger.warning(MIC_SILENT.format(seconds=NO_AUDIO_SECONDS))
        self._tray_changed()
        self._tell_brain_of_microphone()
        if not self.link.send("say", what="mic_silent"):
            logger.info("The brain can't be reached to say the microphone gave nothing")

    def _mic_gives_sound_again(self):
        """A recording has audio, after one which was given up for having none: nothing is wrong any more."""
        logger.info("The microphone is giving sound again")
        self._mic_silent = False
        self._tray_changed()
        self._tell_brain_of_microphone()

    def _say_cant_reach(self):
        """
        Says the brain can't be reached, in the brain's own recorded voice, and lets
        what rings by itself ring again - which the brain would have, had it answered.
        """
        # So how often it is said can be counted from the log.
        logger.info("Saying the brain can't be reached")
        self.phrase.play(self.speaker, self.state.volume("general"))
        self.speaker.allow("announcement")

    def _tell_of_the_lost_turn(self, slept: bool):
        """
        Ends a turn the brain was lost in: by saying it can't be reached - see _say_cant_reach
        - unless the computer slept through the turn. A lid shut while Nova was answering is
        opened hours later, perhaps somewhere else, and the phrase would be said aloud to a
        room which asked nothing: that turn ends without a word.

        Args:
            slept: Whether the computer has slept since the turn began.
        """
        if not slept:
            self._say_cant_reach()
            return
        logger.info("The computer slept part way through a turn, so nothing is said of losing the brain")
        # As after the phrase.
        self.speaker.allow("announcement")

    def _start_timeline(self):
        """Times a wake from now. Called with the lock held."""
        # One still waiting for its reply never got one - nothing was heard, most likely.
        self._save_timeline()
        self._timeline = Timeline()
        self._timeline.mark("wake")

    def _save_timeline(self, **notes):
        """
        Saves the last wake's timing, if it hasn't been already. Called with the lock held.

        Args:
            notes: Anything which explains the times, e.g. outcome="dismissed".
        """
        if self._timeline is not None:
            self._timeline.note(**notes)
            self._timeline.save(self.latency_file)
            self._timeline = None

    def _on_message(self, message: Dict, payload: bytes):
        """Does what the brain asks. Called on the link's own thread."""
        handler = self._handlers.get(message["type"])
        if handler is None:
            logger.warning(f"The brain sent '{message['type']}', which this satellite doesn't know")
            return
        handler(message, payload)

    def _listen(self, message: Dict, payload: bytes):
        recording = message.get("recording")
        recording = recording if isinstance(recording, str) else None
        # Asked for open only by a brain which knows conversations - and nothing else is
        # done differently: it stops nothing which is playing, and plays nothing.
        opened = message.get("open") is True
        # From the moment it's asked for - before the brain's listening sound - so an
        # answer started over the sound isn't lost.
        with self._lock:
            current = self._recording
            # An open listen while an open recording is still going is that recording
            # carrying on under a new number: it is the one being sent, from where it has
            # got to, so no second recording is started for it, which would send its
            # audio again. One for a recording the brain has already stopped, which the
            # main loop hasn't yet finished with, is a recording of its own: it starts
            # from here, and the stop doesn't reach it.
            carried = opened and current is not None and recording is not None and not current.is_set()
            if not carried:
                self._listen_from = self.microphone.position
                self._listen_recording = recording
                self._listen_open = opened
                self._nudged.set()
            # A recording being sent now is the answer, rather than one after it - see
            # _begin - so the brain may stop it as that, and it has no limit if the
            # brain asked for one which hasn't.
            if current is not None and recording is not None and (carried or not opened):
                current.ids.add(recording)
                current.latest = recording
                if opened:
                    current.open = True

    def _stop_listening(self, message: Dict, payload: bytes):
        # Only ever the recording being sent now. One which has already ended by itself,
        # at the limit, is over whatever the brain says - and a stop meant for it, which
        # crossed the next wake on its way, leaves that next one going. A brain which
        # doesn't say which recording means whichever is being sent.
        said = message.get("recording")
        said = said if isinstance(said, str) else None
        with self._lock:
            if self._recording is not None and (said is None or said in self._recording.ids):
                # Before it is set, and here rather than once the main loop sees it's
                # over: the brain's allow, for a turn with nothing to say, follows on this
                # thread within milliseconds, and the main loop can be a piece of audio
                # behind. Told after it, the orb would be left thinking.
                self._orb_states.listening_ended(True)
                self._recording.set()
                # Here rather than once the main loop sees it's stopped, which can be
                # after the brain's allow has arrived, when it has nothing to say.
                self._turn_open = True

    def _allow(self, message: Dict, payload: bytes):
        # Sent as the brain's turn ends, whatever came of it.
        with self._lock:
            # A wake with no reply is timed now, rather than at the next wake - unless its
            # recording is still going, when this is the end of the turn before, which
            # the brain ended just as the wake word was heard.
            if self._turn_open:
                self._save_timeline()
            self._turn_open = False
            # The end of the turn before, which came as a press began this one: its
            # recording still has the microphone, and this turn's own end mutes it.
            recording = self._recording
            stale = recording is not None and not recording.is_set()
        # A turn which said nothing is over, so the orb isn't left waiting for its words.
        self._orb_states.turn_ended()
        self.speaker.allow(message["kind"])
        # Not in a conversation, where the microphone stays on from turn to turn and is
        # muted again when the conversation ends - see _set_conversation.
        if not stale and not self._conversing:
            self._mute_mic_again()

    def _play_sound(self, message: Dict, payload: bytes):
        kind = message.get("kind", "reply")
        # Only ever one of the satellite's own sounds, whatever the name says.
        filename = os.path.join(self.sounds_folder, os.path.basename(message["name"]))
        playback = self.speaker.play_file(filename, volume=message.get("volume", 1.0), kind=kind,
                                          start=message.get("start") or 0.0, length=message.get("length"))
        if playback is None:
            # It can't be played, so the brain mustn't wait for it to finish.
            self.link.send("played", id=message["id"], stopped=False, position=0)
            return
        self._follow(message["id"], _FromBrain(playback, kind))
        self._stop_if_listening(playback, kind)

    def _play_stream(self, message: Dict, payload: bytes):
        kind = message.get("kind", "reply")
        waiting = queue.Queue()
        playback = self.speaker.play_stream(_pieces(waiting), sample_rate=message.get("rate"),
                                            volume=message.get("volume", 1.0), kind=kind,
                                            paused=bool(message.get("paused", False)))
        self._follow(message["id"], _FromBrain(playback, kind, message.get("channels", 1), waiting))
        self._stop_if_listening(playback, kind)

    def _stop_if_listening(self, playback: Playback, kind: str):
        """
        Stops a reply which starts while a press's recording is open - pressed while the
        brain was still working on the last request, say. It would play into the open
        microphone, which has no echo cancelling here, and come back as the user's next
        request. So it goes as one a press over it would have, and the brain is told it was
        stopped. Only a press's recording: the brain's own listen, for the answer to a
        question, keeps the chime it plays. So does an open recording, which a
        conversation plays its replies over, with the echo cancelled. The Pi cancels its
        own echo, so its replies play as they always have.

        Args:
            playback: The reply, just started.
            kind: What the brain says it is.
        """
        if not self.push_to_talk or kind != "reply":
            return
        # _waking too, so a press still setting its recording up is waited for rather than
        # missed - in the same order _begin takes them.
        with self._waking, self._lock:
            recording = self._recording
            # Not an open one, which a conversation's replies are meant to play over: the
            # brain made it so after the press, and a press over the reply cuts in on it.
            listening = (recording is not None and recording.from_press and not recording.open
                         and not recording.is_set())
        if listening:
            logger.info("A reply came while listening after a press, so it isn't played")
            playback.stop()

    def _stream_audio(self, message: Dict, payload: bytes):
        with self._lock:
            playing = self._playing.get(message.get("id"))
            # One the satellite has stopped, which the brain hasn't heard about yet.
            if playing is None or playing.pieces is None or playing.playback.done:
                return
        audio = np.frombuffer(payload, np.int16).astype(np.float32) / 32768
        if playing.channels > 1:
            audio = audio.reshape(-1, playing.channels)
        playing.pieces.put(audio)

    def _stream_end(self, message: Dict, payload: bytes):
        with self._lock:
            playing = self._playing.get(message.get("id"))
        if playing is not None:
            playing.let_go()

    def _set_playback(self, message: Dict, payload: bytes):
        with self._lock:
            playing = self._playing.get(message.get("id"))
        # The satellite owns what plays, so one which has already ended stays ended.
        if playing is None:
            return
        if "paused" in message:
            playing.playback.paused = bool(message["paused"])
        if "volume" in message:
            volume = max(0.0, min(1.0, float(message["volume"])))
            fade = message.get("fade")
            # A fade which makes no sense, or from an older brain none at all, is a jump -
            # as it always was.
            if isinstance(fade, (int, float)) and not isinstance(fade, bool) and math.isfinite(fade):
                playing.playback.fade_to(volume, fade)
            else:
                playing.playback.volume = volume

    def _stop(self, message: Dict, payload: bytes):
        # One of the brain's playbacks by its id - a volume beep, say, without the reply
        # playing alongside it - or whole kinds of sound.
        if "id" not in message:
            self.speaker.stop(message.get("kinds"))
            return
        with self._lock:
            playing = self._playing.get(message["id"])
        # One which has already ended has been reported, or is about to be.
        if playing is not None:
            playing.playback.stop()

    def _take_state(self, message: Dict, payload: bytes):
        self.state.update(message)
        longest = message.get("longest_request")
        # Anything else is left alone, so an old or confused brain can't make a
        # recording of no length or one which never ends: "15" as text, True, NaN, 0,
        # or 1e-9, which is no audio at all. The brain's own setting is at least 5.
        if isinstance(longest, (int, float)) and not isinstance(longest, bool) and 1 <= longest < math.inf:
            self.longest_request = min(longest, MOST_SECONDS)
        elif longest is not None and ascii(longest) != self._refused_longest:
            # Once for each such value, as the brain sends it with every state - kept as
            # text, as NaN is never equal to itself. One missing is from an old brain.
            self._refused_longest = ascii(longest)
            logger.warning(f"The brain's longest_request makes no sense, so a recording still lasts up to "
                           f"{self.longest_request:g} seconds: {ascii(longest)[:80]}")
        # The orb's settings come with the state of a push-to-talk satellite, as the longest
        # request does - and one the orb can't take is left, the same way.
        if self.orb is not None:
            self._take_orb_setting(message.get("screen_orb"))
        # The app's settings come with the state of a push-to-talk satellite too, each taken
        # or refused on its own.
        self._take_app(message.get("app"))
        # A push-to-talk satellite has no wake word to tune, to check a voice for or to
        # note an unmute for: only the mute, which the state copy has just taken.
        if self.wake is None:
            return
        confidence = message.get("wake_confidence")
        # Held to the same care, as the Pi has nobody at the keyboard to notice. Only 0.05
        # to 0.99 is taken: near 0 the wake word fires on any noise, and at 1 it all but
        # never fires - a score of exactly 1.00 came in 2 of about 500 wakes here. Text
        # such as "0.75", True or NaN is left alone too.
        if (isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
                and 0.05 <= confidence <= 0.99 and confidence != self.wake.sensitivity):
            # A plain assignment is enough: the listening thread only reads it, one
            # score at a time, and a change taking effect on the next one is fine.
            self.wake.sensitivity = confidence
            logger.info(f"Listening for the wake word at {confidence} now")
        # The usual sensitivity, sent beside the one in force so a wake which only the raised
        # one dropped can be logged - see WakeWordDetector. Held to the same range, and not
        # kept from one state to the next: an older brain sends none, and then nothing can be
        # said of what was dropped.
        usual = message.get("usual_wake_confidence")
        self.wake.usual_sensitivity = (usual if isinstance(usual, (int, float)) and not isinstance(usual, bool)
                                       and 0.05 <= usual <= 0.99 else None)
        # From the copy, which has just taken the message's, if it made sense.
        self._check_voice_at(self.state.voice_check)
        # Before the unmute takes effect, so no wake or clip can ever see it unmuted with
        # this not yet noted. The brain sends this with every state, so only a real change counts.
        if self.wake.muted and not self.state.muted:
            self._unmuted_at = self.microphone.position + round(IN_FLIGHT_SECONDS * RATE)
        self.wake.set_muted(self.state.muted)

    def _take_orb_setting(self, setting):
        """
        Passes the orb the settings the brain sent for it, if they make sense.

        Args:
            setting: The state's screen_orb, which should be {"on": a bool, "place": one of
                PLACES, "size": one of SIZES}. None when the brain doesn't send it, which
                is nothing to say. Anything else is left alone and logged, once for each
                such value, as the brain repeats it with every state.
        """
        if setting is None:
            return
        if (isinstance(setting, dict) and isinstance(setting.get("on"), bool)
                and isinstance(setting.get("place"), str) and setting["place"] in PLACES
                and isinstance(setting.get("size"), str) and setting["size"] in SIZES):
            self.orb.configure(setting["on"], setting["place"], setting["size"])
        elif ascii(setting) != self._refused_orb:
            self._refused_orb = ascii(setting)
            logger.warning(f"The brain's screen_orb makes no sense, so the orb stays as it was: "
                           f"{ascii(setting)[:80]}")

    def _show_orb(self, state: str):
        """Has the orb show a state, which OrbStates works out. Never waits - see ScreenOrb."""
        orb = self.orb
        if orb is not None:
            orb.show(state)

    def _take_app(self, app):
        """
        Takes the settings the brain sent for the app: the shortcut which makes Nova listen,
        the settings page's address, how long a mute of the microphone lasts and whether the
        music plays in Feishin. Each is checked on its own, so one which makes no sense leaves
        that one as it was and the others are still taken.

        Args:
            app: The state's app, {"shortcut": text, "page": text, "mic_mute_minutes": a whole
                number above 0, "feishin": true or false}. None, or a field left out, when the brain
                doesn't send it, which is nothing to say - but feishin left out is Nova's own player;
                "" for the shortcut means none, and for the page none too.
                Anything else is left alone and logged, once for each such value, as the brain
                repeats it with every state.
        """
        if app is None:
            return
        if not isinstance(app, dict):
            self._refuse_app("app", app, "the app's settings stay as they were")
            return
        changed = False
        text = app.get("shortcut")
        if text is not None:
            try:
                new = shortcut.read(text)
            except shortcut.ShortcutError as e:
                self._refuse_app("shortcut", text, f"the shortcut stays as it was ({e})")
            else:
                self._refused_app.pop("shortcut", None)
                changed = new != self._shortcut or changed
                self._shortcut = new
                # Given again whatever it is, so one which was taken is tried again - the tray
                # keeps one it has registered, and says whether it is taken.
                if self.tray is not None:
                    self.tray.set_shortcut(new)
        page = app.get("page")
        if isinstance(page, str) and not page.strip():
            # No page: the brain has no address for it.
            self._refused_app.pop("page", None)
            changed = self._page is not None or changed
            self._page = None
        elif page is not None:
            # The same rule as for a page the brain asks to have opened (see _computer).
            checked = safe_url(page.strip()) if isinstance(page, str) else None
            if checked is None:
                self._refuse_app("page", page, "the settings page stays as it was")
            else:
                self._refused_app.pop("page", None)
                changed = checked != self._page or changed
                self._page = checked
        minutes = app.get("mic_mute_minutes")
        if minutes is not None:
            if _whole(minutes) and minutes > 0:
                self._refused_app.pop("mic_mute_minutes", None)
                self._mic_minutes = minutes
            else:
                self._refuse_app("mic_mute_minutes", minutes, "a mute of the microphone lasts as long as it did")
        home = app.get("home_network")
        # Only the Mac goes out of the house; the PC never says where it is.
        if home is not None and self.machine == "mac":
            try:
                networks = whereabouts.parse(home) if isinstance(home, str) else None
            except ValueError:
                networks = None
            if networks is None:
                self._refuse_app("home_network", home, "the home network stays as it was")
            else:
                self._refused_app.pop("home_network", None)
                if networks != self._home_networks:
                    self._home_networks = networks
                    self._whereabouts_wanted.set()
        feishin = app.get("feishin", False)
        # Left out is Nova's own player, as it is from a brain from before Feishin.
        if isinstance(feishin, bool):
            self._refused_app.pop("feishin", None)
            changed = self._play_in_feishin(feishin) or changed
        else:
            self._refuse_app("feishin", feishin, "the music plays where it did")
        if changed:
            self._tray_changed()

    def _refuse_app(self, field: str, value, consequence: str):
        """Logs a setting of the app which made no sense, once for each such value of each field."""
        if ascii(value) != self._refused_app.get(field):
            self._refused_app[field] = ascii(value)
            logger.warning(f"The brain's app {field} makes no sense, so {consequence}: {ascii(value)[:80]}")

    def _play_in_feishin(self, on: bool) -> bool:
        """
        Starts or stops the link to Feishin, as the brain says where this satellite's music plays.
        Set to Feishin, what Nova showed of its own music is cleared, as Feishin shows its own.
        Never waits on Feishin: a remote stopped is let go on a thread of its own, as this is the
        link's reader.

        Args:
            on: Whether the music plays in Feishin. True is let go where there's no remote's
                password, so this satellite never said it can.

        Returns:
            Whether it changed - and so what the tray's menu offers.
        """
        if on and self._feishin_login is None:
            return False
        with self._feishin_lock:
            if on == (self._feishin is not None):
                return False
            if on:
                user, password, port = self._feishin_login

                def said(state: Optional[Dict]):
                    # With this remote, so one stopped can't speak for the next.
                    self._tell_feishin_state(remote, state)

                remote = FeishinRemote(user, password, port, open_app=self._open_feishin, on_state=said)
                self._feishin = remote
                self._feishin_said = None
            else:
                remote, self._feishin, self._feishin_said = self._feishin, None, None
                # Nothing of Feishin's is the satellite's music now.
                if self.link is not None:
                    self.link.send("feishin_state", state=None)
        if on:
            logger.info("Playing music in Feishin now")
            remote.start()
            # Cover and all, so none of it is shown again when the music is Nova's once more. The media
            # keys let go too, so a Mac sends them to Feishin rather than to Nova, which would drop them.
            if self.media is not None:
                self.media.show("stopped", "", "", "", cover=None)
                self.media.release_keys()
        else:
            logger.info("Playing music in Nova now")
            if self.media is not None:
                self.media.take_keys()
            threading.Thread(target=remote.stop, daemon=True, name="feishin-stop").start()
        return True

    def _tell_feishin_state(self, remote: FeishinRemote, state: Optional[Dict]):
        """
        Tells the brain what Feishin is doing, as the remote says it, on the remote's own thread -
        unless the remote has been stopped since.
        """
        with self._feishin_lock:
            if self._feishin is not remote:
                return
            # Exactly this message, as the remote trims the queue and the names until it fits a line. One
            # which still doesn't (a song id that long) is never sent: the brain would take it for a broken
            # link, and it would be sent again as the satellite connects, and again.
            if len(json.dumps({"type": "feishin_state", "state": state})) + 1 > protocol.MAX_LINE:
                if not self._feishin_too_long:
                    logger.warning("What Feishin is doing is too long to tell the brain, so it wasn't told")
                self._feishin_too_long = True
                return
            self._feishin_too_long = False
            self._feishin_said = state
            if self.link is not None:
                self.link.send("feishin_state", state=state)

    def _open_feishin(self) -> bool:
        """
        Opens Feishin, as anything on this computer's list of apps is opened, for the remote when
        it's needed and not there. Found by its name, so wherever it's installed.

        Returns:
            Whether it was found and asked to open.
        """
        if not self.opens:
            return False
        with self._apps_lock:
            app = next((each for each in self._apps.values() if str(each.get("name", "")).casefold() == "feishin"),
                       None)
        if app is None:
            logger.warning("Feishin isn't in this computer's list of apps, so it can't be opened")
            return False
        logger.info("Opening Feishin")
        # Not brought to the front: it's opened for its music, not to be looked at.
        answer, _ = self._open(app["target"], "Opening Feishin.", browser=False)
        return "said" in answer

    def _tray_changed(self):
        """
        Tells the tray something it shows may have changed. Never waits - see Tray - but the tray
        may call back into the satellite, so it's called with neither _lock nor _mic_lock held.
        """
        tray = self.tray
        if tray is not None:
            tray.changed()

    def _app_state(self, opening: bool = False) -> AppState:
        """
        Gives what the tray shows, from whichever thread it asks on - the tray's own.

        Args:
            opening: Whether the menu is about to be drawn, so the computer's microphone is
                looked at there and then rather than taken from the last look (the watch, or a
                change made here).

        Returns:
            Whether the brain is connected, whether the microphone is muted - None when it
            can't be told, or there's no computer's volume to ask - whether music plays, the
            shortcut as shown (None for none, or while another program has it), whether
            there's a page which can be opened, whether Nova starts at logon (which on a Mac
            macOS can stop), and whether there are media controls - whether it's the Mac's
            menu, which words and shows its shortcut as macOS does - and the one thing wrong,
            if anything is.
        """
        shortcut_now = self._shortcut
        mac = _on_mac()
        background = self._background
        link = self.link
        connected = link is not None and link.connected
        # Why not, as far as the link knows - which is nothing until a try has failed.
        no_brain = None if connected else (link.failure if link is not None else None) or "not_connected"
        if no_brain == "no_answer" and self._away:
            # From away the brain is reached through Tailscale alone, so that is where to look.
            no_brain = "no_answer_away"
        return AppState(
            connected=connected,
            mic_muted=self._mic_for_the_tray(opening),
            playing=self._music_playing,
            shortcut=None if shortcut_now is None or self._shortcut_taken else shortcut.shown(shortcut_now, mac=mac),
            # Only where a page can be opened: without the computer's parts Settings could only fail.
            page=self._page is not None and self.opens,
            # His own choice - and, on a Mac, that macOS hasn't been told not to run what starts it.
            at_logon=not os.path.exists(NO_LOGON_MARK) and background.get(LOGON_AGENT) not in ("off", "missing"),
            # Feishin has the keys while it plays the music, so the menu has none of its own.
            music=self.media is not None and self._feishin is None,
            # So the menu says "Start at login", and shows the shortcut as macOS does.
            mac=mac,
            # Everything which is wrong, for the one which wins to be shown - see app_menu.REASONS.
            reason=first_reason(["mic_live" if self._mic_live_said() else None, no_brain, self._mic_problem(),
                                 "background_off" if "off" in background.values() else None,
                                 "no_page" if self._page is None else None, "away" if self._away else None]),
        )

    def _mic_problem(self) -> Optional[str]:
        """
        What is wrong with the microphone, as the icon, its menu and the settings page say it -
        one of protocol.MIC_PROBLEMS, which are app_menu.REASONS' kinds too - or None.
        """
        if self._mic_permission == "refused":
            return "mic_refused"
        return "mic_silent" if self._mic_silent else None

    def _look_at_mic_permission(self) -> Optional[str]:
        """
        Asks macOS how it stands on Nova using the microphone, on a Mac - from the main loop at
        a press, the thread which looks every ALLOWED_EVERY seconds, and macOS's own once he
        has answered its prompt. A change is shown on the icon and told to the brain, and one
        to or from a refusal is logged.

        Returns:
            "allowed", "refused", "unasked", or None anywhere but a Mac or where it can't be
            asked - see microphone.mac_permission. A look which fails after one which didn't
            changes nothing, and gives what macOS last said.
        """
        if not _on_mac():
            return None
        permission = mac_permission()
        if permission is None:
            return self._mic_permission
        with self._allowed_lock:
            was, self._mic_permission = self._mic_permission, permission
        if permission != was:
            if permission == "refused":
                logger.warning(MIC_REFUSED)
            elif was == "refused":
                logger.info("macOS is letting Nova use the microphone again")
            self._tray_changed()
            self._tell_brain_of_microphone()
        return permission

    def _ask_for_the_microphone(self):
        """
        Has macOS ask him whether Nova may use the microphone, if it never has. Its answer comes
        on a thread of macOS's own, which looks again, so the icon and the brain follow it.
        """
        if self._mic_permission != "unasked":
            return

        def answered(allowed: bool):
            try:
                logger.info(f"Nova was {'allowed' if allowed else 'refused'} the microphone when macOS asked")
                self._look_at_mic_permission()
            except Exception:
                # Never into macOS's own thread.
                logger.exception("Couldn't take macOS's answer about the microphone")

        if ask_mac_permission(answered):
            logger.info("macOS has never asked whether Nova may use the microphone, so it asks now")

    def _watch_what_mac_allows(self):
        """
        Looks at what macOS must allow Nova - the microphone (see _look_at_mic_permission) and
        running in the background - as it starts and every ALLOWED_EVERY seconds, until
        stopped. Its first look at the background is the first there is: nothing waits on
        this thread, so a call into macOS which never came back would cost the menu's tick and
        its line, and nothing else.
        """
        while True:
            self._look_at_mic_permission()
            if self._note_background():
                self._tray_changed()
            if self._finished.wait(ALLOWED_EVERY):
                return

    def _note_background(self) -> bool:
        """
        Asks macOS how it stands on running each of Nova's LaunchAgents in the background, and
        notes it for the menu: switched off under Login Items, launchd starts none of them, so
        "Start at login" was ticked with nothing starting, and no update reached the Mac. Each
        found switched off, or not found at all, is logged as it becomes so, and so is none
        being off any more. A look which fails after one which answered changes nothing.

        Returns:
            Whether anything changed, for the caller to tell the tray.
        """
        was = self._background
        standing = {}
        for label in NOVA_AGENTS:
            now = agent_standing(label)
            standing[label] = now if now is not None else was.get(label)
        if standing == was:
            return False
        self._background = standing
        for label, now in standing.items():
            if now == was.get(label):
                continue
            if now == "off":
                logger.warning(f"macOS isn't letting Nova run in the background: {label} ({AGENT_DOES[label]}) is "
                               f"switched off under System Settings, General, Login Items")
            elif now == "missing":
                logger.warning(f"macOS can't find Nova's LaunchAgent {label} ({AGENT_DOES[label]}): Nova needs "
                               f"installing again")
        if "off" in was.values() and "off" not in standing.values():
            logger.info("macOS is letting all of Nova run in the background again")
        return True

    def _tell_brain_of_microphone(self, connecting: bool = False):
        """
        Tells the brain what is wrong with this satellite's microphone, or that nothing is any
        more, for its settings page - whenever that isn't what it was last told on this
        connection. From whichever thread found the change, and the link's as it connects.

        Args:
            connecting: Whether a connection has just been made, whose brain has been told
                nothing yet and takes that for nothing wrong - so it is told only if something is.
        """
        link = self.link
        if link is None:
            return
        with self._allowed_lock:
            if connecting:
                self._mic_problem_told = None
            problem = self._mic_problem()
            # Not noted as told unless it was sent, so the next look, or connection, tries again.
            if problem != self._mic_problem_told and link.send("microphone", problem=problem):
                self._mic_problem_told = problem

    def _open_pane(self, pane: str):
        """Opens the pane of System Settings where something Nova needs is allowed - one of mac_power.PANES - from the menu's line."""
        logger.info(f"Opening System Settings, where Nova is allowed the {pane.replace('_', ' ')}")
        try:
            mac_power.open_pane(pane)
        except Exception as e:
            logger.warning(f"Couldn't open System Settings ({type(e).__name__})")

    def _mic_for_the_tray(self, opening: bool) -> Optional[bool]:
        """Whether the tray shows the microphone as muted (see _mic_shown), looking first if the menu is opening."""
        if self.system_volume is None:
            return None
        # On a Mac the menu opens on the main thread, which a look (osascript) would hold for
        # as long as it takes: the microphone watch's last look is used instead.
        if not opening or _on_mac():
            # Without _mic_lock, which is held across Windows calls that can take seconds if
            # its thread is stuck, and the tray's thread must stay free for a press or a click.
            # Two plain reads: a pair caught half way through a change is put right by the
            # tray_changed which _note_mic's caller makes once it lets the lock go.
            return self._mic_shown()
        # Only as the menu opens does the tray wait for Windows, as it means to.
        with self._mic_lock:
            changed = self._note_mic(self._look_at_microphone())
            shown = self._mic_shown()
        if changed:
            self._tray_changed()
        return shown

    def _mic_live_said(self) -> bool:
        """
        Whether a microphone he asked to have muted is live and can't be muted, and he has been
        told so - which the icon and its menu then say for as long as it is. The tray's state
        calls this without _mic_lock, as it does _mic_shown.
        """
        said = self._mic_said_live
        return any(name in said for name in self._mic_live)

    def _mic_shown(self) -> Optional[bool]:
        """
        Whether the tray shows Windows' microphone as muted: when it is, or a press is holding
        it open, as it's muted again when the turn ends. None if it can't be told. The tray's
        state calls this without _mic_lock; anything which changes the answer holds it.
        """
        return True if self._mic_held_open else self._mic_seen

    def _note_mic(self, muted: Optional[bool]) -> bool:
        """
        Notes what Windows' microphone is now, as looked at or as it was just left.

        Args:
            muted: Whether it's muted, or None if it couldn't be looked at. Call with _mic_lock held.

        Returns:
            Whether that changes what the tray shows from what it was last told, so the
            caller tells it once the lock is let go.
        """
        self._mic_seen = muted
        shown = (self._mic_shown(), self._mic_live_said())
        changed = shown != self._mic_told
        self._mic_told = shown
        return changed

    def _look_at_microphone(self) -> Optional[bool]:
        """
        Looks at whether Windows' microphone is muted. Call with _mic_lock held.

        Returns:
            Whether it is, or None if it couldn't be looked at - logged once, however often.
        """
        try:
            return bool(self.system_volume.microphone_muted())
        except Exception as e:
            self._mic_look_failed_once(e)
            return None

    def _mic_look_failed_once(self, error: Exception):
        """Logs that the computer's microphone couldn't be looked at, the first time only."""
        if not self._mic_look_failed:
            logger.warning(f"Couldn't look at whether the computer's microphone is muted ({type(error).__name__})")
            self._mic_look_failed = True

    def _watch_mic(self):
        """
        Looks at Windows' microphone each MIC_WATCH seconds, so a mute by hand reaches the tray,
        until stopped - each MIC_LOOK_EVERY seconds instead while looking fails.
        """
        wait = MIC_WATCH
        while not self._finished.wait(wait):
            with self._mic_lock:
                muted = self._look_at_microphone()
                self._note_mic(muted)
                if muted is not True and self._mic_until is not None and not self._mic_held_open:
                    # Not muted during Nova's mute: turned back on by hand, or a microphone
                    # which has just become the default, perhaps one with no mute to look at.
                    # The hour's thread looks now, not at its next slice.
                    self._mic_changed.set()
            # After a look which failed - Windows' volume thread may be stuck - the next is
            # MIC_LOOK_EVERY away, until one succeeds, so the lock isn't held most of the time.
            wait = MIC_WATCH if muted is not None else MIC_LOOK_EVERY
            # Told on every look, not only on a change: the tray skips a look it already shows,
            # and so a change it missed - read half way through one - is put right within
            # MIC_WATCH. Only once the lock is let go: the tray never waits, but it may call back.
            self._tray_changed()

    def _shortcut_is_taken(self, taken: bool):
        """
        The tray says whether another program has the shortcut, on its own thread, each time it
        tries it. A change is passed to the brain, which shows it on the settings page.
        """
        taken = bool(taken)
        if taken == self._shortcut_taken:
            return
        self._shortcut_taken = taken
        logger.info("Another program has the shortcut, so Nova's isn't set" if taken else "Nova has its shortcut")
        self._tray_changed()
        self._tell_brain_shortcut_taken()

    def _tell_brain_shortcut_taken(self):
        """
        Tells the brain whether the shortcut is taken, if it can be reached; also done as each
        connection is made. From the tray's thread and the link's, so the read and the send are
        made together under _taken_lock: one which read the old value can't arrive after the new.
        """
        link = self.link
        if link is not None:
            with self._taken_lock:
                link.send("shortcut_taken", taken=self._shortcut_taken)

    def _menu_chosen(self, choice: str):
        """
        Does what an item of the tray's menu says, on the tray's own thread - so it never raises
        into it, and never waits long. A choice Nova doesn't know is logged and left.

        Args:
            choice: The item's id, from voice_assistant.app_menu.
        """
        # Made as it's chosen, so each method is looked up then.
        actions = {
            "listen": self._pressed,
            "play_pause": self._menu_play_pause,
            "next": lambda: self._media_pressed("next"),
            "mute": self._menu_mute,
            "settings": self._open_page,
            # The lines saying macOS won't let Nova have the microphone, or run in the
            # background - see app_menu.OPENS.
            "microphone_pane": lambda: self._open_pane("microphone"),
            "login_items_pane": lambda: self._open_pane("login_items"),
            "at_logon": self._menu_at_logon,
            "restart": lambda: self._leave(RESTART_CODE, "Restarting, as the user chose in the menu"),
            "quit": lambda: self._leave(QUIT_CODE, "Quitting, as the user chose in the menu"),
        }
        action = actions.get(choice) if isinstance(choice, str) else None
        if action is None:
            logger.debug(f"The tray's menu gave a choice Nova doesn't know: {ascii(choice)[:40]}")
            return
        logger.debug(f"Menu item chosen: {choice}")
        try:
            action()
        except Exception:
            logger.exception(f"Menu item {choice} failed")

    def _menu_play_pause(self):
        """Pauses the music when it's playing, and plays it otherwise - also when the brain never said."""
        self._media_pressed("pause" if self._music_playing is True else "play")

    def _menu_mute(self):
        """
        Mutes Windows' microphone for the minutes the brain gave if it's on, and turns it on if it's
        muted, with the sound for it - as by voice, but the brain isn't asked, so it works with the
        brain away. Does nothing when the microphone can't be told or reached.
        """
        muted = self._app_state(True).mic_muted
        if muted is None:
            logger.info("The microphone can't be reached, so the menu's mute does nothing")
            return
        # With nothing held: this takes _mic_lock, and the speaker is used after it lets go.
        answer = self._mute_microphone({"mute": not muted, "minutes": self._mic_minutes})
        if "muted" not in answer:
            logger.info("The computer's microphone couldn't be changed from the menu, so no sound is played")
            return
        sound = MIC_OFF_SOUND if answer["muted"] else MIC_ON_SOUND
        self.speaker.play_file(os.path.join(self.sounds_folder, sound), volume=self.state.volume("general"))

    def _menu_at_logon(self):
        """
        Has Nova start when he signs in if it doesn't, and not if it does: the mark is the file
        which says not. On a Mac where macOS has what starts Nova switched off, the line shows
        no tick whatever the mark says, and choosing it can only mean "start it": the mark goes,
        and Login Items is opened, as that switch is his alone to turn.
        """
        if self._background.get(LOGON_AGENT) == "off":
            try:
                os.remove(NO_LOGON_MARK)
            except FileNotFoundError:
                pass
            except OSError as e:
                logger.warning(f"Couldn't change whether Nova starts at sign-in ({type(e).__name__})")
            logger.info("Nova is to start at sign-in, but macOS has that switched off, so Login Items is opened")
            self._open_pane("login_items")
            self._tray_changed()
            return
        try:
            if os.path.exists(NO_LOGON_MARK):
                os.remove(NO_LOGON_MARK)
                logger.info("Nova will start when the user signs in")
            else:
                with open(NO_LOGON_MARK, "w"):
                    pass
                logger.info("Nova won't start when the user signs in")
        except OSError as e:
            logger.warning(f"Couldn't change whether Nova starts at sign-in ({type(e).__name__})")
        self._tray_changed()

    def _leave(self, code: int, why: str, chosen: bool = True):
        """
        Ends the app with this exit code, as Quit and Restart do. The icon goes at once - closing
        the tray from its own thread doesn't wait for itself - while the rest is closed down
        by the main loop's clean up, which closes it again, harmlessly.

        Args:
            code: The exit code: QUIT_CODE or RESTART_CODE, which the launcher acts on.
            why: What's logged, as it goes.
            chosen: Whether he chose it in the menu, when QUIT_CODE is his Quit (see quitting).
        """
        logger.info(why)
        try:
            if self.tray is not None:
                self.tray.close()
        finally:
            if code == QUIT_CODE and chosen:
                self.quitting()
            self.stop(code)

    def _end_as_asked(self):
        """
        Ends the app, and its launcher, for an update's or a deploy's stop on a PC, which asks
        over the press port with this run's key a few seconds before it ends Nova by force (see
        stop_nova.ps1): so the icon leaves the tray now, where a process ended by force leaves
        it, dead, until the pointer passes over it. On the press listener's thread, so the icon
        goes even if the main loop is stuck. Not his Quit: a mute of the microphone by Nova is
        kept, as for a restart, and the next Nova carries it on.
        """
        self._leave(QUIT_CODE, "Ending, as an update or a deploy asked", chosen=False)

    def _end_for_removal(self):
        """
        Ends the app, and its launcher, for Nova's removal from a PC, which asks over the press
        port as an update's stop does but says Nova isn't coming back (see uninstall.ps1). So
        it is his Quit in all but the menu: a mute of the microphone by Nova is ended as it
        goes, as once Nova has been removed nothing would turn it back on.
        """
        self._leave(QUIT_CODE, "Quitting, as Nova's removal from this computer asked")

    def _open_page(self):
        """
        Opens the settings page at its satellites, from the menu or a second launch of the app.
        Nothing without an address, or where Nova can't open pages - so a second launch's ask
        is still answered.
        """
        page = self._page
        # Said where he'd look, as the launcher's log says it asked whatever happened here.
        if page is None:
            logger.warning("Asked to open the settings page, but the brain has no address for it yet - open the "
                           "page once at the brain's Tailscale address, or set it under Everything else there")
            return
        if not self.opens:
            logger.warning("Asked to open the settings page, but Nova can't open pages here")
            return
        # Any fragment the address has is replaced, so there's one, and no slash is added.
        self._open_in_browser(page.partition("#")[0] + "#satellites")

    def _open_in_browser(self, url: str):
        """Opens a web address, which safe_url has passed, as the brain's request to open a page does, then brings it to the front."""
        logger.info(f"Opening a page on {url_host(url)}")
        _, then = self._open(url, "", browser=True)
        if then is not None:
            # Which can take seconds, and the tray's and the listener's threads must stay free.
            threading.Thread(target=then, daemon=True, name="front").start()

    def _check_voice_at(self, sureness: Optional[float]):
        """
        Has the wake word count only when the voice check is this sure it's the user's voice.

        Args:
            sureness: From 0, for no check, to 0.99, as the state copy keeps it - having
                left out anything else. None, before the brain has ever said, changes nothing.
        """
        if self.wake is None or sureness is None or sureness == self.wake.voice_check_threshold:
            return
        # A plain assignment, as with the sensitivity.
        self.wake.voice_check_threshold = sureness
        if not sureness:
            logger.info("Not checking it's your voice now")
        elif self.wake.voice_check is None:
            # Not "now", which would mislead the first look at the log.
            logger.info(f"Checking it's your voice at {sureness} once a voice check's been trained")
        else:
            logger.info(f"Checking it's your voice at {sureness} now")

    def _away_settled(self, message: Dict, payload: bytes):
        # The brain has saved what it was told as the satellite connected, and rings on
        # whatever was still ringing here - so the satellite forgets it, and stops. What
        # it stops may ring from the copy again, if the brain is lost while ringing it.
        with self._lock:
            sent, self._handing_over = self._handing_over, None
            if sent is None:
                return
            self.alarms.clear_report(sent)
            self.ringer.quiet()
            self.alarms.taken_over(sent["ringing"])

    def _save_note(self, message: Dict, payload: bytes):
        id = message.get("id")
        if not isinstance(id, str):
            # Nothing could be answered, and the brain has given up waiting by now.
            logger.warning("The brain asked for a note to be saved without an id, so it wasn't")
            return
        title = message.get("title")
        # On a thread of its own, as this is the link's reader: the disk, or Windows
        # looking for the folder, never holds up hearing the brain or answering its pings.
        threading.Thread(target=self._write_note, args=(id, title if isinstance(title, str) else "", payload),
                         daemon=True, name="save-note").start()

    def _write_note(self, id: str, title: str, payload: bytes):
        """
        Saves a note in the Downloads folder and tells the brain how it went.

        What the note says is never logged, here or in anything which fails, as it may
        be anything the user said.

        Args:
            id: What the brain knows the note by, to say in the answer.
            title: What to call it.
            payload: What it says, as UTF-8.
        """
        try:
            # Looked for now, not when the satellite started: it may have been made or
            # moved since.
            try:
                folder = downloads_folder()
            except Exception as e:
                logger.warning(f"Couldn't look for a Downloads folder ({type(e).__name__}: {e})")
                folder = None
            if folder is None:
                raise NoteRefused("There's no Downloads folder to save it in.")
            try:
                # surrogatepass, as the brain's encoding of a broken reply's lone
                # surrogate is, for save_note to refuse it as it refuses any other.
                text = payload.decode("utf-8", "surrogatepass")
            except UnicodeDecodeError as e:
                raise NoteRefused("The file couldn't be written.") from e
            file = save_note(folder, title, text, sys.platform == "win32")
        except NoteRefused as e:
            logger.info(f"Didn't save a note: {e}")
            self.link.send("note_saved", id=id, error=str(e))
        except Exception as e:
            # Only what kind of failure, as some exceptions carry what they were handed.
            logger.error(f"Saving a note failed ({type(e).__name__})")
            self.link.send("note_saved", id=id, error="The file couldn't be written.")
        else:
            logger.info(f"Saved a note as {file}")
            self.link.send("note_saved", id=id, file=file)

    def _send_list(self, kind: str, items: list):
        """
        Sends the brain one of the lists, apps or windows, as a JSON payload - unless this
        brain already has it as it is.
        """
        payload = json.dumps(items, ensure_ascii=False).encode("utf-8")
        if len(payload) > protocol.MAX_AUDIO:
            logger.warning(f"The {kind} list is too long to send, so the brain keeps the last one")
            return
        connection = self._connection
        if self._sent.get(kind) == (connection, payload) or self.link is None:
            return
        if self.link.send(kind, payload):
            self._sent[kind] = (connection, payload)

    def _keep_apps(self):
        """
        Builds the list of things this computer can open, as it starts and every
        APPS_EVERY seconds after, and sends it to the brain - without what launches each.
        """
        build_at = 0.0
        while not self._finished.is_set():
            self._apps_wanted.clear()
            if time.monotonic() >= build_at:
                try:
                    items = self._apps_api.catalogue()
                except Exception as e:
                    logger.warning(f"Couldn't list what this computer can open ({type(e).__name__})")
                else:
                    with self._apps_lock:
                        self._apps = {item["id"]: item for item in items}
                    # So a game's window is known by its name here, as "close Fortnite" says it.
                    self._windows_api.set_installed(items)
                    logger.info(f"Found {len(items)} things this computer can open")
                build_at = time.monotonic() + APPS_EVERY
            with self._apps_lock:
                apps = list(self._apps.values())
            self._send_list("apps", [{key: app[key] for key in ("id", "name", "kind")} for app in apps[:MOST_APPS]])
            self._apps_wanted.wait(max(0.0, build_at - time.monotonic()))

    def _keep_whereabouts(self):
        """
        Tells the brain whether this Mac is on the home network: once on each connection, as soon
        as the home network is known, and again whenever a look every WHEREABOUTS_EVERY seconds
        finds it has changed. Nothing is said while no home network has ever been known, so the
        brain takes the Mac for at home, as it always has; one which stops being known after it
        was is said as at home, so the brain isn't left thinking the Mac is away.
        """
        # The connection last told, and what it was told.
        told: Tuple[int, Optional[bool]] = (0, None)
        while not self._finished.is_set():
            self._whereabouts_wanted.clear()
            connection = self._connection
            try:
                home = whereabouts.at_home(self._home_networks, whereabouts.source_address)
            except Exception as e:
                # Never the end of the thread, nor a change: the next look tries again.
                logger.warning(f"Couldn't tell whether this computer is at home ({type(e).__name__})")
            else:
                if home is None and told[1] is not None:
                    # No home network any more, after one was known: what the brain takes on its own.
                    home = True
                if home is not None and self._away == home:
                    self._away = not home
                    self._tray_changed()
                link = self.link
                if home is not None and told != (connection, home) and link is not None:
                    # Not noted as told if it wasn't sent, so the next look, or connection, tries again.
                    if link.send("at_home", home=home):
                        if told[1] is not None and told[1] != home:
                            logger.info("This computer is at home again" if home
                                        else "This computer is away from home")
                        told = (connection, home)
            self._whereabouts_wanted.wait(WHEREABOUTS_EVERY)

    def _keep_windows(self):
        """Looks at which programs have a window open every WINDOWS_EVERY seconds, and sends the brain their names."""
        failing = False
        while not self._finished.is_set():
            self._windows_wanted.clear()
            try:
                names = self._windows_api.open_windows()
            except Exception as e:
                # Once until it works again, as it's looked at every few seconds.
                if not failing:
                    logger.warning(f"Couldn't list the open windows ({type(e).__name__})")
                failing = True
            else:
                failing = False
                self._send_list("windows", names[:MOST_WINDOWS])
            self._windows_wanted.wait(WINDOWS_EVERY)

    def _computer(self, message: Dict, payload: bytes):
        id = message.get("id")
        if not isinstance(id, str):
            # Nothing could be answered, and the brain has given up waiting by now.
            logger.warning("The brain asked for something on this computer without an id, so it wasn't done")
            return
        # On a thread of its own, as this is the link's reader: Windows opening something,
        # or bringing it to the front, never holds up hearing the brain.
        threading.Thread(target=self._do_on_computer, args=(id, message), daemon=True, name="computer").start()

    def _feishin_asked(self, message: Dict, payload: bytes):
        """
        The brain asking for something to be done in Feishin: done on a thread of its own, as
        this is the link's reader and Feishin may first have to be opened, and always answered.
        """
        id = message.get("id")
        if not isinstance(id, str):
            # Nothing could be answered, and the brain has given up waiting by now.
            logger.warning("The brain asked for something in Feishin without an id, so it wasn't done")
            return
        threading.Thread(target=self._do_in_feishin, args=(id, message), daemon=True, name="feishin").start()

    def _do_in_feishin(self, id: str, message: Dict):
        """
        Does what the brain asked in Feishin and tells it how it went - see protocol.py's feishin
        and feishin_done.

        Args:
            id: What the brain knows the request by, to say in the answer.
            message: The feishin message, with its action and what that needs.
        """
        action = message.get("action")
        remote = self._feishin
        if remote is None:
            logger.info("The brain asked for something in Feishin while the music isn't played there")
            ok, problem = False, "failed"
        elif action not in protocol.FEISHIN_ACTIONS:
            # Never passed on, so something Feishin can't do never opens it.
            logger.warning(f"The brain asked for something Feishin doesn't do: {ascii(action)[:40]}")
            ok, problem = False, "failed"
        else:
            fields = {key: message[key] for key in FEISHIN_FIELDS if key in message}
            try:
                ok, problem = remote.do(action, **fields)
            except Exception as e:
                logger.error(f"Something asked of Feishin failed ({type(e).__name__})")
                ok, problem = False, "failed"
        answer = {"ok": ok} if ok else {"ok": False, "problem": problem or "failed"}
        if not self.link.send("feishin_done", id=id, **answer):
            logger.info("The brain can't be reached to say how something asked of Feishin went")

    def _approval(self, message: Dict, payload: bytes):
        """
        The brain asking for the user's OK to a big action: asked of Windows Hello on a
        thread of its own, as this is the link's reader and the prompt waits for the user.
        Each id is asked once, however often it's sent.
        """
        id, description = message.get("id"), message.get("description")
        if self.hello is None or not isinstance(id, str) or not isinstance(description, str):
            # Nothing is answered: the brain's wait for this satellite simply runs out.
            logger.warning("The brain asked for an approval which this satellite can't ask, so it wasn't answered")
            return
        with self._approvals_lock:
            if id in self._approvals_asked:
                logger.warning("The brain asked for an approval already asked, so it wasn't asked again")
                return
            self._approvals_asked.append(id)
        threading.Thread(target=self._approve, args=(id, description), daemon=True, name="approval").start()

    def _approve(self, id: str, description: str):
        """
        Asks Hello, and sends the answer - unless the brain withdrew the approval
        meanwhile, and so wants none, or Hello gave no answer (anything but verified or
        his own Cancel), when the brain goes on waiting for the phone.
        """
        # Counted while Hello asks, so an update waits for the answer - see _busy.
        with self._approvals_lock:
            self._approving += 1
        try:
            approved = self.hello.ask(id, description)
        finally:
            with self._approvals_lock:
                self._approving -= 1
        if approved is None or self.hello.withdrawn(id):
            return
        self.link.send("approval_answer", id=id, approved=approved)

    def _approval_withdraw(self, message: Dict, payload: bytes):
        """The brain giving up on an approval: its prompt is cancelled, or never shown if it's still to come."""
        id = message.get("id")
        if self.hello is not None and isinstance(id, str):
            self.hello.cancel(id)

    def _do_on_computer(self, id: str, message: Dict):
        """
        Does what the brain asked on this computer and tells it how it went - then, for
        something opened, brings it to the front.

        Args:
            id: What the brain knows the request by, to say in the answer.
            message: The computer message, with its action and what that needs.
        """
        action = message.get("action")
        then = None
        try:
            answer, then = self._on_computer(action, message)
        except Exception as e:
            # Only what kind of failure, as some exceptions carry what they were handed.
            logger.error(f"Something asked of this computer failed ({type(e).__name__})")
            answer = {"error": CANT_DO}
        if not self.link.send("computer_done", id=id, **answer):
            logger.info("The brain can't be reached to say how something asked of this computer went")
        if then is not None:
            then()

    def _on_computer(self, action, message: Dict) -> Tuple[Dict, Optional[Callable[[], object]]]:
        """
        Does one action of protocol.COMPUTER_ACTIONS.

        Returns:
            The answer for computer_done - {"said": ...} or {"error": ...}, and for volume
            the level and mute, for the microphone its mute - and what to do once it's sent,
            if anything.
        """
        if action == "volume":
            return self._change_volume(message), None
        if action == "mic":
            return self._mute_microphone(message), None
        if action == "power":
            return self._power(message)
        if not self.opens or action not in protocol.COMPUTER_ACTIONS:
            return {"error": CANT_DO}, None
        if action == "open":
            # Only ever something from this computer's own list, by the id it gave it.
            item = message.get("item")
            with self._apps_lock:
                app = self._apps.get(item) if isinstance(item, str) else None
            if app is None:
                logger.info("Asked to open something which isn't in this computer's list")
                return {"error": NOT_HERE}, None
            logger.info(f"Opening {app['name']}")
            return self._open(app["target"], f"Opening {app['name']}.", browser=False)
        if action == "open_url":
            # Checked again here, so nothing but an https:// address is ever opened.
            url = message.get("url")
            checked = safe_url(url) if isinstance(url, str) else None
            if checked is None:
                logger.info("Refused to open something which isn't a web address it may")
                return {"error": NOT_A_WEB_ADDRESS}, None
            # The host alone: the rest of an address can hold what's his.
            logger.info(f"Opening a page on {url_host(checked)}")
            return self._open(checked, f"Opening {url_host(checked)}.", browser=True)
        if action == "close":
            name = message.get("name")
            if not isinstance(name, str) or not name.strip():
                return {"error": CANT_DO}, None
            try:
                closed = self._windows_api.close(name)
            except pc_windows.Refused as refused:
                return self._refused_by_windows("close", refused.name), None
            if closed is None:
                return {"error": f"{name.strip()} isn't open."}, None
            logger.info(f"Closing {closed}")
            return {"said": f"Closing {closed}."}, None
        if action == "close_front":
            try:
                closed = self._windows_api.close_front()
            except PermissionError:
                # On a Mac, until Nova is allowed the Accessibility API: said, so he knows why.
                logger.info("Couldn't close the window in front, as Nova isn't allowed Accessibility")
                return {"error": NEEDS_ACCESS}, None
            if closed is None:
                return {"error": NOTHING_TO_CLOSE}, None
            logger.info(f"Closing {closed}, which was in front")
            return {"said": f"Closing {closed}."}, None
        if action == "hide":
            name = message.get("name")
            if not isinstance(name, str) or not name.strip():
                return {"error": CANT_DO}, None
            try:
                hidden = self._windows_api.hide(name)
            except pc_windows.Refused as refused:
                return self._refused_by_windows("hide", refused.name), None
            if hidden is None:
                return {"error": f"{name.strip()} isn't open."}, None
            logger.info(f"Hiding {hidden}")
            return {"said": f"Hiding {hidden}."}, None
        if action == "hide_front":
            hidden = self._windows_api.hide_front()
            if hidden is None:
                return {"error": NOTHING_TO_HIDE}, None
            logger.info(f"Hiding {hidden}, which was in front")
            return {"said": f"Hiding {hidden}."}, None
        # One added to the protocol which this satellite doesn't know yet.
        return {"error": CANT_DO}, None

    @staticmethod
    def _refused_by_windows(doing: str, name: str) -> Dict:
        """
        The answer to a close or hide of a program which is open but Windows wouldn't let Nova
        touch - one running as administrator, as Task Manager is on an administrator's account -
        rather than that it isn't open, which it plainly is.

        Args:
            doing: "close" or "hide".
            name: The program, as pc_windows names it.
        """
        logger.info(f"Windows wouldn't let Nova {doing} {name}")
        return {"error": f"Windows won't let me {doing} {name}. It may be running as administrator."}

    def _power(self, message: Dict) -> Tuple[Dict, Optional[Callable[[], object]]]:
        """
        One of the Mac's power words, done by the Mac itself once the brain has its answer - so
        the brain can play the chime before a shut down. Anywhere but a Mac it's refused, as the
        PC's power is HASS.Agent's. With check, it's only asked whether it may - which for shut
        down and restart is whether System Events will take it, so a refusal is said rather than
        chimed, and so is the Mac not answering in time, which is not told as a refusal. The
        brain checks first, so the real one isn't checked again: that would only hold it up
        after the chime.
        """
        kind = message.get("kind")
        if not _on_mac() or kind not in protocol.POWER_KINDS:
            return {"error": CANT_DO}, None
        if message.get("check") is True:
            may = mac_power.may_control() if kind in mac_power.NEEDS_AUTOMATION else True
            if may is None:
                return {"error": MAC_DIDNT_ANSWER}, None
            if not may:
                return {"error": NEEDS_AUTOMATION.format(doing=POWER_DOING[kind])}, None
            return {"said": "Done."}, None
        logger.info(f"Doing the Mac's power word {kind}")

        def act():
            try:
                mac_power.act(kind)
            except Exception as e:
                # Only its type: a failed command's output could hold what's his. Already answered,
                # and the chime played, so it's only logged.
                logger.warning(f"The Mac couldn't do its power word {kind} ({type(e).__name__})")

        return {"said": "Done."}, act

    def _open(self, target: str, said: str, browser: bool) -> Tuple[Dict, Optional[Callable[[], object]]]:
        """Opens an app's target or a web address, then has it brought to the front once the brain has its answer."""
        windows = self._windows_api
        before = windows.ready_to_open()
        try:
            windows.start(target)
        except OSError as e:
            logger.warning(f"{'Windows' if _on_windows() else 'The Mac'} couldn't open it ({type(e).__name__})")
            return {"error": COULDNT_OPEN}, None
        return {"said": said}, lambda: windows.bring_to_front(before, browser=browser)

    def _change_volume(self, message: Dict) -> Dict:
        """Changes Windows' own volume as the brain asked, and says what it is now."""
        if self.system_volume is None:
            return {"error": NO_VOLUME}
        change = {}
        direction, step, level, mute = (message.get(key) for key in ("direction", "step", "level", "mute"))
        if direction in ("up", "down"):
            change["direction"] = direction
            if _whole(step) and 0 < step <= 100:
                change["step"] = step
        if _whole(level):
            change["level"] = level
        if isinstance(mute, bool):
            change["mute"] = mute
        if change.get("mute") is True:
            self._play_before_muting()
        try:
            now = self.system_volume.change(**change)
        except Exception as e:
            logger.warning(f"Couldn't change the computer's volume ({type(e).__name__})")
            return {"error": NO_VOLUME}
        logger.info(f"The computer's volume is at {now['level']} percent{', muted' if now['muted'] else ''}")
        return {"said": "Muted." if now["muted"] else f"Volume {now['level']} percent.", **now}

    def _play_before_muting(self):
        """
        Plays mic_off.wav here and waits for it to end - for at most MUTE_SOUND_WAIT seconds - so
        it's heard before Windows' mute, which would silence it. A sound which can't be played is
        skipped: the mute goes ahead.
        """
        try:
            playback = self.speaker.play_file(os.path.join(self.sounds_folder, MUTE_SOUND),
                                              volume=self.state.volume("general"))
            if playback is not None:
                playback.wait(MUTE_SOUND_WAIT)
        except Exception as e:
            logger.warning(f"Couldn't play the sound before muting the computer ({type(e).__name__})")

    def _mute_microphone(self, message: Dict) -> Dict:
        """
        Mutes or unmutes Windows' own microphone as the brain asked, and says whether it's muted
        now. A mute lasts the minutes the brain sent (MIC_MUTE_MINUTES if none, from an older
        brain), each mute starting them again; an unmute ends them. The microphone muted is
        the default one, kept by its name with the hour; an unmute turns back on every one
        Nova muted.
        """
        mute, minutes = message.get("mute"), message.get("minutes", MIC_MUTE_MINUTES)
        if not isinstance(mute, bool) or not (_whole(minutes) and minutes > 0):
            return {"error": CANT_DO}
        if self.system_volume is None:
            return {"error": NO_MICROPHONE}
        with self._mic_lock:
            try:
                device, muted = self.system_volume.mute_microphone(mute)
            except Exception as e:
                logger.warning(f"Couldn't change the computer's microphone ({type(e).__name__})")
                return {"error": NO_MICROPHONE}
            # Said by voice, so a press's recording ending doesn't change it back.
            self._mic_held_open = False
            if muted:
                # A new mute: a microphone which can't be muted in it is said afresh.
                self._mic_said_live = []
                self._keep_mic_mute(time.time() + minutes * MINUTE, _with_mic(self._mic_devices, device))
                # The look which this wakes mutes the default one for calls too, where it's another.
                self._mic_looked = [device]
            else:
                # The default one is on; any other Nova muted comes back with it.
                self._mic_devices = [other for other in self._mic_devices if other not in (device, "")]
                self._mic_until = None
                self._turn_mics_back_on()
            changed = self._note_mic(muted)
        self._mic_changed.set()
        if changed:
            self._tray_changed()
        logger.info(f"The computer's microphone is {f'muted for {minutes} minutes' if muted else 'on'}")
        return {"said": "Microphone muted." if muted else "Microphone on.", "muted": muted}

    def _load_mic_mute(self) -> Tuple[Optional[float], List[str], Optional[str], List[str], Optional[float]]:
        """
        Reads MIC_MUTE_FILE once.

        Returns:
            When a mute of Windows' microphone by Nova from before a restart ends - or None for
            none; the name of each microphone Nova muted and has still to turn back on - [""],
            the default one whichever it is, for an hour an older Nova kept, which named none;
            the name of the microphone a press's turn had open when the satellite stopped, or
            None if none had; the names of the microphones he has been told, in this mute, are
            live and can't be muted; and, where microphones are still to be turned back on
            after a mute, when that mute ended - now, if the file doesn't say.
        """
        try:
            kept = storage.load_json(MIC_MUTE_FILE)
        except (OSError, ValueError) as e:
            logger.warning(f"Couldn't read when the computer's microphone comes back on ({type(e).__name__})")
            return None, [], None, [], None
        if not isinstance(kept, dict):
            return None, [], None, [], None
        until = kept.get("until")
        until = float(until) if isinstance(until, (int, float)) and not isinstance(until, bool) else None
        devices = kept.get("devices")
        if isinstance(devices, list):
            devices = [device for device in devices if isinstance(device, str)]
        else:
            devices = [""] if until is not None else []
        opened = kept.get("opened")
        left_open = (opened if isinstance(opened, str) else "") if kept.get("held_open") is True else None
        told = kept.get("told")
        if isinstance(told, list) and until is not None:
            told = [name for name in told if isinstance(name, str)]
        else:
            told = []
        since = None
        if until is None and devices:
            since = kept.get("since")
            if not isinstance(since, (int, float)) or isinstance(since, bool):
                since = time.time()
        return until, devices, left_open, told, since

    def _save_mic_mute(self, held: bool = False):
        """
        Writes the hour and the microphones Nova muted to MIC_MUTE_FILE, or removes it when
        there's neither. Call with _mic_lock held.

        Args:
            held: Whether a press's turn has the microphone open, which is noted beside an hour.

        Raises:
            OSError: It couldn't be written or removed.
        """
        kept: Dict = {}
        if self._mic_until is not None:
            kept["until"] = self._mic_until
        if self._mic_devices:
            kept["devices"] = list(self._mic_devices)
            if self._mic_owed_since is not None:
                kept["since"] = self._mic_owed_since
        if held and self._mic_until is not None:
            kept.update(held_open=True, opened=self._mic_opened)
        if self._mic_said_live and self._mic_until is not None:
            kept["told"] = list(self._mic_said_live)
        if kept:
            storage.save_json(MIC_MUTE_FILE, kept)
        elif os.path.exists(MIC_MUTE_FILE):
            os.remove(MIC_MUTE_FILE)

    def _keep_mic_held_open(self, held: bool):
        """
        Notes in MIC_MUTE_FILE, beside the hour, that a press's turn is holding the microphone open
        - or that it no longer is - so a restart in the middle of the turn isn't taken for his
        unmuting it by hand. Only while an hour runs. Call with _mic_lock held.
        """
        if self._mic_until is None:
            return
        try:
            self._save_mic_mute(held)
        except OSError as e:
            logger.warning(f"Couldn't keep that a turn has the microphone open ({type(e).__name__})")

    def _mute_mic_left_open(self):
        """
        As the satellite starts: mutes the microphone again if a turn which never finished left it
        open, and carries on the hour as it was, not taking it for a hand unmute.
        """
        if self._mic_left_open is None:
            return
        left_open, self._mic_left_open = self._mic_left_open, None
        with self._mic_lock:
            if self._mic_until is None or time.time() >= self._mic_until or self._mic_held_open:
                return
            try:
                _, muted = self.system_volume.mute_microphone(True, device=left_open)
            except Exception as e:
                logger.warning(f"Couldn't mute the computer's microphone again ({type(e).__name__})")
                return
            self._keep_mic_held_open(False)
            changed = self._note_mic(muted)
        logger.info("The computer's microphone was left open by a turn that didn't finish, so it's muted again")
        if changed:
            self._tray_changed()

    def _keep_mic_mute(self, until: Optional[float], devices: List[str]):
        """
        Notes when Windows' microphone comes back on, or that it won't, and which microphones
        Nova has muted and not turned back on, here and in MIC_MUTE_FILE. Call with _mic_lock held.
        """
        self._mic_until = until
        self._mic_devices = devices
        if until is None:
            # No mute, so no microphone is live against his asking, and nothing was said of one.
            self._mic_live, self._mic_said_live = [], []
        if until is not None or not devices:
            self._mic_owed_since = None
        elif self._mic_owed_since is None:
            # The mute has just ended with these still to be turned back on: their days start.
            self._mic_owed_since = time.time()
        try:
            self._save_mic_mute()
        except OSError as e:
            # Kept here all the same: only a restart before it's due would lose it.
            logger.warning(f"Couldn't keep when the computer's microphone comes back on ({type(e).__name__})")

    def _unmute_mic_when_due(self):
        """
        Waits for a mute of Windows' microphone by Nova to run out, and turns it back on, until
        the satellite stops - and, after a mute has ended, goes on looking for any microphone
        which wasn't there to be turned back on.
        """
        while not self._finished.is_set():
            # Cleared before looking, so a change made while looking isn't missed.
            self._mic_changed.clear()
            with self._mic_lock:
                until, owed = self._mic_until, bool(self._mic_devices)
            if until is not None and time.time() >= until:
                self._mic_mute_ran_out(until)
                continue
            if until is not None and self._look_at_muted_mics(until):
                continue
            if until is None and owed:
                self._turn_owed_mics_back_on()
            # In slices, looking at the clock again after each, as the PC may sleep meanwhile.
            if until is not None:
                wait = min(until - time.time(), MIC_LOOK_EVERY)
            else:
                wait = MIC_LOOK_EVERY if owed else None
            self._mic_changed.wait(wait)

    def _look_at_muted_mics(self, until: float) -> bool:
        """
        Looks at each default microphone during Nova's mute - the default one, and on Windows
        the default one for calls where that is another - once each slice of the wait for the
        hour, as a mute starts, and when the tray's watch finds the default one on. Not while a
        press's turn holds it open.

        If one is a microphone Nova muted, was a default and muted at the look before, and is on
        now, he has turned it back on himself (his mic's touch button, or Windows): Nova's mute
        is ended, with nothing played - so a mute of his own after that isn't undone when the
        hour would have run out - and any other microphone Nova muted comes back with it. Found
        on in any other way, it has become a default since the look before (a headset switched
        on, or the one before switched off) or since Nova started, or is the one for calls as
        the mute starts: he asked not to be heard, so it is muted, and turned back on with the
        rest. A different microphone being on is never taken for his hand, nor is one which was
        away and has come back on.

        Args:
            until: When the mute is due to run out, so one changed since is left alone.

        Returns:
            Whether the mute was ended.
        """
        ended, said = False, []
        with self._mic_lock:
            if self._mic_until != until or self._mic_held_open:
                return False
            try:
                defaults = self.system_volume.microphones()
                device, muted = defaults[0]
            except Exception as e:
                # Logged once, rather than every 30 seconds; the hour runs out as it would have.
                self._mic_look_failed_once(e)
                return False
            changed = self._note_mic(muted)
            if "" in self._mic_devices and device != "":
                # An hour an older Nova kept named no microphone: the default one is it, from now on.
                self._keep_mic_mute(until, _with_mic(self._mic_devices, device))
            by_hand = [name for name, muted in defaults
                       if muted is False and name in self._mic_devices and name in self._mic_looked]
            if by_hand:
                self._mic_looked = []
                self._mic_devices = [other for other in self._mic_devices if other not in by_hand]
                self._mic_until = None
                self._turn_mics_back_on()
                ended = True
            else:
                looked, live, tell = [], [], []
                for place, (name, muted) in enumerate(defaults):
                    # With no mute at all, nothing later will mute it. One whose mute only
                    # failed is tried again at the next look before he is told anything: one
                    # slow answer from the computer is not a microphone which can't be muted.
                    sure = muted is None
                    if muted is False:
                        mine = name in self._mic_devices
                        muted, sure = self._mute_default_mic(name)
                        if muted:
                            self._keep_mic_mute(until, _with_mic(self._mic_devices, name))
                            said.append(MIC_MUTED_AGAIN if mine
                                        else MIC_MUTED_TOO if place == 0 else MIC_FOR_CALLS_MUTED_TOO)
                            if place == 0:
                                self._mic_seen = True
                    if muted:
                        looked.append(name)
                    else:
                        live.append(name)
                        if (sure or name in self._mic_live) and name not in self._mic_said_live:
                            tell.append(name)
                self._mic_looked, self._mic_live = looked, live
                if tell:
                    self._mic_said_live = self._mic_said_live + tell
                    said.extend(MIC_LIVE for _ in tell)
                    self._keep_mic_mute(until, self._mic_devices)
            # Again, now it's known what is live: the icon and its menu say that too.
            changed = self._note_mic(self._mic_seen) or changed
        if changed:
            self._tray_changed()
        if ended:
            logger.info("The computer's microphone was turned back on by hand, so Nova's mute of it is over")
        for line in said:
            # He asked not to be heard, and is: a warning, where the rest is only what was done.
            logger.log(logging.WARNING if line == MIC_LIVE else logging.INFO, line)
            # And Nova says it, once for each such microphone in each mute, if there's a brain
            # to say it (the brain's say): the icon may be out of sight when a headset goes on.
            link = self.link
            if line == MIC_LIVE and (link is None or not link.send("say", what="mic_live")):
                logger.info("The brain can't be reached to say a microphone is live")
        return ended

    def _mute_default_mic(self, name: str) -> Tuple[bool, bool]:
        """
        Mutes a default microphone found on during Nova's mute, by its name. Call with _mic_lock held.

        Returns:
            Whether it's muted now; and, if it isn't, whether that is sure to stay so - it has
            no mute, or the computer answered and left it on - rather than a call which failed
            and may not the next time. One which couldn't be muted is logged the once, with
            why, however often it's tried again.
        """
        try:
            _, muted = self.system_volume.mute_microphone(True, device=name)
            refused, sure = None if muted else "refused", not muted
        except Exception as e:
            muted, refused, sure = False, type(e).__name__, isinstance(e, CantBeMuted)
        if not muted and not self._mic_new_failed:
            self._mic_new_failed = True
            logger.warning("A different microphone became the computer's default during Nova's mute, "
                           f"and it couldn't be muted ({refused})")
        return muted, sure

    def _turn_mics_back_on(self) -> bool:
        """
        Turns back on every microphone Nova muted which is still muted, by its name, as a mute
        ends - the hour over already (_mic_until None). One which isn't there now (a headset
        switched off) or couldn't be asked stays in _mic_devices and the file, for
        _turn_owed_mics_back_on to look for: nothing Nova muted is forgotten while it may
        still be muted. Call with _mic_lock held.

        Returns:
            Whether any was muted and is now on.
        """
        devices = self._mic_devices
        reached: Dict[str, Optional[bool]] = {}
        if devices:
            try:
                reached = self.system_volume.unmute_microphones(devices)
            except Exception as e:
                logger.warning(f"Couldn't turn the computer's microphone back on ({type(e).__name__})")
        self._keep_mic_mute(None, [device for device in devices if reached.get(device) is None])
        return any(turned is True for turned in reached.values())

    def _turn_owed_mics_back_on(self):
        """
        After a mute has ended: turns back on any microphone Nova muted which wasn't there
        then, once it is, with mic_on.wav as when the hour runs out. Looked for each
        MIC_LOOK_EVERY seconds for as long as any is owed, which is MIC_OWED_FOR at most: after
        that it is forgotten, and left as it is.
        """
        with self._mic_lock:
            if self._mic_until is not None or not self._mic_devices:
                return
            devices = self._mic_devices
            since = self._mic_owed_since
            if since is not None and time.time() - since >= MIC_OWED_FOR:
                # Before it is looked for once more: after this long, one found muted is as
                # likely muted by his own hand, which is not Nova's to undo.
                self._keep_mic_mute(None, [])
                logger.info(f"A microphone Nova muted hasn't been there for {round(MIC_OWED_FOR / 86400)} days since "
                            "Nova's mute ended, so Nova no longer looks for it")
                return
            try:
                reached = self.system_volume.unmute_microphones(devices)
            except Exception as e:
                # Logged once; looked for again as before.
                self._mic_look_failed_once(e)
                return
            left = [device for device in devices if reached.get(device) is None]
            if len(left) == len(devices):
                return
            self._keep_mic_mute(None, left)
            back_on = any(turned is True for turned in reached.values())
            changed = self._note_mic(self._look_at_microphone())
        if changed:
            self._tray_changed()
        if not back_on:
            return
        logger.info("A microphone Nova muted is there again, so it's back on")
        self.speaker.play_file(os.path.join(self.sounds_folder, MIC_ON_SOUND), volume=self.state.volume("general"))

    def _mic_mute_ran_out(self, until: float):
        """
        Turns Windows' microphone back on as Nova's mute runs out, with mic_on.wav - every one
        Nova muted which is still muted (even by hand during a press's turn), or which a
        press's turn has open, which then leaves it on. One turned back on by hand meanwhile is
        left as it is, and nothing plays.

        Args:
            until: When it was due, so a mute or unmute since is left alone.
        """
        with self._mic_lock:
            if self._mic_until != until:
                return
            held, self._mic_held_open = self._mic_held_open, False
            self._mic_until = None
            owed = len(self._mic_devices)
            # Asked whatever the press did: he may have muted it by hand during the turn.
            back_on = self._turn_mics_back_on() or held
            left = len(self._mic_devices)
            changed = self._note_mic(self._look_at_microphone() if left < owed else self._mic_seen)
        if changed:
            self._tray_changed()
        if left:
            logger.info("Nova's mute of the computer's microphone ran out with a microphone it muted not there, "
                        "so that one is turned back on when it's next there")
        if not back_on:
            if not left:
                logger.info("Nova's mute of the computer's microphone ran out, but it was already on")
            return
        logger.info("Nova's mute of the computer's microphone ran out, so it's back on")
        self.speaker.play_file(os.path.join(self.sounds_folder, MIC_ON_SOUND), volume=self.state.volume("general"))

    def _end_mic_mute_as_quit(self):
        """
        Ends a mute of the computer's microphone by Nova as the user quits, as its hour running
        out does: once Nova has gone nothing would turn it back on, and every program would
        find it muted. mic_on.wav is heard to its end - for at most MUTE_SOUND_WAIT seconds -
        before the speaker is closed. A microphone muted by hand is not Nova's, and is left.
        One which isn't there, or can't be turned back on, stays in the file, for the next
        Nova to turn back on.
        """
        with self._mic_lock:
            if self._mic_until is None and not self._mic_devices:
                return
            # A press's turn which has one of them open leaves it on: the turn's end mutes
            # nothing again. One it opened which was muted by hand is still muted again.
            held = (self._mic_held_open and self._mic_until is not None
                    and (self._mic_opened in self._mic_devices or "" in self._mic_devices))
            if held:
                self._mic_held_open = False
            self._mic_until = None
            back_on = self._turn_mics_back_on() or held
        if not back_on:
            logger.info("Quitting during Nova's mute of the computer's microphone, but it was already on")
            return
        logger.info("Quitting during Nova's mute of the computer's microphone, so it's back on")
        try:
            playback = self.speaker.play_file(os.path.join(self.sounds_folder, MIC_ON_SOUND),
                                              volume=self.state.volume("general"))
            if playback is not None:
                playback.wait(MUTE_SOUND_WAIT)
        except Exception as e:
            logger.warning(f"Couldn't play the sound for the microphone coming back on ({type(e).__name__})")

    def _restart(self, message: Dict, payload: bytes):
        logger.info("Restarting, as the brain asked")
        self.stop(1)

    def _update_offer(self, message: Dict, payload: bytes):
        """
        The brain offering an update: a receiver is made for it, bound to this connection's
        nonces, which drops any transfer before it - the newest offer wins. Refused at once,
        with update_result, if this satellite can't be updated or the offer makes no sense;
        ignored, with a log, while an update is already being installed.
        """
        version = _commit_or_none(message.get("version"))
        with self._update_lock:
            installing = self._installing
        if installing:
            logger.info(f"The brain offered update {code_version.short(version)} while one is being "
                        f"installed, so it was ignored")
            return
        self._receiver = self._receiving = None
        nonces = self.link.nonces
        # Never a receiver without a way to install what it receives, or without the
        # nonces its proof is bound to.
        if self.update_format is None or nonces is None:
            self._refuse_update(version, WRONG_FORMAT)
            return
        receiver = UpdateReceiver(self.password, self.update_format)
        try:
            receiver.offer(message, nonces)
        except UpdateRefused as refused:
            self._refuse_update(version, refused.reason)
            return
        self._receiver, self._receiving = receiver, version
        logger.info(f"Receiving update {code_version.short(version)} from the brain")

    def _update_chunk(self, message: Dict, payload: bytes):
        """
        The next piece of the update being received. Kept in memory and nothing more, as
        the brain gives each chunk a short time to be sent: nothing here touches the disk
        or waits for a lock.
        """
        receiver, version = self._receiver, self._receiving
        if receiver is None:
            logger.debug("Ignoring an update chunk, as no update is being received")
            return
        try:
            receiver.chunk(message, payload)
        except UpdateRefused as refused:
            self._receiver = self._receiving = None
            self._refuse_update(version, refused.reason)

    def _update_end(self, message: Dict, payload: bytes):
        """
        The last of the update: its proof is checked, and if it came from the brain it is
        installed once the satellite is free, on a thread of its own - unless it is a
        version which failed here before and the brain hasn't asked to try it again, when
        the brain is sent how it went then instead. One taken back only because its new code
        didn't reconnect is installed once more first (UpdateState.may_try_again).
        """
        receiver, version = self._receiver, self._receiving
        if receiver is None:
            logger.debug("Ignoring the end of an update, as none is being received")
            return
        try:
            verified = receiver.end(message)
        except UpdateRefused as refused:
            self._receiver = self._receiving = None
            self._refuse_update(version, refused.reason)
            return
        # The end of a transfer which an offer since has replaced.
        if verified is None:
            return
        self._receiver = self._receiving = None
        if not verified.retry:
            failed = self.update_state.failed_result(verified.version)
            if failed is not None and self.update_state.may_try_again(verified.version):
                logger.info(f"Update {code_version.short(verified.version)} was taken back here as it didn't "
                            f"reconnect, so it is installed once more")
            elif failed is not None:
                logger.info(f"Update {code_version.short(verified.version)} failed here before, so it "
                            f"wasn't installed again")
                self.link.send("update_result", **failed)
                return
        with self._update_lock:
            if self._installing:
                logger.info(f"Update {code_version.short(verified.version)} came while one is being "
                            f"installed, so it was ignored")
                return
            self._installing = True
        threading.Thread(target=self._install_when_free, args=(verified,), daemon=True, name="update").start()

    def _guard_update(self, handler: Callable[[Dict, bytes], None]) -> Callable[[Dict, bytes], None]:
        """
        Wraps an update handler so anything unexpected in it is logged with its reason and
        reported to the brain as a failed update, rather than leaving the brain waiting.

        Args:
            handler: One of the update handlers.

        Returns:
            The handler, guarded.
        """
        def guarded(message: Dict, payload: bytes):
            # The version being received, as the handler may forget it before it fails.
            version = _commit_or_none(message.get("version")) or self._receiving
            try:
                handler(message, payload)
            except Exception as error:
                logger.exception(f"Taking an update from the brain failed ({error})")
                self._receiver = self._receiving = None
                self._refuse_update(version, f"The satellite couldn't take the update, as something went "
                                             f"wrong ({type(error).__name__}).")
        return guarded

    def _refuse_update(self, version: Optional[str], reason: str):
        """
        Tells the brain an update wasn't taken, and why. Not noted as a failure, as nothing
        was installed: the brain may offer the same version again, which may go.

        Args:
            version: The commit offered, or None if the offer didn't name one - when only
                the log hears of it, as the brain would drop a result without a version.
            reason: The error to send.
        """
        if version is None:
            logger.warning(f"Refused an update which named no commit: {reason}")
            return
        logger.warning(f"Refused update {code_version.short(version)}: {reason}")
        self.link.send("update_result", version=version, ok=False, error=reason)

    def _busy(self) -> Optional[str]:
        """
        What the satellite is doing which an update mustn't cut short, as installing one
        restarts it. Music isn't one: it is noted and resumes where it was.

        Returns:
            "recording", "thinking" (the brain working on a reply), "speaking" (anything
            the brain plays but music), "ringing", "conversation" or "approval" - or None,
            when it is free.
        """
        with self._lock:
            recording = self._recording is not None
            # The brain working on what was said, whose reply hasn't come yet.
            thinking = self._turn_open
            speaking = any(playing.kind != "music" for playing in self._playing.values())
        if recording:
            return "recording"
        if thinking:
            return "thinking"
        if speaking:
            return "speaking"
        if self.ringer.ringing:
            return "ringing"
        if self._conversing:
            return "conversation"
        with self._approvals_lock:
            approving = self._approving
        if approving:
            return "approval"
        return None

    def _install_when_free(self, verified: Verified):
        """
        Installs a verified update once the satellite is free: the brain is told it is
        installing, the update is noted as begun, and the installer for its format takes it
        over - from which the satellite is restarted on the new code. Until the installer
        stops it, the satellite goes on holding the installer off whenever it is busy (see
        _hold_while_busy). Run on a thread of its own; an install the installer refuses, or
        anything unexpected, is noted and reported to the brain as a failed update.

        Args:
            verified: The update, proved to have come from the brain.
        """
        version = verified.version
        handed_off = False
        try:
            held_by = None
            while True:
                busy = self._busy()
                if busy is None:
                    break
                if busy != held_by:
                    logger.info(f"Update {code_version.short(version)} waits until the satellite is free "
                                f"({busy})")
                    held_by = busy
                # Given up on if the satellite stops meanwhile: the brain offers it again.
                if self._finished.wait(UPDATE_LOOK):
                    logger.info(f"The satellite is stopping, so update {code_version.short(version)} "
                                f"wasn't installed")
                    return
            logger.info(f"Installing update {code_version.short(version)}")
            self.link.send("update_installing", version=version)
            # Before the installer, so the new code finds it and confirms itself.
            self.update_state.begin(version, self.version)
            # One left by a satellite stopped while busy would hold this installer off for nothing.
            self._set_hold(None)
            try:
                if verified.format == "zip":
                    # The PC's task or the Mac's agent, whichever this machine has.
                    (install_mac_zip if _on_mac() else install_zip)(
                        paths.PROJECT_DIRECTORY, UPDATE_FOLDER, version, self.version, verified.archive)
                else:
                    install_bundle(paths.PROJECT_DIRECTORY, UPDATE_FOLDER, version, verified.archive)
            except InstallRefused as refused:
                logger.warning(f"Update {code_version.short(version)} wasn't installed: {refused.reason}")
                result = {"version": version, "ok": False, "error": refused.reason}
                if refused.needs_you:
                    result["needs_you"] = [refused.needs_you]
                self._update_failed(result)
                return
            handed_off = True
            update_format = verified.format
            deadline = time.monotonic() + HANDOFF_LONGEST
            logger.info(f"Update {code_version.short(version)} is with its installer, which restarts the satellite")
        except Exception as error:
            logger.exception(f"Installing update {code_version.short(version)} failed ({error})")
            self._update_failed({"version": version, "ok": False,
                                 "error": f"The update failed on the satellite, as something went wrong "
                                          f"({type(error).__name__})."})
        finally:
            # Only once nothing is being installed: after a hand-off, this process is
            # stopped by the installer, and the next starts with nothing installing.
            if not handed_off:
                with self._update_lock:
                    self._installing = False
        if handed_off:
            self._hold_while_busy(version, deadline, update_format)

    def _hold_while_busy(self, version: str, deadline: float, update_format: str = "bundle"):
        """
        Keeps the hold file while the satellite is busy and removes it while it is free,
        looking every UPDATE_LOOK seconds, until the satellite stops - which the installer
        does, once there is no hold or it has waited long enough. If it is still running
        at the deadline, the installer never will stop it, and the update is given up (see
        _handoff_lapsed). So it is once the installer has been seen not running for longer
        than HANDOFF_ENDED_GRACE while this process still runs; where that can't be told,
        only the deadline gives up.

        Args:
            version: The commit handed to the installer.
            deadline: The time.monotonic() by which the installer should have stopped it.
            update_format: "bundle" or "zip", which says what the installer is.
        """
        held: Optional[str] = None
        ended_since: Optional[float] = None
        while True:
            busy = self._busy()
            if busy != held:
                self._set_hold(busy)
                held = busy
            if self._finished.wait(UPDATE_LOOK):
                return
            if time.monotonic() >= deadline:
                self._handoff_lapsed(version, f"the {HANDOFF_LONGEST:g} second backstop passed")
                return
            if installer_running(update_format, version) is False:
                now = time.monotonic()
                if ended_since is None:
                    ended_since = now
                elif now - ended_since >= HANDOFF_ENDED_GRACE:
                    self._handoff_lapsed(version, f"the installer has ended, not running for {now - ended_since:.0f} "
                                                  f"seconds")
                    return
            else:
                # Running, or unknown: the grace starts again from the next time it has ended.
                ended_since = None

    def _handoff_lapsed(self, version: str, why: str):
        """
        Gives up an update whose installer took it over but never restarted the satellite:
        the hold goes, the brain is sent the installer's own result if it left one - by the
        same path as on connecting - or else told the installer didn't restart it, which is
        noted so the same version isn't installed again unless the brain says to retry; the
        update is forgotten as pending, and the next one can be installed.

        Args:
            version: The commit handed to the installer.
            why: Which test gave up, and after how long, for the log.
        """
        logger.warning(f"Update {code_version.short(version)} was handed to its installer, but the "
                       f"installer didn't restart the satellite ({why}), so the update is given up")
        self._set_hold(None)
        try:
            with self._result_lock:
                left = self.update_state.result_to_send()
        except Exception:
            logger.exception("Couldn't read whether the installer left a result")
            left = None
        if left is not None:
            self._report_update()
        else:
            self._update_failed({"version": version, "ok": False, "error": HANDOFF_LAPSED})
        try:
            self.update_state.clear_pending()
        except Exception:
            logger.exception("Couldn't forget the update given up as pending")
        with self._update_lock:
            self._installing = False

    def _set_hold(self, busy: Optional[str]):
        """
        Writes the hold file, atomically, holding what the satellite is doing - or removes
        it for None. Never raises: a hold that can't be kept only means the installer
        doesn't wait, which the satellite can't help.

        Args:
            busy: What _busy said, or None.
        """
        path = os.path.join(UPDATE_FOLDER, HOLD_FILE)
        try:
            if busy is None:
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
            else:
                storage.save_text(path, busy)
        except Exception:
            logger.exception("Couldn't keep the update's hold file")

    def _update_failed(self, result: Dict):
        """
        Notes an update which didn't go - so the same version isn't installed again unless
        the brain says to retry - forgets it as pending, and tells the brain, which is then
        not told again.

        Args:
            result: The update_result to send: version, ok False, error and any needs_you.
        """
        with self._result_lock:
            try:
                self.update_state.note_result(result)
                self.update_state.clear_pending()
            except Exception:
                logger.exception("Couldn't note how the update went")
            if self.link.send("update_result", **result):
                try:
                    self.update_state.sent()
                except Exception:
                    logger.exception("Couldn't forget the update's result once sent")

    def _report_update(self):
        """
        As the brain is reached: confirms an update this code is the new version of - which
        the installer's helper waits for before it keeps it - and sends the brain how the
        last update went, if it hasn't been told. Forgotten only once sent.
        """
        try:
            with self._result_lock:
                confirmed = self.update_state.confirm(self.version)
            if confirmed:
                logger.info(f"Running update {code_version.short(self.version)}, so it is confirmed")
                if _on_windows():
                    # On a thread of its own, as schtasks can take seconds and this is the link's;
                    # it sends the result once it has looked.
                    threading.Thread(target=self._look_at_update_task, daemon=True, name="update-task").start()
                    return
            self._send_update_result()
        except Exception:
            logger.exception("Couldn't confirm or report the last update")

    def _send_update_result(self):
        """Sends the brain the update's result it hasn't been told, if there is one. Forgotten only once sent."""
        with self._result_lock:
            stored = self.update_state.result_to_send()
            if stored is None:
                return
            # Only the result's own fields, whatever else the file holds.
            result = clean_result(stored)
            if result is None:
                # The brain would drop it, so sending it on every connection is no use.
                logger.warning("The last update's result made no sense, so it was dropped")
                self.update_state.sent()
            elif self.link.send("update_result", **result):
                self.update_state.sent()

    def _look_at_update_task(self):
        """
        Looks, with the update this PC has just confirmed, at whether its task "Nova update"
        still runs with highest privileges, as installs before 0.9.9 registered it, and if so
        puts what he must do in that update's result, for the settings page to show; then sends
        it. Only said when the look shows it: a look which fails says nothing either way, and
        the result goes as it was. Run on a thread of its own.
        """
        try:
            elevated = update_task_elevated()
            if elevated:
                logger.warning("The update task runs with highest privileges, so the settings page is told how "
                               "to remove it")
                with self._result_lock:
                    self.update_state.add_needs_you(self.version, ELEVATED_TASK)
            elif elevated is None:
                logger.warning("Couldn't look at the PC's update task, so whether it runs with highest privileges "
                               "isn't known: check_app.ps1 shows it")
            self._send_update_result()
        except Exception:
            logger.exception("Couldn't look at the update task or report the last update")

    def _follow(self, id: str, playing: _FromBrain):
        """Keeps one of the brain's playbacks by its id, and reports on it until it ends."""
        with self._lock:
            self._playing[id] = playing
        # Here, on the link's thread and before the report's thread can end it, so it
        # starts before it ends, and before whatever the brain sends next. Not for a stream
        # the speaker refused at once - an announcement while a press has them silenced,
        # or any while the speaker can't open - which says nothing, so mustn't end the
        # orb's thinking. One already done here was refused: a stream's end comes later,
        # on this same thread. Worked out once, so its end is told only if its start was.
        playing.counted = playing.spoken and not playing.playback.done
        if playing.counted:
            self._orb_states.speaking_started()
        threading.Thread(target=self._report, args=(id, playing), daemon=True, name=f"played-{id}").start()

    def _report(self, id: str, playing: _FromBrain):
        """
        Tells the brain how far its music has got each second, and when any of its playbacks
        ends - and times a reply's start, for the wake it answers (see _time_reply).
        """
        playback = playing.playback
        # Nova's spoken reply is streamed, where its chimes are sounds.
        if playing.kind == "reply" and playing.pieces is not None:
            self._time_reply(playback)
        while not playback.wait(PROGRESS_EVERY):
            if playing.kind == "music":
                self.link.send("progress", id=id, position=playback.position)
        playing.let_go()
        # Not before the brain has heard of a wake which stopped it. Told the other
        # way round, the brain would take a reply talked over for one which had
        # finished, and the wake for a new request.
        with self._waking:
            pass
        # Before the brain is told, which answers with whatever comes next - a question to
        # listen to, say - and the orb must not still be speaking then.
        if playing.counted:
            self._orb_states.speaking_ended()
        with self._lock:
            if self._playing.get(id) is playing:
                del self._playing[id]
            self.link.send("played", id=id, stopped=playback.stopped, position=playback.position)

    def _time_reply(self, playback: Playback):
        """
        Marks the last wake's reply as the speaker starts to play it, which is when the
        user starts to hear the answer - not as its first audio arrives, which can be a
        while before.

        Args:
            playback: The reply.
        """
        # The wake it's the reply to, so a wake word said again as it starts isn't given it.
        with self._lock:
            timeline = self._timeline
        # Looked at as often as the speaker takes more audio.
        while not playback.position and not playback.wait(BLOCK_SECONDS):
            pass
        # Over before any of it played - talked over, most likely.
        if not playback.position:
            return
        heard = time.monotonic()
        with self._lock:
            if timeline is not None and self._timeline is timeline:
                self._timeline.mark("reply_audio", at=heard)
                self._save_timeline()

    def _on_connected(self, connected: bool):
        """Called on the link's own thread each time the brain is reached, or lost."""
        if not connected:
            # Nobody is left to say whether the music still plays, so the menu says Play or pause.
            self._music_playing = None
            # Nothing the brain was doing will end now, so the orb can't wait for it to.
            self._orb_states.lost()
            self._forget_the_brain()
            self._tray_changed()
            # A transfer is bound to the connection it came on, so it can't go on on the next.
            self._receiver = self._receiving = None
            return
        # First, as the new code's helper is waiting for it to confirm itself.
        self._report_update()
        # A new brain, or the same one started again, has neither list yet.
        self._connection += 1
        self._apps_wanted.set()
        self._windows_wanted.set()
        self._whereabouts_wanted.set()
        self._tray_changed()
        # What Feishin is doing, which this brain may never have heard, as it only changes now and then.
        with self._feishin_lock:
            if self._feishin is not None and self._feishin_said is not None:
                self.link.send("feishin_state", state=self._feishin_said)
        # Whether another program has the shortcut, taken or not, so a brain which has just
        # started hears it too. Not under _lock: the tray's own thread tells it as well.
        if self.tray is not None:
            self._tell_brain_shortcut_taken()
        # What is wrong with the microphone, if anything is, for the brain's settings page.
        self._tell_brain_of_microphone(connecting=True)
        with self._lock:
            # The brain takes over whatever is still ringing, which it hears is - having
            # been off as it came due, it wouldn't know to ring it otherwise. It's only
            # quietened, and the report forgotten, once the brain says it has saved
            # them (see _away_settled): a brain lost before then may never have, and the
            # next would never hear of them, so an alarm would stop early. The brain
            # starts ringing it before it says so, so for that moment both ring it.
            report = {**self.alarms.away_report(), "ringing": self.ringer.ringing_ids()}
            if self.link.send("away", **report):
                self._handing_over = report
                self.link.expect("away_settled", SETTLE_WAIT)
        # Whether or not the canceller is ready, so a brain which has just started knows.
        self._tell_echo_ready(connecting=True)

    def _take_conversation(self, message: Dict, payload: bytes):
        """The brain says a conversation has started or ended here - see _set_conversation."""
        on = message.get("on")
        if not isinstance(on, bool):
            logger.warning(f"The brain sent a conversation which isn't on or off: {ascii(on)[:40]}")
            return
        self._set_conversation(on)

    def _set_conversation(self, on: bool, lost: bool = False):
        """
        Starts or ends a conversation. A push-to-talk satellite holds its microphone and
        speaker open for as long as it lasts, with the echo canceller taking its own sound
        out of what it hears - they were opened afresh, so it starts again - and unmutes
        Windows' microphone as a press does, which a turn's end no longer mutes again.
        Ending it lets all of that go, and the microphone is as an ordinary press leaves it,
        muted again if the press had unmuted it. A wake word satellite only notes it: it
        has both open already, and its canceller is always on. Either way an open recording
        which is still going ends with it, so the orb isn't left listening.

        Args:
            on: True as it starts, False as it ends - or as the brain is lost.
            lost: Whether it ends because the brain is, in which case an open recording is
                left going, to end as "dropped" when its next piece can't be sent, which
                says the brain can't be reached - ended here it would end silently or
                not, by which was looked at first.
        """
        with self._conversation_lock:
            if on == self._conversing:
                return
            self._conversing = on
            if self.push_to_talk:
                if on:
                    self.microphone.hold()
                    self.speaker.hold()
                    # After both are open, as it's their opening which makes it start again.
                    if self.echo is not None:
                        self.echo.engaged = True
                else:
                    if self.echo is not None:
                        self.echo.engaged = False
                    self.microphone.release()
                    self.speaker.release()
        if on:
            self._unmute_windows()
        else:
            with self._lock:
                recording = None if lost else self._recording
                if recording is not None and recording.open and not recording.is_set():
                    # As _stop_listening does, but with nothing to answer, so the orb is
                    # let go of rather than left thinking.
                    self._orb_states.listening_ended(False)
                    recording.set()
            self._mute_mic_again()
        # So the brain hears it now, not at the next look.
        self._tell_echo_ready()
        logger.info(f"A conversation has {'started' if on else 'ended'} here")

    def _tell_echo_ready(self, connecting: bool = False):
        """
        Tells the brain whether the echo canceller has lined the speaker up with the
        microphone and is taking Nova's own sound out - when the brain is reached, and each
        time that changes. False where there's none, or while it isn't engaged. And whether
        it's ready because the microphone doesn't hear the speaker at all, as with headphones
        on: only then may the voice cut in at a computer - see Session._voice_cuts_in_here.

        Args:
            connecting: Whether the brain has just been reached, and is told whatever it is.
        """
        with self._echo_lock:
            ready = self.echo is not None and self.echo.ready
            unheard = ready and self.echo.unheard
            if (ready, unheard) == self._echo_told and not connecting:
                return
            link = self.link
            # Not noted as told if it wasn't sent, so the next look tries again.
            if link is not None and link.send("echo_ready", ready=ready, **({"unheard": True} if unheard else {})):
                self._echo_told = (ready, unheard)

    def _take_quiet(self, message: Dict, payload: bytes):
        """
        The brain says Nova has started, or stopped, speaking on another satellite, so
        this one ignores the wake word meanwhile - see QUIET_MOST and QUIET_AFTER. A press
        is deliberate, so it still works.
        """
        now = time.monotonic()
        if message.get("on") is True:
            self._quiet_until = now + QUIET_MOST
        else:
            self._quiet_until = min(self._quiet_until, now + QUIET_AFTER)

    def _take_now_playing(self, message: Dict, payload: bytes):
        """
        The brain says what this satellite's music is doing, for Windows' media controls
        to show: the cover with it only when it's a new one, as the payload, or none now.
        """
        state = message.get("state")
        if state in ("playing", "paused", "stopped"):
            # Whether or not there are media controls to show it on: the tray's menu says
            # Play or Pause by it.
            self._music_playing = state == "playing"
            self._tray_changed()
        # Set to Feishin, Feishin shows its own music, and nothing of Nova's is shown.
        if self.media is None or self._feishin is not None:
            return
        if state not in ("playing", "paused", "stopped"):
            logger.warning(f"The brain sent a now_playing which isn't playing, paused or stopped: "
                           f"{ascii(state)[:40]}")
            return
        names = [message.get(name) for name in ("track", "artist", "album")]
        names = [name if isinstance(name, str) else "" for name in names]
        if "cover" not in message:
            cover = UNCHANGED
        else:
            cover = payload if message["cover"] is True and payload else None
        self.media.show(state, *names, cover=cover)

    def _media_pressed(self, action: str):
        """
        A button of Windows' media controls, on a thread of Windows': passed on to the brain to act
        on - unless the music plays in Feishin, whose own media session has the keys.
        """
        if self._feishin is not None:
            logger.info(f"Media button: {action}, left to Feishin")
            return
        logger.info(f"Media button: {action}")
        link = self.link
        if link is None or not link.send("media", action=action):
            logger.info("The brain can't be reached, so the media button does nothing")
            if link is not None:
                # Somebody is at the computer, so the brain is tried now, for the next one -
                # where just after a sleep the link would let a moment go by first.
                link.hurry()

    def _forget_the_brain(self):
        """
        Stops what the brain was playing, which nothing will now come to finish or
        stop - and says the brain can't be reached, if it went with the user waiting
        for its answer and the computer awake.
        """
        # Nothing is left to say the other satellite has stopped speaking.
        self._quiet_until = 0.0
        # Nor to play the music, which stops below with the rest.
        if self.media is not None:
            self.media.show("stopped", "", "", "")
        with self._lock:
            playing, self._playing = list(self._playing.values()), {}
            # Nobody is left to hear a follow-up.
            self._listen_from = None
            # Nor to say it has what it was told on connecting, which it may never have
            # saved - so what rings from the copy rings on, and the report is kept, for
            # the next brain.
            self._handing_over = None
            waiting, self._turn_open = self._turn_open and not self._stopping, False
            # Whether the turn went with a sleep, which nobody is waiting on the answer to.
            slept = waiting and self.link.slept_since(self._turn_from)
            if waiting:
                self._save_timeline(outcome="slept" if slept else "no_brain")
        for each in playing:
            each.playback.stop()
            each.let_go()
        # Nobody is left to end a conversation, or to hear it: the devices it held open
        # are let go, and an open recording ends.
        self._set_conversation(False, lost=True)
        # Nobody is left to end the turn which a press opened the microphone for.
        self._mute_mic_again()
        if waiting:
            # After the brain's own sounds have stopped, so it isn't stopped with them.
            # It lets the alarms ring again too.
            self._tell_of_the_lost_turn(slept)
            return
        # The brain may have silenced the alarms while it talked to the user, and can't
        # let them ring again now - when the satellite's own copy may need to.
        self.speaker.allow("announcement")

    def _ring_when_due(self):
        """Rings what falls due in the alarm copy, for as long as the brain can't be reached to ring it."""
        while not self._finished.wait(FALLBACK_CHECK):
            try:
                # Under the lock, so nothing starts ringing just as the brain is reached.
                with self._lock:
                    if not self.link.connected:
                        self.ringer.check(time.time())
            except Exception:
                logger.exception("Couldn't check the alarm copy")
            try:
                # Looked at here, on a thread which is already waking every second, rather than
                # on one of its own: the canceller is ready some seconds after it's engaged.
                self._tell_echo_ready()
            except Exception:
                logger.exception("Couldn't tell the brain whether the echo canceller is ready")

    def _note_start(self) -> bool:
        """
        Leaves RUNNING_MARK, which _clean_up takes away, saying where the press listener
        is if there is one - it's started before this is called.

        Returns:
            Whether the last run left one too, so never stopped properly - which the
            brain is told, and tells the user's phone.
        """
        try:
            unclean = storage.load_json(RUNNING_MARK) is not None
        except (OSError, ValueError):
            # Half written as the power went, most likely - which is a restart too.
            unclean = True
        try:
            mark = {"started_at": time.time()}
            if self.press_listener is not None:
                # Where a second launch of the app finds this one, to ask it to open its page.
                mark["press_port"] = self.press_listener.port
                if self.press_listener.quit_key is not None:
                    # Where an update's or a deploy's stop finds the key to ask it to end with
                    # (stop_nova.ps1): in this account's own data folder, which no other can read.
                    mark["quit_key"] = self.press_listener.quit_key
            storage.save_json(RUNNING_MARK, mark)
        except OSError as e:
            logger.warning(f"Couldn't note that the satellite is running: {e}")
        return unclean

    def _clean_up(self):
        """
        Closes everything down in order: the brain first, so nothing more arrives to
        play, then what rings, and only then the speaker and the microphone.
        """
        self._stopping = True
        self._finished.set()
        self._mic_changed.set()
        # So the list threads see it now, not at their next look.
        self._apps_wanted.set()
        self._windows_wanted.set()
        self._whereabouts_wanted.set()
        if self.press_listener is not None:
            # First, so no press arrives to start a recording of a satellite shutting down.
            self.press_listener.close()
        if self.link is not None:
            if self._quit:
                # Before the connection closes, so the brain doesn't keep the music for a Nova
                # started again soon after: his Quit stops it as a closed lid does. With no brain
                # to tell, nothing was playing through it.
                self.link.send("quitting")
            self.link.stop()
        # Feishin plays on: only the link to it is closed.
        with self._feishin_lock:
            remote, self._feishin = self._feishin, None
        if remote is not None:
            remote.stop()
        if self.tray is not None:
            # On this thread, as it waits for the tray's, even if a menu choice has closed it
            # already - closing it again is safe.
            self.tray.close()
        if self.media is not None:
            self.media.close()
        if self.hello is not None:
            self.hello.close()
        if self.system_volume is not None:
            if self._quit:
                self._end_mic_mute_as_quit()
            # Never left open by a press past the satellite's own end.
            self._mute_mic_again()
            self.system_volume.close()
        if self.orb is not None:
            self.orb.close()
        self.ringer.quiet()
        with self._lock:
            self._save_timeline()
        self.speaker.close()
        self.microphone.close()
        # Last, once nothing feeds it: see PlayedAudio.close.
        if self.echo is not None:
            self.echo.close()
        # Stopped properly, so the next start isn't taken for a restart after a problem.
        try:
            os.remove(RUNNING_MARK)
        except OSError:
            pass
        logger.info("Shut down cleanly")


# What a satellite exits with when it can't start until something is put right - its
# password, a mistake in its settings - having said what in its log: the brain's own number
# for the same thing (see backend.py). systemd doesn't start a Pi's again for it
# (RestartPreventExitStatus in nova-satellite.service), as it would only fail the same way,
# every ten seconds for ever. A computer only ends with it when its icon couldn't be shown to
# say what's wrong, and its launcher, which has the same number, then says so in a box.
NOT_STARTED_EXIT_STATUS = 78


class NotSetUp(ConfigError):
    """
    A satellite with no brain to connect to yet: no address for it, or no password.

    Attributes:
        shown: The same in a few words, for a computer's icon to say - see CantStart.
        file: The file it is to be put right in, by its whole path.
    """

    def __init__(self, said: str, shown: str, file: str):
        super().__init__(said)
        self.shown = shown
        self.file = file


class CantStart:
    """
    What a computer shows in the satellite's place when Nova can't start until something is
    put right: its grey icon in the tray or the menu bar, which says what, with a menu of
    Restart Nova and Quit. It stays until one of them is chosen, so the launcher is never
    part way through a long wait when the file has been put right; and it is run, stopped
    and told of a Quit as a satellite is, so whatever runs a satellite runs this.
    """

    def __init__(self, shown: str, file: str):
        """
        Args:
            shown: What's wrong in a few words, e.g. "No password".
            file: The file it is to be put right in, by its whole path.
        """
        self._shown = shown
        self._file = file
        self._exit_code: Optional[int] = None
        self._asked = threading.Event()
        # There's no shortcut, so nothing is ever pressed or taken.
        if _on_mac():
            self.tray = Tray(self._app_state, self._menu_chosen, lambda: None, lambda taken: None,
                             MAC_ICONS_FOLDER, icon_files=MAC_ICON_FILES)
        else:
            self.tray = Tray(self._app_state, self._menu_chosen, lambda: None, lambda taken: None, ICONS_FOLDER)

    def _app_state(self, opening: bool = False) -> AppState:
        """Gives what the tray shows: not connected, nothing which works, and why Nova can't start."""
        return AppState(connected=False, mic_muted=None, playing=None, shortcut=None, page=False,
                        at_logon=not os.path.exists(NO_LOGON_MARK), music=False, mac=_on_mac(),
                        reason="cant_start", detail=self._shown, file=self._file)

    def _menu_chosen(self, choice: str):
        """
        Ends with the launcher's code for Restart Nova or Quit, on the tray's own thread. The
        icon is run()'s to take away, at once: the tray may call this before it has even
        been handed back to __init__.
        """
        code = {"restart": RESTART_CODE, "quit": QUIT_CODE}.get(choice)
        if code is None:
            return
        logger.info(f"{'Quit' if code == QUIT_CODE else 'Restart Nova'} was chosen in the menu of a Nova which "
                    f"couldn't start")
        self.stop(code)

    def run(self):
        """
        Keeps the icon up until stopped.

        Raises:
            SystemExit: Once stopped, with the code it was stopped with - RESTART_CODE or
                QUIT_CODE from the menu, which the launcher reads.
        """
        try:
            # In short waits, as a signal's handler - Ctrl+C, where Nova is run by hand - only
            # runs between them.
            while not self._asked.wait(1):
                pass
        finally:
            self.tray.close()
        raise SystemExit(self._exit_code)

    def stop(self, code: int = 0):
        """Has run() end with this code, from any thread - the first stop's, or a Quit's, as Satellite.stop."""
        if self._exit_code is None or code == QUIT_CODE:
            self._exit_code = code
        self._asked.set()

    def quitting(self):
        """The stop which follows is the user's Quit, which a satellite needs to know: here there's nothing to end."""

    def shutdown(self, *args):
        """Ctrl+C or a stop signal: ends run() from inside, as Satellite.shutdown does."""
        raise SystemExit(0)

    def _open_page(self):
        """The app was opened again on a Mac: with no brain there's no page to open, and the icon says why."""


def not_started(problem: ConfigError) -> CantStart:
    """
    Logs why the satellite can't start, and what to do about it, in one line - it was the
    last line of a traceback, in the journal or the launcher's copy of stderr alone. A
    computer then shows its grey icon saying so, for as long as it takes; a Pi, or a computer
    whose icon can't be shown, exits with NOT_STARTED_EXIT_STATUS.

    Args:
        problem: What's wrong, in a sentence which names the file and the setting.

    Returns:
        What shows the icon, to be run in the satellite's place.
    """
    said = str(problem).rstrip()
    said += "" if said.endswith((".", "?")) else "."
    said += " Nova hasn't started: put that right in the file"
    if not _on_a_computer():
        logger.error(f"{said}, then start it again.")
        sys.exit(NOT_STARTED_EXIT_STATUS)
    # A mistake in the settings has a sentence too long for the icon, which names the file
    # and leaves the rest to the log.
    shown = CantStart(getattr(problem, "shown", "A mistake"), getattr(problem, "file", paths.CONFIG_FILE))
    if not shown.tray.available:
        # Last, as the launcher shows the user the last line written before this exit.
        logger.error(f"{said}. Its icon couldn't be shown either, so it has stopped.")
        sys.exit(NOT_STARTED_EXIT_STATUS)
    logger.error(f"{said}, then choose Restart Nova in its icon's menu.")
    return shown


def _make() -> Union[Satellite, CantStart]:
    """
    Makes the satellite from this install's settings, or what says why it can't start - see
    not_started.

    Raises:
        SystemExit: With 1, on a Mac whose icon couldn't be made - or as not_started raises it.
    """
    try:
        made = Satellite(Config())
    except ConfigError as e:
        return not_started(e)
    if _on_mac() and made.push_to_talk and made.tray is None:
        # On a Mac the icon holds the shortcut, the menu and Quit, so without it Nova would
        # run for the whole session with no way to make it listen and none to end it. The
        # icon is made once, in its first five seconds, and at login, with everything else
        # starting, the main thread can be too busy for that: so it ends as an error, which
        # the launcher starts it again for two seconds later - and tells the user of, should
        # it happen three times in a row.
        logger.error("Nova's icon couldn't be put in the menu bar, so it has stopped rather than run unseen, "
                     "with no shortcut and no Quit. It is started again by itself.")
        sys.exit(1)
    return made


def _run_on_mac() -> int:
    """
    Runs the satellite on a Mac. AppKit's loop has the main thread - for the menu bar, the
    shortcut, the orb and Now Playing - and the satellite is made, runs and closes down on a
    thread of its own; mac_main.run stops it on SIGINT and SIGTERM. Opening the app again
    opens the settings page, on a thread of its own too, as opening waits for the Mac and
    the main thread mustn't.

    Returns:
        What the process exits with - see mac_main.run.
    """
    def reopen(made: "Satellite"):
        threading.Thread(target=made._open_page, daemon=True, name="reopen").start()

    # macOS ending the app (a log out, a restart, a Quit from Activity Monitor) is a Quit, so
    # the launcher ends rather than starting the satellite again - and where macOS itself asked
    # the app to end, the satellite is told it is one, which ends a mute of the microphone by Nova.
    return mac_main.run(_make, on_reopen=reopen, terminate_code=QUIT_CODE,
                        on_terminate=lambda made: made.quitting())


# The satellite's log, in the logs folder: the file the README and the soak monitor point to.
# It was OLD_LOG_NAME, from a name the project had before Nova.
LOG_NAME = "satellite.log"
OLD_LOG_NAME = "smart_assistant.log"


def _move_old_log(folder: str) -> bool:
    """
    Moves an install's log, and the trimmed copies kept beside it, from OLD_LOG_NAME to
    LOG_NAME the first time the satellite starts under the new name - so its history stays
    in the one file a user is sent to, and no file of the old name is left lying beside it.
    Once there is a log of the new name nothing is moved: code from before, after an update
    taken back, writes the old name again for a while, and that is left as it is rather than
    put in the middle of the new one.

    Args:
        folder: The logs folder.

    Returns:
        Whether anything was moved.
    """
    if os.path.exists(os.path.join(folder, LOG_NAME)):
        return False
    moved = False
    for suffix in [""] + [f".{number}" for number in range(1, OLD_LOGS_KEPT + 1)]:
        old, new = os.path.join(folder, OLD_LOG_NAME + suffix), os.path.join(folder, LOG_NAME + suffix)
        if os.path.exists(old) and not os.path.exists(new):
            try:
                os.rename(old, new)
                moved = True
            except OSError:
                # Left where it is, and the log starts afresh: nothing is lost.
                pass
    return moved


def main():
    """Runs the satellite until it is stopped, or says why it can't start."""
    paths.make_folders()
    moved = _move_old_log(paths.LOGS_DIR)
    setup_logging(os.path.join(paths.LOGS_DIR, LOG_NAME))
    if moved:
        logger.info(f"Moved the log from {OLD_LOG_NAME}, its name before 1.0.0, to {LOG_NAME}")
    # The satellite's password, the one secret it keeps - see paths.py.
    paths.load_secrets()
    if sys.platform == "darwin":
        sys.exit(_run_on_mac())
    try:
        satellite = _make()
        # Ctrl+C and systemd's stop both end the main loop - see Satellite.shutdown.
        signal.signal(signal.SIGINT, satellite.shutdown)
        signal.signal(signal.SIGTERM, satellite.shutdown)
        satellite.run()
    except Exception:
        # Anything else may not happen again, so it's left for systemd, or the launcher, to
        # start it again - with the traceback in the satellite's log too, as setup_logging
        # only catches other threads'.
        logger.exception("Nova stopped on an error it didn't expect")
        sys.exit(1)


if __name__ == "__main__":
    main()
