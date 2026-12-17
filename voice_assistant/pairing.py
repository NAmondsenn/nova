"""
Pairing Module.

Tries this install's brain address and password, once, and says which is wrong - for the
installers to run once they have written the two files, as

    python -m voice_assistant.pairing

with the venv's Python, and NOVA_CONFIG pointed at this install's settings folder as its
launcher points it. It prints one sentence and ends with a status a script can branch on:
WORKED, CANT_READ, NO_ANSWER, NOT_NOVA, UNKNOWN_NAME or WRONG_PASSWORD. Any other status
(1, as Python's own failures and a missing module end with) means it couldn't try.

It reads the address, the satellite's name and its password exactly where the satellite
does, and takes nothing on its command line or from its environment: a password in either
could be read by another account. Nor does it print or log the password, in whole or in part.

It goes only as far into the handshake as it needs: the brain proves it knows the password
before the satellite does (see protocol.greet), so the answer is known before this side
would be let in, and it never is. The brain makes no session, and a satellite of the same
name which is already connected - Nova still running, on a computer whose installer is run
again to mend it - stays as it was. Nor does it say a version, so nothing is offered to it.

Only what a satellite already has, and nothing for sound or a screen, is imported here, so it
runs as soon as the packages are in, on a Pi with no sound card too.
"""

import socket
import sys
import threading
import time
from typing import List, NamedTuple, Optional, Tuple

from dotenv import dotenv_values

from voice_assistant import paths, protocol, satellite_link
from voice_assistant.config import Config, ConfigError
from voice_assistant.protocol import ProtocolError, UnknownSatellite, WrongPassword, greet
from voice_assistant.satellite_link import Stream, _host_and_port

# The statuses it ends with, one for each answer. Not 1 or 2, which Python ends with for its
# own failures, so a caller can tell "couldn't try" from any of these.
WORKED = 0
CANT_READ = 3
NO_ANSWER = 4
NOT_NOVA = 5
UNKNOWN_NAME = 6
WRONG_PASSWORD = 7

# How long the whole try may take, in seconds: finding the brain, connecting, its answer, and
# waiting for it to hang up.
LIMIT = 10.0

# What the hello says the satellite's speaker plays at - which a brain reads only once it has
# let a satellite in, as this never is.
SAMPLE_RATE = 48000

# Where it does the job, as it goes: what an answer which doesn't come in time means turns on it.
CONNECTING, ASKING, LETTING_GO = "connecting", "asking", "letting go"

SET_UP_AGAIN = "Run the set-up again."


class Outcome(NamedTuple):
    """What the check found: its status, and the one sentence it says."""
    status: int
    said: str


def _no_answer(address: str) -> Outcome:
    return Outcome(NO_ANSWER, f"Nothing answers at {address}. Check the address, and that Tailscale is on and "
                              f"signed in on this computer.")


def _not_nova(address: str) -> Outcome:
    return Outcome(NOT_NOVA, f"Something at {address} answered, but not as Nova's brain does. Check the address, "
                             f"and that Nova is running on the brain.")


def _worked(address: str, name: str) -> Outcome:
    return Outcome(WORKED, f"The brain at {address} knows the {name} satellite and its password.")


def _let_go_within() -> float:
    """
    How long the brain may take to hang up on a handshake left unfinished, in seconds: as long
    as it waits for any message (its handshake reads with the satellite link's Stream and
    timeout), and a second more.
    """
    return satellite_link.SOCKET_TIMEOUT + 1


