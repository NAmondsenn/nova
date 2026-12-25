"""
Page Address Module.

The address Nova's own settings page is reached at, for what opens it from elsewhere: Settings
in a computer's menu and a second open of the app, the link in Wrapped's notification and the
one in the weekly clean-songs note. Without one, a stranger's Settings was greyed with no word
why, and a second open of the app did nothing.

It is worked out in this order, the first which gives one winning:

1. settings_page.address, set on the page.
2. wrapped.link, where it was kept before it had a setting of its own: still read, so an install
   which set it there keeps its address with nothing to do.
3. The origin of the newest passkey, which was added at the page's Tailscale address, checked by
   the browser itself - the address the phone's approval link opens.
4. The address the page was last opened at over Tailscale - see SeenAt.

Nova never asks tailscale itself. What a request says is only believed where nobody but the
user could have sent it, and only as a machine's name on a tailnet over https, which is all a
Tailscale https address can be: whatever is learnt here is what every computer's menu opens.
"""

import logging
import re
import threading
from typing import Callable, Optional

from voice_assistant.storage import load_json, save_json

logger = logging.getLogger(__name__)

# A machine's name on a tailnet, as Tailscale gives its https certificates: labels of letters,
# digits and hyphens, neither starting nor ending with a hyphen, under .ts.net - with no port, no
# login and nothing after it.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
TAILNET_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})+\.ts\.net")


def tailnet_address(host: Optional[str], proto: Optional[str]) -> Optional[str]:
    """
    The page's address from a request Tailscale passed on to it.

    Args:
        host: The request's Host header.
        proto: Its X-Forwarded-Proto header, which tailscale serve sets to "https" for a request
            which came over https.

    Returns:
        "https://" and the host, in lower case, if it is a machine's name on a tailnet with no
        port and the request came over https - otherwise None.
    """
    if proto != "https" or not isinstance(host, str):
        return None
    host = host.lower()
    return f"https://{host}" if TAILNET_NAME.fullmatch(host) else None


def approves(origin: str, config) -> bool:
    """
    Whether the settings page at a passkey's origin can approve now: at the page's Tailscale
    address always, and at its password address only while that may do everything.

    Args:
        origin: Where the passkey was added, e.g. "https://nova.example.com".
        config: The settings as they are now, for settings_page.proxy_everything.
    """
    if config.section("settings_page").get("proxy_everything") is True:
        return True
    scheme, _, host = origin.partition("://")
    return tailnet_address(host, scheme) is not None


class SeenAt:
    """
    Where the page was last opened at over Tailscale, kept in the data folder through a restart -
    never in the install's settings file, which an update taken back would refuse a new name in.
    The settings page's server tells it of each let-in request for the page at its Tailscale
    address; through NPM it is never told.
    """

    def __init__(self, path: str, changed: Optional[Callable[[], None]] = None):
        """
        Args:
            path: The file it is kept in.
            changed: Called when it changes, so every computer can be sent the new address.
        """
        self.path = path
        self._changed = changed
        self._lock = threading.Lock()
        self._address = self._read()

    def _read(self) -> str:
        """The address kept, or "" for none - or for one which isn't an address it would have learnt."""
        try:
            kept = load_json(self.path, {})
        except (OSError, ValueError):
            return ""
        address = kept.get("address") if isinstance(kept, dict) else None
        if not isinstance(address, str) or not address.startswith("https://"):
            return ""
        return address if tailnet_address(address[len("https://"):], "https") == address else ""

    def note(self, host: Optional[str], proto: Optional[str]):
        """
        Notes that the page was opened at this address, keeping it if it's one to keep.

        Args:
            host: The request's Host header.
            proto: Its X-Forwarded-Proto header.
        """
        address = tailnet_address(host, proto)
        if address is None:
            return
        with self._lock:
            if address == self._address:
                return
            self._address = address
            try:
                save_json(self.path, {"address": address})
            except OSError as e:
                logger.warning(f"Couldn't keep where the settings page was opened, so it's known until Nova "
                               f"restarts: {e}")
        logger.info(f"The settings page was opened at {address}, which the computers' menus now open")
        if self._changed is not None:
            self._changed()

    def address(self) -> str:
        """Where the page was last opened at over Tailscale, or "" if it never has been."""
        return self._address


def address(config, passkeys=None, seen: Optional[SeenAt] = None) -> str:
    """
    The address the settings page is reached at, worked out in the module's order.

    Args:
        config: The settings as they are now, for settings_page.address and wrapped.link.
        passkeys: The passkeys (passkeys.PasskeyStore), for the newest's origin, or None.
        seen: Where the page was last opened at over Tailscale, or None.

    Returns:
        The address, with no slash added or taken away, or "" if none is known.
    """
    for section, name in (("settings_page", "address"), ("wrapped", "link")):
        value = config.section(section).get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    keys = passkeys.all() if passkeys is not None else []
    if keys:
        return max(keys, key=lambda each: each.added).origin
    return seen.address() if seen is not None else ""
