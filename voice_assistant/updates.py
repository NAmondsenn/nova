"""
Updates Module.

The brain's side of "update once, everything updates". The brain's own commit is the one
every satellite should run, so each satellite which connects on another commit is offered
the brain's, in the format it said it takes, proved with the keys of that connection. This
also keeps what the settings page shows: which commit each satellite runs, whether it is
behind, being updated, failed or needs the user to run a command, kept in a file so a
satellite which is away is still listed.

A phone is the one satellite which isn't offered the brain's commit: its app has a number of
its own and only its user can install a newer one, so what is known of it is whether there is
one, and where - see phone_app.py.
"""

import collections
import logging
import os
import threading
from time import monotonic
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from voice_assistant import code_version, phone_app, protocol, storage
from voice_assistant.remote import RemoteSatellite
from voice_assistant.update_archive import ArchiveError, make_bundle, make_zip

logger = logging.getLogger(__name__)

# How many bundles are kept, each made from one satellite's commit, so satellites on
# the same old commit connecting together are not each given a fresh one.
BUNDLES_KEPT = 4

# Said of a satellite whose hello didn't say it takes updates, as it never will until
# its code is replaced by hand once. Whatever kind of machine it is: every kind has a set-up of
# its own to run again, a Mac too, which was once updated only by a deploy of its own.
OLD_REASON = "Update by hand once"

# How long after a transfer to a satellite failed it isn't offered the update again as it
# connects, in seconds. A link too slow for even the brain's slices of a chunk (remote.
# UPDATE_SLICE) drops the satellite part way; it is back seconds later, and was sent the whole
# update again at every connection, for ever. The page's Update button asks at once whatever.
HOLD_AFTER_FAILED = 10 * 60


