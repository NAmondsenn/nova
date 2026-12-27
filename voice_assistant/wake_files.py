"""
Wake Files Module.

What a phone listens for its wake word with on a drive, given to it over its connection:
openWakeWord's two shared models, which come with its package on the brain, and the wake
word itself, trained for a phone's microphone, which is put in the phone-wake folder of
Nova's data folder by hand. It is the voice of whoever trained it, so it is never in the
repo, and most installs have none: then there is nothing to give, which is nothing wrong.
"""

import hashlib
import importlib.util
import logging
import os
import threading
from typing import Any, BinaryIO, Dict, Optional, Set, Tuple

from voice_assistant import protocol
from voice_assistant.wake_phrase import DEFAULT_WAKE_WORD

logger = logging.getLogger(__name__)

# openWakeWord's own, which every wake word needs, and the wake word's.
SHARED = ("melspectrogram.onnx", "embedding_model.onnx")
WAKE_WORD_FILE = "hey_nova.onnx"


def package_folder() -> Optional[str]:
    """
    Returns the folder openWakeWord's package keeps its models in, or None if it isn't installed. The
    package is only looked for, never loaded, as the brain has no other use for it.
    """
    try:
        found = importlib.util.find_spec("openwakeword")
    except ValueError:
        # One which is loaded with no word of where from, as a stand-in for it is.
        return None
    if found is None or not found.submodule_search_locations:
        return None
    return os.path.join(list(found.submodule_search_locations)[0], "resources", "models")


def _mark(file: BinaryIO) -> Tuple[int, int]:
    """Returns an open file's size and when it was last written, which change if what's in it does."""
    found = os.fstat(file.fileno())
    return found.st_size, found.st_mtime_ns


def _checksum(file: BinaryIO) -> str:
    """Returns the SHA-256 of an open file, as hex."""
    return hashlib.file_digest(file, "sha256").hexdigest()


class WakeFiles:
    """The files a phone listens for its wake word with, and pieces of them."""

    def __init__(self, folder: str, package: Optional[str]):
        """
        Args:
            folder: The folder the wake word's own file is put in.
            package: The folder openWakeWord's two are in, as package_folder gives it - None for none.
        """
        self._paths: Dict[str, str] = {name: os.path.join(package, name) for name in SHARED} if package else {}
        self._paths[WAKE_WORD_FILE] = os.path.join(folder, WAKE_WORD_FILE)
        # Each phone's session asks on threads of its own.
        self._lock = threading.Lock()
        # Each file as it was last listed: its mark, and the checksum of what it held then.
        self._listed: Dict[str, Tuple[Tuple[int, int], str]] = {}
        # The files it has been said can't be read, so each is said once and not at every state.
        self._said: Set[str] = set()

    def listed(self) -> Optional[Dict[str, Any]]:
        """
        Returns:
            The wake word and its files as a phone is told of them - {"word", "files": [{"name",
            "size", "sha256"}]} - or None unless every one of them is there. Looked for afresh each
            time, so a file put there is found with no restart, but a checksum is only worked out
            when a file's size or time has changed.
        """
        with self._lock:
            if len(self._paths) <= len(SHARED):
                return None
            files = []
            for name, path in self._paths.items():
                noted = self._noted(name, path)
                if noted is None:
                    return None
                (size, _), sha256 = noted
                files.append({"name": name, "size": size, "sha256": sha256})
            return {"word": DEFAULT_WAKE_WORD, "files": files}

    def _noted(self, name: str, path: str) -> Optional[Tuple[Tuple[int, int], str]]:
        """Returns a file's mark and checksum as it is now, noting them - None if it isn't there. The caller holds the lock."""
        try:
            with open(path, "rb") as file:
                mark = _mark(file)
                if not mark[0]:
                    # One which is still being copied there, say.
                    return None
                if name not in self._listed or self._listed[name][0] != mark:
                    self._listed[name] = (mark, _checksum(file))
        except FileNotFoundError:
            return None
        except OSError as e:
            if name not in self._said:
                self._said.add(name)
                logger.warning(f"Could not read {name}, so a phone has no wake word on a drive: {e}")
            return None
        return self._listed[name]

    def piece(self, name: str, start: int) -> Optional[bytes]:
        """
        Args:
            name: The file's name, as a phone asked for it - only ever looked up among the listed
                ones, never made a path of.
            start: How many bytes into it the piece starts.

        Returns:
            The next protocol.WAKE_PIECE bytes, or what is left of the file. None if there are none
            there, it isn't one of the listed files, or it has changed since it was listed, as a
            phone which put pieces of two files together would have neither.
        """
        with self._lock:
            noted = self._listed.get(name)
        if noted is None or not 0 <= start < noted[0][0]:
            return None
        try:
            with open(self._paths[name], "rb") as file:
                file.seek(start)
                piece = file.read(protocol.WAKE_PIECE)
                # Looked at once it's read, so one written over meanwhile is seen too.
                return piece if _mark(file) == noted[0] else None
        except OSError:
            return None
