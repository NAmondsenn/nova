"""
Driving Module.

What a phone on a drive may have done by saying yes. Driving, nobody can put a finger
on a phone for each big action, so his fingerprint as the drive starts lets them be read
back and answered aloud until it ends - see docs/decisions/0037.

The phone keeps a P-256 key in its secure chip which signs only just after his
fingerprint, and the brain keeps the public half in driving_keys.json. A challenge
signed with it unlocks big things on that drive. Everything else here takes that away
again: a stop, the drive's end, the phone gone quiet, a new password. The drives
themselves are kept nowhere, so a restarted brain covers nobody.

The user knows a drive as hands-free, as it's for walks too, and big things unlocked on
one as full access. The code, the messages and the settings' keys go by the older words.
"""

import base64
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Set, Tuple

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.protocol import DRIVES
from voice_assistant.storage import load_json, save_json

logger = logging.getLogger(__name__)

# How long a challenge may be answered, and what was read back said yes to, in seconds.
CHALLENGE_LASTS = 60
HELD_FOR = 60
# How long a drive lasts with nothing heard from its phone, in seconds: a tunnel or a stretch
# with no signal, but not a phone left somewhere.
QUIET_FOR = 30 * 60


@dataclass
class _Drive:
    """One phone's drive."""

    # When its phone was last heard from, and when it paused, if it has.
    heard: float
    paused: Optional[float] = None
    # Whether his fingerprint has unlocked big things on it.
    big: bool = False
    # Whether is_new has said that it is, and that big things are locked on it has been said.
    known: bool = False
    told: bool = False
    # Whether joins_car has said that its phone is in the car.
    in_car: bool = False
    # The journeys whose way was opened or turned down on it: how he was travelling, and where to.
    ways: Set[Tuple[str, str]] = field(default_factory=set)


@dataclass
class _Held:
    """What was read back at a phone, waiting for his yes."""

    id: str
    do: Callable[[], Dict]
    until: float


def read_key(spki: bytes) -> ec.EllipticCurvePublicKey:
    """
    Args:
        spki: A public key as DER SubjectPublicKeyInfo.

    Returns:
        The key.

    Raises:
        ValueError: It isn't a P-256 key.
    """
    try:
        key = serialization.load_der_public_key(spki)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise ValueError("not a public key") from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise ValueError("not a P-256 key")
    return key


