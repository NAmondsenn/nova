"""
Nova's Backend
Runs Nova's brain on a home server - see voice_assistant/brain.py and docs/decisions/0006. Each
satellite - each Pi - connects to it, and it hears, answers and rings for them all.

It's only reachable over the tailnet: it listens on this machine alone, and Tailscale
passes the tailnet's connections on to it -

    tailscale serve --bg --tcp 10400 tcp://localhost:10400

- and each satellite has to prove its own password before anything else. The brain
keeps them, one for each satellite; on the satellite it's NOVA_BACKEND_TOKEN, in
~/.config/nova/.env. Run with:

    venv/bin/python backend.py

and let a satellite in, or stop letting it in, with:

    venv/bin/python backend.py add-satellite NAME
    venv/bin/python backend.py remove-satellite NAME
"""

import argparse
import logging
import os
import signal
import sys
from typing import List, Optional

from voice_assistant import paths
from voice_assistant.brain import RESTART_EXIT_STATUS, Brain, PortTaken
from voice_assistant.config import Config, ConfigError
from voice_assistant.kept_settings import keep_old_defaults
from voice_assistant.logging_setup import log_transcripts, setup_logging
from voice_assistant.satellite_passwords import SatellitePasswords, name_problem

# Named, as run as a program this file is __main__.
logger = logging.getLogger("backend")

# What the brain exits with when it can't start until something is put right - a setting,
# or something setup.sh installs - having said what in its log. systemd doesn't start it
# again for it (RestartPreventExitStatus in nova-backend.service), as it would only fail
# the same way five times and then hand over to the update's take-back. 78 is EX_CONFIG
# in sysexits.h.
NOT_STARTED_EXIT_STATUS = 78


def manage_satellites(argv: List[str]):
    """
    Adds or removes a satellite's password, then returns.

    Args:
        argv: add-satellite NAME [--password-stdin], or remove-satellite NAME.

    Raises:
        SystemExit: If the arguments are wrong, or the name isn't a machine name or is
            already there, or the password given is too short, or remove-satellite can't
            read or write the passwords file.
    """
    parser = argparse.ArgumentParser(prog="backend.py")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add-satellite", help="let a satellite in, and print its new password")
    add.add_argument("name")
    # Reading it from stdin keeps an existing password out of the process list.
    add.add_argument("--password-stdin", action="store_true", help="take the password from stdin")
    commands.add_parser("remove-satellite", help="stop admitting a satellite").add_argument("name")
    args = parser.parse_args(argv)

    passwords = SatellitePasswords()
    if args.command == "remove-satellite":
        try:
            removed = passwords.remove(args.name)
        except (OSError, ValueError) as e:
            # Whatever is wrong with the file, said plainly as add-satellite does - not a traceback.
            sys.exit(f"Couldn't change {passwords.path}: {e}")
        if not removed:
            sys.exit(f"There is no satellite called {args.name}")
        print(f"Removed {args.name}")
        return
    # The page's own rule - see Brain.add_satellite.
    problem = name_problem(args.name)
    if problem:
        sys.exit(problem)
    given = sys.stdin.readline().strip() if args.password_stdin else None
    try:
        password = passwords.add(args.name, given)
    except ValueError as e:
        sys.exit(str(e))
    if given is None:
        print(f"Added {args.name}. Its password, which is not shown again, is:\n{password}")
    else:
        print(f"Added {args.name}")


def not_started(problem: Exception, what_to_do: str):
    """
    Logs why the brain can't start, and what to do about it, in one line - in backend.log
    as well as the journal, where an uncaught error went alone, as a traceback - then
    exits with NOT_STARTED_EXIT_STATUS.

    Args:
        problem: What's wrong, in a sentence: a ConfigError names the file and the
            setting, a NotInstalled what isn't there.
        what_to_do: To follow "Nova hasn't started: ", e.g. "put that right in the file".
    """
    said = str(problem).rstrip()
    said += "" if said.endswith((".", "?")) else "."
    logger.error(f"{said} Nova hasn't started: {what_to_do}, then start it again.")
    sys.exit(NOT_STARTED_EXIT_STATUS)


def main(argv: Optional[List[str]] = None):
    """
    Runs the brain, or - given add-satellite or remove-satellite - manages the
    satellites' passwords and returns.

    Args:
        argv: The command line after the program's name. None runs the brain.
    """
    if argv:
        manage_satellites(argv)
        return
    # Keys and passwords from ~/.config/nova/.env, then the settings - the repository's
    # config.yaml with this install's own on top. See paths.py.
    paths.load_secrets()
    setup_logging(os.path.join(paths.LOGS_DIR, "backend.log"))
    try:
        config = Config()
    except ConfigError as e:
        not_started(e, "put that right in the file")
    # An install which ran before a default changed keeps what it had - before anything reads it.
    keep_old_defaults(config)
    # Whether what's said, and the replies, are kept in the logs - see logging_setup.py.
    log_transcripts(config.section("logging").get("log_transcripts", False))
    try:
        brain = Brain(config)
        # Ctrl+C and systemd's stop both end it properly - see Brain.shutdown.
        signal.signal(signal.SIGINT, brain.shutdown)
        signal.signal(signal.SIGTERM, brain.shutdown)
        brain.run()
    except paths.NotInstalled as e:
        not_started(e, "run 'bash setup.sh --brain' as root to install it")
    except PortTaken as e:
        not_started(e, f"stop that program, or change backend.port in {paths.CONFIG_FILE} and the port "
                       "'tailscale serve' passes on")
    except Exception:
        # Anything else may not happen again, so it's left for systemd to start it again -
        # with the traceback in backend.log too, as setup_logging only catches other threads'.
        logger.exception("Nova's brain stopped on an error it didn't expect")
        sys.exit(1)
    # Cleaned up properly, but with the status systemd restarts it for.
    if brain.restarting:
        sys.exit(RESTART_EXIT_STATUS)


if __name__ == "__main__":
    main(sys.argv[1:])
