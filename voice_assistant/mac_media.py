"""
Mac Media Module.

Nova's music in the Mac's Now Playing, as windows_media.py shows it in Windows' media
controls - see docs/superpowers/specs/2026-11-26-mac-app-design.md. The brain says what the
satellite's music is doing (now_playing), and this shows it as the Mac's now-playing music:
the track, artist, album and cover, playing or paused, in Control Centre's Now Playing and
on the lock screen. Stopped, it's cleared. The media keys (F7 to F9 on a Mac keyboard,
AirPods' presses) and Now Playing's buttons then come here, and go to the brain as media.

It goes through MediaPlayer's MPNowPlayingInfoCenter and MPRemoteCommandCenter by PyObjC,
which is only on the Mac: imported on first use, and only on darwin, so the Pi and the brain
never need it. Without it, or off a Mac, MacMedia does nothing and says it isn't available,
and the satellite's hello says it has no media controls.

MediaPlayer is used on the main thread, which on a Mac runs AppKit's loop (mac_main.py), so
each change is handed there through mac_main.on_main - by a thread of MacMedia's own, so
the satellite never waits on the main thread to show its music. While the main thread is
held, only the newest of what's asked is kept, and shown once it's free.
"""

import logging
import queue
import sys
import threading
from typing import Any, Callable, Optional, Tuple

from voice_assistant import mac_main
from voice_assistant.windows_media import UNCHANGED

logger = logging.getLogger(__name__)

# The most seconds a change waits for the main thread before it's given up on, and logged.
MEDIA_WAIT = 2

# The most seconds close waits for the last change and the release of the buttons.
CLOSE_WAIT = 5

# MPNowPlayingPlaybackState's values.
STATE_PLAYING = 1
STATE_PAUSED = 2
STATE_STOPPED = 3

# MPRemoteCommandHandlerStatusSuccess, which each button's handler answers with.
HANDLED = 0

# The remote commands Nova takes, by the name _MediaPlayer gives each, and what each is sent
# to the brain as. togglePlayPause (the play/pause key) is worked out from what's shown.
ACTIONS = {"play": "play", "pause": "pause", "nextTrack": "next", "previousTrack": "previous"}
TOGGLE = "togglePlayPause"


class _MediaPlayer:
    """
    The few parts of MediaPlayer MacMedia uses, imported when this is made - which raises
    ImportError where PyObjC's MediaPlayer isn't installed. Every method is called only on
    the main thread, through mac_main.on_main. Tests give MacMedia a fake of this instead.
    """

    def __init__(self):
        import AppKit
        import Foundation
        import MediaPlayer

        self._appkit = AppKit
        self._foundation = Foundation
        self._mp = MediaPlayer
        self._targets = []
        # Whether the last cover couldn't be read, so one which keeps failing is logged once.
        self._cover_failing = False

    def set_now_playing(self, track: str, artist: str, album: str, cover: Optional[bytes], playing: bool) -> None:
        """
        Shows the music in Now Playing.

        Args:
            track: What's playing.
            artist: Who it's by.
            album: What it's from.
            cover: The cover's picture, or None for none.
            playing: Whether it's playing, else paused.
        """
        mp = self._mp
        info = {
            mp.MPMediaItemPropertyTitle: track,
            mp.MPMediaItemPropertyArtist: artist,
            mp.MPMediaItemPropertyAlbumTitle: album,
            mp.MPNowPlayingInfoPropertyPlaybackRate: 1.0 if playing else 0.0,
        }
        artwork = self._artwork(cover)
        if artwork is not None:
            info[mp.MPMediaItemPropertyArtwork] = artwork
        center = mp.MPNowPlayingInfoCenter.defaultCenter()
        center.setNowPlayingInfo_(info)
        center.setPlaybackState_(STATE_PLAYING if playing else STATE_PAUSED)

    def _artwork(self, cover: Optional[bytes]):
        """
        The cover as Now Playing's artwork, or None for none - also when the picture can't be
        read, which is logged once until a cover can be read again.
        """
        if not cover:
            return None
        data = self._foundation.NSData.dataWithBytes_length_(cover, len(cover))
        image = self._appkit.NSImage.alloc().initWithData_(data)
        if image is None:
            if not self._cover_failing:
                logger.warning("Couldn't read the cover for the Mac's Now Playing")
            self._cover_failing = True
            return None
        self._cover_failing = False
        # On a Mac artwork is made from a handler giving the picture at a size; the one
        # picture is given at any size, and Now Playing scales it.
        return self._mp.MPMediaItemArtwork.alloc().initWithBoundsSize_requestHandler_(
            image.size(), lambda size: image)

    def clear(self) -> None:
        """Takes the music out of Now Playing, and says it's stopped."""
        center = self._mp.MPNowPlayingInfoCenter.defaultCenter()
        center.setNowPlayingInfo_(None)
        center.setPlaybackState_(STATE_STOPPED)

    def listen(self, on_command: Callable[[str], None]) -> None:
        """
        Takes the play, pause, play/pause, next and previous commands, from the media keys
        and Now Playing's buttons.

        Args:
            on_command: Called on the main thread with the command's name ("play", "pause",
                "togglePlayPause", "nextTrack" or "previousTrack"), so it mustn't wait long.

        Raises:
            Exception: Whatever MediaPlayer raised, once the commands already taken are let
                go again, so a listen which fails part-way leaves none taken.
        """
        center = self._mp.MPRemoteCommandCenter.sharedCommandCenter()
        commands = {"play": center.playCommand(), "pause": center.pauseCommand(),
                    TOGGLE: center.togglePlayPauseCommand(), "nextTrack": center.nextTrackCommand(),
                    "previousTrack": center.previousTrackCommand()}
        added = []
        try:
            for name, command in commands.items():
                command.setEnabled_(True)
                added.append((command, command.addTargetWithHandler_(self._handler(name, on_command))))
        except Exception:
            for command, target in added:
                try:
                    command.removeTarget_(target)
                except Exception:
                    logger.debug("Couldn't let go of a media key after a failed listen", exc_info=True)
            # Every one, as the one which failed may have been enabled already.
            for command in commands.values():
                try:
                    command.setEnabled_(False)
                except Exception:
                    logger.debug("Couldn't disable a media key after a failed listen", exc_info=True)
            raise
        self._targets.extend(added)

    @staticmethod
    def _handler(name: str, on_command: Callable[[str], None]):
        """A command's handler, passing on its name; always answered as handled."""
        def handle(event):
            on_command(name)
            return HANDLED
        return handle

    def release_keys(self) -> None:
        """
        Lets go of the commands, disabled with no target, so macOS sends the media keys to another
        app's music - Feishin's, while Nova's music plays there. listen takes them again.
        """
        targets, self._targets = self._targets, []
        for command, target in targets:
            command.removeTarget_(target)
            command.setEnabled_(False)

    def release(self) -> None:
        """Lets go of the commands and takes the music out of Now Playing, as the satellite stops."""
        self.release_keys()
        self.clear()


