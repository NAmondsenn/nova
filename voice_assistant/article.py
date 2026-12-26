"""
Article Module.

The daily article: kept for 14 days, written the first time he talks to Nova each day, its link sent
to the phone, and read when he says yes to "Do you want to hear your daily article?" or asks (decision 0053).

The set time (08:00 on weekdays, 10:00 at weekends, bank holidays going by their day of the week) is
"not before": talking to Nova earlier does nothing. Each minute a look, from ten minutes before it until
18:00 or two hours after it, whichever is later, gathers only the lab, quietly, and keeps it as today's
prepared lab. His first talk from the set time on starts the write: every other part fresh, the
prepared lab used whatever its age with the alerts which came since added; the notification goes, once,
and Nova asks him, once a day, if he wants to hear it (the offer is given back, to be made after his next
reply, if he wakes Nova over it before it's heard). Asking for it works at any time and with the switch off: written then if
there's none today, and said when ready.

What's been done, the day it was spoken and the day it was sent, is in the file with the articles,
and both are kept before anything is said or sent, so a restart neither says it twice nor sends two
notifications. Times are the brain's wall clock, as now() gives it.

The notification's words are made here, never by the model, so nothing from the lab reaches the lock
screen beyond a word that something needs a look. No article's words or part's facts are logged.
"""

import copy
import logging
import os
import re
import threading
from dataclasses import asdict
from datetime import date, datetime, time as dt_time, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from voice_assistant import paths, storage
from voice_assistant.article_parts import LAB_WAIT, NO_ALERTS, PART_ORDER, PART_WAIT, Part, Parts
from voice_assistant.article_writing import plain

logger = logging.getLogger(__name__)

ARTICLE_FILE = os.path.join(paths.DATA_DIR, "articles.json")
# Days kept; seconds before the set time the lab is prepared; seconds a lab part is good for; the hour
# after which the lab is no longer looked at ahead, bar WRITES_FOR.
KEEP_DAYS, EARLY, LAB_REUSE, LATEST_HOUR = 14, 600, 3600, 18
TITLE = "Your day"
GIVE_ME_A_MINUTE = "I'll put it together, give me a minute."
SENDING_SOON = "I'll put it together and send it to your phone."
AGAIN = "I'll write it again, give me a minute."
UP_TO_DATE = "I'll bring it up to date, give me a minute."
NOT_UP_TO_DATE = "I couldn't bring it up to date, so here's the earlier one."
ON_ITS_WAY = "It's on its way."
TELL_ME_MORE = "Say tell me more for the rest."
SENT = "I've sent it to your phone."
NO_PHONE = "There's no phone topic set for ntfy, so I can't send it."
NOT_SENT = "I couldn't send it to your phone just now."
READY = "Your article for {weekday} is ready."
NEEDS_A_LOOK = " Something in the lab needs a look."

# What a time is read as when the setting is missing or isn't one: config.yaml's defaults.
WEEKDAY_TIME, WEEKEND_TIME = "08:00", "10:00"
# Seconds after the set time the lab may still be looked at ahead (the later of this and 18:00 is the cut-off).
WRITES_FOR = 2 * 3600
# Seconds between looks; each is at the start of a minute, so none is stepped over.
LOOK_EVERY = 60
# Since when the first article counts, with none before it.
FIRST_SINCE = 24 * 3600
# Seconds after it was written that an article asked to be said is written again first, so a shift, a leaving time
# or a kick-off that has passed meanwhile isn't said as coming: heard at 15:07, the one of 12:00 gave a 12:30 kick-off.
STALE_AFTER = 30 * 60

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _time(value, default: str) -> str:
    """A time of day as the settings hold it, "08:00", or the default if it isn't one."""
    return value if isinstance(value, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value) else default


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _day(value) -> Optional[date]:
    """An ISO day, or None if it isn't one."""
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _readable(article) -> bool:
    return (isinstance(article, dict) and _day(article.get("day")) is not None
            and isinstance(article.get("spoken"), str) and isinstance(article.get("sections"), list))


