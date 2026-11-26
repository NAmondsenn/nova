"""
Whereabouts Module.

Whether a computer satellite - the Mac, which goes out of the house - is on the home
network or away from it. Away, it still reaches the brain over Tailscale, but a timer set
there should ring there, not on the bedroom Pi, and its "stop" shouldn't reach the house.

The brain can't tell from the connection itself: on the Mac every peer address the brain
sees is 127.0.0.1's or Tailscale's, whichever network the Mac is on. So the Mac asks its
own routing table which address it would send from to reach the home network: one inside
that network, and not Tailscale's, means it is there. Asking sends nothing anywhere.

A known limit: a network elsewhere which happens to use the very range of the home one
(a café on 192.168.1.0/24, say) counts as home.
"""

import ipaddress
import socket
from typing import Callable, List, Optional

# Tailscale's addresses, from the shared address space (RFC 6598). A route to home through
# Tailscale - a subnet router - leaves from one of these, and is from away.
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")

# Any port will do: a UDP socket's connect only picks the route, and nothing is sent.
_ANY_PORT = 9


def parse(text: str) -> List[ipaddress.IPv4Network]:
    """
    Reads the home network as it is written on the settings page.

    Args:
        text: IPv4 networks such as "192.168.1.0/24", separated by commas. Blanks are
            ignored, and an address with its length ("192.168.1.7/24") is its network.

    Returns:
        The networks, in the order given - none for a blank text.

    Raises:
        ValueError: For anything else, such as "home", "10.0.0.0/33" or an IPv6 network.
    """
    networks = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        network = ipaddress.ip_network(part, strict=False)
        if not isinstance(network, ipaddress.IPv4Network):
            raise ValueError(f"{part} isn't an IPv4 network")
        networks.append(network)
    return networks


def source_address(host: str) -> Optional[str]:
    """
    The address this machine would send from to reach a host - read from a UDP socket's
    connect, which sends nothing.

    Args:
        host: An IPv4 address.

    Returns:
        The address, or None when there's no route to the host at all.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, _ANY_PORT))
            return sock.getsockname()[0]
    except OSError:
        return None


def at_home(networks: List[ipaddress.IPv4Network],
            source: Callable[[str], Optional[str]] = source_address) -> Optional[bool]:
    """
    Whether this machine is on the home network.

    Args:
        networks: The home network, as parse gives it.
        source: Finds the address this machine would send from to reach a host - only
            replaced by the tests.

    Returns:
        None when there are no networks, so nothing can be said. Otherwise True when, for
        any of them, the address toward its first host lies inside it and isn't
        Tailscale's; False when none does, or there's no route at all.
    """
    if not networks:
        return None
    for network in networks:
        # A /32's only address is its first host.
        first = next(iter(network.hosts()), network.network_address)
        address = source(str(first))
        if address is None:
            continue
        try:
            sent_from = ipaddress.ip_address(address)
        except ValueError:
            continue
        if sent_from in network and sent_from not in TAILSCALE:
            return True
    return False
