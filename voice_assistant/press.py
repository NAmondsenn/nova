"""
Press.

How a key press reaches a push-to-talk satellite, such as the PC: a small web server on
this machine's loopback address, which a key script of your own (AutoHotkey, say) posts
to. It answers three requests only - POST /press, POST /open, which a second launch of
the app makes to have the running one show its page, and on a PC POST /quit, which an
update's or a deploy's stop makes so Nova takes its icon away before it is ended by force -
and refuses anything which isn't certainly one of them. A web page open in the user's
browser can post to a local address too, so the request must carry a header no page can
add without the server's say-so (X-Nova-Press), and the Host it was sent to must be this
address, which a page reaching it through a name of its own (DNS rebinding) won't have.

Ending Nova asks for more, as anything on the computer can reach the port, another
account's programs among them: the request must also carry this run's own key
(X-Nova-Quit), a random one made as the listener is, which the satellite writes only into
its running mark in its own data folder. So the asker has proved it can read this
account's own files - which makes it this account, or an administrator, who could end
Nova anyway - and that it read them during this run.

Nova's removal from a PC asks to end it the same way, with the same key, and says Nova
isn't coming back (X-Nova-For-Good): that end is the user's own Quit in all but the menu.
"""

import hmac
import logging
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Where it listens: this machine only, never the network.
ADDRESS = "127.0.0.1"

# The header a press must carry, and its value. A browser page can't send a custom
# header to another origin without asking first (an OPTIONS request, which is refused).
PRESS_HEADER = "X-Nova-Press"

# The header a request to end Nova must carry as well, holding this run's key.
QUIT_HEADER = "X-Nova-Quit"

# The header, with the value 1, by which a request to end Nova says it is ending for good.
FOR_GOOD_HEADER = "X-Nova-For-Good"

# How soon after one press the next is taken for a bounce of the same key rather than
# another press, in seconds. A key held down repeats far quicker than anyone presses
# twice, and a deliberate second press - to end a recording - takes longer.
PRESS_DEBOUNCE = 0.4

# How long a connection may stay silent before it's dropped, in seconds, so one which
# says nothing can't hold a thread for good.
CLIENT_TIMEOUT = 5

# How many times the port is tried for, and how far apart in seconds, before giving up -
# so a satellite started again at once, whose last run's port isn't free yet (on Windows,
# while its connections finish closing), gets it rather than failing again and again.
BIND_ATTEMPTS = 5
BIND_WAIT = 1.0


def _on_windows() -> bool:
    """Whether this is Windows, where the PC's push-to-talk satellite runs."""
    return os.name == "nt"


class _Server(ThreadingHTTPServer):
    """A server which keeps its port to itself, which Windows needs to be asked for."""

    def server_bind(self):
        if _on_windows():
            # Where SO_REUSEADDR, which the standard server sets, lets a second socket
            # bind a port which is in use - a second satellite, or another program on
            # this machine - and presses then go to whichever of them Windows picks.
            # Left on elsewhere, where it only gets past connections still closing, so a
            # restarted satellite can bind again at once.
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _Handler(BaseHTTPRequestHandler):
    """Answers POST /press, POST /open and POST /quit, and refuses everything else."""

    timeout = CLIENT_TIMEOUT

    def do_POST(self):
        listener: "PressListener" = self.server.listener
        expected_host = f"{ADDRESS}:{self.server.server_address[1]}"
        if (self.path not in ("/press", "/open", "/quit") or self.headers.get(PRESS_HEADER) != "1"
                or self.headers.get("Host") != expected_host):
            self._answer(403)
            return
        if self.path == "/quit":
            if not listener.is_this_runs_key(self.headers.get(QUIT_HEADER)):
                listener.refused_an_end()
                self._answer(403)
                return
            if self.headers.get(FOR_GOOD_HEADER) == "1" and listener.has_removal:
                action, failure = listener.asked_to_end_for_good, "A request to end Nova for good"
            else:
                action, failure = listener.asked_to_end, "A request to end Nova"
        elif self.path == "/open":
            if not listener.has_open:
                # Nothing to open on this satellite, so it's refused like anything else.
                self._answer(403)
                return
            action, failure = listener.opened, "An open"
        else:
            action, failure = listener.pressed, "A press"
        try:
            action()
        except Exception:
            logger.exception(f"{failure} failed")
            self._answer(500)
            return
        self._answer(204)

    def _refuse(self):
        self._answer(403)

    # Whatever else is asked is refused the same way. A method not named here is
    # answered 501 by the standard handler, which does nothing either.
    do_GET = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _refuse

    def _answer(self, status: int):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        # To the satellite's log, not to the console.
        logger.debug("Press listener: " + format % args)