def _lab_part(found, keep_failed: bool = False) -> Optional[Part]:
    """
    The lab part kept with an article, for using again, or None if it isn't one or couldn't be had (with
    keep_failed, one which couldn't be had is kept as it is, its line too).
    """
    if not isinstance(found, dict) or found.get("key") != "lab" or (found.get("failed") and not keep_failed):
        return None
    facts, jobs = found.get("facts"), found.get("jobs")
    if not isinstance(facts, list) or not all(isinstance(fact, str) for fact in facts):
        return None
    jobs = [job for job in jobs if isinstance(job, str)] if isinstance(jobs, list) else []
    failed = found.get("failed") if isinstance(found.get("failed"), str) else ""
    return Part("lab", list(facts), failed=failed, quoted=found.get("quoted") is True, jobs=jobs,
                needs_look=found.get("needs_look") is True)


class ArticleStore:
    """
    The articles of the last KEEP_DAYS days, newest first, with the day the spoken version was said and
    the day the notification went: one JSON file in Nova's data folder, readable by Nova only. A save
    which fails is logged and held here until a restart, so a minute's look can't send it again.
    """

    def __init__(self, path: str, today: Callable[[], date] = date.today):
        """
        Args:
            path: The file.
            today: Gives today, only replaced by the tests: articles older than KEEP_DAYS are dropped when
                the file is read, so they go even with the daily article off.
        """
        self.path = path
        self._lock = threading.RLock()
        self._articles, self._spoken_on, self._sent_on, self._prepared = self._load()
        oldest = today() - timedelta(days=KEEP_DAYS)
        recent = [entry for entry in self._articles if date.fromisoformat(entry["day"]) > oldest]
        if len(recent) < len(self._articles):
            self._articles = recent
            self._save()

    def _load(self) -> Tuple[List[Dict], Optional[str], Optional[str], Optional[Dict]]:
        try:
            found = storage.load_json(self.path, {})
            if not isinstance(found, dict):
                raise ValueError("not an object")
        except (OSError, ValueError):
            # Kept aside, so the next save can't write over what it held; Nova starts without them.
            kept = storage.keep_aside(self.path)
            logger.error("The articles file couldn't be read, so starting without it"
                         + (f"; it is kept as {kept}" if kept else ""))
            return [], None, None, None
        articles: Dict[str, Dict] = {}
        for entry in (found.get("articles") if isinstance(found.get("articles"), list) else []):
            if _readable(entry):
                articles.setdefault(entry["day"], entry)
        newest_first = sorted(articles.values(), key=lambda entry: entry["day"], reverse=True)

        def kept_day(name: str) -> Optional[str]:
            return found.get(name) if _day(found.get(name)) else None

        prepared = found.get("prepared")
        if not (isinstance(prepared, dict) and _day(prepared.get("day")) and isinstance(prepared.get("lab"), dict)
                and _number(prepared.get("lab_at"))):
            prepared = None
        return newest_first, kept_day("spoken_on"), kept_day("sent_on"), prepared

    def _save(self) -> None:
        try:
            storage.save_json(self.path, {"articles": self._articles, "spoken_on": self._spoken_on,
                                          "sent_on": self._sent_on, "prepared": self._prepared})
        except (OSError, TypeError) as error:
            logger.warning(f"Couldn't save the articles file ({type(error).__name__}), so what's kept holds "
                           f"until Nova restarts")

    def for_day(self, day: date) -> Optional[Dict]:
        with self._lock:
            found = next((entry for entry in self._articles if entry["day"] == day.isoformat()), None)
            return copy.deepcopy(found)

    def latest(self) -> Optional[Dict]:
        with self._lock:
            return copy.deepcopy(self._articles[0]) if self._articles else None

    def keep(self, article: Dict) -> None:
        """Keeps an article in place of its day's, and drops those older than KEEP_DAYS before the newest."""
        with self._lock:
            articles = [entry for entry in self._articles if entry["day"] != article["day"]]
            articles.append(copy.deepcopy(article))
            articles.sort(key=lambda entry: entry["day"], reverse=True)
            oldest = date.fromisoformat(articles[0]["day"]) - timedelta(days=KEEP_DAYS)
            self._articles = [entry for entry in articles if date.fromisoformat(entry["day"]) > oldest]
            self._save()

    def all(self) -> List[Dict]:
        """Every article kept, newest first."""
        with self._lock:
            return copy.deepcopy(self._articles)

    @property
    def spoken_on(self) -> Optional[str]:
        with self._lock:
            return self._spoken_on

    @spoken_on.setter
    def spoken_on(self, day: Optional[str]) -> None:
        with self._lock:
            self._spoken_on = day
            self._save()

    @property
    def prepared(self) -> Optional[Dict]:
        """The lab gathered ahead for a day's article: {"day", "lab", "lab_at"}, or None."""
        with self._lock:
            return copy.deepcopy(self._prepared)

    @prepared.setter
    def prepared(self, prepared: Optional[Dict]) -> None:
        with self._lock:
            self._prepared = copy.deepcopy(prepared)
            self._save()

    @property
    def sent_on(self) -> Optional[str]:
        with self._lock:
            return self._sent_on

    @sent_on.setter
    def sent_on(self, day: Optional[str]) -> None:
        with self._lock:
            self._sent_on = day
            self._save()


