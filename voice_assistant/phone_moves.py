"""
Phone Moves Module.

Moving music to the user's phone and from it, between the players of two satellites - see phone_music.py for what the
phone's own does, Brain.move_music for what is moved where, and docs/decisions/0059.

The user leaves the room as he says it. So the music is paused where it is as Nova answers, and goes on at the phone, which
takes some seconds to begin, from just that place. If that comes to nothing it stays paused, and "play" there goes on with
it. None of it is said on the phone while that is on its way, as the music takes the sound from Nova for good. A phone whose
app is closed, or whose link is lost meanwhile, is waited for, for a while, and the music moved as it links.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

from voice_assistant.actions import Action, Choice
from voice_assistant.music import PHONE_MUSIC, MusicStays
from voice_assistant.satellite_names import listed, matching

# Logger setup
logger = logging.getLogger(__name__)

# How long a move to a phone which isn't there, or was lost in the middle of it, waits for its link, in seconds.
WAITS_FOR = 120
# How long after a phone's music has gone elsewhere it may still be given back to it, in seconds.
GIVES_BACK_WITHIN = 60
# How long a satellite whose link had gone as its music moved to a phone is remembered, in seconds, and how long after it is
# back it is looked at: it may go on with that music by itself, as a laptop does which was shut.
REMEMBERED_FOR = 300
COMES_BACK_WITHIN = 15

NO_MUSIC_TO_MOVE = "There's no music to move."
LOST_PHONE = "I lost your phone in the middle of that. Open Nova there, and the music goes on."


@dataclass(frozen=True)
class WhichMusic(Choice):
    """
    The answers to "Which music, the PC's or your phone's?": the words for one of them, and no other.

    Attributes:
        places: Each satellite which plays, by name, as satellite_names matches words against them.
        to: Where the music is to go, as the user said it.
    """
    answers: Tuple[Tuple[str, Action], ...] = ()
    places: Dict[str, Tuple[Optional[str], List[str]]] = field(default_factory=dict)
    to: str = ""

    def chosen(self, said: str) -> Optional[Action]:
        """As Choice's: the move from the one said, or None."""
        said = re.sub(r"^(?:the )?(?:one|music)? ?(?:that's )?(?:from|off|on|at)? ?", "", said)
        said = re.sub(r"(?:'s)?(?: (?:music|one|song))?$", "", said)
        # "The PC's", as an answer is tidied.
        found = matching(said, self.places) or matching(re.sub(r"s$", "", said), self.places)
        return Action("move_music", {"to": self.to, "source": found[0]}) if len(found) == 1 else None


@dataclass(frozen=True)
class _Waiting:
    """
    A move which waits for a phone's link: to which, from where, where it was asked for, and until when.
    """
    phone: str
    source: str
    spoken_at: str
    until: float


