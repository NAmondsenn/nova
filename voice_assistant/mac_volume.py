"""
Mac Volume Module.

The Mac's own volume and its microphone mute, for SystemVolume (see pc_volume.py) - the
output volume and mute, which scale everything the Mac plays, Nova included, and the input
volume, which is as near to a microphone mute as macOS has. See
docs/superpowers/specs/2026-11-26-mac-app-design.md.

It goes through AppleScript's `get volume settings` and `set volume`, run with osascript:
nothing to install, and no permission to ask for. macOS has no mute for the microphone,
so Nova's mute of it is the input volume at 0, with the level from before kept in a file
so a restart or a quit while muted doesn't leave it at 0 for good. Every call to the Mac is
run_script, which the tests replace.
"""

import logging
import os
import subprocess
from typing import Any, Callable, Dict, Optional

from voice_assistant import paths, storage

logger = logging.getLogger(__name__)

# The most seconds each osascript is waited for. A change is a read and a write, so two of
# them have to fit in pc_volume's JOB_WAIT (3): a hung one is then an OSError of its own
# rather than a timeout of the volume's thread.
SCRIPT_WAIT = 1.2

# The input volume, in percent, an unmute gives when none was saved from before the mute
# (it was muted by hand, or the file was lost).
RESTORE_INPUT = 75

# The input volume from before Nova's mute, {"level": 0 to 100}.
LEVEL_FILE = os.path.join(paths.DATA_DIR, "mic_level_before_mute.json")


def run_script(script: str) -> str:
    """
    Runs one line of AppleScript.

    Args:
        script: The AppleScript.

    Returns:
        What osascript printed, without the line end.

    Raises:
        OSError: osascript isn't there, failed, or took longer than SCRIPT_WAIT seconds.
    """
    try:
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=True,
                              timeout=SCRIPT_WAIT)
    except subprocess.SubprocessError as e:
        raise OSError(f"osascript failed ({type(e).__name__})") from e
    return done.stdout.strip()


def parse_settings(text: str) -> Dict[str, Any]:
    """
    Reads the line `get volume settings` prints.

    Args:
        text: For example "output volume:44, input volume:75, alert volume:100, output muted:false".

    Returns:
        Each setting by its name: the volumes as whole numbers, the mute as a bool, and None
        for a `missing value` (a device with no volume to set).
    """
    settings: Dict[str, Any] = {}
    for part in text.split(","):
        name, _, value = part.strip().partition(":")
        value = value.strip()
        if value == "missing value":
            settings[name] = None
        elif value in ("true", "false"):
            settings[name] = value == "true"
        else:
            try:
                settings[name] = int(float(value))
            except ValueError:
                settings[name] = None
    return settings


class _Output:
    """The output's volume as 0 to 1, and its mute, in the shape pc_volume's _Endpoint has."""

    def __init__(self, run: Callable[[str], str]):
        # Read by the first thing asked of this object and kept until a change (which clears it), so a
        # job which asks several things reads once.
        self._read: Optional[Dict[str, Any]] = None
        self._run = self._clearing(run)

    def _clearing(self, run):
        def go(script: str) -> str:
            if script != "get volume settings":
                self._read = None
            return run(script)
        return go

    def _settings(self) -> Dict[str, Any]:
        if self._read is None:
            self._read = parse_settings(self._run("get volume settings"))
        return self._read

    def _volume(self) -> int:
        value = self._settings().get("output volume")
        if value is None:
            raise OSError("The output has no volume to set")
        return value

    def level(self) -> float:
        return self._volume() / 100

    def set_level(self, level: float):
        self._run(f"set volume output volume {round(max(0.0, min(1.0, level)) * 100)}")

    def muted(self) -> bool:
        return bool(self._settings().get("output muted"))

    def set_mute(self, mute: bool):
        self._run("set volume with output muted" if mute else "set volume without output muted")


class _Input:
    """The microphone's volume as 0 to 1, muted when it is 0, in the shape pc_volume's _Endpoint has."""

    def __init__(self, run: Callable[[str], str], level_file: str):
        self._run = run
        self._level_file = level_file
        # Kept as _Output's is.
        self._read: Optional[Dict[str, Any]] = None
        self._run = _Output._clearing(self, run)

    def _volume(self) -> int:
        if self._read is None:
            self._read = parse_settings(self._run("get volume settings"))
        value = self._read.get("input volume")
        if value is None:
            raise OSError("The input has no volume to set")
        return value

    def level(self) -> float:
        return self._volume() / 100

    def set_level(self, level: float):
        self._run(f"set volume input volume {round(max(0.0, min(1.0, level)) * 100)}")

    def muted(self) -> bool:
        return self._volume() == 0

    def set_mute(self, mute: bool):
        """
        Mutes by setting the input volume to 0, keeping what it was in the level file, or puts
        it back and removes the file. A mute when it's already 0 keeps the level from before.
        """
        if mute:
            now = self._volume()
            if now > 0:
                try:
                    storage.save_json(self._level_file, {"level": now})
                except OSError as e:
                    # Muted all the same: an unmute then gives RESTORE_INPUT.
                    logger.warning(f"Couldn't keep the microphone's level before its mute ({type(e).__name__})")
            self._run("set volume input volume 0")
            return
        # An unmute of a microphone which isn't muted leaves its level alone.
        if self._volume() == 0:
            self._run(f"set volume input volume {self._saved_level()}")
        try:
            os.remove(self._level_file)
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning(f"Couldn't remove the microphone's saved level ({type(e).__name__})")

    def _saved_level(self) -> int:
        """The level from before the mute, or RESTORE_INPUT if none was kept or it can't be read."""
        try:
            kept = storage.load_json(self._level_file)
        except (OSError, ValueError):
            return RESTORE_INPUT
        level: Optional[Any] = kept.get("level") if isinstance(kept, dict) else None
        if isinstance(level, (int, float)) and not isinstance(level, bool) and 0 < level <= 100:
            return round(level)
        return RESTORE_INPUT


class MacAudio:
    """The Mac's output and microphone, as pc_volume.SystemVolume's backend contract has them."""

    def __init__(self, run: Callable[[str], str] = run_script, level_file: str = LEVEL_FILE):
        """
        Args:
            run: Runs a line of AppleScript and gives what it printed - run_script, or a fake.
            level_file: Where the microphone's level from before a mute is kept.
        """
        self._run = run
        self._level_file = level_file
        # Reached once now, so a Mac whose osascript can't be run says so as the satellite starts.
        run("get volume settings")

    def endpoint(self) -> _Output:
        """The output's volume and mute."""
        return _Output(self._run)

    def microphone(self) -> _Input:
        """The microphone's volume, and its mute, which is that volume at 0."""
        return _Input(self._run, self._level_file)
