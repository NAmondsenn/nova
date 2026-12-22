"""
Vault Module.

The brain's own git clone of the notes vault, where plans are written - see
docs/decisions/0042. It pulls, commits one plan
file by name and pushes, with a key of its own, so nothing else of the machine's git or SSH
setup is used and nothing but a plan is ever staged.

Vault never raises: every git failure (no network, key refused, a timeout, a conflict) comes
back as a False result with a short reason in last_error. Nothing git prints is logged, as it
can quote a commit's subject (a plan's title); only the command and a short reason are.
"""

import logging
import os
import shlex
import shutil
import subprocess
from datetime import date, datetime
from typing import Callable, Dict, List, Optional

from voice_assistant import plan_notes

logger = logging.getLogger(__name__)

# How long any one git call may take, in seconds.
GIT_TIMEOUT = 60

# How long the first clone may take, in seconds: it fetches the whole vault.
CLONE_TIMEOUT = 300

# GitHub's published host keys, shipped with the code so the first connection is checked too.
KNOWN_HOSTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "github_known_hosts")

# Who commits are made by. Set per call so no global git config is needed.
AUTHOR = "Nova <nova@localhost>"

# The folder name used when the setting isn't one plain name.
DEFAULT_FOLDER = "plans"

# The ending of a plan file parked while its name is changed.
MOVING = ".moving"

def _plain(name: str) -> bool:
    """Whether name is one plain file name: no folder part, nothing hidden or relative."""
    return bool(name) and name == os.path.basename(name) and not name.startswith(".") \
        and "\\" not in name and "\0" not in name