class PhoneMoves:
    """Moves music to phones and from them, for the brain."""

    def __init__(self, session_for: Callable[[str], object], spoken_name: Callable[[str], str],
                 say: Callable[[str, str, str], None], came_from: Callable[[str], None]):
        """
        Args:
            session_for: Gives a satellite's session, or None if it isn't connected - Brain.session_for.
            spoken_name: What a satellite is called in a reply - Brain.spoken_name.
            say: Says a sentence by itself on the satellite named first, for what is known only later, about music which
                was asked for at the one named last.
            came_from: Told which satellite the music came from, once it has moved - for "move it back".
        """
        self._session_for = session_for
        self._spoken_name = spoken_name
        self._say = say
        self._came_from = came_from
        self._waiting: Optional[_Waiting] = None
        # The music which moved from each satellite that had gone by then: its songs' ids, and until when that counts.
        self._left: Dict[str, Tuple[Set[str], float]] = {}

    def which(self, sessions: List, places: Dict[str, Tuple[Optional[str], List[str]]], to: str) -> Dict:
        """Asks which music is meant, of the sessions which play."""
        names = [session.satellite.name for session in sessions]
        asked = listed([f"{self._spoken_name(name)}'s" for name in names], "or")
        return {"success": True, "message": f"Which music, {asked}?",
                "ask_first": WhichMusic(places={name: places.get(name, (None, [])) for name in names}, to=to)}

    def from_phone(self, source, target) -> Dict:
        """
        Moves a phone's music to another satellite. The phone's is paused once the other plays, or has it ready to play as
        soon as Nova has finished talking there.

        Args:
            source: The phone's session.
            target: The other's.

        Returns:
            Dict with 'success' and the 'message' to say.
        """
        there, here = self._spoken_name(target.satellite.name), self._spoken_name(source.satellite.name)
        stays = {"success": False, "message": f"I couldn't move the music to {there}, so it's staying on {here}."}
        try:
            state = source.music_player.handing_over()
        except MusicStays as e:
            return {"success": False, "message": str(e)}
        except Exception as e:
            logger.warning(f"The {source.satellite.name} satellite couldn't hand its music over: {type(e).__name__}")
            return stays
        if state is None:
            return {"success": False, "message": NO_MUSIC_TO_MOVE, "nothing_to_move": True}
        given_back = threading.Event()
        # When the phone was paused for it, and how often it had been used by then.
        paused: Dict[str, float] = {}

        def give_back():
            # Feishin has the music but wasn't seen to start it, and the phone is paused by now.
            given_back.set()
            sentence = f"{there[:1].upper() + there[1:]} didn't start it"
            try:
                # It may have connected afresh since.
                phone = self._session_for(source.satellite.name)
                if phone is not None and paused and phone.music_player.uses() != paused["uses"]:
                    # He has done something else there since.
                    return
                if paused and time.monotonic() - paused["at"] > GIVES_BACK_WITHIN:
                    sentence += "."
                elif phone is None or phone.music_player.take_back():
                    sentence += f", and I couldn't start it on {here} again."
                else:
                    sentence += f", so it's back on {here}."
            except Exception as e:
                logger.warning(f"Couldn't give a phone's music back to it: {type(e).__name__}")
                sentence += f", and I couldn't start it on {here} again."
            logger.warning(f"The {target.satellite.name} satellite didn't start the music from the "
                           f"{source.satellite.name} one")
            self._say(target.satellite.name, sentence, target.satellite.name)

        try:
            taken = target.music_player.take_over({**state, "give_back": give_back})
        except Exception as e:
            logger.warning(f"The {target.satellite.name} satellite couldn't take the music over: {type(e).__name__}")
            taken = None
        if not (isinstance(taken, dict) and taken.get("success")) or given_back.is_set():
            # Nothing was done to the phone's yet, so it goes on.
            return stays
        said = f"Moved to {there}." if self._stopped(source) else f"It's on {there} now, but I couldn't stop it on {here}."
        paused.update(at=time.monotonic(), uses=source.music_player.uses())
        # Whatever left there before, this is music he asked for.
        self._left.pop(target.satellite.name, None)
        self._moved(source, target)
        return {"success": True, "message": f"{said} {state['say']}" if state.get("say") else said}

    def to_phone(self, source, target, spoken_at: str) -> Dict:
        """
        Moves music to a phone. It is paused where it is as Nova answers, as the user is leaving that room, and goes on at
        the phone from just there, or stays paused if that comes to nothing. The phone begins only once she has finished, as
        its player takes the sound from her.

        Args:
            source: The session of the satellite it plays on.
            target: The phone's.
            spoken_at: The satellite the user asked at, where it's said if it comes to nothing.

        Returns:
            Dict with 'success', the 'message' to say, and 'after_said', which begins it.
        """
        self._waiting = None
        problem = target.music_player.why_not()
        if problem:
            return {"success": False, "message": problem}
        wanted = target.music_player.expect()
        quieten = self._quieten(source)

        def begin() -> Dict:
            quieten()
            # On a thread of its own, as the user may want something else said meanwhile.
            threading.Thread(target=self._take, args=(source, target, spoken_at, wanted), daemon=True,
                             name="to-the-phone").start()
            return {"success": True, "message": ""}

        # Said over it, "no" or "stop" leaves the music where it is, and it goes on there if he is where it plays.
        return {"success": True, "message": f"Moving it to {self._spoken_name(target.satellite.name)}.",
                "after_said": begin, "if_heard": True}

    def wait_for(self, phone: str, source, spoken_at: str) -> Dict:
        """
        Keeps a move to a phone which isn't connected, from a session, until Nova is opened on it - see linked. The music is
        paused as in to_phone, as he is on his way.
        """
        self._waiting = _Waiting(phone, source.satellite.name, spoken_at, time.monotonic() + WAITS_FOR)
        quieten = self._quieten(source)

        def after() -> Dict:
            quieten()
            return {"success": True, "message": ""}

        return {"success": True, "message": f"Open Nova on {self._spoken_name(phone)} and I'll move it.",
                "after_said": after, "if_heard": True}

    @staticmethod
    def _quieten(source) -> Callable[[], None]:
        """
        Pauses the music which is to go to a phone: at once if it's heard now. If it's only paused for Nova to talk it's
        quiet already, and what this gives, called once her reply has been heard, keeps it so.
        """
        player = source.music_player

        def pause():
            try:
                player.pause()
                player.cancel_resume()
            except Exception as e:
                logger.warning(f"The music on the {source.satellite.name} satellite couldn't be paused: {type(e).__name__}")

        now = player.now_at()
        if now is not None and now[2]:
            pause()
        return pause

    def linked(self, session) -> None:
        """
        A phone has connected: it's asked what plays there, and has the music which waited for it - or, with an app too
        old for that, it's said where the music was asked for that it won't come.

        Args:
            session: Its session.
        """
        try:
            plays = hasattr(session.music_player, "begin")
            if plays:
                session.music_player.begin()
            waiting, name = self._waiting, session.satellite.name
            if waiting is None or waiting.phone != name:
                return
            self._waiting = None
            if time.monotonic() > waiting.until:
                return
            if not plays:
                self._say(name, PHONE_MUSIC, waiting.spoken_at)
                return
            source = self._session_for(waiting.source)
            if source is None:
                gone = self._spoken_name(waiting.source)
                self._say(name, f"I can't reach {gone} any more, so I can't move its music.", waiting.spoken_at)
                return
            # Not what he plays there again, or has elsewhere by now.
            if source.music_player.is_playing() or not source.music_player.has_music():
                return
            problem = session.music_player.why_not()
            if problem:
                self._say(name, problem, waiting.spoken_at)
                return
            self._take(source, session, waiting.spoken_at, session.music_player.expect())
        except Exception as e:
            logger.warning(f"Couldn't ask the {session.satellite.name} satellite what plays there: {type(e).__name__}")

    def _take(self, source, target, spoken_at: str, wanted: Callable[[], bool]):
        """
        Has a phone take the music, which has been paused where it was. What goes wrong is said, and leaves it paused there:
        he has left that room.
        """
        player, name = source.music_player, target.satellite.name
        try:
            state = player.handing_over()
            if state is None:
                self._tell(target, NO_MUSIC_TO_MOVE, spoken_at)
                return
            taken = target.music_player.take_over({**state, "now_at": player.now_at, "wanted": wanted})
        except Exception as e:
            logger.warning(f"Couldn't move the music to the {name} satellite: {type(e).__name__}")
            taken = {"success": False, "message": f"I couldn't move the music to {self._spoken_name(name)}."}
        if not taken["success"]:
            if taken["message"] and not target.satellite.connected:
                self._lost(source, target, spoken_at)
            elif taken["message"]:
                self._tell(target, taken["message"], spoken_at)
            return
        # Its link may have dropped and be back since, with another player, which is the one that sounds.
        giver = self._session_for(source.satellite.name)
        if giver is source and player.goes_on():
            # He has it play there again, so he has changed his mind.
            target.music_player.pause()
            return
        if giver is not source:
            self.remember(source.satellite.name, [song.get("id") for song in state["queue"]])
        if giver is not None and not self._stopped(giver):
            self._tell(target, f"It's on {self._spoken_name(name)} now, but I couldn't stop it on "
                               f"{self._spoken_name(source.satellite.name)}.", spoken_at)
        self._moved(source, target)
        if giver is not None and giver is not source:
            # What was kept for it as its link went may only be about to go on.
            self.came_back(giver)

    def _tell(self, target, message: str, spoken_at: str):
        """Says what came of a move to a phone at the phone, where he is by now, or else where he asked."""
        name = target.satellite.name
        self._say(name if self._session_for(name) is not None else spoken_at, message, spoken_at)

    def _lost(self, source, target, spoken_at: str):
        """
        A phone's link went in the middle of a move, so what became of it there isn't known: the app keeps it from beginning.
        It goes on as the phone is back, as a move does which waited for it.
        """
        name = target.satellite.name
        self._waiting = _Waiting(name, source.satellite.name, spoken_at, time.monotonic() + WAITS_FOR)
        back = self._session_for(name)
        if back is not None and back is not target:
            self.linked(back)
        elif back is None:
            self._say(spoken_at, LOST_PHONE, spoken_at)

    def remember(self, name: str, song_ids: List[str]):
        """Notes the music which moved to a phone from a satellite which had gone, which so was never told to stop."""
        self._left[name] = set(song_ids), time.monotonic() + REMEMBERED_FOR

    def came_back(self, session):
        """
        A satellite has connected. If its music moved to a phone while it was gone, and it goes on with that by itself, it is
        paused there, by a thread which looks at it for a while. Not once he has asked for music there.

        Args:
            session: Its session.
        """
        name, player = session.satellite.name, session.music_player
        left = self._left.get(name)
        if left is None or not hasattr(player, "let_go"):
            return
        asked = player.asks

        def look():
            until = min(left[1], time.monotonic() + COMES_BACK_WITHIN)
            while time.monotonic() < until and player.asks == asked and self._left.get(name) is left:
                now = player.now_at()
                if now is not None and now[2] and now[0] in left[0]:
                    self._stopped(session)
                    break
                if not session.satellite.connected:
                    # Gone again, so it's looked at when it is back.
                    return
                time.sleep(0.05)
            if self._left.get(name) is left:
                del self._left[name]

        threading.Thread(target=look, daemon=True, name="came-back").start()

    @staticmethod
    def _stopped(source) -> bool:
        """Stops the music where it came from, and says whether that worked."""
        try:
            source.music_player.let_go()
            return True
        except Exception as e:
            logger.warning(f"The music on the {source.satellite.name} satellite couldn't be stopped: {type(e).__name__}")
            return False

    def _moved(self, source, target):
        self._came_from(source.satellite.name)
        logger.info(f"Moved the music from the {source.satellite.name} satellite to the {target.satellite.name} one")
