"""
Whereabouts Test
Checks a computer can tell whether it is on the home network or away from it, from the
address it would send from toward the home network - with no packet sent anywhere.
"""

import ipaddress

import pytest

from voice_assistant import whereabouts

# Test values only - documentation ranges, never anyone's real network.
HOME = [ipaddress.ip_network("203.0.113.0/24")]


def source_of(address):
    """Stands in for source_address: always this address, whatever is asked."""
    asked = []

    def source(host):
        asked.append(host)
        return address

    source.asked = asked
    return source


def test_a_source_inside_the_home_network_is_home():
    source = source_of("203.0.113.57")
    assert whereabouts.at_home(HOME, source=source) is True
    # Asked toward the network's first host.
    assert source.asked == ["203.0.113.1"]


def test_a_tailscale_source_is_away():
    # Reaching the home range through a Tailscale subnet route is from away.
    assert whereabouts.at_home(HOME, source=source_of("100.101.1.2")) is False
    # Even when the home network given takes in Tailscale's own range.
    assert whereabouts.at_home(whereabouts.parse("100.64.0.0/10"), source=source_of("100.101.1.2")) is False


def test_a_source_elsewhere_is_away():
    assert whereabouts.at_home(HOME, source=source_of("192.0.2.40")) is False


def test_any_of_several_networks_is_home():
    networks = whereabouts.parse("192.0.2.0/24, 203.0.113.0/24")
    assert whereabouts.at_home(networks, source=lambda host: "203.0.113.9" if host == "203.0.113.1" else None) is True


def test_no_networks_is_unknown():
    assert whereabouts.at_home([], source=source_of("203.0.113.57")) is None


def test_no_route_is_away():
    assert whereabouts.at_home(HOME, source=source_of(None)) is False


def test_parse_takes_a_list_and_refuses_nonsense():
    assert whereabouts.parse("10.0.0.0/8, 192.168.1.0/24") == [ipaddress.ip_network("10.0.0.0/8"),
                                                              ipaddress.ip_network("192.168.1.0/24")]
    assert whereabouts.parse("") == [] and whereabouts.parse(" , ") == []
    # An address in the network says the network.
    assert whereabouts.parse("192.168.1.7/24") == [ipaddress.ip_network("192.168.1.0/24")]
    for nonsense in ("home", "10.0.0.0/33", "10.0.0.0/8 192.168.1.0/24", "2001:db8::/32"):
        with pytest.raises(ValueError):
            whereabouts.parse(nonsense)


def test_source_address_sends_nothing_and_is_none_without_a_route(monkeypatch):
    # Loopback is always reachable, from itself.
    assert whereabouts.source_address("127.0.0.1") == "127.0.0.1"

    class NoRoute:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def connect(self, address):
            raise OSError("Network is unreachable")

    monkeypatch.setattr(whereabouts.socket, "socket", NoRoute)
    assert whereabouts.source_address("192.0.2.1") is None