class Updates:
    """Offers satellites the brain's commit, and knows how each one's update is going."""

    def __init__(self, project: str, version: Optional[str], password_for: Callable[[str], Optional[str]],
                 folder: str):
        """
        Args:
            project: The brain's project folder, which the archives are made from.
            version: The commit the brain runs, read once as it started - or None if it
                can't tell, in which case nothing is offered.
            password_for: Gives a satellite's password by its name, or None if it has none.
            folder: Where satellites.json is kept, made if it isn't there.
        """
        self.project = project
        self.version = version
        self.password_for = password_for
        self.folder = folder
        # The newest app for the phone, as this code has it. Read once, as the commit was, so a phone
        # is never sent to an app the updater has just fetched word of, before the brain runs that code.
        self.newest_app = phone_app.newest(project)
        # Gives where Nova's code is published, which the link to that app starts with. Set by the
        # brain, as it's in the settings.
        self.repository: Callable[[], Optional[str]] = lambda: None
        # Guards everything below and the file. Never held while an archive is made or sent.
        self._lock = threading.Lock()
        # Each commit's date, found once: it never changes, and the page asks every few seconds.
        self._dates: Dict[str, Optional[str]] = {}
        self._releases: Dict[str, str] = {}
        self._tags: Dict[str, str] = {}
        self._zip: Optional[Tuple[str, bytes]] = None
        self._bundles: "collections.OrderedDict[Tuple[str, Optional[str]], bytes]" = collections.OrderedDict()
        # How each satellite's update is going: {"state", "reason", "command"}.
        self._states: Dict[str, Dict] = {}
        self._known: Dict[str, Dict] = {}
        # The satellites an offer is being made or sent to, so two archives are never
        # interleaved on one connection.
        self._offering: set = set()
        # Each satellite a transfer to failed, and when it may be offered one again as it connects.
        self._held_until: Dict[str, float] = {}
        try:
            loaded = storage.load_json(self._path(), {})
            if isinstance(loaded, dict):
                # Nothing is connected until it says hello, whatever the file last said.
                self._known = {name: dict(entry, connected=False) for name, entry in loaded.items()
                               if isinstance(name, str) and isinstance(entry, dict)}
        except (OSError, ValueError) as e:
            logger.warning(f"Couldn't read the satellites' versions: {e}")

    def _path(self) -> str:
        return os.path.join(self.folder, "satellites.json")

    def _save(self):
        """Writes what's known of the satellites. The caller holds the lock."""
        try:
            os.makedirs(self.folder, exist_ok=True)
            storage.save_json(self._path(), self._known)
        except (OSError, TypeError) as e:
            logger.warning(f"Couldn't save the satellites' versions: {e}")

    def paused(self) -> bool:
        """
        Whether the brain's code has moved under it: the updater has changed the clone
        and the brain hasn't restarted, so what it would offer isn't what it runs.
        """
        return code_version.running_version(self.project) != self.version

    def seen(self, satellite: RemoteSatellite) -> None:
        """Notes a satellite which has connected - what it runs and how it updates."""
        with self._lock:
            self._known[satellite.name] = {"version": satellite.version, "updates": satellite.updates,
                                           "format": satellite.update_format, "app": satellite.app,
                                           "machine": satellite.machine, "connected": True}
            # It has come back, so an update which was going on has ended one way or another.
            if self._states.get(satellite.name, {}).get("state") == "updating":
                del self._states[satellite.name]
            self._save()

    def gone(self, name: str) -> None:
        """Notes a satellite which has disconnected."""
        with self._lock:
            if name in self._known:
                self._known[name]["connected"] = False
                self._save()

    def _archive(self, format: str, base: Optional[str]) -> bytes:
        """
        The brain's code in a format, from the cache if it was made already.

        Raises:
            ArchiveError: If it can't be made.
        """
        version = self.version
        with self._lock:
            if format == "zip":
                if self._zip is not None and self._zip[0] == version:
                    return self._zip[1]
            elif (version, base) in self._bundles:
                self._bundles.move_to_end((version, base))
                return self._bundles[(version, base)]
        # Without the lock, as git can take a while.
        if format == "zip":
            made = make_zip(self.project, version)
        else:
            made = make_bundle(self.project, version, base)
        with self._lock:
            if format == "zip":
                self._zip = (version, made)
            else:
                self._bundles[(version, base)] = made
                while len(self._bundles) > BUNDLES_KEPT:
                    self._bundles.popitem(last=False)
        return made

    def _set(self, name: str, state: str, reason: Optional[str] = None, command: Optional[str] = None,
             refused: bool = False):
        # A refusal's note is about the version it refused, so it goes once the satellite is on the
        # brain's commit, as a failure does.
        with self._lock:
            self._states[name] = {"state": state, "reason": reason, "command": command, "refused": refused}

    def offer(self, satellite: RemoteSatellite, retry: bool = False) -> bool:
        """
        Offers a satellite the brain's commit, if it is behind and can take it.

        Args:
            satellite: The connected satellite.
            retry: Whether this is the second go at the same version: asked for, by the
                page's Update button or by voice, rather than offered as it connected.

        Returns:
            Whether the update was sent. False, with nothing sent, if the satellite
            doesn't take updates, takes none of the formats, is on the brain's commit,
            the brain has no commit or has moved from it, or its password or nonces
            aren't known, or, unless asked for, a transfer to it failed in the last
            HOLD_AFTER_FAILED; or if the archive couldn't be made or the satellite went.
        """
        name = satellite.name
        if (not satellite.updates or satellite.update_format not in protocol.UPDATE_FORMATS
                or self.version is None or satellite.version == self.version):
            return False
        if self.paused():
            logger.info(f"Not offering the {name} satellite an update, as the brain's code has moved and it "
                        f"hasn't restarted")
            return False
        if satellite.nonces is None:
            logger.warning(f"Not offering the {name} satellite an update, as its connection has no nonces")
            return False
        password = self.password_for(name)
        if not password:
            logger.warning(f"Not offering the {name} satellite an update, as the brain has no password for it")
            return False
        with self._lock:
            held = not retry and monotonic() < self._held_until.get(name, 0.0)
            if held or name in self._offering:
                busy = True
            else:
                busy = False
                self._offering.add(name)
        if held:
            logger.info(f"Not offering the {name} satellite an update yet, as the last one sent to it was cut "
                        f"off; the Update button sends it at once")
            return False
        if busy:
            logger.info(f"Not offering the {name} satellite an update, as one is already being sent to it")
            return False
        try:
            try:
                archive = self._archive(satellite.update_format, satellite.version)
            except ArchiveError as e:
                logger.warning(f"Couldn't make the {name} satellite's update: {e}")
                # Not the satellite's failure if the brain's code moved while it was made.
                if not self.paused():
                    self._set(name, "failed", "The brain couldn't make the update")
                return False
            proof = protocol.update_proof(password, *satellite.nonces, self.version, satellite.update_format,
                                          archive)
            self._set(name, "updating")
            logger.info(f"Offered the {name} satellite {code_version.short(self.version)}")
            if not satellite.send_update(self.version, satellite.update_format, archive, proof, retry):
                logger.warning(f"The {name} satellite went while its update was being sent, so it isn't offered "
                               f"it again for {HOLD_AFTER_FAILED // 60} minutes")
                self._set(name, "failed", "The connection went while the update was being sent")
                with self._lock:
                    self._held_until[name] = monotonic() + HOLD_AFTER_FAILED
                return False
            with self._lock:
                self._held_until.pop(name, None)
            return True
        finally:
            with self._lock:
                self._offering.discard(name)

    def result(self, name: str, message: Dict) -> None:
        """
        Notes how a satellite's update went, as it said. One carrying something for him to do is
        "needs you" with its first command, installed or refused. One which worked, but to a commit
        the brain has since moved from, is only behind again, not failed.

        Args:
            name: The satellite.
            message: Its update_result: version, ok, and error or needs_you.
        """
        version = message.get("version")
        needs = message.get("needs_you") or []
        if needs and (not message.get("ok") or version == self.version):
            # Something is for him to do, whether the install went through or was refused (local
            # changes, say), so the page shows what to run rather than a bare failure.
            first = needs[0]
            self._set(name, "needs_you", first.get("why"), first.get("command"), refused=not message.get("ok"))
            logger.info(f"The {name} satellite needs you ({'updated to' if message.get('ok') else 'not updated to'} "
                        f"{code_version.short(version)}): {first.get('why')}")
            return
        if message.get("ok") and version == self.version:
            self._set(name, "current")
            logger.info(f"The {name} satellite is updated to {code_version.short(version)}")
            return
        if message.get("ok"):
            # It installed what it was offered, but the brain's code has moved on since: no
            # failure, only behind again, which it reads as once its state is dropped.
            with self._lock:
                self._states.pop(name, None)
            logger.info(f"The {name} satellite is updated to {code_version.short(version)}, which is no longer "
                        f"the brain's commit")
            return
        error = message.get("error") or "It is not on the brain's commit"
        self._set(name, "failed", error)
        logger.warning(f"The {name} satellite's update to {code_version.short(version)} failed: {error}")

    def installing(self, name: str, version: str) -> None:
        """Notes a satellite which has begun to install."""
        self._set(name, "updating")
        logger.info(f"The {name} satellite is installing {code_version.short(version)}")

    def behind(self) -> List[str]:
        """The connected satellites which take updates and aren't on the brain's commit."""
        with self._lock:
            return [name for name, entry in self._known.items()
                    if entry.get("connected") and entry.get("updates") and entry.get("version") != self.version]

    def app_of(self, name: str) -> Optional[int]:
        """The app a phone last had, connected or not, or None if that isn't known."""
        with self._lock:
            app = self._known.get(name, {}).get("app")
        return app if isinstance(app, int) else None

    def _new_app_for(self, entry: Dict) -> bool:
        """Whether what's known of a phone says that there is a newer app for it than its own."""
        app = entry.get("app")
        return self.newest_app is not None and (app is None or app < self.newest_app)

    def phone_behind(self, names: Iterable[str]) -> bool:
        """
        Whether there is a new app for him to install on a phone.

        Args:
            names: The satellites which may connect, as one since removed is still known here.

        Returns:
            True if any phone among them last said an older app than the newest - connected or not,
            as a phone's link closes with its app.
        """
        with self._lock:
            known = [self._known.get(name, {}) for name in names]
        return any(entry.get("machine") == "phone" and self._new_app_for(entry) for entry in known)

    def phone_app(self) -> Dict:
        """
        The newest app for the phone, as a phone is told of it in its state - see protocol.py.

        Returns:
            {"newest": its number, "get": where it is fetched from}, or an empty dict if either isn't
            known, as one is no use to a phone without the other.
        """
        get = self._app_link()
        return {} if get is None else {"newest": self.newest_app, "get": get}

    def _app_link(self) -> Optional[str]:
        """Where the newest app for the phone is fetched from, or None if that isn't known."""
        return None if self.newest_app is None else phone_app.link(self.repository(), self.newest_app)

    def _date(self, version: Optional[str]) -> Optional[str]:
        """A commit's date as commit_date gives it, asked of git once for each commit."""
        if version is None:
            return None
        with self._lock:
            if version in self._dates:
                return self._dates[version]
        date = code_version.commit_date(self.project, version)
        # Not kept when git couldn't say, as the commit may arrive later.
        if date is not None:
            with self._lock:
                self._dates[version] = date
        return date

    def _release(self, version: Optional[str]) -> Optional[str]:
        """A commit's release as code_version.release gives it, asked of git once for each commit."""
        if version is None:
            return None
        with self._lock:
            if version in self._releases:
                return self._releases[version]
        release = code_version.release(self.project, version)
        # Not kept when there is none, as the commit may arrive later.
        if release is not None:
            with self._lock:
                self._releases[version] = release
        return release

    def brain_release(self) -> Tuple[Optional[str], Optional[str]]:
        """
        The release the brain's own code is, and its tag if the brain is on exactly that release -
        for the set-up section's lines. See code_version.release_tag.

        Returns:
            E.g. ("1.0.1", "v1.0.1") on a release, ("1.0.1", None) on a commit since it, and
            (None, None) where the release can't be told.
        """
        release = self._release(self.version)
        if release is None:
            return None, None
        with self._lock:
            tag = self._tags.get(self.version)
        if tag is None:
            tag = code_version.release_tag(self.project, self.version)
            # Not kept when there is none, as a release's tag may be fetched later.
            if tag is not None:
                with self._lock:
                    self._tags[self.version] = tag
        return release, tag

    def versions(self, known: Iterable[str]) -> Dict:
        """
        What the settings page shows.

        Args:
            known: The satellites' names, in the order to list them.

        Returns:
            {"brain": {"version", "short", "date", "release"}, "satellites": [{"name",
            "version", "short", "date", "release", "connected", "state", "reason", "command"}]}. State is
            "current", "behind", "updating", "failed", "needs_you", or "old" for one which
            takes no update. A phone is "current" or "new_app", and has three more: "app", the number
            of the app it last said it runs, "newest" and "get", the newest there is and where it is
            fetched from, each None where it isn't known.
        """
        with self._lock:
            known_entries = {name: dict(entry) for name, entry in self._known.items()}
            states = {name: dict(entry) for name, entry in self._states.items()}
        satellites = []
        for name in known:
            entry = known_entries.get(name, {})
            version = entry.get("version")
            reason = command = None
            kept = states.get(name)
            phone = entry.get("machine") == "phone"
            if phone:
                state = "new_app" if self._new_app_for(entry) else "current"
            elif entry.get("updates") is False:
                state, reason = "old", OLD_REASON
            elif kept is not None and not (
                    (kept["state"] == "failed" or kept.get("refused")) and version == self.version):
                state, reason, command = kept["state"], kept["reason"], kept["command"]
            elif self.version is not None and version != self.version:
                state = "behind"
            else:
                state = "current"
            satellites.append({"name": name, "version": version, "short": code_version.short(version),
                               "date": self._date(version), "release": self._release(version),
                               "connected": bool(entry.get("connected")), "state": state,
                               "reason": reason, "command": command,
                               **({"app": entry.get("app"), "newest": self.newest_app, "get": self._app_link()}
                                  if phone else {})})
        return {"brain": {"version": self.version, "short": code_version.short(self.version),
                          "date": self._date(self.version), "release": self._release(self.version)},
                "satellites": satellites}
