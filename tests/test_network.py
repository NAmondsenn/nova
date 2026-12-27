"""
Network Test
Checks the assistant can tell when there's no way onto the internet, from routing
tables like the Pi's own, with the network cable in and out - and where it is on the tailnet.
"""

import runpy
import socket
import sys

import pytest

from voice_assistant import network

on_linux = pytest.mark.skipif(sys.platform != "linux", reason="only Linux keeps a socket to one interface like this")

HEADER = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
LOCAL_ONLY = "eth0\t00000A0A\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n"
DEFAULT_ROUTE = "eth0\t00000000\t01000A0A\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"

# Tailscale's routes, and the "unreachable" default the kernel keeps on loopback -
# neither is a way onto the internet.
IPV6_WITHOUT_A_WAY_OUT = (
    "fd7a115ca1e000000000000000000053 80 00000000000000000000000000000000 00 "
    "00000000000000000000000000000000 00000400 00000005 00000000 00000001 tailscale0\n"
    "00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
    "00000000000000000000000000000000 ffffffff 00000001 00000000 00200200       lo\n")


def test_a_default_route_means_online():
    assert network.has_default_route(HEADER + DEFAULT_ROUTE + LOCAL_ONLY, IPV6_WITHOUT_A_WAY_OUT,
                                     interface_up=lambda name: True)


def test_with_the_cable_out_there_is_no_way_online():
    # Only the local network, Tailscale's own routes and loopback's placeholder.
    assert not network.has_default_route(HEADER + LOCAL_ONLY, IPV6_WITHOUT_A_WAY_OUT,
                                         interface_up=lambda name: True)


def test_a_route_on_an_unplugged_interface_doesnt_count():
    assert not network.has_default_route(HEADER + DEFAULT_ROUTE, interface_up=lambda name: name != "eth0")


def test_without_a_routing_table_to_read_requests_are_tried(monkeypatch, tmp_path):
    # Anywhere but Linux, as always.
    monkeypatch.setattr(network, "ROUTE_FILE", str(tmp_path / "missing"))
    assert network.online()


def test_home_networks_are_the_directly_connected_routes():
    # The network the brain is on, not the way out, Tailscale's or loopback's - nor one gone down.
    table = (HEADER
             + "eth0\t00000000\t0105A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
             + "eth0\t0005A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n"
             + "tailscale0\t64646464\t00000000\t0001\t0\t0\t0\tFFFFFFFF\t0\t0\t0\n"
             + "lo\t0000007F\t00000000\t0001\t0\t0\t0\t000000FF\t0\t0\t0\n"
             + "eth1\t000010AC\t00000000\t0000\t0\t0\t0\t0000FFFF\t0\t0\t0\n")
    assert network.home_networks(table) == ["192.168.5.0/24"]


def test_home_networks_without_a_routing_table_are_none(monkeypatch, tmp_path):
    monkeypatch.setattr(network, "ROUTE_FILE", str(tmp_path / "missing"))
    assert network.home_networks() == []


# Where the machine is on the tailnet. Loopback stands in for Tailscale's interface, being the one
# every machine has.

@on_linux
def test_the_tailscale_address_is_its_interfaces_own(monkeypatch):
    monkeypatch.setattr(network, "TAILSCALE_INTERFACE", "lo")
    assert network.tailscale_address() == "127.0.0.1"
    assert network.tailscale_place() == ("127.0.0.1", socket.if_nametoindex("lo"))


def test_a_machine_without_tailscale_has_no_tailscale_address():
    # No such interface, as conftest has it for every test.
    assert network.tailscale_address() is None and network.tailscale_place() is None


@on_linux
def test_an_interface_with_no_address_set_is_never_taken_for_every_address(monkeypatch):
    # Listening on 0.0.0.0 would be listening to the whole home network.
    monkeypatch.setattr(network, "TAILSCALE_INTERFACE", "lo")
    monkeypatch.setattr(network.fcntl, "ioctl", lambda *args: bytes(256))
    assert network.tailscale_address() is None and network.tailscale_place() is None


def test_where_fcntl_doesnt_exist_the_module_still_loads_and_finds_no_address(monkeypatch):
    # Windows, whose satellites load this module too.
    monkeypatch.setitem(sys.modules, "fcntl", None)
    assert runpy.run_path(network.__file__)["tailscale_address"]() is None


@on_linux
def test_a_socket_is_kept_to_the_tailscale_interface(monkeypatch):
    monkeypatch.setattr(network, "TAILSCALE_INTERFACE", "lo")
    with socket.socket() as kept:
        network.keep_to_tailscale(kept)
        assert kept.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 16).rstrip(b"\0") == b"lo"


@on_linux
def test_a_socket_which_cant_be_kept_to_the_interface_says_so():
    with socket.socket() as kept, pytest.raises(OSError):
        network.keep_to_tailscale(kept)
