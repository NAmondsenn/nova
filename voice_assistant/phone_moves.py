"""
Phone Moves Module.

Moving music to the user's phone and from it, between the players of two satellites - see phone_music.py for what the
phone's own does, Brain.move_music for what is moved where, and docs/decisions/0059.

The user leaves the room as he says it. So the music is paused where it is as Nova answers, and goes on at the phone, which
takes some seconds to begin, from just that place. If that comes to nothing it stays paused, and "play" there goes on with
it. None of it is said on the phone while that is on its way, as the music takes the sound from Nova for good. A phone whose
app is closed, or whose link is lost meanwhile, is waited for, for a while, and the music moved as it links. So is one on
which Nova may not see what plays yet.

All that is one _Move, from Nova's answer until the phone plays or the move is called off - by "pause", by "no" over her
answer, or by other music asked for.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Collection, Dict, List, Optional, Set, Tuple

from voice_assistant.actions import Action, Choice
from voice_assistant.music import MUSIC_MOVED, PHONE_MUSIC, MusicStays
from voice_assistant.phone_music import NO_ANSWER, NOT_TAKEN
from voice_assistant.satellite_names import listed, matching

# Logger setup
logger = logging.getLogger(__name__)

# How long a move to a phone which isn't there, or was lost in the middle of it, waits for its link, in seconds.
WAITS_FOR = 120
# For how long the music of a move which came to nothing is "it", if he asks for one to that phone again, in seconds.
COUNTS_FOR = 3600
# How long after a phone's music has gone elsewhere it may still be given back to it, in seconds.
GIVES_BACK_WITHIN = 60
# How long a satellite whose link had gone as its music moved to a phone is remembered, in seconds, and how long after it is
# back it is looked at: it may go on with that music by itself, as a laptop does which was shut.
REMEMBERED_FOR = 300
COMES_BACK_WITHIN = 15

# For how long a phone which gave no answer is asked again on the link it has, in seconds, and how often: the brain lets a
# silent link go after 15 seconds, and the phone then links afresh.
STILL_LINKED_FOR = 20
ASKS_EVERY = 1.0

NO_MUSIC_TO_MOVE = "There's no music to move."
LOST_PHONE = "I lost your phone in the middle of that. Open Nova there, and the music goes on."
ONCE_ON = "Once it's on, I'll move it."
ONCE_IT_DOES = "I'll move it once it does."

# What a move to a phone is doing: Nova is answering, it waits for the phone's link, or for the access there, the phone is
# sent the music, or it has come to nothing.
ASKED, FOR_ITS_LINK, FOR_THE_ACCESS, GOING, OVER = "asked", "for its link", "for the access", "going", "over"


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


@dataclass(eq=False)
class _Move:
    """
    A move to a phone.

    Attributes:
        phone: The phone's name.
        source: The satellite the music is on.
        spoken_at: The one it was asked for at.
        at: When it was asked for, by the clock all players go by.
        doing: One of ASKED and the others. Changed by PhoneMoves._becomes alone. One which is OVER is kept, as it says which
            music "it" is if he asks again.
        until: Until when it waits, by the monotonic clock.
        quiet: Whether the music was paused for it, so that what plays there after is his doing.
        sent: What the phone was sent, as handing_over gives it, or None if nothing yet.
        waited: Whether it didn't come at once, so that Claude is told as it does.
        lost: Whether it has been said that the phone was lost.
        again: The phone's session which has been sent it and gave no answer. It is tried there once more.
    """
    phone: str
    source: str
    spoken_at: str
    at: float
    doing: str = ASKED
    until: float = 0.0
    quiet: bool = False
    sent: Optional[Dict] = None
    waited: bool = False
    lost: bool = False
    again: Optional[object] = None


class PhoneMoves:
    """Moves music to phones and from them, for the brain."""

    def __init__(self, session_for: Callable[[str], object], spoken_name: Callable[[str], str],
                 say: Callable[[str, str, str], None], came_from: Callable[[str], None],
                 note: Callable[[str, str, str], None]):
        """
        Args:
            session_for: Gives a satellite's session, or None if it isn't connected - Brain.session_for.
            spoken_name: What a satellite is called in a reply - Brain.spoken_name.
            say: Says a sentence by itself on the satellite named first, for what is known only later, about music which
                was asked for at the one named last.
            came_from: Told which satellite the music came from, once it has moved - for "move it back".
            note: Tells Claude something, at the two satellites named and in the order say has them, with nothing said.
        """
        self._session_for = session_for
        self._spoken_name = spoken_name
        self._say = say
        self._came_from = came_from
        self._note = note
        # The last move to a phone, and what is held while what it does changes.
        self._move: Optional[_Move] = None
        self._lock = threading.Lock()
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
        self._moved(source.satellite.name, target.satellite.name)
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
        move = self._new(target.satellite.name, source, spoken_at)
        problem = target.music_player.why_not()
        if not problem:
            return self._once_heard(move, source, f"Moving it to {self._spoken_name(move.phone)}.")
        move.quiet = self._pause(source)
        if problem != NO_ANSWER:
            return {"success": False, "message": self._for_the_access(move, target, problem)}
        self._becomes(move, FOR_ITS_LINK, ASKED)
        self._on_a_thread(self._ask_again, move, target)
        return {"success": False, "message": f"{problem} {ONCE_IT_DOES}"}

    def wait_for(self, phone: str, source, spoken_at: str) -> Dict:
        """As to_phone, for one which isn't connected: it has the music as Nova is opened on it - see linked."""
        return self._once_heard(self._new(phone, source, spoken_at), source,
                                f"Open Nova on {self._spoken_name(phone)} and I'll move it.")

    def cant(self, source, message: str) -> Dict:
        """Pauses music which was to go to a phone that can't have it, as he is leaving all the same, and gives the reply."""
        self._pause(source)
        return {"success": False, "message": message}

    def _new(self, phone: str, source, spoken_at: str) -> _Move:
        """A move, in place of the last one."""
        self.stop()
        self._move = _Move(phone, source.satellite.name, spoken_at, self._now(source), until=time.monotonic() + WAITS_FOR)
        return self._move

    def _becomes(self, move: _Move, doing: str, *before: str) -> bool:
        """Has a move do something else, if it does one of what's given now. Says whether it did."""
        with self._lock:
            if move.doing not in before:
                return False
            move.doing = doing
            return True

    @staticmethod
    def _on_a_thread(do: Callable, *args):
        """Does what takes some seconds, as the user may want something else said meanwhile."""
        threading.Thread(target=do, args=args, daemon=True, name="to-the-phone").start()

    def _once_heard(self, move: _Move, source, message: str) -> Dict:
        """
        The reply to a move which can go ahead once it has been heard. Said over it, "no" or "stop" leaves the music where it
        is, and it goes on there if he is where it plays: that is only held for Nova to talk, where any other is paused now.
        """
        there = self._session_for(move.phone) is not None
        if self._sounds(source):
            self._pause(source)

        def begin() -> Dict:
            if move.doing == ASKED:
                # What plays on after that couldn't be paused.
                move.quiet = self._pause(source) and not self._plays(source)
                self._becomes(move, FOR_ITS_LINK, ASKED)
                target = self._session_for(move.phone)
                if target is not None:
                    self._on_a_thread(self._go_on, move, target, there)
            return {"success": True, "message": ""}

        return {"success": True, "message": message, "after_said": begin, "if_heard": True}

    @staticmethod
    def _sounds(source) -> bool:
        """Whether a satellite's music is heard now, and isn't only held for Nova to talk."""
        now = source.music_player.now_at()
        return now is not None and now[2]

    @classmethod
    def _plays(cls, source) -> bool:
        """
        Whether a satellite's music plays, or will once Nova has finished talking there. If he starts it himself while she
        talks, in Feishin say, only its being heard shows that.
        """
        return source.music_player.goes_on() or cls._sounds(source)

    @staticmethod
    def _pause(source) -> bool:
        """Pauses a satellite's music, for after Nova has talked there too. Says whether that worked."""
        try:
            worked = source.music_player.pause()["success"]
            source.music_player.cancel_resume()
            return bool(worked)
        except Exception as e:
            logger.warning(f"The music on the {source.satellite.name} satellite couldn't be paused: {type(e).__name__}")
            return False

    # What becomes of a move meanwhile

    def stop(self) -> None:
        """Calls off a move to a phone which isn't through, as the user has just said something else about the music."""
        move = self._move
        if move is None or not self._becomes(move, OVER, ASKED, FOR_ITS_LINK, FOR_THE_ACCESS, GOING):
            return
        phone = self._session_for(move.phone)
        if phone is not None and hasattr(phone.music_player, "stop_taking"):
            phone.music_player.stop_taking()

    def asked(self, names: Collection[str], pause: bool) -> None:
        """
        The user has asked for quiet, or for music. That calls a move off if it was asked for where the music is, where it
        is to go, or where he asked for the move. Nova's own pause for talking is no such thing, and never comes here.

        Args:
            names: The satellite he asked at, and those which share its room.
            pause: Whether it is quiet he asked for.
        """
        move = self._move
        if move is None:
            return
        # Music which only waits for the access would begin beside other music, wherever that is.
        if {move.phone, move.source, move.spoken_at} & set(names) or (not pause and move.doing == FOR_THE_ACCESS):
            self.stop()
        if not pause and move.doing == OVER:
            # That is what "it" is from now on.
            self._move = None

    def leave(self, names: Collection[str]) -> bool:
        """
        Calls a move off as asked does for quiet, where he says "never mind" and there is one to call off.

        Args:
            names: The satellite he said it at, and those which share its room.

        Returns:
            Whether there was.
        """
        if not self.on_its_way(names):
            return False
        self.stop()
        return True

    def on_its_way(self, names: Collection[str]) -> bool:
        """Whether a move which one of these has to do with is under way, or still waits."""
        move = self._move
        return (move is not None and move.doing != OVER and (move.doing == GOING or time.monotonic() <= move.until)
                and bool({move.phone, move.source, move.spoken_at} & set(names)))

    def giver(self, to: str, everyone: List) -> Optional[object]:
        """
        Whose music "it" is when he asks for a move to a phone again, after one which isn't through or came to nothing: the one
        it was to come from. For an hour, and not once he has listened to something else, on the phone or anywhere.

        Args:
            to: The satellite the music is to go to now.
            everyone: Every connected session.

        Returns:
            Its session, or None if there is none such.
        """
        move, named = self._move, {session.satellite.name: session for session in everyone}
        source = named.get(move.source) if move is not None and move.phone == to else None
        if source is None or not source.music_player or not source.music_player.has_music():
            return None
        if self._now(source) - move.at > COUNTS_FOR:
            return None
        for name, session in named.items():
            heard = getattr(session.music_player, "last_heard", lambda: None)() if name != move.source else None
            if heard is not None and heard > move.at:
                return None
        return source

    @staticmethod
    def _now(session) -> float:
        """The time by the clock all players go by."""
        return getattr(session.music_player, "_clock", time.monotonic)()

    def linked(self, session) -> None:
        """
        A phone has connected: it's asked what plays there, and has the music which waited for it.

        Args:
            session: Its session.
        """
        try:
            if hasattr(session.music_player, "begin"):
                session.music_player.begin()
        except Exception as e:
            logger.warning(f"Couldn't ask the {session.satellite.name} satellite what plays there: {type(e).__name__}")
        move = self._move
        if move is not None and move.phone == session.satellite.name and move.doing == FOR_ITS_LINK:
            self._go_on(move, session)

    def _go_on(self, move: _Move, target, at_once: bool = False):
        """
        A phone can be sent the music now. What goes wrong is said, and leaves it paused where it was: he has left that room.

        Args:
            move: The move.
            target: The phone's session.
            at_once: Whether he has only just asked, with the phone there, so that whatever plays on it is to make way.
        """
        if not self._becomes(move, OVER if time.monotonic() > move.until else GOING, FOR_ITS_LINK, FOR_THE_ACCESS):
            return
        if move.doing == OVER:
            return
        move.waited = move.waited or not at_once
        try:
            player, source = target.music_player, self._session_for(move.source)
            if not hasattr(player, "begin"):
                self._came_to_nothing(move, target, PHONE_MUSIC)
            elif move.sent is not None and player.took(move.sent):
                # It had begun, and only its answer was lost.
                self._arrived(move, source, target)
            elif source is None:
                self._came_to_nothing(
                    move, target, f"I can't reach {self._spoken_name(move.source)} any more, so I can't move its music.")
            elif not at_once and (player.is_playing() or not source.music_player.has_music()
                                  or (move.quiet and self._plays(source))):
                # He plays something of his own there, has it play where it was again, or has it elsewhere by now.
                self._becomes(move, OVER, GOING)
                self._move = None if self._move is move else self._move
            elif (problem := player.why_not()) == NO_ANSWER:
                self._lost(move, target)
            elif problem:
                self._tell(target, self._for_the_access(move, target, problem), move.spoken_at)
            else:
                self._take(move, source, target)
        except Exception as e:
            logger.warning(f"Couldn't move the music to the {move.phone} satellite: {type(e).__name__}")
            self._came_to_nothing(move, target, f"I couldn't move the music to {self._spoken_name(move.phone)}.")

    def _take(self, move: _Move, source, target):
        """Has a phone take the music, which has been paused where it was."""
        player, phone = source.music_player, target.music_player
        state = player.handing_over()
        if state is None:
            self._came_to_nothing(move, target, NO_MUSIC_TO_MOVE)
            return
        wanted = phone.expect()
        move.sent = state
        taken = phone.take_over({**state, "now_at": player.now_at, "wanted": lambda: move.doing == GOING and wanted()})
        if taken["success"]:
            self._arrived(move, source, target)
        elif not taken["message"]:
            # Something else was asked of the phone meanwhile.
            self._becomes(move, OVER, GOING)
        elif taken["message"] == NO_ANSWER or not target.satellite.connected:
            self._lost(move, target)
        elif taken.get("no_access"):
            if move.doing == GOING:
                self._tell(target, self._for_the_access(move, target, taken["message"]), move.spoken_at)
        else:
            self._came_to_nothing(move, target, taken["message"])

    def _arrived(self, move: _Move, source, target):
        """A phone plays the music. It is stopped where it was: source is the session the phone had it from, or None."""
        self._becomes(move, OVER, GOING)
        self._move = None if self._move is move else self._move
        # Its link may have dropped and be back since, with another player, which is the one that sounds.
        giver = self._session_for(move.source)
        if giver is not None and giver is source and move.quiet and self._plays(giver):
            # He has it play there again, so he has changed his mind.
            target.music_player.pause()
            return
        same = giver is not None and giver is source
        if not same:
            self.remember(move.source, [song.get("id") for song in move.sent["queue"]])
        if giver is not None and not self._stopped(giver):
            self._tell(target, f"It's on {self._spoken_name(move.phone)} now, but I couldn't stop it on "
                               f"{self._spoken_name(move.source)}.", move.spoken_at)
        self._moved(move.source, move.phone)
        if move.waited:
            self._note(move.phone, MUSIC_MOVED, move.spoken_at)
        if giver is not None and not same:
            # What was kept for it as its link went may only be about to go on.
            self.came_back(giver)

    def _came_to_nothing(self, move: _Move, target, message: str):
        """Says why a move failed - unless he has called it off by now."""
        if self._becomes(move, OVER, GOING):
            self._tell(target, message, move.spoken_at)

    def _tell(self, target, message: str, spoken_at: str):
        """Says what came of a move to a phone at the phone, where he is by now, or else where he asked."""
        name = target.satellite.name
        self._say(name if self._session_for(name) is not None else spoken_at, message, spoken_at)

    def _for_the_access(self, move: _Move, target, problem: str) -> str:
        """Has a move wait until Nova may see what plays on the phone, and gives what to say of that."""

        def go_on(player):
            phone = self._session_for(move.phone)
            if phone is not None:
                self._go_on(move, phone)

        self._becomes(move, FOR_THE_ACCESS, ASKED, GOING)
        move.until = time.monotonic() + WAITS_FOR
        return target.music_player.wait_for_access(problem, go_on, ONCE_ON)

    def _lost(self, move: _Move, target):
        """
        A phone gave no answer, which it always does while it can be reached: so its link has gone, whether or not that has
        been noticed, and what became of the music there isn't known. It goes on as the phone is back. One which answers
        everything but this, twice, isn't lost: its player doesn't take it.
        """
        if move.again is target and target.satellite.connected:
            self._came_to_nothing(move, target, NOT_TAKEN)
            return
        move.again = target
        if not move.lost:
            move.until = time.monotonic() + WAITS_FOR
        if not self._becomes(move, FOR_ITS_LINK, GOING):
            return
        back = self._session_for(move.phone)
        if back is not None and back is not target:
            self._go_on(move, back)
            return
        if not move.lost:
            move.lost = True
            self._say(move.spoken_at, LOST_PHONE, move.spoken_at)
        self._ask_again(move, target)

    def _ask_again(self, move: _Move, target):
        """Asks a phone which gave no answer again while it has the same link, which may only have been slow."""
        until = min(move.until, time.monotonic() + STILL_LINKED_FOR)
        while move.doing == FOR_ITS_LINK and target.satellite.connected and time.monotonic() < until:
            if target.music_player.begin():
                self._go_on(move, target)
                return
            time.sleep(ASKS_EVERY)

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

    def _moved(self, source: str, target: str):
        self._came_from(source)
        logger.info(f"Moved the music from the {source} satellite to the {target} one")
