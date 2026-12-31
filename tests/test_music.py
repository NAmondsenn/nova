"""
Music Test
Checks how the music is held quiet while the assistant talks, and how the player is
chosen, using fakes in place of the players themselves.
"""

import logging
import time
from types import SimpleNamespace

import pytest

from voice_assistant import spotify_controller
from voice_assistant.feishin import FeishinPlayer
from voice_assistant.music import PHONE_MUSIC, MusicHold, make_player, means_liked_songs, why_no_music, why_no_player
from voice_assistant.navidrome import NavidromePlayer


class FakeMusic:
    """Stands in for SpotifyController's pause and resume, noting the order they happen in."""

    def __init__(self, pause_takes=0.0):
        self.pause_takes = pause_takes
        self.calls = []

    def pause_for_speech(self):
        time.sleep(self.pause_takes)
        self.calls.append("pause")

    def resume_after_speech(self):
        self.calls.append("resume")


def test_the_music_comes_back_only_once_nothing_is_left_to_say():
    # A reminder queued behind a conversation used to start just as the music
    # came back after it.
    music = FakeMusic()
    hold = MusicHold(music)
    hold.hold()           # the conversation
    hold.hold()           # a reminder waiting for it to finish
    hold.release()
    hold.wait()
    assert music.calls == ["pause"]

    hold.release()
    hold.wait()
    assert music.calls == ["pause", "resume"]


def test_a_resume_never_overtakes_the_pause_its_undoing():
    music = FakeMusic(pause_takes=0.2)
    hold = MusicHold(music)
    hold.hold()
    hold.release()
    hold.wait()
    assert music.calls == ["pause", "resume"]


def test_a_timers_next_round_doesnt_bounce_the_music_back_on():
    music = FakeMusic()
    hold = MusicHold(music)
    hold.hold()
    hold.release(after=0.2)
    hold.hold()           # the next round, a moment later
    time.sleep(0.3)
    hold.wait()
    assert music.calls == ["pause"]


def test_without_a_player_holding_the_music_does_nothing():
    hold = MusicHold(None)
    hold.hold()
    hold.release()
    hold.wait()


def test_a_player_on_the_local_network_is_still_paused_offline():
    # Navidrome doesn't need the internet, so there's nothing to wait out.
    music = FakeMusic()
    music.needs_internet = False
    hold = MusicHold(music, online=lambda: False)
    hold.hold()
    hold.release()
    hold.wait()
    assert music.calls == ["pause", "resume"]


def test_spotify_is_left_alone_offline():
    music = FakeMusic()
    music.cancel_resume = lambda: music.calls.append("cancel")
    hold = MusicHold(music, online=lambda: False)
    hold.hold()
    hold.release()
    hold.wait()
    assert music.calls == ["cancel"]


def test_an_unknown_player_means_no_music(make_config):
    assert make_player(make_config(music={"player": "winamp"}), speaker=None, volume=None) is None


def test_navidrome_without_its_settings_means_no_music(make_config, monkeypatch):
    monkeypatch.delenv("NAVIDROME_PASSWORD", raising=False)
    assert make_player(make_config(music={"player": "navidrome"}, navidrome={"url": "http://nd:4533",
                                                                             "username": "nova"}),
                       speaker=None, volume=None) is None


def test_why_theres_no_music_is_said(make_config, monkeypatch):
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "NAVIDROME_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    spotify = make_config(music={"player": "spotify"})
    # None is the player when none is chosen.
    # As the settings page shows it, where the places are its own sections.
    assert why_no_player(make_config()) == "Music needs a music player, which isn't set up. Choose Navidrome or Spotify under Music."
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client-id")
    assert why_no_player(spotify) == "Music needs Spotify, which isn't set up. Add its client ID and secret under Keys."
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "client-secret")
    monkeypatch.delenv("SPOTIFY_REDIRECT_URI", raising=False)
    # It named a variable and sent the reader to a file ("SPOTIFY_REDIRECT_URI isn't set. setup.sh puts it in
    # Nova's .env - add it there, then restart Nova."), from before the settings page had anywhere to give it.
    assert why_no_player(spotify) == ("Music needs Spotify, which isn't set up. Spotify's redirect address isn't set. "
                                      "Add it under Keys.")
    assert why_no_music(spotify) == ("Music needs Spotify, which isn't set up. Spotify's redirect address isn't set. "
                                     "Add it on the settings page, under Keys.")
    monkeypatch.setenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
    assert why_no_player(spotify) == "Spotify couldn't be set up. Recent problems, under Status, says why."

    navidrome = make_config(music={"player": "navidrome"}, navidrome={"url": "", "username": "nova"})
    assert why_no_player(navidrome) == "Music needs Navidrome, which isn't set up. Add its address under Music."
    no_user = make_config(music={"player": "navidrome"}, navidrome={"url": "http://nd:4533", "username": " "})
    assert why_no_player(no_user) == "Music needs Navidrome, which isn't set up. Add its user for Nova under Music."
    with_address = make_config(music={"player": "navidrome"}, navidrome={"url": "http://nd:4533", "username": "nova"})
    assert why_no_player(with_address) == "Music needs Navidrome, which isn't set up. Add its password under Keys."
    monkeypatch.setenv("NAVIDROME_PASSWORD", "secret")
    assert why_no_player(with_address) == "Navidrome couldn't be set up. Recent problems, under Status, says why."
    # Not one of the two, so neither's to blame.
    assert why_no_player(make_config(music={"player": "winamp"})) == (
        "The music player chosen isn't Navidrome or Spotify. Choose one under Music.")


