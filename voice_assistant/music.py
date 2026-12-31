"""
Music Module.

Which plays the music - Navidrome, your own server, or Spotify - and keeping it
quiet while the assistant has something to say.

Both players do the same things the same way, so actions.py doesn't mind which it
has: play, play_playlist, pause, skip, previous, restart, repeat, shuffle,
current_track, get_volume, set_volume, and pause_for_speech / resume_after_speech
/ cancel_resume / was_playing for MusicHold. Each also has a name, for saying what
went wrong, and says whether it needs the internet. For music asked for during a
conversation, Navidrome has asked_for and set_share, as it plays quietly until the
conversation ends (see Session._let_music_play); Spotify, which plays what's asked for
at once at a volume of its own, has hold_for_speech instead, as it's kept paused until
then (see ActionExecutor._until_the_conversation_ends). Any other player needs one or
the other.
"""

import difflib
import logging
import os
import threading
import weakref
from typing import Optional

from voice_assistant.computers import COMPUTER_MACHINES

# Logger setup
logger = logging.getLogger(__name__)

PLAYERS = ("navidrome", "spotify")

# What has been logged of why there's no music, for each set of settings: Nova has one while it
# runs, and makes a player with it as each satellite connects - see _note_no_music.
_NOTED: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _on_the_page(spoken: bool) -> str:
    """Where a section of the settings page is, as said - on the page, which the page itself needn't say."""
    return "on the settings page, " if spoken else ""


def _not_chosen(spoken: bool = True) -> str:
    """Why there's no music on a new install, until a player is chosen."""
    return f"Music needs a music player, which isn't set up. Choose Navidrome or Spotify {_on_the_page(spoken)}under Music."


# As it's said, where there are no settings to ask why - see actions.UNAVAILABLE.
NOT_CHOSEN = _not_chosen()
# Where all of Navidrome is set up, said after "... needs Navidrome, which isn't set up." where
# what's missing of it isn't asked - _missing says the first piece alone.
SET_UP_NAVIDROME = "Add its address and user on the settings page, under Music, and its password under Keys."


# What people call their saved or starred songs when asking for them like a playlist -
# and, since it arrives from speech, what speech-to-text makes of "liked songs": "light songs"
# is too far from it to be caught by the likeness below, and "car songs" too near.
LIKED_SONGS_NAMES = ("liked songs", "liked music", "my likes", "likes",
                     "saved songs", "saved tracks", "saved music",
                     "favourites", "favorites", "favourite songs", "favorite songs",
                     "starred songs", "starred", "light songs", "lite songs")


def means_liked_songs(name: str) -> bool:
    """
    Whether a requested "playlist" is really the user's liked songs.

    Matched loosely, since this arrives from speech like anything else - "liked
    songs" comes back as "leaked songs" often enough to be worth allowing for.

    Args:
        name: The playlist name as the user said it.

    Returns:
        True if they meant their liked songs.
    """
    wanted = name.strip().lower()
    if wanted.startswith("my "):
        wanted = wanted[3:]
    return any(wanted == liked or difflib.SequenceMatcher(None, wanted, liked).ratio() >= 0.8
               for liked in LIKED_SONGS_NAMES)


# What Nova says when music is asked for at a phone whose app is older than the one which can say what plays there, and
# for one with the new app where Spotify is the music player.
PHONE_MUSIC = "I can't play music there until you've updated Nova on your phone."
PHONE_NEEDS_NAVIDROME = "Music on your phone only works with Navidrome."
# And for one whose app is closed, as Nova only has a link to it while it's open.
OPEN_ON_PHONE = "Open Nova on your phone, and ask me again."


# What Claude is told of music at a phone which was asked for before, as it's known only once the reply has been said.
MUSIC_SINCE = 'Of the music just asked for Nova has since said by herself: "{}"'
MUSIC_MOVED = "The music which was to go to the user's phone plays there now."
MUSIC_BEGUN = "The music which waited for the user to give the access has begun by itself."


