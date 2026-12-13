"""
Mac Media Test
Checks how the Mac satellite shows Nova's music in the Mac's Now Playing and passes on its
media keys and buttons, against a fake of _MediaPlayer, MediaPlayer's side. The fake is only
ever called on a stand-in main thread, as on_main hands work there, so the tests also prove
nothing reaches it from the satellite's own threads. MediaPlayer itself is never imported:
it's only on a Mac.
"""

import logging
import queue
import threading
import time
import types

import pytest

from voice_assistant import mac_main, mac_media
from voice_assistant.mac_media import MacMedia
from voice_assistant.windows_media import UNCHANGED

COVER = b"\x89PNG cover"
OTHER = b"\x89PNG other"


@pytest.fixture
def main_thread(monkeypatch):
    """A stand-in main thread, which on_main hands work to as AppKit's loop would take it."""
    jobs = queue.Queue()

    def serve():
        while True:
            work = jobs.get()
            if work is None:
                return
            work()

    thread = threading.Thread(target=serve, daemon=True, name="fake-main")
    thread.start()
    monkeypatch.setattr(mac_main, "_is_main", lambda: threading.current_thread() is thread)
    monkeypatch.setattr(mac_main, "_post", jobs.put)
    yield thread
    jobs.put(None)
    thread.join(2)


class FakeMediaPlayer:
    """Stands in for _MediaPlayer: notes each call, and that it came on the main thread."""

    def __init__(self, main):
        self.main = main
        self.calls = []
        self.on_command = None
        self.failing = False

    def _note(self, *call):
        assert threading.current_thread() is self.main, "MediaPlayer was called off the main thread"
        self.calls.append(call)

    def set_now_playing(self, track, artist, album, cover, playing):
        if self.failing:
            raise OSError("Now Playing refused it")
        self._note("now_playing", track, artist, album, cover, playing)

    def clear(self):
        self._note("clear")

    def listen(self, on_command):
        self._note("listen")
        self.on_command = on_command

    def release(self):
        self._note("release")

    def release_keys(self):
        self._note("release_keys")


@pytest.fixture
def fake(main_thread):
    return FakeMediaPlayer(main_thread)


def until(check):
    """Waits up to two seconds for check to be true; whether it was."""
    deadline = time.monotonic() + 2
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    return check()


def shown(media):
    """Waits until the media's thread has shown everything asked of it."""
    assert media._settle(2)


def test_playing_is_shown_with_its_cover(fake):
    media = MacMedia(lambda action: None, backend=fake)
    assert media.available
    media.show("playing", "Song", "Singer", "Record", COVER)
    shown(media)
    assert fake.calls == [("listen",), ("now_playing", "Song", "Singer", "Record", COVER, True)]
    media.close()
    assert fake.calls[-1] == ("release",)


def test_unchanged_keeps_the_last_cover(fake):
    media = MacMedia(lambda action: None, backend=fake)
    media.show("playing", "Song", "Singer", "Record", COVER)
    shown(media)
    media.show("paused", "Song", "Singer", "Record")
    shown(media)
    media.show("playing", "Next", "Singer", "Record", UNCHANGED)
    shown(media)
    assert fake.calls[-2:] == [("now_playing", "Song", "Singer", "Record", COVER, False),
                               ("now_playing", "Next", "Singer", "Record", COVER, True)]
    media.close()


def test_none_takes_the_cover_away(fake):
    media = MacMedia(lambda action: None, backend=fake)
    media.show("playing", "Song", "Singer", "Record", COVER)
    shown(media)
    media.show("playing", "Spoken", "Someone", "", None)
    shown(media)
    media.show("playing", "Spoken", "Someone", "")
    shown(media)
    assert fake.calls[-2:] == [("now_playing", "Spoken", "Someone", "", None, True)] * 2
    media.close()


def test_a_new_cover_replaces_the_last(fake):
    media = MacMedia(lambda action: None, backend=fake)
    media.show("playing", "Song", "Singer", "Record", COVER)
    shown(media)
    media.show("playing", "Other", "Singer", "Album", OTHER)
    shown(media)
    media.show("paused", "Other", "Singer", "Album")
    shown(media)
    assert fake.calls[-1] == ("now_playing", "Other", "Singer", "Album", OTHER, False)
    media.close()