def _load_backend():
    """MediaPlayer's parts, on a Mac with PyObjC's MediaPlayer installed - else None, said in the log."""
    if sys.platform != "darwin":
        return None
    try:
        return _MediaPlayer()
    except ImportError as e:
        logger.info(f"PyObjC's MediaPlayer isn't installed, so Nova's music isn't shown in Now Playing ({e})")
    except Exception as e:
        logger.warning(f"MediaPlayer couldn't be loaded, so Nova's music isn't shown in Now Playing ({e})")
    return None


class MacMedia:
    """
    Nova's music in the Mac's Now Playing, for as long as the satellite runs: shows what the
    brain says the music is doing, and passes on the media keys pressed. Has the same
    interface as WindowsMedia.
    """

    def __init__(self, on_button: Callable[[str], None], backend: Optional[Any] = None):
        """
        Args:
            on_button: Called with "play", "pause", "next" or "previous" for each of those
                pressed, in the order pressed - on a thread of MacMedia's own, never the main
                thread, so sending it to the brain over a bad network never holds the menu
                or the orb.
            backend: MediaPlayer's parts, as _MediaPlayer has them - left out, they're loaded,
                on a Mac with PyObjC's MediaPlayer installed. Tests give a fake.
        """
        self._on_button = on_button
        self._backend = backend if backend is not None else _load_backend()
        self._ready = False
        # Whether it last showed playing, which the play/pause key's toggle follows.
        self._playing = False
        # The last cover's picture, which a show with UNCHANGED shows again.
        self._cover: Optional[bytes] = None
        # Whether the last change failed, so a display which keeps failing is logged once.
        self._failing = False
        # The newest show not yet handed to the main thread, as (state, track, artist, album,
        # cover); whether one is being handed over now; and whether close has been called.
        self._changed = threading.Condition()
        self._wanted: Optional[Tuple[str, str, str, str, Optional[bytes]]] = None
        # Whether the media keys are wanted, set by release_keys and take_keys, and whether they're taken,
        # which only MacMedia's thread changes.
        self._keys_wanted = True
        self._keys_taken = True
        self._busy = False
        self._closing = False
        self._worker: Optional[threading.Thread] = None
        # The buttons pressed, passed on by a thread of their own; None at close ends it.
        self._presses: "queue.Queue[Optional[str]]" = queue.Queue()
        self._passer: Optional[threading.Thread] = None
        if self._backend is None:
            return
        try:
            mac_main.on_main(lambda: self._backend.listen(self._command), wait=mac_main.MAIN_WAIT)
        except Exception as e:
            logger.warning(f"The Mac's media keys couldn't be taken, so Nova's music isn't shown in Now Playing: {e}")
            if isinstance(e, TimeoutError):
                # The listen may be under way still, and finish once the main thread is free:
                # a release is left to follow it there, not waited for, so the media keys
                # aren't left taken by a MacMedia which has given up.
                mac_main.later(self._backend.release, "Couldn't let go of the Mac's media keys")
            return
        self._ready = True
        self._worker = threading.Thread(target=self._serve, daemon=True, name="mac-media")
        self._worker.start()
        self._passer = threading.Thread(target=self._pass_on, daemon=True, name="mac-media-keys")
        self._passer.start()

    @property
    def available(self) -> bool:
        """Whether Nova's music can be shown - and so whether the hello says it has media controls."""
        return self._ready

    def show(self, state: str, track: str, artist: str, album: str, cover=UNCHANGED):
        """
        Shows what the music is doing, as the brain's now_playing says, without waiting for
        the main thread - see the module's docstring. Never raises: a display which fails is
        logged, once until it works again.

        Args:
            state: "playing", "paused" or "stopped" - which clears it.
            track: What's playing.
            artist: Who it's by.
            album: What it's from.
            cover: The new cover's picture, None to take the last away, or left out to
                keep it.
        """
        if not self._ready:
            return
        with self._changed:
            if self._closing:
                return
            if cover is UNCHANGED:
                cover = self._cover
            else:
                self._cover = cover or None
                cover = self._cover
            self._playing = state == "playing"
            self._wanted = (state, track, artist, album, cover)
            self._changed.notify_all()

    def release_keys(self):
        """
        Lets go of the media keys and Now Playing's buttons, for another app's music to have them -
        Feishin's, while the satellite's music plays there (docs/decisions/0046, point 6). Left
        taken, macOS can send them to Nova, which passes them on to nothing. Without waiting, in
        order with what's shown.
        """
        self._want_keys(False)

    def take_keys(self):
        """Takes the media keys back, as the music is Nova's again - see release_keys."""
        self._want_keys(True)

    def _want_keys(self, wanted: bool):
        if not self._ready:
            return
        with self._changed:
            if self._closing:
                return
            self._keys_wanted = wanted
            self._changed.notify_all()

    def close(self):
        """Lets go of the media keys and clears Now Playing, as the satellite stops."""
        if self._worker is None:
            return
        with self._changed:
            self._closing = True
            self._changed.notify_all()
        self._presses.put(None)
        self._worker.join(CLOSE_WAIT)

    def _settle(self, timeout: float) -> bool:
        """Waits until everything shown, and the keys, have been handed to the main thread; whether it was in time."""
        with self._changed:
            return self._changed.wait_for(
                lambda: self._wanted is None and self._keys_wanted == self._keys_taken and not self._busy, timeout)

    def _serve(self):
        """
        MacMedia's thread: hands each newest show to the main thread, then the keys let go or taken if
        that's wanted, and at close the release.
        """
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._wanted is not None or self._keys_wanted != self._keys_taken
                                       or self._closing)
                wanted, self._wanted = self._wanted, None
                keys = self._keys_wanted
                if wanted is None and self._closing:
                    closing = True
                else:
                    closing = False
                    self._busy = True
            if closing:
                self._on_main(self._backend.release, "Couldn't let go of the Mac's media keys")
                return
            if wanted is not None:
                self._show_now(*wanted)
            if keys != self._keys_taken:
                if keys:
                    done = self._on_main(lambda: self._backend.listen(self._command),
                                         "Couldn't take the Mac's media keys back")
                else:
                    done = self._on_main(self._backend.release_keys, "Couldn't let go of the Mac's media keys")
                with self._changed:
                    if done:
                        self._keys_taken = keys
                    elif self._keys_wanted == keys:
                        # Not tried again until it's wanted otherwise, so a main thread which refuses isn't
                        # asked over and over.
                        self._keys_wanted = self._keys_taken
            with self._changed:
                self._busy = False
                self._changed.notify_all()

    def _show_now(self, state: str, track: str, artist: str, album: str, cover: Optional[bytes]):
        """Shows what the music is doing, on the main thread."""
        if state == "stopped":
            work = self._backend.clear
        else:
            def work():
                self._backend.set_now_playing(track, artist, album, cover, state == "playing")
        if self._on_main(work, "Couldn't show Nova's music in the Mac's Now Playing", once=True):
            self._failing = False

    def _on_main(self, work: Callable[[], None], failed: str, once: bool = False) -> bool:
        """
        Has the main thread do work, waiting at most MEDIA_WAIT; whether it did.

        Args:
            work: What to do.
            failed: What's logged when it fails.
            once: Whether a failure is logged only once until work succeeds again.
        """
        try:
            mac_main.on_main(work, wait=MEDIA_WAIT)
            return True
        except Exception as e:
            if not (once and self._failing):
                logger.warning(f"{failed}: {e}")
            if once:
                self._failing = True
            return False

    def _command(self, name: str):
        """
        A media key or Now Playing button, on the main thread: the ones Nova acts on are handed
        to _pass_on's thread, so the main thread never waits on the brain.
        """
        # The toggle follows the brain's state as last shown, not what macOS thinks is playing.
        action = ("pause" if self._playing else "play") if name == TOGGLE else ACTIONS.get(name)
        if action is not None:
            self._presses.put(action)

    def _pass_on(self):
        """MacMedia's keys thread: passes on each button pressed, in turn, until close."""
        while True:
            action = self._presses.get()
            if action is None:
                return
            try:
                self._on_button(action)
            except Exception:
                logger.exception("Couldn't pass on a media key")