def test_why_theres_no_music_said_aloud_names_the_settings_page(make_config, monkeypatch):
    for key in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "NAVIDROME_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    assert why_no_music(make_config()) == (
        "Music needs a music player, which isn't set up. Choose Navidrome or Spotify on the settings page, under Music.")
    assert why_no_music(make_config(music={"player": "spotify"})) == (
        "Music needs Spotify, which isn't set up. Add its client ID and secret on the settings page, under Keys.")
    navidrome = make_config(music={"player": "navidrome"}, navidrome={"url": "http://nd:4533", "username": "nova"})
    assert why_no_music(navidrome) == "Music needs Navidrome, which isn't set up. Add its password on the settings page, under Keys."
    monkeypatch.setenv("NAVIDROME_PASSWORD", "secret")
    assert why_no_music(navidrome) == (
        "Navidrome couldn't be set up. Recent problems, on the settings page, under Status, says why.")
    assert why_no_music(make_config(music={"player": "winamp"})) == (
        "The music player chosen isn't Navidrome or Spotify. Choose one on the settings page, under Music.")


def test_a_new_install_has_no_music_player_until_one_is_chosen(tmp_path):
    from voice_assistant.config import Config

    config = Config(path=str(tmp_path / "none.yaml"))
    assert make_player(config, speaker=None, volume=None) is None
    assert why_no_player(config) == "Music needs a music player, which isn't set up. Choose Navidrome or Spotify under Music."


def test_no_music_is_logged_once_at_info_however_often_a_satellite_connects(make_config, monkeypatch, caplog):
    # A part which isn't set up, as music needn't be, is no warning - nor worth a line at every connection.
    monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)
    # Nova has one set of settings while it runs: a session is made with them at each connection.
    spotify, none = make_config(music={"player": "spotify"}), make_config()
    with caplog.at_level(logging.INFO, logger="voice_assistant.music"):
        for _ in range(3):
            assert make_player(spotify, speaker=None, volume=None) is None
            assert make_player(none, speaker=None, volume=None) is None

    # Music's own lines only: caplog catches every thread's, another test's left running included.
    assert [record.levelname for record in caplog.records if record.name == "voice_assistant.music"] == ["INFO", "INFO"]
    assert caplog.text.count("Music needs Spotify, which isn't set up.") == 1
    assert caplog.text.count("Choose Navidrome or Spotify under Music.") == 1


@pytest.mark.parametrize("player, navidrome, unset", [
    ("spotify", {}, "SPOTIFY_CLIENT_ID"),
    ("spotify", {}, "SPOTIFY_CLIENT_SECRET"),
    ("spotify", {}, "SPOTIFY_REDIRECT_URI"),
    ("navidrome", {"url": "", "username": "nova"}, None),
    ("navidrome", {"url": "http://nd:4533", "username": ""}, None),
    ("navidrome", {"url": "http://nd:4533", "username": "nova"}, "NAVIDROME_PASSWORD"),
])
def test_what_the_page_says_is_missing_is_what_kept_the_player_from_being_made(
        make_config, monkeypatch, caplog, player, navidrome, unset):
    # The two read the same checks, so the page can't say "couldn't set up" of a player
    # which was never going to be made, nor name something that's there.
    for key, value in [("SPOTIFY_CLIENT_ID", "client-id"), ("SPOTIFY_CLIENT_SECRET", "client-secret"),
                       ("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback"), ("NAVIDROME_PASSWORD", "secret")]:
        monkeypatch.setenv(key, value)
    if unset:
        monkeypatch.delenv(unset)
    config = make_config(music={"player": player}, navidrome=navidrome)
    caplog.set_level(logging.INFO)
    assert make_player(config, speaker=None, volume=None) is None
    said = why_no_player(config)
    assert "Recent problems" not in said and said in caplog.text


