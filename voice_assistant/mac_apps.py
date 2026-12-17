"""
Mac Apps Module.

The things the Mac satellite can open, found on the Mac itself - see
docs/superpowers/specs/2026-11-26-mac-app-design.md. It's the apps in the Mac's app
folders, each read from its own Info.plist: {"id", "name", "kind", "target"}, as
pc_apps gives them. The id is the satellite's own, a short hash, which is all the brain
asks for it by, and the target is the app's bundle id, which mac_windows.start opens with
`open -b` and which never leaves the Mac - so nothing the brain sends is ever run, only
looked up. Steam's and Epic's games install as apps, so they are among them.

Only the standard library is used (plistlib reads the Info.plists, which are often
binary), so this imports anywhere and the tests run on the Pi with folders of fake apps.
"""

import hashlib
import logging
import os
import plistlib
from typing import Dict, Iterator, List, Optional, Sequence

from voice_assistant import mac_identity
from voice_assistant.computers import plain
from voice_assistant.pc_apps import UNINSTALL

logger = logging.getLogger(__name__)

# The folders looked in, in this order: the first app of a name wins. Each is looked in
# and one folder below it, which takes in Utilities and the folders some apps install into.
FOLDERS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
           "~/Applications")

# Nova's own bundle id, the one the Nova.app installed on this Mac goes by: never offered, as
# opening it would start a second Nova.
OWN_BUNDLE = mac_identity.id_in_use()

# An app bundle's ending.
APP = ".app"


def _apps_in(folder: str) -> Iterator[str]:
    """
    The apps directly in a folder and one folder below it, in order of name - never one
    inside an app, as that's a helper of the app around it.

    Raises:
        OSError: The folder itself can't be read.
    """
    for entry in sorted(os.listdir(folder), key=str.lower):
        path = os.path.join(folder, entry)
        if entry.endswith(APP):
            yield path
            continue
        if not os.path.isdir(path):
            continue
        try:
            below = sorted(os.listdir(path), key=str.lower)
        except OSError as e:
            # Only what kind of failure: the path can hold his name.
            logger.warning(f"Couldn't look in a folder of apps on this Mac ({type(e).__name__})")
            continue
        for inner in below:
            if inner.endswith(APP):
                yield os.path.join(path, inner)


def _bundle(app: str) -> Optional[str]:
    """
    An app's bundle id, from its Info.plist, if it's one a person opens.

    Returns:
        The bundle id, or None for one with none, Nova itself, or one which runs in the
        background with no Dock icon (LSUIElement or LSBackgroundOnly).

    Raises:
        OSError or plistlib.InvalidFileException: The Info.plist can't be read.
    """
    with open(os.path.join(app, "Contents", "Info.plist"), "rb") as file:
        info = plistlib.load(file)
    if not isinstance(info, dict):
        return None
    bundle = info.get("CFBundleIdentifier")
    if not isinstance(bundle, str) or not bundle.strip() or bundle == OWN_BUNDLE:
        return None
    if _set(info.get("LSUIElement")) or _set(info.get("LSBackgroundOnly")):
        return None
    return bundle


def _set(flag) -> bool:
    """Whether an Info.plist flag is on, written as a bool, a number or a string ("1", "YES", "true")."""
    if isinstance(flag, bool):
        return flag
    if isinstance(flag, int):
        return flag == 1
    return isinstance(flag, str) and flag.strip().lower() in ("1", "yes", "true")


def build(folders: Sequence[str]) -> List[Dict]:
    """
    Builds the list of things the Mac can open.

    Args:
        folders: The folders to look in, in order - FOLDERS with ~ expanded, or the tests'.

    Returns:
        Each app, as {"id", "name", "kind", "target"}: the name is the .app's own without
        ".app", as Finder shows it, and the target its bundle id. Never an Uninstall one, and
        only the first of those with the same name or the same bundle id. A folder or an Info.plist which can't be
        read adds nothing, and is logged by its type only.
    """
    items, seen, bundles = [], set(), set()
    for folder in folders:
        try:
            apps = list(_apps_in(folder))
        except FileNotFoundError:
            # ~/Applications, say, which many Macs haven't got.
            continue
        except OSError as e:
            logger.warning(f"Couldn't look in a folder of apps on this Mac ({type(e).__name__})")
            continue
        for app in apps:
            name = os.path.basename(app)[:-len(APP)].strip()
            key = plain(name)
            if not key or key.startswith(UNINSTALL) or key in seen:
                continue
            try:
                bundle = _bundle(app)
            except Exception as e:
                logger.warning(f"Skipped an app whose Info.plist couldn't be read ({type(e).__name__})")
                continue
            if bundle is None or bundle in bundles:
                continue
            seen.add(key)
            bundles.add(bundle)
            items.append({"id": hashlib.sha1(("app" + bundle).encode("utf-8")).hexdigest()[:12], "name": name,
                          "kind": "app", "target": bundle})
    return items


def catalogue() -> List[Dict]:
    """The things this Mac can open, from its app folders - see build."""
    return build([os.path.expanduser(folder) for folder in FOLDERS])
