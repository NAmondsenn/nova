"""
Update State Module.

What a satellite remembers about its updates, in one folder: the update it has begun and
is waiting to see running (pending.json), the file the installer's helper waits for
before it keeps the new code (confirmed), the result still to tell the brain
(result.json), and the latest failure (failed.json), so the same broken commit isn't
fetched and tried again and again - though one which only didn't reconnect is tried once
more (tried_again.json).

Every write is atomic (storage.save_json), and reading a missing or broken file gives
nothing rather than an error - a satellite which can't read its notes carries on as if
there were none.
"""

import logging
import os
import time
from typing import Dict, Optional

from voice_assistant import protocol, storage

logger = logging.getLogger(__name__)

# Most "needs you" lines kept, so one result stays small.
_NEEDS_YOU_MOST = 3
# Longest a why or a command is kept, so a damaged notes file can't make a huge result.
_TEXT_MOST = 200
# How every installer's script begins the error for new code which didn't reconnect in its
# three minutes (scripts/update_satellite.sh, scripts/windows/update_pc.ps1 and
# scripts/mac/update_mac.sh say it in the same words): the one failure tried once more.
NOT_RECONNECTED = "The new code didn't reconnect to the brain within 3 minutes"


def clean_result(stored: Dict) -> Optional[Dict]:
    """
    A result as read from a file, cut down to what update_result carries, as the file may
    be an installer script's, an older version's or damaged.

    Args:
        stored: What the file held.

    Returns:
        {version, ok, error?, needs_you?}: an error kept only if it is text (cut to
        protocol.MOST_UPDATE_ERROR), and needs-you lines only those with a why and a
        command - or None if there is no commit id or no ok, which the brain would drop.
    """
    version, ok = stored.get("version"), stored.get("ok")
    if not (isinstance(version, str) and protocol.COMMIT.fullmatch(version) and isinstance(ok, bool)):
        return None
    result: Dict = {"version": version, "ok": ok}
    if isinstance(stored.get("error"), str):
        result["error"] = stored["error"][:protocol.MOST_UPDATE_ERROR]
    needs_you = stored.get("needs_you")
    if isinstance(needs_you, list):
        result["needs_you"] = [{"why": each["why"][:_TEXT_MOST], "command": each["command"][:_TEXT_MOST]}
                               for each in needs_you
                               if isinstance(each, dict) and isinstance(each.get("why"), str)
                               and isinstance(each.get("command"), str)][:_NEEDS_YOU_MOST]
    return result


class UpdateState:
    """
    The update records in one folder.

    Args:
        folder: Where the files live; made on the first write.
    """

    def __init__(self, folder: str):
        self._folder = folder

    def _path(self, name: str) -> str:
        return os.path.join(self._folder, name)

    def _read(self, name: str) -> Optional[Dict]:
        """A JSON file's dict, or None if it is missing, broken or not a dict."""
        try:
            data = storage.load_json(self._path(name))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _remove(self, name: str):
        try:
            os.remove(self._path(name))
        except FileNotFoundError:
            pass

    def failed_before(self, version: str) -> Optional[str]:
        """The error noted for this version in failed.json, else None."""
        failed = self._read("failed.json")
        if failed and failed.get("version") == version and isinstance(failed.get("error"), str):
            return failed["error"]
        return None

    def failed_result(self, version: str) -> Optional[Dict]:
        """
        The whole result noted for this version in failed.json, to send again in place of
        installing it, so a needs-you keeps its command.

        Args:
            version: The commit offered.

        Returns:
            {version, ok: False, error?, needs_you?} if failed.json is for this version,
            else None - cleaned by clean_result, as the file may be the installer
            script's or damaged.
        """
        failed = self._read("failed.json")
        if not failed or failed.get("version") != version:
            return None
        # A failure, whatever the file says of ok.
        return clean_result({**failed, "ok": False})

    def may_try_again(self, version: str) -> bool:
        """
        Whether a version which failed here is installed once more without the brain asking:
        only one taken back because its new code didn't reconnect, which a computer asleep
        through part of the wait, or the brain away for those minutes, can cause with nothing
        wrong in the version, and only once. Any other failure is answered from failed.json
        as before. begin() notes the try, in tried_again.json, which the installer's next
        failure doesn't touch, so a second take-back of the same version is the last.

        Args:
            version: The commit offered.

        Returns:
            True if failed.json says this version didn't reconnect and it hasn't been begun
            again since; False otherwise.
        """
        error = self.failed_before(version)
        if error is None or not error.startswith(NOT_RECONNECTED):
            return False
        tried = self._read("tried_again.json")
        return not (tried and tried.get("version") == version)

    def begin(self, version: str, previous: Optional[str]) -> None:
        """
        Notes an update begun: the version going in and the one it replaces. One which didn't
        reconnect before is noted as tried again, so may_try_again gives it no more tries.
        """
        if self.may_try_again(version):
            storage.save_json(self._path("tried_again.json"), {"version": version})
        storage.save_json(self._path("pending.json"),
                          {"version": version, "previous": previous, "at": time.time()})

    def _needs_you(self) -> list:
        """The notes file's lines as {why, command}, at most _NEEDS_YOU_MOST."""
        try:
            with open(self._path("notes"), encoding="utf-8", errors="replace") as file:
                lines = file.read().splitlines()
        except (OSError, ValueError):
            return []
        found = []
        for line in lines:
            if not line.strip():
                continue
            why, _, command = line.partition("\t")
            found.append({"why": why[:_TEXT_MOST], "command": command[:_TEXT_MOST]})
        return found[:_NEEDS_YOU_MOST]

    def confirm(self, running: Optional[str]) -> bool:
        """
        Confirms the pending update if the satellite is running it.

        Args:
            running: The version now running.

        Returns:
            True if pending.json named it: then confirmed, result.json are written and
            pending.json and notes removed. False, with nothing changed, otherwise.
        """
        pending = self._read("pending.json")
        if not pending or running is None or pending.get("version") != running:
            return False
        needs_you = self._needs_you()
        # The helper keeps the new code only once it sees this file.
        storage.save_text(self._path("confirmed"), running)
        storage.save_json(self._path("result.json"),
                          {"version": running, "ok": True, "needs_you": needs_you})
        self._remove("pending.json")
        self._remove("notes")
        return True

    def add_needs_you(self, version: str, note: Dict) -> None:
        """
        Puts something he must do first in the result of the update this satellite has just
        confirmed, once - or, if that has been sent already, in a result of its own for the
        version running, as the brain reads either the same way.

        Args:
            version: The version running, which was just confirmed.
            note: {"why", "command"}.
        """
        result = self._read("result.json")
        if not result or result.get("version") != version or result.get("ok") is not True:
            result = {"version": version, "ok": True, "needs_you": []}
        others = [each for each in result.get("needs_you") or [] if each != note]
        result["needs_you"] = ([note] + others)[:_NEEDS_YOU_MOST]
        storage.save_json(self._path("result.json"), result)

    def note_result(self, result: Dict) -> None:
        """
        Keeps a result to send; a failure is also kept whole as the latest in failed.json,
        as the installers' scripts keep theirs, so failed_result can give its needs-you too.
        """
        storage.save_json(self._path("result.json"), result)
        if not result.get("ok"):
            storage.save_json(self._path("failed.json"), result)

    def result_to_send(self) -> Optional[Dict]:
        """The result the brain hasn't been told yet, else None."""
        return self._read("result.json")

    def sent(self) -> None:
        """The brain has the result: forgets it."""
        self._remove("result.json")

    def clear_pending(self) -> None:
        """Forgets a pending update."""
        self._remove("pending.json")
