"""
Mac Identity Module.

The id Nova's Mac app goes by: Nova.app's bundle id. macOS keeps the microphone,
Accessibility and Automation grants under it, lists Nova under it in Login Items, and the
three LaunchAgents scripts/mac/install.sh writes are named after it.

Which id that is, is a fact about the Mac and not about the code: it is whatever the Nova.app
installed there says in its own Info.plist. A Mac installed under an earlier id keeps it
through every update, as changing it would cost Nova every grant with nobody at the Mac to
give them again, and leave the code which is running starting agents which are gone. Only
Nova's installer (scripts/mac/setup.sh), run by the user at the Mac, moves one to NOVA_ID.

So nothing names an id but NOVA_ID here and nova_id in scripts/mac/stop_nova.sh, which a test
holds to each other, and everything else asks id_in_use. Only the standard library is used, so
this imports anywhere.
"""

import os
import plistlib
import re
import sys
from typing import Optional, Tuple

# The id a new install is given.
NOVA_ID = "io.github.namondsenn.nova"

# What scripts/mac/Info.plist holds where the id goes, for install.sh to fill in with the id
# the Mac's Nova goes by. A tree whose Info.plist holds it keeps whichever id it finds.
PLACEHOLDER = "@NOVA_BUNDLE_ID@"

# What an id may be made of, as install.sh writes it into file names and commands.
_ID = re.compile(r"[A-Za-z0-9.-]+")


def id_in_plist(path: str) -> Optional[str]:
    """
    Args:
        path: An Info.plist.

    Returns:
        The bundle id it gives, or None if it can't be read or gives none which is letters,
        digits, dots and hyphens alone - the placeholder among them.
    """
    try:
        with open(path, "rb") as file:
            found = plistlib.load(file).get("CFBundleIdentifier")
    except Exception:
        # A missing file, one which is no plist, or one whose top is not a dictionary.
        return None
    if isinstance(found, str) and _ID.fullmatch(found):
        return found
    return None


def installed_id(bundle: Optional[str] = None) -> Optional[str]:
    """
    Args:
        bundle: The Nova.app to read; the user's own, in ~/Applications, if None.

    Returns:
        The id the Nova.app installed on this Mac carries, or None if there is none to read.
    """
    if bundle is None:
        bundle = os.path.join(os.path.expanduser("~"), "Applications", "Nova.app")
    return id_in_plist(os.path.join(bundle, "Contents", "Info.plist"))


def id_in_use(system: str = sys.platform, bundle: Optional[str] = None) -> str:
    """
    Args:
        system: sys.platform, or a stand-in; "darwin" is the Mac.
        bundle: The Nova.app to read; the user's own if None.

    Returns:
        The id this Mac's Nova goes by: its installed Nova.app's, and NOVA_ID where there is
        none to read, as anywhere but a Mac.
    """
    if system != "darwin":
        return NOVA_ID
    return installed_id(bundle) or NOVA_ID


def agents(bundle_id: str) -> Tuple[str, str, str]:
    """
    Args:
        bundle_id: The id a Mac's Nova goes by.

    Returns:
        The labels of its three LaunchAgents, as install.sh names them: what starts Nova at
        login, what a deploy and an update start it with, and what installs an update.
    """
    return bundle_id, f"{bundle_id}.start", f"{bundle_id}.update"