def test_stopped_clears_it(fake):
    media = MacMedia(lambda action: None, backend=fake)
    media.show("playing", "Song", "Singer", "Record", COVER)
    shown(media)
    media.show("stopped", "", "", "")
    shown(media)
    assert fake.calls[-1] == ("clear",)
    media.close()


def test_the_keys_are_let_go_and_taken_again(fake):
    # Music played in Feishin: Nova lets the media keys go, so macOS sends them to Feishin, and takes them back
    # once the music is Nova's again - each once, in order with what's shown.
    media = MacMedia(lambda action: None, backend=fake)
    media.show("stopped", "", "", "", None)
    media.release_keys()
    media.release_keys()
    shown(media)
    assert fake.calls == [("listen",), ("clear",), ("release_keys",)]
    media.take_keys()
    media.take_keys()
    shown(media)
    assert fake.calls[3:] == [("listen",)]
    media.release_keys()
    shown(media)
    media.close()
    assert fake.calls[4:] == [("release_keys",), ("release",)]


def test_letting_the_keys_go_removes_and_disables_every_command():
    commands = {name: FakeCommand() for name in ("play", "pause", "toggle", "next", "previous")}
    center = types.SimpleNamespace(
        playCommand=lambda: commands["play"], pauseCommand=lambda: commands["pause"],
        togglePlayPauseCommand=lambda: commands["toggle"], nextTrackCommand=lambda: commands["next"],
        previousTrackCommand=lambda: commands["previous"])
    player = object.__new__(mac_media._MediaPlayer)
    player._mp = types.SimpleNamespace(
        MPRemoteCommandCenter=types.SimpleNamespace(sharedCommandCenter=lambda: center))
    player._targets = []
    player.listen(lambda name: None)
    assert all(command.targets and command.enabled for command in commands.values())
    player.release_keys()
    assert all(not command.targets and not command.enabled for command in commands.values())
    player.listen(lambda name: None)
    assert all(len(command.targets) == 1 and command.enabled for command in commands.values())


def test_the_buttons_reach_the_brain(fake):
    pressed = []
    media = MacMedia(pressed.append, backend=fake)
    for command in ("play", "pause", "nextTrack", "previousTrack", "seekForward"):
        fake.on_command(command)
    assert until(lambda: len(pressed) == 4)
    assert pressed == ["play", "pause", "next", "previous"]
    media.close()


def test_toggle_follows_what_is_shown(fake):
    pressed = []
    media = MacMedia(pressed.append, backend=fake)
    media.show("playing", "Song", "Singer", "Record", COVER)
    fake.on_command("togglePlayPause")
    media.show("paused", "Song", "Singer", "Record")
    fake.on_command("togglePlayPause")
    media.show("stopped", "", "", "")
    fake.on_command("togglePlayPause")
    assert until(lambda: len(pressed) == 3)
    assert pressed == ["pause", "play", "play"]
    media.close()


def test_a_button_which_fails_doesnt_reach_the_main_thread(fake, caplog):
    def broken(action):
        raise RuntimeError("the link is down")

    media = MacMedia(broken, backend=fake)
    with caplog.at_level(logging.ERROR, logger=mac_media.__name__):
        fake.on_command("play")
        assert until(lambda: "media key" in caplog.text)
    media.close()


def test_a_button_is_passed_on_off_the_main_thread(fake):
    # Sending it to the brain can wait on a bad network: the menu and the orb mustn't.
    let_go = threading.Event()
    on = []

    def slow(action):
        on.append(threading.current_thread())
        let_go.wait(5)

    media = MacMedia(slow, backend=fake)
    started = time.monotonic()
    fake.on_command("play")
    assert time.monotonic() - started < 1
    assert until(lambda: on)
    let_go.set()
    assert on[0] is not threading.current_thread() and on[0].name == "mac-media-keys"
    media.close()


