"""
Plan Notes Module.

Names plan files and lays out plan notes, for plans that Nova writes into the vault after a
conversation, and for listing and reading the plans already there.

A title comes from speech, passed through Claude, so it's treated as hostile: it's made into a
plain lowercase name that can only land in the folder itself. Plans are read back only by the
name of a file the listing gave, so no path from outside ever reaches open.
"""

import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import List, Optional, Sequence

# The longest slug kept, before ".md" - well inside every file system's limit.
MOST_SLUG = 60

# A date at the start of a file name: 2026-11-24-revision.md.
NAME_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})(?!\d)")

# The "updated:" line of a note's front matter.
UPDATED = re.compile(r"^updated:\s*(\d{4}-\d{2}-\d{2})\s*$")


@dataclass
class PlanEntry:
    """One plan file: its name in the folder, its title and the day it was last updated."""

    name: str
    title: str
    day: date


def slug(title: str) -> str:
    """
    Makes a title into a lowercase file name stem.

    Args:
        title: Whatever the plan was called.

    Returns:
        Lowercase ASCII letters, digits and single hyphens only, with no leading or trailing
        hyphen, at most MOST_SLUG characters and cut at a hyphen where it can be. Accents are
        folded to their plain letters. "plan" if nothing is left.
    """
    folded = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    name = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    if len(name) > MOST_SLUG:
        cut = name[:MOST_SLUG]
        # Only back off to a hyphen if the cut landed inside a word.
        if name[MOST_SLUG] != "-" and "-" in cut:
            cut = cut.rsplit("-", 1)[0]
        name = cut.strip("-")
    return name or "plan"


def free_name(folders: Sequence[str], day: date, title: str) -> str:
    """
    Finds a file name for a new plan that no folder already has.

    Args:
        folders: The folders a plan can live in; the name must be free in all of them.
        day: The day it's written.
        title: What the plan is called.

    Returns:
        "<day>-<slug>.md", or with "-2", "-3" ... before ".md", the first not present.
    """
    stem = f"{day.isoformat()}-{slug(title)}"
    number = 1
    while True:
        name = f"{stem}.md" if number == 1 else f"{stem}-{number}.md"
        if not any(os.path.exists(os.path.join(folder, name)) for folder in folders):
            return name
        number += 1


def render(title: str, body: str, day: date, first: datetime, latest: datetime) -> str:
    """
    Lays out a plan note.

    Args:
        title: The plan's title.
        body: The plan's text, put in as given.
        day: The day it's updated, for the front matter.
        first: When the conversation began.
        latest: When it last spoke.

    Returns:
        Front matter (updated, status, where it came from and when), the title as a heading, a
        blank line, then the body, ending in one newline.
    """
    # One line, so a title can't break the heading or add front matter lines.
    title = " ".join(title.split())
    span = f"{first:%H:%M}-{latest:%H:%M}"
    head = f"---\nupdated: {day.isoformat()}\nstatus: plan\nfrom: Nova conversation, {span}\n---\n"
    return f"{head}# {title}\n\n{body.rstrip(chr(10))}\n"


def _split(text: str) -> tuple:
    """Splits a note into its front matter lines (maybe none) and the lines after them."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for end in range(1, len(lines)):
            if lines[end].strip() == "---":
                return lines[1:end], lines[end + 1 :]
    return [], lines


def _plain_file(path: str, folder: str) -> bool:
    """Whether a path is a real file directly in its folder: not a link out of it, and not a link at all."""
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    return os.path.dirname(os.path.realpath(path)) == os.path.realpath(folder)


def _entry(path: str, name: str) -> Optional[PlanEntry]:
    """Makes the entry for one file, or None if it can't be read."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        modified = datetime.fromtimestamp(os.path.getmtime(path)).date()
    except OSError:
        return None
    front, rest = _split(text)
    title = next((line[2:].strip() for line in rest if line.startswith("# ")), "")
    day = None
    for line in front:
        found = UPDATED.match(line.strip())
        if found:
            day = _parse_day(found.group(1))
            break
    if day is None:
        found = NAME_DAY.match(name)
        day = _parse_day(found.group(1)) if found else None
    return PlanEntry(name, title or name[: -len(".md")], day or modified)


def _parse_day(text: str) -> Optional[date]:
    """Reads a YYYY-MM-DD date, or None if it isn't one."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def list_plans(folders: Sequence[str]) -> List[PlanEntry]:
    """
    Lists the plans in some folders.

    Args:
        folders: The folders to look in; their subfolders are not.

    Returns:
        Every .md file directly in them, newest first by day and then by name, so later names come first within a day. A name in two
        folders is listed once, from the first. Unreadable files are left out.
    """
    seen = {}
    for folder in folders:
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if name in seen or not name.endswith(".md") or not _plain_file(path, folder):
                continue
            entry = _entry(path, name)
            if entry:
                seen[name] = entry
    return sorted(seen.values(), key=lambda e: (e.day, e.name), reverse=True)


def read_plan(folders: Sequence[str], name: str) -> Optional[str]:
    """
    Reads one plan.

    Args:
        folders: The folders to look in.
        name: A file name as list_plans gave it; anything else, such as a path, is refused.

    Returns:
        The text, or None if the name isn't one of the listed plans or can't be read.
    """
    if name not in {entry.name for entry in list_plans(folders)}:
        return None
    for folder in folders:
        path = os.path.join(folder, name)
        if _plain_file(path, folder):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    return f.read()
            except OSError:
                return None
    return None
