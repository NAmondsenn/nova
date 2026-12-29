"""
Drive Messages Module.

What the brain does about each thing a phone says of its drive - see protocol.py's drive_
messages. What may be done on one is driving.py's to say; this passes it on, answers the
phone and has Nova say what the user should hear. A phone is known by the name its password
proved as it connected, never by anything in a message.

A drive's key, challenges and signatures are never logged.
"""

import base64
import logging
import queue
import threading
from typing import Dict, List, Optional

from voice_assistant.actions import DRIVE_OVER
from voice_assistant.driving import read_key

logger = logging.getLogger(__name__)

# How often a phone's thread looks whether it has gone, in seconds, while it says nothing.
CHECK = 1.0

# Said once a drive: the brain has forgotten that it was unlocked - and it began with no link, so never was.
LOCKED_AGAIN = "Full access needs your fingerprint again. Turn it on when you've stopped."
LOCKED = "Full access is off. Turn it on when you've stopped."

# What only a phone which connected on a drive may say.
ONLY_ON_A_DRIVE = ("drive_ask", "drive_start", "drive_resume", "drive_ending")

# What only locks big things, so is done though the phone has gone since saying it: dropped, it would leave them
# unlocked for the phone's next connection.
ONLY_LOCKS = ("drive_pause", "drive_end")

# What a phone waits to be told how its drive stands after. It counts those, to know an answer from news.
ANSWERED = ("drive_ask", "drive_start", "drive_resume", "drive_pause", "drive_end")