class Vault:
    """The clone of the vault and the few git steps plans need."""

    def __init__(self, folder: str, settings: Callable[[], Dict],
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        """
        Args:
            folder: Where the clone lives (or will).
            settings: Gives the plans section of the settings (repository, key_file, folder).
            run: How git is run; subprocess.run, or a stand-in in tests.
        """
        self.folder = folder
        self._settings = settings
        self._run = run
        self.last_error = ""
        self.last_ok: Optional[datetime] = None
        # The file name the last save() ended up with, which differs from the one given
        # when the name had been taken.
        self.last_name = ""
        self._last_stdout = self._last_stderr = ""
        # The address the clone's origin was last seen to match, so it's checked only on a change.
        self._origin = ""

    @property
    def set_up(self) -> bool:
        """Whether an address and a key are both saved (not whether the clone exists)."""
        config = self._settings()
        return bool(config.get("repository")) and bool(config.get("key_file"))

    @property
    def plans_folder(self) -> str:
        """The folder plans go in: the setting if it is one plain name, else "plans"."""
        name = str(self._settings().get("folder") or "")
        if not _plain(name):
            name = DEFAULT_FOLDER
        return os.path.join(self.folder, name)

    def ensure_clone(self) -> bool:
        """
        Makes the clone if it isn't there, removing a half-made folder first.

        Returns:
            Whether a clone is there afterwards.
        """
        try:
            if not self.set_up:
                return False
            if os.path.isdir(os.path.join(self.folder, ".git")):
                return self._same_origin()
            if os.path.lexists(self.folder):
                shutil.rmtree(self.folder, ignore_errors=True)
            repository = self._settings()["repository"]
            result = self._call(["clone", "--quiet", "--", repository, self.folder], inside=False,
                                timeout=CLONE_TIMEOUT)
            if result is None:
                return False
            self._origin = repository
            return True
        except Exception:
            logger.exception("Vault clone failed")
            self.last_error = "couldn't make the vault copy"
            return False

    def pull(self) -> bool:
        """
        Brings the clone up to date, keeping any commits of its own on top and any edits as they are.

        Returns:
            Whether it worked - or there was nothing to pull, as a brand-new repository has no
            branch yet. A failed rebase is abandoned so the clone is left as it was.
        """
        try:
            if not self._ready():
                return False
            # A pull from a brand-new repository fails, as there's no branch there yet - so
            # the first plan's push, which makes one, was never tried. The remote is only
            # asked while the copy has never seen a branch there.
            seen = self._call(["for-each-ref", "--count=1", "--format=%(refname)", "refs/remotes/origin/"])
            if seen is None:
                return False
            if not seen.stdout.strip():
                heads = self._call(["ls-remote", "--heads", "origin"])
                if heads is None:
                    return False
                if not heads.stdout.strip():
                    return True
            if self._call(["pull", "--rebase", "--autostash", "--quiet"]) is not None:
                return True
            if os.path.isdir(os.path.join(self.folder, ".git", "rebase-merge")) \
                    or os.path.isdir(os.path.join(self.folder, ".git", "rebase-apply")):
                self._call(["rebase", "--abort"], record=False)
                self.last_error = "pull conflict"
            return False
        except Exception:
            logger.exception("Vault pull failed")
            self.last_error = "pull failed"
            return False

    def save(self, name: str, message: str) -> bool:
        """
        Commits one plan file by name and pushes it.

        Args:
            name: The file's name in the plans folder.
            message: The commit message.

        Returns:
            Whether origin has the commit. On a failure the file and any commit stay as they
            are, to be tried again. If someone else had added the same name, the plan is
            moved to the next free one and last_name says which.
        """
        try:
            self.last_name = name
            if not _plain(name) or not self._ready():
                if not _plain(name):
                    self.last_error = "not a plain file name"
                return False
            if not self._commit(name, message):
                return False
            if not self.pull():
                if self.last_error != "pull conflict":
                    return False
                name = self.rename_on_conflict(name)
                if not name:
                    return False
                # Set at once, so a caller retrying never touches his file.
                self.last_name = name
                if not self._commit(name, message) or not self.pull():
                    return False
            return self._push()
        except Exception:
            logger.exception("Vault save failed")
            self.last_error = "save failed"
            return False

    def push(self) -> bool:
        """
        Pulls and pushes commits already made, with no file to commit.

        Returns:
            Whether origin has them. On a failure the commits stay, to be tried again.
        """
        try:
            if not self._ready() or not self.pull():
                return False
            return self._push()
        except Exception:
            logger.exception("Vault push failed")
            self.last_error = "push failed"
            return False

    def _push(self) -> bool:
        """Pushes after a pull, once more if the remote moved in between."""
        if self._call(["push", "--quiet"]) is not None:
            self.last_ok = datetime.now()
            return True
        if self._moved(self._last_stderr):
            if self.pull() and self._call(["push", "--quiet"]) is not None:
                self.last_ok = datetime.now()
                return True
        return False

    def leftovers(self) -> List[str]:
        """
        Finds plan files written but never committed.

        Returns:
            Names of untracked .md files directly in the plans folder.
        """
        try:
            if not self._ready():
                return []
            self._unpark()
            rel = os.path.relpath(self.plans_folder, self.folder)
            result = self._call(["ls-files", "-z", "--others", "--exclude-standard", "--", rel],
                                record=False)
            if result is None:
                return []
            names = []
            for path in result.stdout.split("\0"):
                folder, _, base = path.rpartition("/")
                if path and folder == rel and base.endswith(".md"):
                    names.append(base)
            return sorted(names)
        except Exception:
            logger.exception("Vault leftovers failed")
            return []

    def ahead(self) -> bool:
        """Whether the clone has commits origin doesn't."""
        try:
            if not self._ready():
                return False
            result = self._call(["rev-list", "--count", "@{u}..HEAD"], record=False)
            return result is not None and result.stdout.strip() not in ("", "0")
        except Exception:
            logger.exception("Vault ahead check failed")
            return False

    def ahead_names(self) -> List[str]:
        """
        Finds the plans in commits origin doesn't have yet.

        Returns:
            Names of .md files directly in the plans folder, still there, that commits ahead
            of origin touched.
        """
        try:
            if not self._ready():
                return []
            rel = os.path.relpath(self.plans_folder, self.folder)
            result = self._call(["log", "-z", "--name-only", "--format=", "@{u}..HEAD", "--",
                                 rel], record=False)
            if result is None:
                return []
            names = set()
            for path in result.stdout.replace("\n", "\0").split("\0"):
                folder, _, base = path.rpartition("/")
                if path and folder == rel and base.endswith(".md") \
                        and os.path.isfile(os.path.join(self.plans_folder, base)):
                    names.add(base)
            return sorted(names)
        except Exception:
            logger.exception("Vault ahead names failed")
            return []

    def rename_on_conflict(self, name: str) -> str:
        """
        Moves a plan whose name someone else took to the next free name.

        Called after a pull was abandoned over that file. The plan's own commit is undone
        (so his file can arrive), the pull is made, and the plan goes back under a free name
        with its day and slug kept.

        Args:
            name: The file name that clashed.

        Returns:
            The new name, or "" if it couldn't be moved.
        """
        try:
            rel = os.path.relpath(os.path.join(self.plans_folder, name), self.folder)
            changed = self._call(["diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
                                  "HEAD"], record=False)
            # Only undo a commit that holds nothing but this plan.
            if changed is None or changed.stdout.strip("\0") != rel:
                self.last_error = "pull conflict"
                return ""
            path = os.path.join(self.plans_folder, name)
            held = path + MOVING
            os.replace(path, held)
            try:
                if self._call(["reset", "--mixed", "--quiet", "HEAD~1"]) is None:
                    os.replace(held, path)
                    return ""
                self.pull()
                new = self._free(name)
                os.replace(held, os.path.join(self.plans_folder, new))
                return new
            except Exception:
                # Never leave the plan parked: put it back under its own name.
                if os.path.exists(held) and not os.path.exists(path):
                    os.replace(held, path)
                raise
        except Exception:
            logger.exception("Vault rename failed")
            self.last_error = "pull conflict"
            return ""

    def _free(self, name: str) -> str:
        """The next free name for a plan, keeping the day and slug at the start of name."""
        stem = name[:-3] if name.endswith(".md") else name
        try:
            day = date.fromisoformat(stem[:10])
            title = stem[11:]
        except ValueError:
            day, title = date.today(), stem
        return plan_notes.free_name([self.plans_folder], day, title)

    def _unpark(self) -> None:
        """Puts back any plan left parked by an interrupted rename, so it shows as a leftover."""
        if not os.path.isdir(self.plans_folder):
            return
        for held in os.listdir(self.plans_folder):
            if held.endswith(".md" + MOVING):
                name = held[:-len(MOVING)]
                if os.path.exists(os.path.join(self.plans_folder, name)):
                    name = self._free(name)
                os.replace(os.path.join(self.plans_folder, held),
                           os.path.join(self.plans_folder, name))

    def _commit(self, name: str, message: str) -> bool:
        """Stages and commits just the one plan file; nothing to commit counts as done."""
        rel = os.path.relpath(os.path.join(self.plans_folder, name), self.folder)
        if self._call(["add", "--", rel]) is None:
            return False
        result = self._call(["commit", "--quiet", "-m", message, "--author", AUTHOR, "--", rel],
                            record=False)
        if result is None:
            stuff = self._last_stdout + self._last_stderr
            if "nothing to commit" in stuff or "no changes added" in stuff \
                    or "nothing added" in stuff:
                return True
            self.last_error = "couldn't commit"
            return False
        return True

    def _ready(self) -> bool:
        """Whether the vault is set up and its clone is there, pointing at the address saved."""
        return self.set_up and os.path.isdir(os.path.join(self.folder, ".git")) \
            and self._same_origin()

    def _same_origin(self) -> bool:
        """Points the clone's origin at the address in the settings, if that was changed."""
        repository = str(self._settings().get("repository"))
        if repository == self._origin:
            return True
        result = self._call(["remote", "get-url", "origin"], record=False)
        if result is None or result.stdout.strip() != repository:
            if self._call(["remote", "set-url", "origin", repository]) is None:
                return False
            logger.info("Vault copy pointed at the repository now saved")
        self._origin = repository
        return True

    def _call(self, args: List[str], inside: bool = True, record: bool = True,
              timeout: int = GIT_TIMEOUT) -> Optional[subprocess.CompletedProcess]:
        """
        Runs one git command with the vault's key, a timeout and its own identity.

        Args:
            args: The git arguments after the options.
            inside: Whether to run in the clone (False for the clone itself).
            record: Whether a failure sets last_error.
            timeout: The most seconds it may take.

        Returns:
            The finished process, or None if git failed or timed out.
        """
        config = self._settings()
        command = ["git"]
        if inside:
            command += ["-C", self.folder]
        command += ["-c", "user.name=Nova", "-c", "user.email=nova@localhost"] + args
        env = dict(os.environ)
        env["GIT_SSH_COMMAND"] = (
            f"ssh -i {shlex.quote(str(config.get('key_file')))} -o IdentitiesOnly=yes "
            f"-o UserKnownHostsFile={shlex.quote(KNOWN_HOSTS)} "
            "-o StrictHostKeyChecking=yes -o BatchMode=yes")
        env["GIT_TERMINAL_PROMPT"] = "0"
        self._last_stdout = self._last_stderr = ""
        try:
            result = self._run(command, timeout=timeout, capture_output=True, text=True,
                               env=env)
        except subprocess.TimeoutExpired:
            logger.warning("git %s took too long", args[0])
            if record:
                self.last_error = "git took too long"
            return None
        except OSError:
            logger.warning("git %s could not run", args[0])
            if record:
                self.last_error = "git couldn't run"
            return None
        self._last_stdout = result.stdout or ""
        self._last_stderr = result.stderr or ""
        if result.returncode == 0:
            return result
        reason = self._reason(self._last_stdout + self._last_stderr)
        logger.warning("git %s failed (%s): %s", args[0], result.returncode, reason)
        if record:
            self.last_error = reason
        return None

    @staticmethod
    def _moved(text: str) -> bool:
        """Whether git's output says the remote has commits the clone lacks."""
        low = text.lower()
        return "fetch first" in low or "non-fast-forward" in low

    @staticmethod
    def _reason(text: str) -> str:
        """A short reason for a git failure, from its output, with none of it quoted."""
        low = text.lower()
        if "host key verification" in low:
            # Only GitHub's keys are known (KNOWN_HOSTS), so the server isn't it.
            return "the vault's address isn't GitHub's"
        if "permission denied" in low or "publickey" in low:
            return "key refused"
        if "conflict" in low or "could not apply" in low:
            return "pull conflict"
        if "could not resolve" in low or "could not read from remote" in low \
                or "unable to access" in low or "connection" in low or "timed out" in low:
            return "couldn't reach GitHub"
        if Vault._moved(low):
            return "the vault moved on"
        return "git failed"