class Driving:
    """The phones' keys, their drives and what is read back to them. Safe to use from any thread."""

    def __init__(self, path: str, on_a_drive: Callable[[str], bool], stop_minutes: Callable[[], int],
                 now: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        """
        Args:
            path: The file the phones' public keys are kept in.
            on_a_drive: Whether a satellite's connection now is one which said it's on a drive. It's
                asked with this one's lock held, so it mustn't wait for anything.
            stop_minutes: How long a stop may last, as set now.
            now: Monotonic time.
            wall: Epoch time, kept with a key.
        """
        self._path = path
        self._on_a_drive = on_a_drive
        self._stop_minutes = stop_minutes
        self._now = now
        self._wall = wall
        # Held for a whole change to the keys, the disk included, so one approved can't be added
        # after they were forgotten. Taken before _lock, never after, as every message from a phone
        # waits for that one.
        self._keys_lock = threading.Lock()
        self._lock = threading.Lock()
        self._drives: Dict[str, _Drive] = {}
        # Per phone: the bytes to sign, and when they're no longer taken.
        self._challenges: Dict[str, Tuple[bytes, float]] = {}
        self._held: Dict[str, _Held] = {}
        # Per phone: which request for its key is waiting for an approval.
        self._asked: Dict[str, str] = {}
        # The phones whose key is forgotten, and is still on the disk as that couldn't be saved.
        self._left_on_disk: Set[str] = set()
        self._stored = self._load()

    # The keys.

    def _load(self) -> Dict[str, Dict]:
        """The keys in the file. One which can't be read is no key, which is the safe way to fail."""
        try:
            stored = load_json(self._path, {})
            if not isinstance(stored, dict):
                raise ValueError("not a list of keys")
        except (OSError, ValueError) as e:
            logger.error(f"Could not read the phones' driving keys, so none are known ({type(e).__name__})")
            return {}
        keys = {}
        for name, each in stored.items():
            try:
                read_key(base64.b64decode(each["key"], validate=True))
            except (TypeError, KeyError, ValueError):
                logger.error(f"Could not read the {name} satellite's driving key, so it has none")
                continue
            keys[name] = each
        return keys

    def has_key(self, satellite: str) -> bool:
        """Whether a phone's key is known, so his fingerprint there can start a drive."""
        with self._lock:
            return satellite in self._stored

    def is_kept(self, satellite: str) -> bool:
        """Whether there's a key of a phone's to forget: one it has, or one still on the disk as forgetting it failed."""
        with self._lock:
            return satellite in self._stored or satellite in self._left_on_disk

    def add_key(self, satellite: str, spki: bytes) -> None:
        """
        Keeps a phone's key, in place of any it had. Only ever once he has approved it.

        Args:
            satellite: The phone.
            spki: Its public key, as DER SubjectPublicKeyInfo.

        Raises:
            ValueError: It isn't a P-256 key.
            OSError: It couldn't be saved, so the one before is still the phone's.
        """
        key = read_key(spki)
        with self._keys_lock:
            self._keep_key(satellite, key)

    def _keep_key(self, satellite: str, key: ec.EllipticCurvePublicKey):
        """As add_key, for one read already. The caller holds the keys' lock."""
        # Written afresh from the key itself, so nothing which came along with it is kept.
        spki = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        kept = {**self._stored, satellite: {"key": base64.b64encode(spki).decode(), "added": self._wall()}}
        save_json(self._path, kept, indent=2)
        with self._lock:
            self._stored = kept
            self._left_on_disk.clear()
            self._lock_up(satellite)
        logger.info(f"The {satellite} satellite's driving key was added")

    def ask_for_key(self, satellite: str) -> Optional[str]:
        """
        Says that a phone's key is about to be asked for, one at a time a phone, so a phone which
        asks over and over doesn't fill his approvals.

        Args:
            satellite: The phone.

        Returns:
            Which request it is, for add_asked_key and key_settled, or None if one is waiting.
        """
        with self._lock:
            if satellite in self._asked:
                return None
            self._asked[satellite] = secrets.token_hex(8)
            return self._asked[satellite]

    def add_asked_key(self, satellite: str, request: str, spki: bytes) -> bool:
        """
        Keeps a key which has been approved, as add_key, unless the phone has been set up afresh
        since: that approval was for the phone before, which may not be his now.

        Args:
            satellite: The phone.
            request: Which request it was, from ask_for_key.
            spki: Its public key.

        Returns:
            Whether it was kept.

        Raises:
            ValueError, OSError: As add_key.
        """
        key = read_key(spki)
        with self._keys_lock:
            with self._lock:
                if self._asked.get(satellite) != request:
                    return False
            self._keep_key(satellite, key)
        return True

    def key_settled(self, satellite: str, request: str) -> None:
        """Says that a request for a key is over, however it ended, so another may be made."""
        with self._lock:
            if self._asked.get(satellite) == request:
                del self._asked[satellite]

    def forget(self, satellite: str) -> None:
        """
        Forgets a phone's key and ends its drive, as for one removed or given a new password:
        whoever has that password now may not have his finger.

        Args:
            satellite: The phone.

        Raises:
            OSError: The key couldn't be taken off the disk, so it would be back after a restart.
                The drive is over, and the key forgotten until then, all the same.
        """
        with self._keys_lock:
            with self._lock:
                kept = {name: each for name, each in self._stored.items() if name != satellite}
                known = len(kept) < len(self._stored) or satellite in self._left_on_disk
                self._stored = kept
                self._asked.pop(satellite, None)
                self._drives.pop(satellite, None)
                self._lock_up(satellite)
                if known:
                    self._left_on_disk.add(satellite)
            if known:
                save_json(self._path, kept, indent=2)
                with self._lock:
                    self._left_on_disk.clear()
                logger.info(f"The {satellite} satellite's driving key was forgotten")

    # A drive.

    def _current(self, satellite: Optional[str]) -> Optional[_Drive]:
        """A phone's drive, ended here if its time has run out. The caller holds the lock."""
        drive = self._drives.get(satellite)
        if drive is None:
            return None
        # A stop is over at its own time, which may be longer than a phone may go unheard: one put
        # away through it has nothing to say, and nothing big can be done meanwhile.
        since, lasts = ((drive.heard, QUIET_FOR) if drive.paused is None
                        else (drive.paused, self._stop_minutes() * 60))
        if self._now() - since <= lasts:
            return drive
        del self._drives[satellite]
        self._lock_up(satellite)
        logger.info(f"The {satellite} satellite's drive ran out")
        return None

    def _lock_up(self, satellite: str):
        """Has big things need his fingerprint again. The caller holds the lock."""
        self._challenges.pop(satellite, None)
        self._held.pop(satellite, None)
        drive = self._drives.get(satellite)
        if drive is not None:
            drive.big = False

    def _covers(self, satellite: Optional[str]) -> bool:
        """As covers. The caller holds the lock."""
        drive = self._current(satellite)
        return drive is not None and drive.big and drive.paused is None and bool(self._on_a_drive(satellite))

    def covers(self, satellite: Optional[str]) -> bool:
        """
        Args:
            satellite: Where something big was asked, or None for nowhere in particular.

        Returns:
            Whether it may be read back and answered aloud there: his fingerprint unlocked big
            things on the drive that phone is on now, and it isn't paused.
        """
        with self._lock:
            return self._covers(satellite)

    def begin(self, satellite: str) -> None:
        """Says that a phone has connected on a drive: the one it was on, or a new one with big things locked."""
        with self._lock:
            if self._current(satellite) is None:
                self._drives[satellite] = _Drive(heard=self._now())

    def is_new(self, satellite: str) -> bool:
        """Whether the drive a phone is on is one this hasn't said it of before."""
        with self._lock:
            drive = self._current(satellite)
            if drive is None or drive.known:
                return False
            drive.known = True
            return True

    def joins_car(self, satellite: str) -> bool:
        """Whether the drive a phone is on is in the car for the first time, which this says once: it may begin as a walk."""
        with self._lock:
            drive = self._current(satellite)
            if drive is None or drive.in_car:
                return False
            drive.in_car = True
            return True

    def challenge(self, satellite: str) -> Optional[bytes]:
        """
        Args:
            satellite: The phone.

        Returns:
            32 bytes for it to sign, taken once and for a minute, in place of any before - or None
            with no key of its to check the answer with. Until it's answered big things are locked.
        """
        with self._lock:
            if satellite not in self._stored:
                return None
            self._current(satellite)
            self._lock_up(satellite)
            challenge = secrets.token_bytes(32)
            self._challenges[satellite] = (challenge, self._now() + CHALLENGE_LASTS)
            return challenge

    def start(self, satellite: str, how: str, signature: bytes) -> bool:
        """
        Unlocks big things on the drive a phone is on, if his fingerprint was given there just now.

        Args:
            satellite: The phone, as its password proved.
            how: "car" or "walk", as it signed.
            signature: Its answer to the challenge: ECDSA with SHA-256 over both and the challenge.

        Returns:
            Whether they're unlocked. The challenge is used up either way.
        """
        with self._lock:
            challenge, until = self._challenges.pop(satellite, (None, 0.0))
            drive = self._current(satellite)
            stored = self._stored.get(satellite)
            if challenge is None or self._now() > until or drive is None or stored is None or how not in DRIVES:
                logger.warning(f"The {satellite} satellite's signature was for no challenge it has now")
                return False
            signed = b"|".join((b"nova-drive", satellite.encode(), how.encode(), challenge))
            try:
                read_key(base64.b64decode(stored["key"])).verify(signature, signed, ec.ECDSA(hashes.SHA256()))
            except InvalidSignature:
                logger.warning(f"The {satellite} satellite's signature wasn't one its driving key makes")
                return False
            drive.big, drive.paused, drive.heard = True, None, self._now()
        logger.info(f"Big things are unlocked on the {satellite} satellite's drive ({how})")
        return True

    def pause(self, satellite: str) -> None:
        """Locks big things at a phone which has stopped, until it resumes within the stop. A second one changes nothing."""
        with self._lock:
            self._challenges.pop(satellite, None)
            self._held.pop(satellite, None)
            drive = self._current(satellite)
            if drive is not None and drive.paused is None:
                drive.paused = self._now()

    def resume(self, satellite: str) -> bool:
        """
        Says that a phone is on its way again.

        Args:
            satellite: The phone.

        Returns:
            Whether big things are unlocked there: only if they were, and the stop wasn't too long.
        """
        with self._lock:
            drive = self._current(satellite)
            if drive is not None:
                drive.paused, drive.heard = None, self._now()
            return self._covers(satellite)

    def lock(self, satellite: str) -> None:
        """Has big things need his fingerprint again on a drive which goes on."""
        with self._lock:
            self._lock_up(satellite)

    def turn_off(self, satellite: str) -> None:
        """As lock, asked for by the user himself, so there's no need to tell him of it on this drive."""
        with self._lock:
            self._lock_up(satellite)
            drive = self._current(satellite)
            if drive is not None:
                drive.told = True

    def end(self, satellite: str) -> None:
        """Ends a phone's drive, and lets go of what was read back on it."""
        with self._lock:
            self._drives.pop(satellite, None)
            self._lock_up(satellite)

    def on(self, satellite: Optional[str]) -> bool:
        """Whether a phone's drive is still on, unlocked or not - as it is through a stop, until that's too long."""
        with self._lock:
            return self._current(satellite) is not None

    def heard(self, satellite: str) -> None:
        """Says that something was heard from a phone. One whose time has run out stays ended."""
        with self._lock:
            drive = self._current(satellite)
            if drive is not None:
                drive.heard = self._now()

    def may_say_locked(self, satellite: str) -> bool:
        """Whether that big things are locked is still to be said on the drive a phone is on: once a drive."""
        with self._lock:
            drive = self._current(satellite)
            if drive is None or drive.told:
                return False
            drive.told = True
            return True

    def locked_unsaid(self, satellite: str) -> None:
        """Says that it couldn't be said after all, so it's still to be."""
        with self._lock:
            drive = self._current(satellite)
            if drive is not None:
                drive.told = False

    def settle_way(self, satellite: str, how: Optional[str], destination: str) -> None:
        """
        Notes that the way to a place has been opened, or turned down, so that he isn't asked again.

        Args:
            satellite: The phone.
            how: Its drive's kind, "car" or "walk", as a walk may turn into a drive - or None for neither, of which
                nothing is kept.
            destination: Where to, as Google is asked.
        """
        with self._lock:
            drive = self._current(satellite)
            if drive is not None and how is not None:
                drive.ways.add((how, destination.casefold()))

    def ways_settled(self, satellite: str, how: Optional[str]) -> Set[str]:
        """The places settle_way was told of on the drive or walk a phone is on, in lower case."""
        with self._lock:
            drive = self._current(satellite)
            return {place for each, place in drive.ways if each == how} if drive is not None else set()

    # What was read back.

    def hold(self, satellite: str, description: str, do: Callable[[], Dict]) -> str:
        """
        Holds something big until he says yes to it. Only the last thing read back at a phone is
        held, as a yes is to that.

        Args:
            satellite: The phone it was asked at.
            description: What it does, as it's read back.
            do: Does it, giving a reply with a "message".

        Returns:
            Its id, for take.
        """
        held = _Held(secrets.token_hex(16), do, self._now() + HELD_FOR)
        with self._lock:
            self._held[satellite] = held
        logger.info(f"Read back at the {satellite} satellite: {description}", extra=TRANSCRIPT)
        return held.id

    def let_go(self, satellite: str) -> None:
        """Lets go of what was read back at a phone, as when its connection goes."""
        with self._lock:
            self._held.pop(satellite, None)

    def take(self, satellite: str, id: str) -> Optional[Callable[[], Dict]]:
        """
        Args:
            satellite: The phone he said yes at.
            id: What he said yes to, from hold.

        Returns:
            What does it, once - or None if it isn't held for that phone, was read back over a
            minute ago, or the drive no longer covers it.
        """
        with self._lock:
            held = self._held.get(satellite)
            if held is None or held.id != id:
                return None
            del self._held[satellite]
            return held.do if self._now() <= held.until and self._covers(satellite) else None