def _ask(address: str, name: str, password: str, deadline: float, stage: List[str]) -> Outcome:
    """
    The try itself, as far as it gets by the deadline - see try_brain.

    Args:
        stage: Where it has got to, kept up to date in its first item for whoever gives up
            waiting.
    """
    host, port = _host_and_port(address)
    try:
        sock = socket.create_connection((host, port), timeout=max(deadline - time.monotonic(), 0.1))
    except socket.gaierror:
        return Outcome(NO_ANSWER, f"No computer called {host} was found. Check the address, {address}, and that "
                                  f"Tailscale is on and signed in on this computer.")
    except OSError:
        return _no_answer(address)
    stage[0] = ASKING
    try:
        sock.settimeout(max(deadline - time.monotonic(), 0.1))
        try:
            greet(Stream(sock), name, socket.gethostname(), password, SAMPLE_RATE, False, prove=False)
        except UnknownSatellite as e:
            return Outcome(UNKNOWN_NAME, f"{e}. Add it on the settings page, under Satellites, or give the name it "
                                         f"was added as.")
        except WrongPassword:
            return Outcome(WRONG_PASSWORD, f"{protocol.WRONG_PASSWORD}. Press New password beside {name} on the "
                                           f"settings page, under Satellites, and give the one it shows.")
        except (OSError, ProtocolError):
            return _not_nova(address)
        # Known for certain now. The brain is left to hang up, which it does once it has waited
        # SOCKET_TIMEOUT for this side's proof: hung up on at this point, it would take this for
        # a satellite with the wrong password, and say so in its log. Past the limit if need be,
        # as the answer is in.
        stage[0] = LETTING_GO
        sock.settimeout(_let_go_within())
        try:
            while sock.recv(4096):
                pass
        except OSError:
            pass
        return _worked(address, name)
    finally:
        sock.close()


def try_brain(address: str, name: str, password: str, limit: Optional[float] = None) -> Outcome:
    """
    Tries an address and a password, once, within the limit.

    Args:
        address: The brain's address as written in the settings, "name:port".
        name: The satellite's name.
        password: Its password.
        limit: How long it may take in all, in seconds - LIMIT if None.

    Returns:
        What it found.
    """
    limit = LIMIT if limit is None else limit
    try:
        _host_and_port(address)
    except ConfigError:
        return Outcome(NO_ANSWER, f"{address} isn't an address for the brain. It's the brain's name and port, "
                                  f"like nova:10400.")
    deadline = time.monotonic() + limit
    stage = [CONNECTING]
    found: List[Outcome] = []

    def run():
        try:
            found.append(_ask(address, name, password, deadline, stage))
        except Exception as e:
            found.append(Outcome(1, f"Couldn't try the brain's address and password ({type(e).__name__})."))

    # On a thread of its own, as finding a name can take far longer than any socket's timeout,
    # and nothing else here says how long.
    thread = threading.Thread(target=run, daemon=True, name="pairing")
    thread.start()
    thread.join(limit + 1)
    if not found and stage[0] == LETTING_GO:
        thread.join(_let_go_within() + 1)
    if found:
        return found[0]
    if stage[0] == CONNECTING:
        return _no_answer(address)
    if stage[0] == ASKING:
        return _not_nova(address)
    return _worked(address, name)


def _read() -> Tuple[Optional[Tuple[str, str, str]], Optional[Outcome]]:
    """
    This install's brain address, satellite name and password, read where the satellite
    reads them - or what to say instead.

    Returns:
        The three, and None - or None, and what to say.
    """
    try:
        backend = Config(quiet=True).section("backend")
    # A ConfigError is one, and says which file and why.
    except ValueError as e:
        return None, Outcome(CANT_READ, f"Nova's settings can't be used: {e}. {SET_UP_AGAIN}")
    except OSError as e:
        where = getattr(e, "filename", None) or paths.CONFIG_FILE
        return None, Outcome(CANT_READ, f"Couldn't read Nova's settings, {where} ({e.strerror or type(e).__name__}). "
                                        f"{SET_UP_AGAIN}")
    address = backend.get("address") or ""
    if not address:
        return None, Outcome(CANT_READ, f"There's no address for the brain in {paths.CONFIG_FILE}. {SET_UP_AGAIN}")
    try:
        with open(paths.SECRETS_FILE, encoding="utf-8") as file:
            secrets = dotenv_values(stream=file)
    except (OSError, ValueError) as e:
        why = getattr(e, "strerror", None) or type(e).__name__
        return None, Outcome(CANT_READ, f"Couldn't read the password file, {paths.SECRETS_FILE} ({why}). "
                                        f"{SET_UP_AGAIN}")
    password = secrets.get("NOVA_BACKEND_TOKEN") or ""
    if not password:
        return None, Outcome(CANT_READ, f"There's no password in {paths.SECRETS_FILE}. {SET_UP_AGAIN}")
    # As the satellite names itself.
    name = backend.get("satellite") or socket.gethostname()
    return (str(address), str(name), password), None


def main() -> int:
    """Runs the check on this install's settings, says what it found, and gives its status."""
    read, outcome = _read()
    if read is not None:
        outcome = try_brain(*read)
    print(outcome.said, flush=True)
    return outcome.status


if __name__ == "__main__":
    sys.exit(main())