class MusicStays(Exception):
    """Music which can't be moved from where it is; the message is why, as it's said."""


def in_feishin(config, machine: Optional[str], music_in: str, push_to_talk: bool = False) -> bool:
    """
    Whether a satellite's music plays in Feishin - see docs/decisions/0046. The one test of it: the
    player made (make_player) and what the satellite is told (session.plays_in_feishin) both ask this.

    Whether its app said in its hello that it can drive Feishin isn't part of it. That only decides
    whether the settings page offers the setting: once it's set, Nova never plays the music itself
    there, so an app which can't drive Feishin, its remote's login lost say, has Feishin's player,
    which says what's wrong, rather than Nova's own.

    Args:
        config: Configs loaded from config.yaml.
        machine: What kind of machine the satellite runs on, as SatelliteRooms.machine gives it.
        music_in: Its "Play music in", as SatelliteRooms.music_in gives it.
        push_to_talk: Whether it records on a press, as SatelliteRooms.push_to_talk gives it.

    Returns:
        True only when it is set to Feishin, it is a PC or a Mac which records on a press, and
        Navidrome is the player, as Feishin is a Navidrome client. Only the app on such a computer
        drives Feishin, and only it is told to (Session._app): one which listens for a wake word
        could never play there, so it keeps Nova's own player.
    """
    return (music_in == "feishin" and machine in COMPUTER_MACHINES and push_to_talk
            and _chosen(config) == "navidrome")


def make_player(config, speaker, volume, spotify_speaker: Optional[str] = None, satellite=None,
                music_in: str = "nova", machine: Optional[str] = None, push_to_talk: bool = False, from_nova=None):
    """
    The music player music.player in config.yaml names - or, for a satellite whose music plays in
    Feishin (see in_feishin), a FeishinPlayer, which plays Navidrome's songs there.

    Args:
        config: Configs loaded from config.yaml.
        speaker: The Speaker, which Navidrome plays through.
        volume: The VolumeControl, which keeps Navidrome's volume.
        spotify_speaker: The Spotify Connect speaker Spotify plays on, as the
            satellite said - None for spotify.device_name.
        satellite: The RemoteSatellite the player is for - None for none in particular, which is
            never Feishin's.
        music_in: The satellite's "Play music in", "nova" or "feishin".
        machine: What kind of machine it runs on, as SatelliteRooms.machine gives it.
        push_to_talk: Whether it records on a press, as SatelliteRooms.push_to_talk gives it.
        from_nova: The brain's playlist for phones - see phone_music.FromNova - for a phone whose app can say what
            plays on it, and None for any other satellite.

    Returns:
        The player, or None if it isn't set up - the assistant carries on without music. A satellite
        whose music plays in Feishin never gets Nova's own player instead, whatever goes wrong.
    """
    choice = _chosen(config)
    if machine == "phone" and (from_nova is None or choice != "navidrome"):
        # An older app has no way to the phone's player, and the phone's player plays Navidrome's songs alone.
        return None
    if not choice:
        _note_no_music(config, why_no_player(config))
        return None
    if choice not in PLAYERS:
        logger.warning(f"music.player is '{choice}', which isn't one of {', '.join(PLAYERS)} - no music")
        return None
    if _missing(config, choice):
        _note_no_music(config, why_no_player(config))
        return None

    try:
        if machine == "phone":
            from voice_assistant.phone_music import PhonePlayer
            settings = config.section("navidrome")
            return PhonePlayer(settings["url"].strip(), settings["username"].strip(), os.getenv("NAVIDROME_PASSWORD"),
                               satellite, from_nova)
        if satellite is not None and in_feishin(config, machine, music_in, push_to_talk):
            from voice_assistant.feishin import FeishinPlayer
            return FeishinPlayer.from_config(config, os.getenv("NAVIDROME_PASSWORD"), satellite)
        if choice == "navidrome":
            from voice_assistant.navidrome import NavidromePlayer
            return NavidromePlayer.from_config(config, os.getenv("NAVIDROME_PASSWORD"), speaker, volume)
        from voice_assistant.spotify_controller import SpotifyController
        return SpotifyController(config=config, device_name=spotify_speaker)
    except Exception as e:
        logger.warning(f"Couldn't set up {choice}, so there's no music: {e}")
        return None