def test_a_failing_show_is_logged_once(fake, caplog):
    media = MacMedia(lambda action: None, backend=fake)
    fake.failing = True
    with caplog.at_level(logging.WARNING, logger=mac_media.__name__):
        media.show("playing", "Song", "Singer", "Record", COVER)
        shown(media)
        media.show("paused", "Song", "Singer", "Record")
        shown(media)
        fake.failing = False
        media.show("playing", "Song", "Singer", "Record")
        shown(media)
        fake.failing = True
        media.show("paused", "Song", "Singer", "Record")
        shown(media)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    # Once for the first two, and once more after it had worked again.
    assert len(warnings) == 2
    assert fake.calls[-1] == ("now_playing", "Song", "Singer", "Record", COVER, True)
    media.close()


def test_show_doesnt_wait_for_the_main_thread(monkeypatch, fake):
    media = MacMedia(lambda action: None, backend=fake)
    # The main thread now held, as by an open menu: work handed to it is never taken.
    monkeypatch.setattr(mac_main, "_post", lambda work: None)
    monkeypatch.setattr(mac_media, "MEDIA_WAIT", 0.2)
    finished = threading.Event()

    def satellite():
        for n in range(5):
            media.show("playing", f"Song {n}", "Singer", "Record", COVER)
        finished.set()

    threading.Thread(target=satellite, daemon=True).start()
    assert finished.wait(0.5)
    media.close()


def test_a_listen_the_main_thread_refuses_is_not_available(fake, caplog):
    def refuse(on_command):
        raise OSError("no remote commands")

    fake.listen = refuse
    with caplog.at_level(logging.WARNING, logger=mac_media.__name__):
        media = MacMedia(lambda action: None, backend=fake)
    assert not media.available
    media.show("playing", "Song", "Singer", "Record", COVER)
    media.close()
    assert fake.calls == []
    assert "Now Playing" in caplog.text


def test_no_backend_is_not_available(monkeypatch):
    monkeypatch.setattr(mac_media.sys, "platform", "linux")
    media = MacMedia(lambda action: None)
    assert media.available is False
    media.show("playing", "Song", "Singer", "Record", COVER)
    media.close()


class FakeCommand:
    """One of MPRemoteCommandCenter's commands: its targets, whether it's enabled, and whether adding one fails."""

    def __init__(self, refuses=False):
        self.targets = []
        self.enabled = False
        self.refuses = refuses

    def setEnabled_(self, enabled):
        self.enabled = enabled

    def addTargetWithHandler_(self, handler):
        if self.refuses:
            raise OSError("no more targets")
        self.targets.append(handler)
        return handler

    def removeTarget_(self, target):
        self.targets.remove(target)


def test_a_listen_which_fails_part_way_lets_go_of_what_it_took():
    commands = {"play": FakeCommand(), "pause": FakeCommand(), "toggle": FakeCommand(refuses=True),
                "next": FakeCommand(), "previous": FakeCommand()}
    center = types.SimpleNamespace(
        playCommand=lambda: commands["play"], pauseCommand=lambda: commands["pause"],
        togglePlayPauseCommand=lambda: commands["toggle"], nextTrackCommand=lambda: commands["next"],
        previousTrackCommand=lambda: commands["previous"])
    player = object.__new__(mac_media._MediaPlayer)
    player._mp = types.SimpleNamespace(
        MPRemoteCommandCenter=types.SimpleNamespace(sharedCommandCenter=lambda: center))
    player._targets = []

    with pytest.raises(OSError):
        player.listen(lambda name: None)

    assert all(not command.targets and not command.enabled for command in commands.values())
    assert player._targets == []


def test_a_listen_given_up_on_is_followed_by_a_release(monkeypatch):
    # The main thread held as the satellite starts: the listen may still run once it's free,
    # so a release is left to follow it, and not waited for.
    posted = []
    monkeypatch.setattr(mac_main, "_is_main", lambda: False)
    monkeypatch.setattr(mac_main, "_post", posted.append)
    monkeypatch.setattr(mac_main, "MAIN_WAIT", 0.2)
    fake = FakeMediaPlayer(threading.current_thread())

    media = MacMedia(lambda action: None, backend=fake)

    assert not media.available
    assert len(posted) == 2
    for work in posted:
        work()
    assert fake.calls == [("release",)]