class Article:
    """Writes, keeps, sends and says the daily article: see the module's docstring."""

    def __init__(self, settings: Callable[[], Dict], parts: Parts,
                 write: Callable[[List[Part], date], Optional[Dict]], store: ArticleStore,
                 send: Callable[[str, str, str, str], bool], phone: Callable[[], str], link: Callable[[], str],
                 announce: Callable[[Optional[str], str], bool], version: Callable[[], str],
                 now: Callable[[], datetime] = datetime.now):
        """
        Args:
            settings: Gives the article section of the settings as they are now: enabled, weekday_time,
                weekend_time, spoken and a switch for each part.
            parts: Gathers the parts.
            write: Writes the article from the parts and today, or gives None when it couldn't, and the
                plain version is used.
            store: Where the articles are kept. Public, for the page.
            send: Sends a notification: (topic, message, title, click), True if it went.
            phone: Gives ntfy's phone topic, or "" when there's none.
            link: Gives the page's address, or "" when it isn't known.
            announce: Says text on a satellite (None for the default), True if it was said.
            version: Gives Nova's version, so the next article can say she was updated.
            now: Gives the time, only replaced by the tests.
        """
        self._settings = settings
        self._parts = parts
        self._write_it = write
        self.store = store
        self._send = send
        self._phone = phone
        self._link = link
        self._announce = announce
        self._version = version
        self._now = now
        # Guards the write under way, who waits on it, and the spoken and sent days' check-and-set.
        self._lock = threading.Lock()
        self._writing = False
        # What to do when the write under way is done: ("say", satellite), ("send", None) or ("first", None), which only sends the notification.
        self._then: List[Tuple[str, Optional[str]]] = []
        self._writer: Optional[threading.Thread] = None
        # Whether the write under way keeps today's lab whatever its age: one for a later read (see STALE_AFTER).
        self._keep_lab = False
        # The lab look under way (one helper job at a time), and the day a write at his first talk failed,
        # so each reply doesn't start another.
        self._sender: Optional[threading.Thread] = None
        self._preparing = False
        self._preparer: Optional[threading.Thread] = None
        self._gave_up_on: Optional[str] = None
        # The spoken day as it was before take_offer last marked it, for give_back_spoken; None once given back
        # or heard.
        self._before_take: Optional[Tuple[Optional[str]]] = None
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # When

    def set_time(self, day: date) -> dt_time:
        """The time before which the article isn't written: the weekday time, or the weekend time on Saturday and Sunday."""
        settings = self._settings() or {}
        weekend = day.weekday() >= 5
        text = _time(settings.get("weekend_time" if weekend else "weekday_time"),
                     WEEKEND_TIME if weekend else WEEKDAY_TIME)
        hour, minute = text.split(":")
        return dt_time(int(hour), int(minute))

    def _due(self, now: datetime) -> datetime:
        # In now's own zone, so an aware now is compared on its own wall clock.
        return datetime.combine(now.date(), self.set_time(now.date()), tzinfo=now.tzinfo)

    def _enabled(self) -> bool:
        return (self._settings() or {}).get("enabled") is True

    def _window(self, now: datetime) -> bool:
        """Whether the lab may be looked at ahead: from ten minutes before the set time to the cut-off."""
        due = self._due(now)
        # For a brain which was down: until 18:00 or two hours after the set time, whichever is later.
        until = max(datetime.combine(now.date(), dt_time(LATEST_HOUR), tzinfo=now.tzinfo),
                    due + timedelta(seconds=WRITES_FOR))
        return due - timedelta(seconds=EARLY) <= now < until

    def look(self) -> None:
        """One look: from ten minutes before the set time, gathers the lab alone, once, for the first talk."""
        if not self._enabled():
            return
        now = self._now()
        if (self._settings() or {}).get("lab", True) is False or self.store.for_day(now.date()) is not None:
            return
        if not self._window(now):
            return
        prepared = self.store.prepared
        if prepared is not None and prepared["day"] == now.date().isoformat():
            return
        with self._lock:
            # Not beside a write which gathers the lab live: one helper job at a time.
            if self._preparing or self._writing:
                return
            self._preparing = True
            self._preparer = threading.Thread(target=self._prepare_lab, daemon=True, name="article-lab")
            self._preparer.start()

    def _prepare_lab(self) -> None:
        """Gathers the lab part alone and keeps it as today's, with when, for the write at his first talk."""
        try:
            now = self._now()
            since, last_version = self._since(now, self.store.all())
            parts = self._parts.gather(["lab"], since, last_version)
            lab = next((part for part in parts if part.key == "lab"), None)
            if lab is None or self._stopping.is_set():
                return
            self.store.prepared = {"day": now.date().isoformat(), "lab": asdict(lab), "lab_at": now.timestamp()}
            logger.info("The lab was looked at ahead for the daily article")
        except Exception as error:
            logger.warning(f"The lab couldn't be looked at ahead for the daily article: {type(error).__name__}")
        finally:
            with self._lock:
                self._preparing = False

    def start(self) -> None:
        """Starts the daemon thread, which looks at once and then at the start of each minute."""
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="article")
        self._thread.start()

    def stop(self) -> None:
        """Stops the thread, waiting briefly for a look under way. A write under way is not kept, so it's written again at his next first talk or when he asks."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                self.look()
            except Exception as error:
                logger.warning(f"Looking at whether the daily article is due failed ({type(error).__name__}), "
                               f"will look again")
            now = self._now()
            self._stopping.wait(LOOK_EVERY - (now.second + now.microsecond / 1_000_000))

    # Writing

    def _start_write(self, then: Optional[Tuple[str, Optional[str]]] = None, only_if_idle: bool = False,
                     unmark: bool = False, keep_lab: bool = False) -> bool:
        """
        Starts a write on its own thread, unless one is under way; then is done when it's written either way
        (with only_if_idle, only if this starts it). With unmark, today's spoken mark is cleared in the same step.
        With keep_lab, a write this starts uses today's lab whatever its age, with the alerts since: a later read
        waits on no helper job.
        """
        with self._lock:
            if unmark and self.store.spoken_on == self._now().date().isoformat():
                # Said when written, which marks it then: a restart before that leaves him asked again.
                self.store.spoken_on = None
            if only_if_idle and self._writing:
                return False
            if then is not None:
                self._then.append(then)
            if self._writing:
                return False
            self._writing = True
            self._keep_lab = keep_lab
            self._writer = threading.Thread(target=self._write_then_tell, daemon=True, name="article-write")
            self._writer.start()
            return True

    def _write_then_tell(self) -> None:
        article = None
        try:
            article = self._write()
        except Exception as error:
            logger.warning(f"The daily article couldn't be written: {type(error).__name__}")
        # Taken with the write marked done, so an ask which comes meanwhile either waits on this one or
        # finds today's written.
        with self._lock:
            then, self._then = self._then, []
            self._writing = False
            if article is not None and any(kind == "say" for kind, _ in then):
                # Said where he asked for it, so no question meanwhile (the notification's post is slow).
                self._before_take = None
                self.store.spoken_on = article["day"]
        if article is None and not self._stopping.is_set() and any(kind == "say" for kind, _ in then):
            earlier = self.store.for_day(self._now().date())
            if earlier is not None:
                # Written again for a later read, and failed: the one written before, rather than nothing.
                logger.warning("So the article written before is said instead")
                self._tell(earlier, [entry for entry in then if entry[0] == "say"], opening=NOT_UP_TO_DATE)
                return
        if article is None:
            if any(kind == "first" for kind, _ in then) and not self._stopping.is_set():
                # Not started again by every reply: asking for it, or tomorrow, tries again.
                self._gave_up_on = self._now().date().isoformat()
            if then:
                logger.warning("So nothing was said or sent to those who asked for it")
            return
        self._tell(article, then)
        self._send_due()

    def _write(self) -> Optional[Dict]:
        """
        Gathers the parts and writes today's article, kept before anything is said or sent. None, with
        nothing kept, if Nova was stopped meanwhile: the parts may be cut short, so it is written again at his next
        first talk or ask.
        """
        now = self._now()
        today = now.date()
        settings = self._settings() or {}
        keys = [key for key in PART_ORDER if settings.get(key, True) is not False]
        # One helper job: a lab look under way is waited for, not asked again beside it.
        preparer = self._preparer
        if preparer is not None and preparer.is_alive():
            preparer.join(LAB_WAIT + PART_WAIT + 10)
        articles = self.store.all()
        latest = articles[0] if articles else None
        since, last_version = self._since(now, articles)
        reuse, lab_at = None, now.timestamp()
        with self._lock:
            keep_lab = self._keep_lab
        todays = latest is not None and latest["day"] == today.isoformat()
        prepared = self.store.prepared
        if (latest is None or latest["day"] != today.isoformat()) and prepared is not None \
                and prepared["day"] == today.isoformat():
            # Gathered ahead: used whatever its age, with the alerts which came in since added.
            # One which couldn't be had is used as it is, line and all: no second helper job to hold his reply's article.
            reuse = _lab_part(prepared["lab"], keep_failed=True)
            if reuse is not None:
                reuse = self._with_later_alerts(reuse, prepared["lab_at"])
        else:
            # By when the lab was gathered, not when it was last written in, so reuse can't carry it past the hour.
            gathered = latest.get("lab_at") if latest else None
            if _number(gathered) and keep_lab and todays:
                # A later read: today's lab as it was, failed line and all, with the alerts since, and no helper job.
                reuse = _lab_part(latest.get("lab"), keep_failed=True)
                if reuse is not None:
                    reuse, lab_at = self._with_later_alerts(reuse, gathered), gathered
            elif _number(gathered) and 0 <= now.timestamp() - gathered < LAB_REUSE:
                # No second helper job for a quick re-ask; a lab part which couldn't be had is asked again.
                reuse = _lab_part(latest.get("lab"))
                if reuse is not None:
                    lab_at = gathered
        parts = self._parts.gather(keys, since, last_version, reuse_lab=reuse)
        try:
            written = self._write_it(parts, today)
        except Exception as error:
            logger.warning(f"Writing the daily article failed: {type(error).__name__}")
            written = None
        if not isinstance(written, dict) or not isinstance(written.get("spoken"), str) \
                or not isinstance(written.get("sections"), list):
            written = plain(parts, today)
        lab = next((part for part in parts if part.key == "lab"), None)
        try:
            version = str(self._version() or "")
        except Exception:
            version = ""
        article = {"day": today.isoformat(), "written_at": now.timestamp(), "version": version,
                   "spoken": written["spoken"], "sections": written["sections"], "plain": written.get("plain") is True,
                   "lab": asdict(lab) if lab else None, "lab_at": lab_at if lab else None}
        if self._stopping.is_set():
            logger.info("The daily article wasn't kept: Nova is stopping")
            return None
        self.store.keep(article)
        logger.info(f"The daily article for {today.strftime('%A')} was written"
                    + (" from the facts alone" if article["plain"] else ""))
        return article

    @staticmethod
    def _since(now: datetime, articles: List[Dict]) -> Tuple[float, str]:
        """Since when the lab and the news count, and the version last written: from the last day's article."""
        today = now.date().isoformat()
        # The last day's article, not today's: written again, it counts from the same point as the first.
        before = next((entry for entry in articles if entry["day"] < today), None)
        since = before["written_at"] if before and _number(before.get("written_at")) \
            else now.timestamp() - FIRST_SINCE
        last_version = before.get("version") if before and isinstance(before.get("version"), str) else ""
        return since, last_version

    def _with_later_alerts(self, lab: Part, lab_at: float) -> Part:
        """A prepared lab part with the headlines of alerts which came in since it was gathered, if any."""
        try:
            later = self._parts.alerts_since(lab_at)
        except Exception as error:
            logger.warning(f"The alerts since the lab was looked at couldn't be had: {type(error).__name__}")
            return lab
        # Once each, as a lab kept with them is given the alerts since it was gathered again when written again.
        later = [fact for fact in later if fact not in lab.facts]
        if not later:
            return lab
        facts = [fact for fact in lab.facts if fact != NO_ALERTS] + list(later)
        return Part("lab", facts, failed=lab.failed, quoted=True, jobs=list(lab.jobs), needs_look=True)

    def _tell(self, article: Dict, then: List[Tuple[str, Optional[str]]], opening: str = "") -> None:
        """
        Says the article at each satellite which asked, after opening if any, and sends it to the phone if asked or
        one couldn't say it.
        At his first talk only its notification goes (he is asked if he wants to hear it, see first_talk), and one
        not said where he asked for it isn't sent to the phone as well.
        """
        has_first = any(kind == "first" for kind, _ in then)
        asked_to_send = any(kind == "send" for kind, _ in then)
        if has_first and not asked_to_send:
            # The notification before the saying, so a wait for a gap to say it, or a restart, can't hold or lose it;
            # not when he asked for it sent, which sends it.
            self._send_due()
        satellites = list(dict.fromkeys(satellite for kind, satellite in then if kind == "say"))
        to_phone = any(kind == "send" for kind, _ in then)
        if satellites:
            self._mark_spoken(article["day"])
        for satellite in satellites:
            try:
                said = self._announce(satellite, f"{opening} {self._spoken(article)}".strip())
            except Exception as error:
                logger.warning(f"Saying the daily article failed: {type(error).__name__}")
                said = False
            if not said:
                notified = has_first or self.store.sent_on == self._now().date().isoformat()
                settings = self._settings() or {}
                if notified and settings.get("enabled") is True and settings.get("spoken", True) is not False:
                    # His notification has gone, so none again: he's offered it after his next reply instead.
                    self._give_back_day(article["day"])
                else:
                    # Not the first talk's: the article goes to the phone as before.
                    to_phone = to_phone or not has_first
        if to_phone:
            self._phone_now(article)

    # Sending

    def notification(self, article: Dict) -> Tuple[str, str]:
        """The notification's title and message, made here: nothing from the lab but that it needs a look."""
        message = READY.format(weekday=date.fromisoformat(article["day"]).strftime("%A"))
        lab = article.get("lab")
        if isinstance(lab, dict) and lab.get("needs_look") is True:
            message += NEEDS_A_LOOK
        return TITLE, message

    def _topic(self) -> str:
        topic = self._phone()
        return topic.strip() if isinstance(topic, str) else ""

    def _send_due(self) -> None:
        """Sends today's notification once a day, at or after the set time, with the switch on and a phone topic."""
        if not self._enabled():
            return
        now = self._now()
        today = now.date().isoformat()
        article = self.store.for_day(now.date())
        topic = self._topic()
        if article is None or now < self._due(now) or not topic:
            return
        # Kept before it's sent, so a restart, or the write's thread and the look at once, can't send two.
        with self._lock:
            if self.store.sent_on == today:
                return
            self.store.sent_on = today
        self._deliver(article, topic)

    def _phone_now(self, article: Dict) -> str:
        """Sends an article to the phone as asked, noting it so his first talk sends no second."""
        topic = self._topic()
        if not topic:
            logger.info("The daily article wasn't sent: there's no phone topic")
            return NO_PHONE
        with self._lock:
            self.store.sent_on = article["day"]
        return SENT if self._deliver(article, topic) else NOT_SENT

    def _deliver(self, article: Dict, topic: str) -> bool:
        """Sends the notification, True if it went; one which didn't is logged, without its words."""
        title, message = self.notification(article)
        link = self._link()
        link = link.strip().rstrip("/") if isinstance(link, str) else ""
        # Not tried again if it fails: a notification every minute while ntfy is down would be worse than none.
        try:
            sent = self._send(topic, message, title, f"{link}/article" if link else "")
        except Exception as error:
            logger.warning(f"The daily article's notification couldn't be sent: {type(error).__name__}")
            return False
        if not sent:
            logger.warning("The daily article's notification couldn't be sent")
            return False
        logger.info("The daily article's notification was sent")
        return True

    def send_to_phone(self) -> str:
        """
        Sends today's to the phone: SENT, NOT_SENT if it didn't go, or NO_PHONE with no topic. With none
        written today it's written first and sent when ready: SENDING_SOON, or ON_ITS_WAY if a write is
        already under way.
        """
        if not self._topic():
            return NO_PHONE
        article = self.today()
        if article is None:
            return SENDING_SOON if self._start_write(("send", None)) else ON_ITS_WAY
        return self._phone_now(article)

    # Asking and saying

    def today(self) -> Optional[Dict]:
        return self.store.for_day(self._now().date())

    def _stale(self, article: Dict) -> bool:
        """Whether an article was written over STALE_AFTER ago, so what it says may have passed."""
        written = article.get("written_at")
        return _number(written) and self._now().timestamp() - written > STALE_AFTER

    @staticmethod
    def _spoken(article: Dict) -> str:
        return f"{article['spoken']} {TELL_ME_MORE}"

    def _mark_spoken(self, day: str) -> None:
        with self._lock:
            # Said as asked for, so one taken meanwhile is heard after all.
            self._before_take = None
            if self.store.spoken_on != day:
                self.store.spoken_on = day

    def ask(self, satellite: Optional[str], then: str) -> str:
        """
        Asked for at a satellite: "say" says today's, "send" sends it to the phone, "again" writes it afresh.
        One not written yet is written now, and said at the satellite when ready.
        """
        if then not in ("say", "send", "again"):
            raise ValueError(f"Not a way to ask for the article: {then}")
        if then == "send":
            return self.send_to_phone()
        if then == "say":
            article = self.today()
            if article is not None and not self._stale(article):
                # Marked spoken, so it isn't added after his next reply too.
                self._mark_spoken(article["day"])
                return self._spoken(article)
            if article is not None:
                # Written a while ago: written again first, and said when ready.
                return UP_TO_DATE if self._start_write(("say", satellite), unmark=True, keep_lab=True) else ON_ITS_WAY
        if not self._start_write(("say", satellite), unmark=True):
            return ON_ITS_WAY
        return AGAIN if then == "again" else GIVE_ME_A_MINUTE

    def take_offer(self) -> bool:
        """
        Whether to ask him if he wants to hear today's article, once a day, after his first reply: False if it's off,
        said, asked, or the set time hasn't come. Marked as asked, so give_back_spoken can undo it.
        """
        settings = self._settings() or {}
        if settings.get("enabled") is not True or settings.get("spoken", True) is False:
            return False
        now = self._now()
        # Not offered before the set time, even if it was written sooner by asking.
        if now < self._due(now):
            return False
        day = now.date().isoformat()
        with self._lock:
            # Not while one he asked for by voice is being written: it's said where he asked.
            if self.store.spoken_on == day or any(kind == "say" for kind, _ in self._then):
                return False
            self._before_take = (self.store.spoken_on,)
            self.store.spoken_on = day
        return True

    def first_talk(self, satellite: Optional[str], ask: bool = True) -> bool:
        """
        What the session does after his reply at a satellite. Starts the write from the set time to midnight with
        none written or being written (its notification goes when it's written). Then returns whether to ask him if
        he wants to hear it (see take_offer): once a day, written or not, but not when he asked for it himself or
        the write failed.

        Args:
            satellite: Where he talked; kept for the callers, and unused.
            ask: False when nothing is listening for an answer, so only the write is started and he's asked after
                his next reply.

        Returns:
            True to ask him now.
        """
        settings = self._settings() or {}
        if settings.get("enabled") is not True:
            return False
        now = self._now()
        if self.store.for_day(now.date()) is not None:
            # Written before he talked (he asked for it): the notification goes at his first talk too.
            # On its own thread, so the ntfy post can't hold his reply; only while it hasn't gone today.
            if self.store.sent_on != now.date().isoformat():
                self._sender = threading.Thread(target=self._send_due, daemon=True, name="article-send")
                self._sender.start()
            return ask and self.take_offer()
        if now < self._due(now) or self._gave_up_on == now.date().isoformat():
            return False
        self._start_write(("first", None), only_if_idle=True)
        return ask and self.take_offer()

    def _give_back_day(self, day: str) -> None:
        """Lets the day's article be offered again, as what was said of it never reached him."""
        with self._lock:
            if self.store.spoken_on == day:
                self.store.spoken_on = None

    def give_back_spoken(self) -> None:
        """
        Gives back the offer take_offer last made (or an article said, which wasn't heard) - he woke Nova again before
        any of it was heard - so it's made after his next reply instead. Kept, so a restart has it back too.
        """
        with self._lock:
            if self._before_take is None:
                return
            before, self._before_take = self._before_take[0], None
            self.store.spoken_on = before

    def rest(self) -> str:
        """
        Every section's said, in order: what "tell me more" reads. Today's only, so never yesterday's, and not one
        the spoken version said word for word (the football is put there), as it was just heard.
        """
        article = self.today()
        if article is None:
            return ""
        spoken = article.get("spoken") if isinstance(article.get("spoken"), str) else ""
        return " ".join(section["said"].strip() for section in article["sections"]
                        if isinstance(section, dict) and isinstance(section.get("said"), str)
                        and section["said"].strip() and section["said"].strip() not in spoken)