class PressListener:
    """Calls a function whenever a press, a request to open or one to end is posted to it, from a thread of its own."""

    def __init__(self, port: int, on_press: Callable[[], None], on_open: Optional[Callable[[], None]] = None,
                 on_quit: Optional[Callable[[], None]] = None, on_removal: Optional[Callable[[], None]] = None):
        """
        Args:
            port: Where to listen on this machine, or 0 for any free port - see port.
            on_press: Called, on one of the listener's threads, for each press which isn't
                a bounce of the one before. It should return quickly.
            on_open: Called, on one of the listener's threads, for each request to open the
                app's page, none of them taken for bounces. It should return quickly. Without
                it, such a request is refused.
            on_quit: Called, on one of the listener's threads, for each request to end Nova
                which carries quit_key. Without it there is no key, and every such request
                is refused.
            on_removal: Called in place of on_quit for such a request which says Nova is
                ending for good. Without it, that request is taken as any other to end Nova.
        """
        self._port = port
        self._on_press = on_press
        self._on_open = on_open
        self._on_quit = on_quit
        self._on_removal = on_removal
        # This run's own, never written anywhere by the listener - see the module's note.
        self._quit_key = secrets.token_hex(32) if on_quit is not None else None
        self._server: Optional[_Server] = None
        self._thread: Optional[threading.Thread] = None
        # Guards the time of the last press, as each request has a thread of its own.
        self._lock = threading.Lock()
        self._last_press: Optional[float] = None
        # Whether a request to end Nova has been refused this run, so it's logged the once.
        self._refused_an_end = False

    @property
    def port(self) -> int:
        """Where it listens - once started, the free port it found if it was given 0."""
        return self._port

    @property
    def quit_key(self) -> Optional[str]:
        """The key a request to end Nova must carry, or None if this listener can't be asked to."""
        return self._quit_key

    def is_this_runs_key(self, sent: Optional[str]) -> bool:
        """Whether what a request sent is quit_key, compared in a time which doesn't give it away."""
        if self._quit_key is None or not sent:
            return False
        return hmac.compare_digest(sent.encode("utf-8", "replace"), self._quit_key.encode())

    @property
    def has_open(self) -> bool:
        """Whether there is anything to call for a request to open the page."""
        return self._on_open is not None

    @property
    def has_removal(self) -> bool:
        """Whether there is anything to call for a request to end Nova for good."""
        return self._on_removal is not None

    def start(self):
        """
        Starts listening, trying for the port a few times - see BIND_ATTEMPTS.

        Raises:
            OSError: The port is still taken at the last try.
        """
        for attempt in range(1, BIND_ATTEMPTS + 1):
            try:
                server = _Server((ADDRESS, self._port), _Handler)
                break
            except OSError as error:
                if attempt == BIND_ATTEMPTS:
                    raise
                logger.warning(f"Couldn't listen on {ADDRESS}:{self._port} ({error}), trying again")
                time.sleep(BIND_WAIT)
        server.listener = self
        self._server = server
        # What it was given if that was a port, and the one found if it was 0.
        self._port = server.server_address[1]
        self._thread = threading.Thread(target=server.serve_forever, daemon=True, name="press")
        self._thread.start()
        logger.info(f"Listening for key presses on {ADDRESS}:{self.port}")

    def close(self):
        """Stops listening. Safe to call if it never started, and more than once."""
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def pressed(self):
        """Counts one request which has been accepted as a press - unless it's a bounce."""
        with self._lock:
            now = time.monotonic()
            if self._last_press is not None and now - self._last_press < PRESS_DEBOUNCE:
                return
            self._last_press = now
        self._on_press()

    def opened(self):
        """Passes on one request which has been accepted as asking for the page to open."""
        if self._on_open is not None:
            self._on_open()

    def refused_an_end(self):
        """
        Logs a request to end Nova refused for want of this run's key - once a run, so whatever
        is posting them can't fill the log. Never the key itself, nor what was sent.
        """
        with self._lock:
            told, self._refused_an_end = self._refused_an_end, True
        if not told:
            logger.warning("A request to end Nova was refused, as it didn't carry this run's key")

    def asked_to_end(self):
        """Passes on one request which has been accepted as asking Nova to end."""
        if self._on_quit is not None:
            self._on_quit()

    def asked_to_end_for_good(self):
        """Passes on one request which has been accepted as asking Nova to end for good."""
        if self._on_removal is not None:
            self._on_removal()
