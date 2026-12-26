"""
ntfy Module.

Nova and the user's own ntfy server, both ways.

Alerts posted to the alert topics - the homelab's, say - are said out loud as they
arrive, pausing the music the way a timer does, and "tell me more" reads out the
whole of the last one. Between quiet_from and quiet_until only the most urgent are
said, and the rest wait for "any notifications?" - as do any which arrived while
Nova couldn't reach the server, rather than all being read out at once when it can
again, and any which came while there was no satellite to say them. They're kept in
the data folder, so a restart doesn't lose them.

And Nova sends things to the user's phone: what it just said, when asked to; a
reminder nobody answered; and Nova having had to restart itself after a problem.
What it sends is tagged "nova", so it's never read back out as an alert itself.

It all runs on the brain, through the server's own API, with an access token from
NTFY_TOKEN in the brain's ~/.config/nova/.env.
"""

import json
import logging
import os
import re
import socket
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import requests

from voice_assistant import network, paths, storage
from voice_assistant.logging_setup import TRANSCRIPT

# Logger setup
logger = logging.getLogger(__name__)

# Seconds to wait for the server to take a message, or to start listening.
REQUEST_TIMEOUT = 5

# Seconds send_soon waits before each try again, after a try which got no answer (the
# connection reset or timed out) or a server error: three tries in all. A download's word
# to the phone was lost to one reset on 15 December. A refusal (4xx) isn't tried again.
RETRY_WAITS = (2, 5)

# How a try at sending went: taken, no answer (worth trying again), the server's own error
# (worth trying again) or refused (not).
SENT, NO_ANSWER, SERVER_ERROR, REFUSED = "sent", "no answer", "server error", "refused"

# The server sends something at least every 45 seconds while it's being listened to,
# so a connection quiet for longer than this has gone, and is made afresh.
LISTEN_TIMEOUT = 90

# The longest wait between tries at reaching the server again, in seconds.
MOST_WAIT = 60

# An alert sent longer ago than this when it arrives - because Nova couldn't reach
# the server at the time - isn't said out loud, only kept for "any notifications?".
STALE_SECONDS = 600

# ntfy's top priority, the only one said out loud at night. An alert with no
# priority of its own is ntfy's default, 3.
URGENT = 5
DEFAULT_PRIORITY = 3
# The priority of what's to be on the phone without a sound or a buzz.
SILENT = 2

# The tag on everything Nova sends.
OWN_TAG = "nova"

# How many recent alerts are kept, for "any notifications?" and "tell me more" - in
# ALERTS_FILE, so one nobody's heard yet is still there after a restart. A day's worth,
# for the daily article, which reads them with since().
KEPT = 100
# How many of the latest "any notifications?" reads out, as before more were kept.
SPOKEN_KEPT = 20
ALERTS_FILE = os.path.join(paths.DATA_DIR, "alerts.json")
# Beside it, in "alerts-since.json", the id of the last message heard, so listening after a
# restart carries on from there and an alert posted while the brain was off is still had. A
# file of its own, so a brain taken back to before it still reads the alerts kept.
SINCE_SUFFIX = "-since.json"

# What retopic changes as Nova runs, in the order it takes them - every ntfy setting
# the settings page uses straight away.
RETOPIC = ("phone", "reminders", "restarts", "quiet_from", "quiet_until")

# The longest an alert's headline may be when it's said out loud, in characters.
HEADLINE_CHARS = 120

# How long after an alert "tell me more" means more about it, in seconds.
TELL_MORE_WITHIN = 120


def _time_or(given: str, default: str) -> str:
    """A time of day, as "23:00" - or the default, if what's given isn't one."""
    return given if re.fullmatch(r"\d\d:\d\d", given or "") else default


@dataclass
class Alert:
    """One message from an alert topic."""
    topic: str
    title: str
    message: str
    priority: int = DEFAULT_PRIORITY
    heard: bool = False
    # When it was sent, in seconds; 0.0 for one kept before this was noted.
    at: float = 0.0

    @property
    def headline(self) -> str:
        """What's said when it arrives - its title, or else its first sentence."""
        text = self.title or re.split(r"(?<=[.!?])\s+", self.message, maxsplit=1)[0]
        if len(text) > HEADLINE_CHARS:
            text = text[:HEADLINE_CHARS].rsplit(" ", 1)[0] + "..."
        return text

    @property
    def details(self) -> str:
        """The whole of it, for "tell me more"."""
        parts = [part.rstrip(".") for part in (self.title, self.message) if part]
        return ". ".join(parts) + "." if parts else ""