class DriveMessages:
    """Answers what phones say of their drives."""

    def __init__(self, brain):
        """
        Args:
            brain: The brain, for its driving, sessions and approvals.
        """
        self.brain = brain
        self._lock = threading.Lock()
        # The phones being asked whether to keep going, so one asking over and over is asked for once.
        self._asking = set()

    def connected(self, satellite) -> None:
        """
        Notes that a phone has connected, on a drive or not, as its connection becomes the one it has. What
        was read back on its last is let go of either way, as the question went with it.

        Args:
            satellite: The satellite, of any kind.
        """
        # A satellite a test puts in by hand may say nothing of its machine.
        if getattr(satellite, "machine", None) != "phone":
            return
        driving = self.brain.driving
        driving.let_go(satellite.name)
        if satellite.drive is None:
            # Without saying it paused, the car has gone all the same.
            driving.pause(satellite.name)
        else:
            driving.begin(satellite.name)

    def take(self, session) -> None:
        """
        Does what a phone says of its drive, one thing after another until it goes. On a thread of its own,
        as an answer can take as long as a slow link does.

        Args:
            session: The phone's session.
        """
        satellite = session.satellite
        while satellite.connected:
            # Before the look, so one said in between wakes it again.
            satellite.drive_said.clear()
            unanswered: List[str] = []
            try:
                if self._take_one(session, unanswered):
                    continue
            except Exception:
                logger.exception(f"Couldn't do what the {satellite.name} satellite said of its drive")
                if unanswered:
                    self._tell_after_all(satellite)
                continue
            satellite.drive_said.wait(CHECK)

    def gone(self, session) -> None:
        """
        Does what a phone said which only locks big things, and its thread hadn't come to as its connection
        went - see _said_before_it_went - and drops the rest. The caller holds the brain's lock.

        Args:
            session: The session of the connection which went, of any satellite.
        """
        satellite = session.satellite
        # A satellite a test puts in by hand may say nothing of its machine.
        if getattr(satellite, "machine", None) != "phone":
            return
        while True:
            try:
                message = satellite.drive_messages.get_nowait()
            except queue.Empty:
                return
            self._said_before_it_went(session, message)

    def _said_before_it_went(self, session, message: Dict) -> None:
        """
        Does one thing a phone said on a connection which has gone since, if all it does is lock: what's in
        ONLY_LOCKS, and full access turned off by the user, or he'd be told of that on the next one. The caller
        holds the brain's lock.

        Args:
            session: The session of that connection.
            message: What it said.
        """
        satellite, kind = session.satellite, message["type"]
        if not self._not_replaced(session):
            return
        if kind in ONLY_LOCKS:
            self._lock_for(satellite.name, kind)
        elif kind == "drive_resume" and not message["big"] and satellite.unlocked:
            self.brain.driving.turn_off(satellite.name)

    def _not_replaced(self, session) -> bool:
        """Whether no newer connection has taken a phone's place, gone or not. The caller holds the brain's lock."""
        return self.brain.sessions.get(session.satellite.name) in (session, None)

    def _lock_for(self, name: str, kind: str) -> None:
        """Pauses or ends a phone's drive, as it said."""
        if kind == "drive_pause":
            self.brain.driving.pause(name)
        else:
            self.brain.driving.end(name)

    def _tell_after_all(self, satellite) -> None:
        """Answers a phone whose message couldn't be done, or it would take the next answer it gets for that one's."""
        try:
            self._tell(satellite)
        except Exception:
            # Whatever is wrong with the drive is wrong with this too. Locked is what costs nothing if it's untrue.
            logger.exception(f"Couldn't say how the {satellite.name} satellite's drive stands")
            satellite.send("drive", on=satellite.drive is not None, big=False)

    def _take_one(self, session, unanswered: Optional[List[str]] = None) -> bool:
        """
        Does the next thing a phone said of its drive, and answers it.

        Args:
            session: The phone's session.
            unanswered: An empty list, which has what it said in it for as long as the phone waits for its answer -
                or None if nobody asks.

        Returns:
            Whether there was one.
        """
        satellite = session.satellite
        name, driving = satellite.name, self.brain.driving
        unanswered = [] if unanswered is None else unanswered
        challenge = why = None
        joins = started = astray = False
        # Taken and done in one hold of the lock, so none is ever out of the queue and not yet done as a newer
        # connection takes this one's place. The change is made only while this is the phone's connection now, so
        # one it has already replaced can't unlock, or carry on, the drive after it - see gone for the rest.
        with self.brain._lock:
            try:
                message = satellite.drive_messages.get_nowait()
            except queue.Empty:
                return False
            kind = message["type"]
            if kind in ANSWERED:
                unanswered.append(kind)
            if kind in ONLY_LOCKS:
                if not self._not_replaced(session):
                    return True
                self._lock_for(name, kind)
            elif self.brain.sessions.get(name) is not session or not satellite.connected:
                self._said_before_it_went(session, message)
                return True
            elif kind in ONLY_ON_A_DRIVE and satellite.drive is None:
                astray = True
            elif kind == "drive_ask":
                driving.begin(name)
                # Known from here on, for a drive_resume after it.
                driving.is_new(name)
                joins = satellite.drive == "car" and driving.joins_car(name)
                challenge = driving.challenge(name)
                why = "no_key" if challenge is None else None
            elif kind == "drive_start":
                started = driving.start(name, message["how"], message["signature"])
                why = None if started else "refused" if driving.has_key(name) else "no_key"
            elif kind == "drive_resume":
                # The one it was on may have run out here a moment before it would have on the phone, which goes on
                # driving: a new one then, with big things locked, as for a phone which has just connected.
                driving.begin(name)
                new = driving.is_new(name)
                if not message["big"] and satellite.unlocked:
                    # It was, on this very connection, so he has turned it off himself just now, and is told nothing.
                    driving.turn_off(name)
                elif not message["big"]:
                    # What the phone doesn't believe is unlocked isn't: a drive which ended with no link to say
                    # so mustn't leave the next one unlocked.
                    driving.lock(name)
                # One which was unlocked and is new here is the one he has been on, which a brain started again
                # since knows nothing of, so a mute of his may be from the middle of it.
                joins = satellite.drive == "car" and driving.joins_car(name) and not (new and message["big"])
                if not driving.resume(name) and message["big"]:
                    why = "restarted"
            if driving.covers(name):
                satellite.unlocked = True
        if not satellite.connected:
            return True
        if kind == "drive_key":
            self._key_given(session, message["key"])
            return True
        if astray:
            logger.warning(f"The {name} satellite sent {kind} on a connection which isn't a drive's")
            self._tell(satellite)
            return True
        if joins:
            # Muted before that, it would hear nothing in the car, where no hand is free to unmute it. Not as a walk
            # begins, which is pressed to talk, but as that joins the car.
            self._unmute(session)
        if kind == "drive_ending":
            self._ask_to_keep_going(session)
        elif kind == "drive_end" and message["aloud"]:
            # In a conversation it would wait for a gap, and the phone lets go before there is one: it records nothing
            # more by now, so the brain hears no end of a turn.
            session.end_conversation("said")
            # The phone lets go of the link once told, so only when this has been heard.
            self._say(session, DRIVE_OVER, then=lambda said: self._tell(satellite))
        elif challenge is not None:
            satellite.send("drive_challenge", challenge=base64.b64encode(challenge).decode())
        else:
            self._tell(satellite, why)
            unanswered.clear()
            if kind == "drive_resume":
                self._say_locked(session, LOCKED_AGAIN if why else LOCKED)
        return True

    def _tell(self, satellite, why: Optional[str] = None) -> None:
        """
        Tells a phone how its drive stands with the brain.

        Args:
            satellite: The phone.
            why: Why big things are locked, as protocol.py has it, or None to leave it out.
        """
        driving = self.brain.driving
        satellite.send("drive", on=driving.on(satellite.name), big=driving.covers(satellite.name),
                       **({"why": why} if why else {}))

    def tell_now(self, name: str) -> None:
        """Tells a phone how its drive stands, if it's connected, as when its key has been added or forgotten."""
        session = self.brain.session_for(name)
        if session is not None:
            self._tell(session.satellite, None if self.brain.driving.has_key(name) else "no_key")

    @staticmethod
    def _unmute(session) -> None:
        """Lets go of a phone's own mute, if it's muted."""
        if session.muted:
            logger.info(f"The {session.satellite.name} satellite is in the car, so it's listening again")
            session.set_muted(False)

    @staticmethod
    def _say(session, message: str, then=lambda said: None, still_wanted=None) -> None:
        """Has Nova say something at a phone on a thread of its own, then does something, given whether it was said."""
        def say():
            said = False
            try:
                said = session.announce(message, sound=None, volume_kind="general", still_wanted=still_wanted)
            except Exception:
                logger.exception(f"Couldn't say something of the drive at the {session.satellite.name} satellite")
            finally:
                then(said)

        threading.Thread(target=say, daemon=True, name=f"drive-{session.satellite.name}").start()

    def _say_locked(self, session, message: str) -> None:
        """Says that big things are locked on a drive which has connected so, once a drive."""
        name, driving = session.satellite.name, self.brain.driving
        if driving.covers(name) or not driving.may_say_locked(name):
            return
        # Not once he has unlocked them, while it waited its turn.
        self._say(session, message, still_wanted=lambda: not driving.covers(name),
                  then=lambda said: None if said else driving.locked_unsaid(name))

    def _ask_to_keep_going(self, session) -> None:
        """Asks whether a walk which is nearly over is to go on."""
        name = session.satellite.name
        with self._lock:
            if name in self._asking or not self.brain.driving.on(name):
                return
            self._asking.add(name)

        def ask():
            try:
                session.ask_to_keep_going()
            except Exception:
                logger.exception(f"Couldn't ask at the {name} satellite whether to keep going")
            finally:
                with self._lock:
                    self._asking.discard(name)

        threading.Thread(target=ask, daemon=True, name=f"drive-{name}").start()

    def _key_given(self, session, spki: bytes) -> None:
        """
        Asks him whether a phone's key may be kept, by an approval of its own however lately he gave
        another, as from then on his fingerprint there unlocks big things. One request a phone at a time.

        Args:
            session: The phone's session.
            spki: The key, as the phone sent it.
        """
        name, driving, brain = session.satellite.name, self.brain.driving, self.brain
        try:
            read_key(spki)
        except ValueError as e:
            logger.warning(f"The {name} satellite sent a driving key which was dropped: {e}")
            self._tell(session.satellite, None if driving.has_key(name) else "no_key")
            return
        request = driving.ask_for_key(name)
        if request is None:
            logger.info(f"The {name} satellite sent a driving key again while the last waits for an approval")
            return
        if not session.satellite.connected:
            # Let go as it asked, for a new password say, which may have forgotten its requests just before this one.
            driving.key_settled(name, request)
            return

        def keep() -> Dict:
            if not driving.add_asked_key(name, request, spki):
                return {"success": False, "message": "That phone was set up again or its fingerprint forgotten, so I haven't kept it."}
            return {"success": True, "message": "Your fingerprint on that phone turns on full access in hands-free now."}

        def ended(note: Optional[str] = None) -> None:
            driving.key_settled(name, request)
            self.tell_now(name)

        phone = brain.spoken_name(name)
        try:
            reply = brain.approvals.gate(f"Let your fingerprint on {phone} turn on full access in hands-free", keep,
                                         name, ended=ended, undone="set up full access", fresh=True)
        except Exception:
            # Or no other could be asked for until a restart.
            ended()
            raise
        if not reply["success"]:
            ended()
        self._say(session, reply["message"])