@pytest.mark.parametrize("music_in, player, machine, drives, satellite, wanted", [
    # All three: set to Feishin, Navidrome the player, and a PC or a Mac.
    ("feishin", "navidrome", "pc", True, True, "feishin"),
    ("feishin", "navidrome", "mac", True, True, "feishin"),
    # Whatever its hello said: Nova never plays the music itself on a computer set to Feishin.
    ("feishin", "navidrome", "pc", False, True, "feishin"),
    # Any one missing is the player as it always was.
    ("nova", "navidrome", "pc", True, True, "navidrome"),
    ("feishin", "spotify", "pc", True, True, "spotify"),
    ("feishin", "navidrome", "pi", True, True, "navidrome"),
    ("feishin", "navidrome", None, True, True, "navidrome"),
    # With no satellite there's nothing for Feishin to play on.
    ("feishin", "navidrome", "pc", True, False, "navidrome"),
])
def test_make_player_gives_feishin_only_when_all_three_hold(make_config, monkeypatch, music_in, player, machine,
                                                           drives, satellite, wanted):
    for key, value in [("SPOTIFY_CLIENT_ID", "client-id"), ("SPOTIFY_CLIENT_SECRET", "client-secret"),
                       ("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback"), ("NAVIDROME_PASSWORD", "secret")]:
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(NavidromePlayer, "from_config", lambda *args, **kwargs: "navidrome")
    monkeypatch.setattr(spotify_controller, "SpotifyController", lambda **kwargs: "spotify")
    config = make_config(music={"player": player}, navidrome={"url": "http://nd:4533", "username": "nova"})
    computer = SimpleNamespace(name="pc", machine=machine, feishin=drives, connected=True, feishin_state=None,
                               on_feishin_state=None)

    made = make_player(config, speaker=None, volume=None, satellite=computer if satellite else None,
                       music_in=music_in, machine=machine, push_to_talk=True)

    if wanted == "feishin":
        assert isinstance(made, FeishinPlayer) and made.satellite is computer
        made.close()
    else:
        assert made == wanted


def test_a_phone_has_no_player_and_says_why(make_config, monkeypatch):
    # Navidrome fully set up: the Pi still gets a player, the phone none, and its answer is its own.
    monkeypatch.setenv("NAVIDROME_PASSWORD", "secret")
    monkeypatch.setattr(NavidromePlayer, "from_config", lambda *args, **kwargs: "navidrome")
    config = make_config(music={"player": "navidrome"}, navidrome={"url": "http://nd:4533", "username": "nova"})
    assert make_player(config, speaker=None, volume=None, machine="pi") == "navidrome"
    assert make_player(config, speaker=None, volume=None, machine="phone", push_to_talk=True) is None
    assert PHONE_MUSIC == "I can't play music there until you've updated Nova on your phone."
    assert why_no_music(config, machine="phone") == PHONE_MUSIC
    # Once the app can play it, what is missing is what any other satellite would say - but for Spotify, which plays
    # everywhere else.
    empty, spotify = make_config(), make_config(music={"player": "spotify"})
    assert why_no_music(empty, machine="phone", app_plays=True) == why_no_music(empty)
    assert why_no_music(spotify, machine="phone", app_plays=True) == "Music on your phone only works with Navidrome."
    assert why_no_music(config, machine="pi") == why_no_music(config)


def test_feishin_only_for_a_push_to_talk_computer(make_config):
    # Only the app on a push-to-talk computer drives Feishin: one listening for a wake word keeps Nova's player.
    from voice_assistant.music import in_feishin

    config = make_config(music={"player": "navidrome"})
    assert in_feishin(config, "pc", "feishin", push_to_talk=True) is True
    assert in_feishin(config, "pc", "feishin", push_to_talk=False) is False
    assert in_feishin(config, "mac", "feishin") is False


def test_a_player_swapped_in_while_the_music_is_held_is_held_and_let_go_with_it():
    # The setting changed while Nova talks: the new player is paused for it too, and comes back
    # with the hold, never the old one, which is closed.
    old, new = FakeMusic(), FakeMusic()
    hold = MusicHold(old)
    hold.hold()
    hold.wait()
    hold.swap(new)
    hold.wait()
    hold.release()
    hold.wait()
    assert old.calls == ["pause"]
    assert new.calls == ["pause", "resume"]


def test_feishin_swapped_out_while_held_is_carried_on_at_once():
    # Going from Feishin to Nova while Nova talks: nothing else would ever bring Feishin back, as the
    # hold's release now goes to Nova's new player.
    old, new = FakeMusic(), FakeMusic()
    old.plays_on_its_own = True
    hold = MusicHold(old)
    hold.hold()
    hold.wait()
    hold.swap(new)
    hold.wait()
    assert old.calls == ["pause", "resume"]
    assert new.calls == ["pause"]
    hold.release()
    hold.wait()
    assert old.calls == ["pause", "resume"]
    assert new.calls == ["pause", "resume"]


def test_a_player_swapped_in_with_nothing_held_is_left_alone():
    old, new = FakeMusic(), FakeMusic()
    hold = MusicHold(old)
    hold.swap(new)
    hold.wait()
    assert hold.player is new and new.calls == []
    hold.hold()
    hold.wait()
    assert new.calls == ["pause"] and old.calls == []


def test_liked_songs_are_recognised_when_misheard():
    assert means_liked_songs("leaked songs") and means_liked_songs("my favourites")
    assert means_liked_songs("light songs") and means_liked_songs("my light songs")
    assert not means_liked_songs("workout") and not means_liked_songs("car songs")