class Ntfy:
    """The user's ntfy server: the alert topics listened to, and the topics sent to."""

    def __init__(self, url: str, token: str = "", alerts: Sequence[str] = (), phone: str = "",
                 reminders: str = "", restarts: str = "", quiet_from: str = "23:00",
                 quiet_until: str = "07:00", on_alert: Optional[Callable[[Alert], bool]] = None,
                 session=None, clock: Callable[[], float] = time.time,
                 now: Callable[[], datetime] = datetime.now, path: Optional[str] = None):
        """
        Args:
            url: The server, e.g. "https://ntfy.example.com".
            token: An access token for it, or nothing for a server anyone can use.
            alerts: Topics whose messages are said out loud as they arrive.
            phone: Where "send that to my phone" goes.
            reminders: Where a reminder nobody answered goes.
            restarts: Where Nova having to restart itself goes.
            quiet_from: When night starts, as "23:00".
            quiet_until: When it ends, as "07:00".
            on_alert: Says an alert out loud, and returns whether it was - it wasn't
                with no satellite there to say it. One which wasn't is kept for
                "any notifications?".
            session: What makes the requests - only replaced by the tests.
            clock: The time now, in seconds - only replaced by the tests.
            now: The date and time now - only replaced by the tests.
            path: Where the alerts kept are saved, or None for nowhere - from_config
                gives ALERTS_FILE. The place in the stream is kept beside it.
        """
        self.url = url.rstrip("/")
        self.alerts = [topic for topic in alerts if topic]
        self.phone, self.reminders, self.restarts = phone, reminders, restarts
        self.quiet_from, self.quiet_until = _time_or(quiet_from, "23:00"), _time_or(quiet_until, "07:00")
        self.on_alert = on_alert
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._session = session or requests.Session()
        self._clock = clock
        self._now = now

        self.path = path
        self._since_path = os.path.splitext(path)[0] + SINCE_SUFFIX if path else None
        self._lock = threading.Lock()
        self._kept: List[Alert] = self._load()
        self._last_said: Optional[Alert] = None
        self._said_at = 0.0
        # The last message heard, so listening again after a dropped connection - or a
        # restart, as it's kept - carries on from it rather than missing what came in meanwhile.
        self._last_id: Optional[str] = self._load_since()
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._response = None
        # Whether it's connected and listening right now - for the settings page.
        self.listening = False

    @classmethod
    def from_config(cls, config, token: Optional[str], on_alert: Optional[Callable[[Alert], bool]] = None):
        """
        The server ntfy.url in config.yaml names, or None if it doesn't name one.

        Args:
            config: Configs loaded from config.yaml.
            token: NTFY_TOKEN.
            on_alert: Says an alert out loud, and returns whether it was.
        """
        settings = config.section("ntfy")
        url = (settings.get("url") or "").strip()
        if not url:
            return None
        return cls(url, token or "", alerts=settings.get("alerts") or [], phone=settings.get("phone") or "",
                   reminders=settings.get("reminders") or "", restarts=settings.get("restarts") or "",
                   quiet_from=settings.get("quiet_from", "23:00"), quiet_until=settings.get("quiet_until", "07:00"),
                   on_alert=on_alert, path=ALERTS_FILE)

    def _load(self) -> List[Alert]:
        """The alerts kept before the last restart - none, if there's nowhere to keep them, or they can't be read."""
        if not self.path:
            return []
        try:
            kept = storage.load_json(self.path, default=[])
            return [Alert(**alert) for alert in kept][-KEPT:]
        except (OSError, ValueError, TypeError) as e:
            logger.error(f"Couldn't read the alerts kept, so starting without them: {e}")
            return []

    def _load_since(self) -> Optional[str]:
        """The id of the last message heard before the last restart - None if none was kept, or it can't be read."""
        if not self._since_path:
            return None
        try:
            since = storage.load_json(self._since_path, default={}).get("since")
        except (OSError, ValueError, AttributeError) as e:
            logger.error(f"Couldn't read where the alerts were listened to, so listening from now: {e}")
            return None
        return since if isinstance(since, str) and since else None

    def _save_since(self):
        """Keeps the place in the stream for the next start. One which can't be written is logged, and kept in memory."""
        if not self._since_path:
            return
        try:
            storage.save_json(self._since_path, {"since": self._last_id})
        except (OSError, TypeError) as e:
            logger.error(f"Couldn't save where the alerts were listened to: {e}")

    def _save(self):
        """Keeps the alerts for the next start. Called with the lock held."""
        if not self.path:
            return
        try:
            storage.save_json(self.path, [asdict(alert) for alert in self._kept])
        except (OSError, TypeError) as e:
            # They're still here until the brain restarts, just not after.
            logger.error(f"Couldn't save the alerts kept: {e}")

    # Sending

    def send(self, topic: str, message: str, title: str = "", priority: int = 0, click: str = "") -> bool:
        """
        Sends a message to one of the user's topics, tagged as Nova's - once: its callers
        wait on it, so it never waits to try again (send_soon does).

        Args:
            topic: e.g. the phone topic.
            message: What it says.
            title: A few words saying what it is.
            priority: ntfy's 1 to 5, or 0 for its default.
            click: An address the phone opens when the notification is tapped, or nothing for none.

        Returns:
            Whether the server took it.
        """
        if not topic:
            return False
        how, why = self._try_send(topic, message, title, priority, click)
        if how != SENT:
            logger.warning(f"Couldn't send to {self._named(topic)}: {why}")
        return how == SENT

    def _named(self, topic: str) -> str:
        """
        A topic as the log has it: by its setting, and never by its own name, which on a server anyone can use is
        all it takes to read what's sent to it.
        """
        with self._lock:
            names = {self.restarts: "the restarts topic", self.reminders: "the reminders topic",
                     self.phone: "the phone's topic"}
        return names.get(topic, "a topic")

    def alerts_topic(self, topic: str) -> str:
        """
        An alert's topic as the log has it: by its place in the settings, e.g. "alerts topic 2", as whoever knows its
        name can have Nova say what they send to it.
        """
        return f"alerts topic {self.alerts.index(topic) + 1}" if topic in self.alerts else "an alerts topic"

    def _try_send(self, topic: str, message: str, title: str, priority: int, click: str) -> Tuple[str, str]:
        """
        One try at sending, as send describes it, logging only what was sent.

        Returns:
            How it went - SENT, NO_ANSWER, SERVER_ERROR or REFUSED - and why, when it wasn't sent.
        """
        if not network.online():
            # Nothing went out, so trying again can't send it twice.
            return NO_ANSWER, "no network"
        body = {"topic": topic, "message": message, "tags": [OWN_TAG]}
        if title:
            body["title"] = title
        if priority:
            body["priority"] = priority
        if click:
            body["click"] = click
        try:
            response = self._session.post(self.url, json=body, headers=self._headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
        except (requests.ConnectionError, requests.Timeout) as e:
            # No answer came back: a reset connection, or none in time.
            return NO_ANSWER, str(e)
        except requests.HTTPError as e:
            status = getattr(e.response, "status_code", None) or getattr(response, "status_code", 0)
            return (SERVER_ERROR if status >= 500 else REFUSED), str(e)
        except requests.RequestException as e:
            return REFUSED, str(e)
        logger.info(f"Sent to {self._named(topic)}: '{title or message}'", extra=TRANSCRIPT)
        return SENT, ""

    def send_soon(self, topic: str, message: str, title: str = "", priority: int = 0, click: str = "",
                  waits: Optional[Sequence[float]] = None, failed: Optional[Callable[[], None]] = None):
        """
        Sends a message on a thread of its own, for something which mustn't wait on the
        server, trying again after a try with no answer or a server error.

        Args:
            topic, message, title, priority, click: As for send.
            waits: The seconds to wait before each try again, so (1, 3) tries three times in
                all; RETRY_WAITS if not given, and () for one try. A connection the server
                has dropped fails the first try ("Connection reset by peer", 21 November and
                15 December). A refusal (4xx) isn't tried again. A failure is logged once, at
                the end; a stop ends the waiting.
            failed: Called on that thread once it's known the message wasn't sent, so whoever counts
                on it - an approval waiting on the phone - stops waiting for an answer it can't
                bring. Not after a stop, which is the brain going, not the phone failing.
        """
        waits = RETRY_WAITS if waits is None else waits
        threading.Thread(target=self._send_trying,
                         args=(topic, message, title, priority, click, tuple(waits), failed),
                         name="ntfy-send", daemon=True).start()

    def send_trying(self, topic: str, message: str, title: str = "", priority: int = 0, click: str = "",
                    level: int = logging.WARNING) -> bool:
        """
        Sends a message as send_soon does, trying again as it does, and waits for it: for who is on a
        thread of its own already, and has to know. Returns whether the server took it.

        Args:
            topic, message, title, priority, click: As for send.
            level: The log's level for one which wasn't sent: lower for who sends the same again and again and
                has had it warned of already.
        """
        return self._send_trying(topic, message, title, priority, click, RETRY_WAITS, None, level)

    def _send_trying(self, topic: str, message: str, title: str, priority: int, click: str,
                     waits: Sequence[float], failed: Optional[Callable[[], None]] = None,
                     level: int = logging.WARNING) -> bool:
        """
        send, tried again after each wait in `waits` while no answer came back or the server erred,
        telling `failed` if it wasn't sent, and logging that at `level`. Returns whether it was.
        """
        if not topic:
            self._tell(failed, topic)
            return False
        tries, why = 0, ""
        for wait in (None,) + tuple(waits):
            if wait is not None:
                if self._stopping.wait(wait):
                    logger.log(level, f"Couldn't send to {self._named(topic)}: {why}; Nova stopped before trying again")
                    return False
                logger.debug(f"Trying to send to {self._named(topic)} again")
            how, why = self._try_send(topic, message, title, priority, click)
            tries += 1
            if how == SENT:
                return True
            if how not in (NO_ANSWER, SERVER_ERROR):
                break
        logger.log(level, f"Couldn't send to {self._named(topic)}: {why}"
                          + (f", after {tries} tries" if tries > 1 else ""))
        self._tell(failed, topic)
        return False

    def _tell(self, failed: Optional[Callable[[], None]], topic: str):
        """Tells whoever was waiting on a message that it wasn't sent, if anyone was."""
        if failed is None:
            return
        try:
            failed()
        except Exception as e:
            logger.error(f"Couldn't tell what was waiting on a message to {self._named(topic)} that it wasn't sent "
                         f"({type(e).__name__})")

    # Listening

    def start(self):
        """Starts listening to the alert topics, on a thread of its own."""
        if self.alerts and self._thread is None:
            self._thread = threading.Thread(target=self._listen, name="ntfy", daemon=True)
            self._thread.start()

    def stop(self):
        """Stops listening."""
        self._stopping.set()
        response = self._response
        if response is None:
            return
        # Closing the response itself would wait for the listening thread's read to
        # finish - up to 45 seconds, until the server's next keepalive - which kept
        # Nova from stopping in time. Shutting the connection underneath instead ends
        # that read at once.
        connection = getattr(getattr(response, "raw", None), "connection", None)
        sock = getattr(connection, "sock", None)
        if sock is None:
            response.close()
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def retopic(self, phone: str, reminders: str, restarts: str, quiet_from: str, quiet_until: str):
        """
        Changes where things are sent, and the night, as Nova runs - from the settings
        page. The alert topics it listens to don't change: they're a connection to the
        server, which waits for a restart.

        Args:
            phone: Where "send that to my phone" goes, or nothing.
            reminders: Where a reminder nobody answered goes, or nothing.
            restarts: Where Nova having to restart itself goes, or nothing.
            quiet_from: When night starts, as "23:00".
            quiet_until: When it ends, as "07:00".
        """
        with self._lock:
            self.phone, self.reminders, self.restarts = phone, reminders, restarts
            self.quiet_from, self.quiet_until = _time_or(quiet_from, "23:00"), _time_or(quiet_until, "07:00")

    def quiet(self) -> bool:
        """Whether it's night, when only the most urgent alerts are said out loud."""
        now = self._now().strftime("%H:%M")
        # Both ends at once, so a night changed meanwhile is never half the old one.
        with self._lock:
            quiet_from, quiet_until = self.quiet_from, self.quiet_until
        if quiet_from <= quiet_until:
            return quiet_from <= now < quiet_until
        return now >= quiet_from or now < quiet_until

    def _listen(self):
        """
        Listens to the alert topics until stopped, listening again whenever the
        connection drops - soon after one which worked, and less and less often while
        the server can't be reached at all.
        """
        wait = 1
        while not self._stopping.is_set():
            try:
                if not network.online():
                    raise requests.ConnectionError("no network")
                self._listen_once()
                wait = 1
            except Exception as e:
                # Closing the connection is how listening is stopped part way.
                if self._stopping.is_set():
                    return
                # Said once each time it's lost, rather than at every try - and never in the error's own words, as
                # the address in them is made of the topics' names.
                if wait == 1:
                    status = getattr(getattr(e, "response", None), "status_code", None)
                    why = f"it answered with {status}" if status else type(e).__name__
                    logger.warning(f"Lost the connection to ntfy ({why}), so trying again")
                wait = min(wait * 2, MOST_WAIT)
            self._stopping.wait(wait)

    def _listen_once(self):
        """One connection's worth of listening, until it drops or listening stops."""
        params = {"since": self._last_id} if self._last_id else {}
        with self._session.get(f"{self.url}/{','.join(self.alerts)}/json", params=params, headers=self._headers,
                               stream=True, timeout=(REQUEST_TIMEOUT, LISTEN_TIMEOUT)) as response:
            response.raise_for_status()
            self._response = response
            self.listening = True
            try:
                for line in response.iter_lines():
                    if self._stopping.is_set():
                        return
                    if line:
                        self._received(json.loads(line))
            finally:
                self.listening = False

    def _received(self, event: Dict):
        """
        One event from the server - said out loud if it's an alert which should be,
        kept either way.
        """
        if event.get("event") != "message":
            return
        if event.get("id") and event["id"] != self._last_id:
            self._last_id = event["id"]
            self._save_since()
        if OWN_TAG in (event.get("tags") or []):
            return
        alert = Alert(topic=event.get("topic", ""), title=(event.get("title") or "").strip(),
                      message=(event.get("message") or "").strip(),
                      priority=int(event.get("priority") or DEFAULT_PRIORITY),
                      at=float(event.get("time") or self._clock()))
        with self._lock:
            self._kept = (self._kept + [alert])[-KEPT:]
            self._save()

        if self._clock() - (event.get("time") or self._clock()) > STALE_SECONDS:
            logger.info(f"Kept, but not said - it came while ntfy couldn't be reached: '{alert.headline}'",
                        extra=TRANSCRIPT)
            return
        if alert.priority < URGENT and self.quiet():
            logger.info(f"Kept, but not said - it's night: '{alert.headline}'", extra=TRANSCRIPT)
            return
        logger.info(f"Alert: '{alert.headline}'", extra=TRANSCRIPT)
        said = False
        if self.on_alert:
            try:
                said = bool(self.on_alert(alert))
            except Exception as e:
                logger.error(f"Couldn't say the alert: {e}")
        # Only marked as heard once it's been said - with the default satellite away,
        # it's kept for "any notifications?" instead.
        if said:
            self._said(alert)
        else:
            logger.info(f"Kept, as it wasn't said: '{alert.headline}'",
                        extra=TRANSCRIPT)

    def _said(self, *alerts: Alert):
        with self._lock:
            for alert in alerts:
                alert.heard = True
            self._last_said = alerts[-1]
            self._said_at = self._clock()
            self._save()

    # Asked about

    @property
    def last_said(self) -> Optional[Alert]:
        """The last alert said out loud, or None for none since Nova started."""
        return self._last_said

    def just_said(self) -> bool:
        """Whether an alert was said out loud a moment ago - so "tell me more" is about it."""
        return self._last_said is not None and self._clock() - self._said_at < TELL_MORE_WITHIN

    def since(self, when: float) -> List[Alert]:
        """The alerts kept which came at or after `when`, oldest first, as copies."""
        with self._lock:
            return [replace(alert) for alert in self._kept if alert.at >= when]

    def tell_more(self) -> Dict:
        """
        The whole of the last alert said out loud.

        Returns:
            Dict with 'success' and the 'message' to say.
        """
        alert = self._last_said
        if alert is None:
            return {"success": True, "message": "There haven't been any notifications."}
        return {"success": True, "message": alert.details}

    def unheard(self) -> Dict:
        """
        The alerts which weren't said out loud when they came in, for "any notifications?".

        Returns:
            Dict with 'success' and the 'message' to say.
        """
        with self._lock:
            waiting = [alert for alert in self._kept[-SPOKEN_KEPT:] if not alert.heard]
        if not waiting:
            return {"success": True, "message": "No new notifications."}
        self._said(*waiting)
        if len(waiting) == 1:
            return {"success": True, "message": f"One notification. {waiting[0].details}"}
        headlines = "; ".join(alert.headline.rstrip(".") for alert in waiting)
        return {"success": True, "message": f"{len(waiting)} notifications: {headlines}."}
