"""
Code Version Module.

Which commit of Nova's code this machine runs, and how it can be updated, so a satellite
can say both in its hello and the brain can tell which satellites are behind. A machine
installed from a git checkout (the Pi, the brain) says its HEAD and updates from a git
bundle. A machine installed from a zip (the PC, the Mac) has a COMMIT file written by whatever
installed it, and updates from a zip.
"""

import logging
import os
import re
import subprocess
import sys
from typing import Optional

from voice_assistant import paths
from voice_assistant.protocol import COMMIT

logger = logging.getLogger(__name__)

# How long git may take to answer, so a broken checkout can't hold up the hello.
GIT_TIMEOUT = 10


def _git(project: str, *arguments: str) -> Optional[str]:
    """
    Runs git in the project, giving what it printed.

    Args:
        project: The project's folder.
        arguments: What to give git after "-C project".

    Returns:
        Its output, stripped, or None if git failed, isn't installed or took too long.
    """
    try:
        done = subprocess.run(["git", "-C", project, *arguments], capture_output=True, text=True,
                              timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.strip()


def running_version(project: str = paths.PROJECT_DIRECTORY) -> Optional[str]:
    """
    The commit this code is.

    Args:
        project: The project's folder.

    Returns:
        The COMMIT file's contents if it holds a commit id, else git's HEAD for the
        folder if it has one, else None. A COMMIT file with anything else in it is
        ignored, as a half-written one must not become the version.
    """
    try:
        with open(os.path.join(project, "COMMIT"), encoding="ascii") as file:
            written = file.read().strip()
    except (OSError, UnicodeDecodeError):
        written = ""
    if COMMIT.fullmatch(written):
        return written
    head = _git(project, "rev-parse", "HEAD")
    if head is not None and COMMIT.fullmatch(head):
        return head
    return None


def holds(project: str, version: Optional[str], commit: Optional[str]) -> bool:
    """
    Whether a version of Nova's code has a commit in it: it's that one, or came after it.

    Args:
        project: The project's folder.
        version: The version's commit id, or None.
        commit: The commit's id, or None.

    Returns:
        False as well if either is None, or unknown here.
    """
    if version is None or commit is None or not COMMIT.fullmatch(version) or not COMMIT.fullmatch(commit):
        return False
    return version == commit or _git(project, "merge-base", "--is-ancestor", commit, version) is not None


def update_format(project: str = paths.PROJECT_DIRECTORY) -> Optional[str]:
    """
    How this machine can be updated.

    Args:
        project: The project's folder.

    Returns:
        "bundle" if the folder is a git checkout, but not on a Mac, which can't install one
        (that needs systemd-run); "zip" on Windows or a Mac with a COMMIT file (the PC's or the
        Mac's install), else None, which says the machine can't be updated.
    """
    if os.path.isdir(os.path.join(project, ".git")):
        return None if sys.platform == "darwin" else "bundle"
    if sys.platform in ("win32", "darwin") and os.path.exists(os.path.join(project, "COMMIT")):
        return "zip"
    return None


def commit_date(project: str, version: Optional[str]) -> Optional[str]:
    """
    The day a commit was made, for the settings page.

    Args:
        project: The project's folder.
        version: The commit id, or None.

    Returns:
        E.g. "2026-11-26", or None if the commit is unknown here or there is none.
    """
    if version is None or not COMMIT.fullmatch(version):
        return None
    date = _git(project, "log", "-1", "--format=%cs", version)
    return date or None


# A release as the VERSION file holds it: three plain numbers, nothing else.
_RELEASE = re.compile(r"\d+\.\d+\.\d+")


def release(project: str, version: Optional[str]) -> Optional[str]:
    """
    Nova's release number at a commit, for the settings page.

    Read from the VERSION file as the commit had it, so the brain, which has every commit,
    can name any satellite's release from the commit it reports.

    Args:
        project: The project's folder.
        version: The commit id, or None.

    Returns:
        E.g. "0.9.0", or None if the commit is unknown here, is from before VERSION existed,
        or the file holds anything but three numbers joined by dots.
    """
    if version is None or not COMMIT.fullmatch(version):
        return None
    text = _git(project, "show", f"{version}:VERSION")
    if text is None or not _RELEASE.fullmatch(text):
        return None
    return text


# Where a release's tag may be found in the clone: what origin held at the last press of Update Nova
# with releases followed (scripts/update_target.sh keeps it there), then the clone's own tags, which a
# fresh clone has before any update.
_TAG_PLACES = ("refs/nova/update/tags", "refs/tags")


def release_tag(project: str, version: Optional[str]) -> Optional[str]:
    """
    The tag of Nova's release at a commit, if the commit is exactly that release - for the lines the
    settings page gives a new satellite, which fetch the brain's own release by its tag.

    Nothing is asked of GitHub: only the clone is read. It decides what a line says and never what
    code runs, so a tag made in the clone by hand counts here, which Update Nova would pass over.

    Args:
        project: The project's folder.
        version: The commit id, or None.

    Returns:
        E.g. "v1.0.1" where the VERSION file at the commit says 1.0.1 and a tag of that name points
        at that very commit. None for a commit after a release, one with no such tag, or one unknown here.
    """
    number = release(project, version)
    if number is None:
        return None
    tag = f"v{number}"
    for place in _TAG_PLACES:
        if _git(project, "rev-parse", "-q", "--verify", f"{place}/{tag}^{{commit}}") == version:
            return tag
    return None


# Where Nova's code is published, as a line to paste or a link may name it: https, a host and a path
# of plain characters, with no login, no query and nothing a terminal would read as anything but part
# of one word - a line it goes into is copied and pasted into one.
_PUBLISHED = re.compile(r"https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)+")


def published(repository) -> Optional[str]:
    """
    Where Nova's code is published, for what names it: the settings page's lines for a new
    satellite, and the link to the phone's app.

    Args:
        repository: settings_page.repository as the settings have it, which may be anything.

    Returns:
        E.g. "https://github.com/someone/nova", without git's ".git" or a stroke on its end, or
        None if it isn't a plain https address.
    """
    if not isinstance(repository, str):
        return None
    repository = repository.strip().rstrip("/").removesuffix(".git")
    # ".." is all of a path's characters, and no part of a repository's address.
    if not _PUBLISHED.fullmatch(repository) or ".." in repository:
        return None
    return repository


def file_at(project: str, version: Optional[str], name: str) -> Optional[str]:
    """
    A file of Nova's code as a commit had it.

    Args:
        project: The project's folder.
        version: The commit id, or None.
        name: The file, from the top of the project, e.g. "config.yaml".

    Returns:
        Its text, stripped, or None if the commit is unknown here or had no such file.
    """
    if version is None or not COMMIT.fullmatch(version):
        return None
    return _git(project, "show", f"{version}:{name}")


def short(version: Optional[str]) -> str:
    """
    A commit id as people read it.

    Args:
        version: The commit id, or None.

    Returns:
        Its first 7 characters, or "unknown".
    """
    return version[:7] if version else "unknown"