def why_no_player(config, spoken: bool = False) -> str:
    """
    Why make_player gave no player, as the settings page tells the user - what isn't set
    up and where it goes, for the first thing it can see is missing, else a pointer to the log.

    Args:
        config: Configs loaded from config.yaml, as make_player had them.
        spoken: Whether it's said rather than shown on the page, so the page is named too.

    Returns:
        A sentence saying what to do, or where to look.
    """
    choice = _chosen(config)
    if not choice:
        # A new install's: music is one of the parts which needn't be set up.
        return _not_chosen(spoken)
    if choice not in PLAYERS:
        # Which make_player logged - so it isn't either one's to be blamed.
        return f"The music player chosen isn't Navidrome or Spotify. Choose one {_on_the_page(spoken)}under Music."
    name = "Spotify" if choice == "spotify" else "Navidrome"
    missing = _missing(config, choice, spoken)
    if missing:
        return f"Music needs {name}, which isn't set up. {missing}"
    return f"{name} couldn't be set up. Recent problems, {_on_the_page(spoken)}under Status, says why."


def why_no_music(config, machine: Optional[str] = None, app_plays: bool = False, spoken: bool = True) -> str:
    """
    What Nova says when it's asked for music and has no player: why_no_player, said.

    Args:
        config: Configs loaded from config.yaml, as make_player had them.
        machine: What kind of machine the satellite runs on, as make_player had it.
        app_plays: For a phone, whether its app can play music, as RemoteSatellite.knows_player says.
        spoken: Whether it's said rather than shown on the page - see why_no_player.

    Returns:
        PHONE_MUSIC for a phone with an older app, whatever is set up; otherwise a sentence saying what to do.
    """
    if machine == "phone" and not app_plays:
        return PHONE_MUSIC
    if machine == "phone" and _chosen(config) == "spotify":
        return PHONE_NEEDS_NAVIDROME
    return why_no_player(config, spoken)



def _chosen(config) -> str:
    """The player music.player names - "" when none is, as on a new install until one is chosen."""
    return (config.section("music").get("player") or "").strip().lower()


def _note_no_music(config, why: str):
    """
    Logs why there's no music, once for each reason while Nova runs: music is a part which needn't be
    set up, so not having it is no warning, nor worth a line each time a satellite connects.

    Args:
        config: The settings the player was to be made with.
        why: Why it wasn't, as why_no_player says it.
    """
    noted = _NOTED.setdefault(config, set())
    if why not in noted:
        noted.add(why)
        logger.info(f"There's no music: {why}")


def _missing(config, choice: str, spoken: bool = True) -> Optional[str]:
    """
    Where the first thing the chosen player needs which isn't set goes, said after
    "... needs Navidrome, which isn't set up." - "its" is the player.

    make_player checks these before making the player, and why_no_player says them,
    so the two can't drift apart - a player which hasn't got one is never made, and
    the page never blames the log for it.

    Args:
        config: Configs loaded from config.yaml.
        choice: "navidrome" or "spotify".
        spoken: Whether it's said rather than shown on the page, so the page is named too.

    Returns:
        A sentence saying what's missing and where it goes, or None if nothing is.
    """
    page = _on_the_page(spoken)
    if choice == "spotify":
        if not os.getenv("SPOTIFY_CLIENT_ID") or not os.getenv("SPOTIFY_CLIENT_SECRET"):
            return f"Add its client ID and secret {page}under Keys."
        if not os.getenv("SPOTIFY_REDIRECT_URI"):
            # Set-up writes it, so only a brain set up by hand meets this. It has a tile of its own under Keys.
            return f"Spotify's redirect address isn't set. Add it {page}under Keys."
        return None
    settings = config.section("navidrome")
    if not (settings.get("url") or "").strip():
        return f"Add its address {page}under Music."
    if not (settings.get("username") or "").strip():
        return f"Add its user for Nova {page}under Music."
    if not os.getenv("NAVIDROME_PASSWORD"):
        return f"Add its password {page}under Keys."
    return None


