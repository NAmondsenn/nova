"""
Network Module.

Whether the Pi has a way onto the internet at all, found by reading its routing
table - which is instant, and sends nothing anywhere.

Found testing on the Pi with the network cable out: everything which went to
Claude, Spotify or the weather sat waiting out its timeouts first - over half a
minute for one request to Claude, with its retry - so the assistant seemed to have
stopped working, when the timers and alarms it handles itself could have carried
on straight away.

The same table says which networks the brain is on itself, which the Mac is told as its
home network.

And where this machine is on the tailnet, which the brain listens at itself - see
Brain._listen_on_tailscale.
"""

import ipaddress
import os
import socket
import struct
from typing import Callable, List, Optional, Tuple

try:
    import fcntl
except ImportError:
    # Windows has none, and its satellites load this module as well. Only a brain needs it.
    fcntl = None

ROUTE_FILE = "/proc/net/route"
IPV6_ROUTE_FILE = "/proc/net/ipv6_route"

# Route flags, from the kernel's route.h.
RTF_UP = 0x0001
RTF_REJECT = 0x0200

# The network interface Tailscale makes on Linux.
TAILSCALE_INTERFACE = "tailscale0"
# Asks the kernel for an interface's IPv4 address, from its sockios.h.
SIOCGIFADDR = 0x8915


def _interface_up(interface: str) -> bool:
    """
    Whether a network interface is actually connected - a route can outlive its
    cable being unplugged for a while. Assumed up if it can't be read.
    """
    try:
        with open(f"/sys/class/net/{interface}/operstate") as f:
            return f.read().strip() in ("up", "unknown")
    except OSError:
        return True


def has_default_route(ipv4_routes: str, ipv6_routes: str = "",
                      interface_up: Callable[[str], bool] = _interface_up) -> bool:
    """
    Whether either routing table has a default route - a way off the local network -
    on an interface which is connected. It goes when the cable is unplugged or the
    Wi-Fi drops.

    Args:
        ipv4_routes: The text of /proc/net/route.
        ipv6_routes: The text of /proc/net/ipv6_route.
        interface_up: Checks an interface is connected - only replaced by the tests.
    """
    for line in ipv4_routes.splitlines()[1:]:
        fields = line.split()
        if (len(fields) >= 4 and fields[1] == "00000000" and int(fields[3], 16) & RTF_UP
                and interface_up(fields[0])):
            return True

    for line in ipv6_routes.splitlines():
        fields = line.split()
        # Not the "unreachable" placeholder the kernel keeps on loopback.
        if (len(fields) >= 10 and fields[0] == "0" * 32 and fields[1] == "00" and fields[9] != "lo"
                and not int(fields[8], 16) & RTF_REJECT and interface_up(fields[9])):
            return True
    return False


def online() -> bool:
    """
    Whether there's any point trying to reach the internet right now.

    Returns:
        False only when there's definitely no way off the local network. Where the
        routing table can't be read - anywhere but Linux - it's True, and requests
        are tried as they always were.
    """
    try:
        with open(ROUTE_FILE) as f:
            ipv4 = f.read()
    except OSError:
        return True

    ipv6 = ""
    if os.path.exists(IPV6_ROUTE_FILE):
        try:
            with open(IPV6_ROUTE_FILE) as f:
                ipv6 = f.read()
        except OSError:
            pass
    return has_default_route(ipv4, ipv6)


def home_networks(route_text: Optional[str] = None) -> List[str]:
    """
    The networks this machine is on directly - the brain's own home network, which the Mac
    is told so it can tell when it is away (see whereabouts.py).

    Args:
        route_text: The text of /proc/net/route - read from there when not given.

    Returns:
        Each route which is up, has no gateway and isn't the default one, on an interface
        other than loopback and Tailscale's, as "a.b.c.d/n" - in the table's order, once
        each. Empty where the table can't be read, anywhere but Linux.
    """
    if route_text is None:
        try:
            with open(ROUTE_FILE) as f:
                route_text = f.read()
        except OSError:
            return []
    found: List[str] = []
    for line in route_text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[0] == "lo" or fields[0].startswith("tailscale"):
            continue
        try:
            destination, gateway, flags, mask = (int(fields[i], 16) for i in (1, 2, 3, 7))
        except ValueError:
            continue
        if destination == 0 or gateway != 0 or not flags & RTF_UP:
            continue
        # The kernel writes each address in the machine's own byte order, which on the Pi and
        # the brain alike is little-endian.
        address = ipaddress.IPv4Address(destination.to_bytes(4, "little"))
        length = bin(mask).count("1")
        network = str(ipaddress.ip_network(f"{address}/{length}", strict=False))
        if network not in found:
            found.append(network)
    return found


def tailscale_address() -> Optional[str]:
    """
    This machine's address on the tailnet, asked of the kernel - which is instant, and
    needs neither Tailscale's own program nor any privilege.

    Returns:
        The IPv4 address of Tailscale's interface, or None if there is none: Tailscale isn't
        installed, running or signed in, or this isn't Linux.
    """
    if fcntl is None:
        return None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as asking:
        try:
            # The kernel's struct ifreq, both ways: the interface's name, then its address
            # inside a sockaddr_in. It's shorter than this, and the rest is ignored.
            answer = fcntl.ioctl(asking.fileno(), SIOCGIFADDR, struct.pack("256s", TAILSCALE_INTERFACE.encode()))
        except OSError:
            return None
    address = socket.inet_ntoa(answer[20:24])
    # Never handed out as an address to listen on, as that would be every address there is.
    return None if address == "0.0.0.0" else address


def tailscale_place() -> Optional[Tuple[str, int]]:
    """
    Where this machine is on the tailnet, in a form which changes whenever a socket kept to
    Tailscale's interface has to be made again.

    Returns:
        Its address, and the interface's number - new each time Tailscale starts, as that makes
        the interface again: a socket kept to the old one hears nothing more, though the name
        and the address are the same. None if it isn't on one.
    """
    try:
        # First, so that an interface made again between the two is noticed at the next look.
        number = socket.if_nametoindex(TAILSCALE_INTERFACE)
    except OSError:
        return None
    address = tailscale_address()
    return (address, number) if address else None


def keep_to_tailscale(sock: socket.socket):
    """
    Has a socket hear only what arrives over Tailscale's interface. Linux takes a packet for
    any of its addresses from any network it's on, so listening on the Tailscale address alone
    wouldn't keep the home network out.

    Args:
        sock: The socket, before it's bound.

    Raises:
        OSError: There's no such interface, or the kernel doesn't allow it - one before 5.7 only
            lets root.
    """
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, TAILSCALE_INTERFACE.encode() + b"\0")