class MusicHold:
    """
    Keeps the music paused while the assistant has something to say - a
    conversation, or a timer or reminder going off - and lets it back only once
    nothing is left to say.

    Announcements used to play over the music at full music volume, and one queued
    behind a conversation started just as the music came back afterwards. Now each
    holds the music, and holds are counted, so a reminder waiting for a
    conversation to finish keeps the music paused through both.
    """

    def __init__(self, player, online=None):
        """
        Args:
            player: The music player, or None, when this does nothing.
            online: Says whether the internet can be reached - network.online. With
                no network, a player which needs the internet is left alone rather
                than everything waiting out a request which can't get through.
        """
        self.player = player
        self._online = online or (lambda: True)
        self._holds = 0
        self._lock = threading.Lock()
        # The last pause or resume started. Each waits for the one before it, so a
        # resume can never overtake the pause it's undoing.
        self._change: Optional[threading.Thread] = None

    def _reachable(self) -> bool:
        return not getattr(self.player, "needs_internet", True) or self._online()

    def hold(self):
        """Pauses the music, if this is the first hold. Doesn't wait for the player."""
        with self._lock:
            self._holds += 1
            if self._holds == 1 and self.player and self._reachable():
                self._start_change(self.player.pause_for_speech)

    def release(self, after: float = 0.0):
        """
        Lets go of a hold, resuming the music if it was the last.

        Args:
            after: Seconds to wait first, in case something else is about to be
                said - a plain timer's next round comes three seconds later, and
                the music shouldn't bounce on and off in between.
        """
        if after > 0:
            timer = threading.Timer(after, self.release)
            timer.daemon = True
            timer.start()
            return

        with self._lock:
            self._holds = max(0, self._holds - 1)
            if self._holds == 0 and self.player:
                if self._reachable():
                    self._start_change(self.player.resume_after_speech)
                else:
                    self.player.cancel_resume()

    def swap(self, player):
        """
        Holds a new player in place of the last - the satellite's "Play music in" changed. One swapped in
        while something is being said is paused for it at once, and comes back with the rest when the hold
        is let go; the last one is left to its owner to close.

        A last one which plays on its own (Feishin), swapped out while held, is let go of then: nothing
        else would ever bring it back, and leaving it is what going from it to Nova means. Nova's own
        player swapped out is stopped by its owner closing it, so it isn't brought back. Both start in
        turn with any pause still on its way, so wait() waits for them.

        Args:
            player: The new music player, or None.
        """
        with self._lock:
            last, self.player = self.player, player
            if self._holds and getattr(last, "plays_on_its_own", False):
                self._start_change(last.resume_after_speech)
            if self._holds and player and self._reachable():
                self._start_change(player.pause_for_speech)

    def wait(self):
        """
        Waits for any pause or resume still on its way to the player. Anything else
        sent to it waits for this first, so a slow pause can't land after a "play"
        request and stop the music which was just asked for.
        """
        change = self._change
        if change is not None:
            # Bounded, so a hung request can't hold the assistant up indefinitely.
            change.join(timeout=20)

    def _start_change(self, change):
        """
        Pauses or resumes on a thread of its own - for Spotify it goes through
        Spotify's servers, which takes a moment, or much longer when the network's
        struggling. Called with the lock held, so they start in the order asked.
        """
        previous = self._change

        def run():
            if previous is not None:
                previous.join(timeout=20)
            change()

        self._change = threading.Thread(target=run, daemon=True, name="music-hold")
        self._change.start()
