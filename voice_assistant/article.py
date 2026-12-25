"""
Article Module.

The daily article: kept for 14 days, written each morning and its link sent to the phone, said on
asking, and its spoken version added once a day after his first reply (decision 0053).

Each minute a look sees whether it's due. With the morning switch on, it's written from ten minutes
before the set time (08:00 on weekdays, 10:00 at weekends, bank holidays going by their day of the
week), so it lands on time, and as late as 18:00 or two hours after the set time, whichever is later,
for a brain which was down; one not written by then waits for tomorrow. At or after the set time the
notification goes, once. Asking for it works with the switch off: written then if there's none today,
and said when ready.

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
from voice_assistant.article_parts import PART_ORDER, Part, Parts
from voice_assistant.article_writing import plain

logger = logging.getLogger(__name__)

ARTICLE_FILE = os.path.join(paths.DATA_DIR, "articles.json")
# Days kept; seconds before the set time it's written; seconds a lab part is good for; the hour after
# which a late article is no longer written, bar WRITES_FOR.
KEEP_DAYS, EARLY, LAB_REUSE, LATEST_HOUR = 14, 600, 3600, 18
TITLE = "Your day"
GIVE_ME_A_MINUTE = "I'll put it together, give me a minute."
SENDING_SOON = "I'll put it together and send it to your phone."
AGAIN = "I'll write it again, give me a minute."
ON_ITS_WAY = "It's on its way."
TELL_ME_MORE = "Say tell me more for the rest."
SENT = "I've sent it to your phone."
NO_PHONE = "There's no phone topic set for ntfy, so I can't send it."
NOT_SENT = "I couldn't send it to your phone just now."
READY = "Your article for {weekday} is ready."
NEEDS_A_LOOK = " Something in the lab needs a look."

# What a time is read as when the setting is missing or isn't one: config.yaml's defaults.
WEEKDAY_TIME, WEEKEND_TIME = "08:00", "10:00"
# Seconds after the set time a late article may still be written (the later of this and 18:00 is the cut-off).
WRITES_FOR = 2 * 3600
# Seconds between looks; each is at the start of a minute, so none is stepped over.
LOOK_EVERY = 60
# Since when the first article counts, with none before it.
FIRST_SINCE = 24 * 3600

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


def _lab_part(found) -> Optional[Part]:
    """The lab part kept with an article, for using again, or None if it isn't one or couldn't be had."""
    if not isinstance(found, dict) or found.get("key") != "lab" or found.get("failed"):
        return None
    facts, jobs = found.get("facts"), found.get("jobs")
    if not isinstance(facts, list) or not all(isinstance(fact, str) for fact in facts):
        return None
    jobs = [job for job in jobs if isinstance(job, str)] if isinstance(jobs, list) else []
    return Part("lab", list(facts), quoted=found.get("quoted") is True, jobs=jobs,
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
                the file is read, so they go even with the morning article off.
        """
        self.path = path
        self._lock = threading.RLock()
        self._articles, self._spoken_on, self._sent_on = self._load()
        oldest = today() - timedelta(days=KEEP_DAYS)
        recent = [entry for entry in self._articles if date.fromisoformat(entry["day"]) > oldest]
        if len(recent) < len(self._articles):
            self._articles = recent
            self._save()

    def _load(self) -> Tuple[List[Dict], Optional[str], Optional[str]]:
        try:
            found = storage.load_json(self.path, {})
            if not isinstance(found, dict):
                raise ValueError("not an object")
        except (OSError, ValueError):
            # Kept aside, so the next save can't write over what it held; Nova starts without them.
            kept = storage.keep_aside(self.path)
            logger.error("The articles file couldn't be read, so starting without it"
                         + (f"; it is kept as {kept}" if kept else ""))
            return [], None, None
        articles: Dict[str, Dict] = {}
        for entry in (found.get("articles") if isinstance(found.get("articles"), list) else []):
            if _readable(entry):
                articles.setdefault(entry["day"], entry)
        newest_first = sorted(articles.values(), key=lambda entry: entry["day"], reverse=True)

        def kept_day(name: str) -> Optional[str]:
            return found.get(name) if _day(found.get(name)) else None

        return newest_first, kept_day("spoken_on"), kept_day("sent_on")

    def _save(self) -> None:
        try:
            storage.save_json(self.path, {"articles": self._articles, "spoken_on": self._spoken_on,
                                          "sent_on": self._sent_on})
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
        # What to do when the write under way is done: ("say", satellite) or ("send", None).
        self._then: List[Tuple[str, Optional[str]]] = []
        self._writer: Optional[threading.Thread] = None
        # The spoken day as it was before take_spoken last took it, for give_back_spoken; None once given back
        # or heard.
        self._before_take: Optional[Tuple[Optional[str]]] = None
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # When

    def set_time(self, day: date) -> dt_time:
        """The time the day's article lands: the weekday time, or the weekend time on Saturday and Sunday."""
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

    def look(self) -> None:
        """One look: writes today's from ten minutes before the set time, then sends it at the set time."""
        if not self._enabled():
            return
        now = self._now()
        if self.store.for_day(now.date()) is None:
            due = self._due(now)
            # For a brain which was down: until 18:00 or two hours after the set time, whichever is later.
            until = max(datetime.combine(now.date(), dt_time(LATEST_HOUR), tzinfo=now.tzinfo),
                        due + timedelta(seconds=WRITES_FOR))
            if due - timedelta(seconds=EARLY) <= now < until:
                self._start_write()
            return
        self._send_due()

    def start(self) -> None:
        """Starts the daemon thread, which looks at once and then at the start of each minute."""
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="article")
        self._thread.start()

    def stop(self) -> None:
        """Stops the thread, waiting briefly for a look under way. A write under way is not kept, so the next start writes today's afresh."""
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

    def _start_write(self, then: Optional[Tuple[str, Optional[str]]] = None) -> bool:
        """Starts a write on its own thread, unless one is under way; then is done when it's written either way."""
        with self._lock:
            if then is not None:
                self._then.append(then)
            if self._writing:
                return False
            self._writing = True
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
        if article is None:
            if then:
                logger.warning("So nothing was said or sent to those who asked for it")
            return
        self._tell(article, then)
        self._send_due()

    def _write(self) -> Optional[Dict]:
        """
        Gathers the parts and writes today's article, kept before anything is said or sent. None, with
        nothing kept, if Nova was stopped meanwhile: the parts may be cut short, so the next start writes it afresh.
        """
        now = self._now()
        today = now.date()
        settings = self._settings() or {}
        keys = [key for key in PART_ORDER if settings.get(key, True) is not False]
        articles = self.store.all()
        latest = articles[0] if articles else None
        # The last day's article, not today's: written again, it counts from the same point as the first.
        before = next((entry for entry in articles if entry["day"] < today.isoformat()), None)
        since = before["written_at"] if before and _number(before.get("written_at")) \
            else now.timestamp() - FIRST_SINCE
        last_version = before.get("version") if before and isinstance(before.get("version"), str) else ""
        reuse, lab_at = None, now.timestamp()
        # By when the lab was gathered, not when it was last written in, so reuse can't carry it past the hour.
        gathered = latest.get("lab_at") if latest else None
        if _number(gathered) and 0 <= now.timestamp() - gathered < LAB_REUSE:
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

    def _tell(self, article: Dict, then: List[Tuple[str, Optional[str]]]) -> None:
        """Says the article at each satellite which asked, and sends it to the phone if asked or one couldn't say it."""
        satellites = list(dict.fromkeys(satellite for kind, satellite in then if kind == "say"))
        to_phone = any(kind == "send" for kind, _ in then)
        if satellites:
            self._mark_spoken(article["day"])
        for satellite in satellites:
            try:
                said = self._announce(satellite, self._spoken(article))
            except Exception as error:
                logger.warning(f"Saying the daily article failed: {type(error).__name__}")
                said = False
            if not said:
                to_phone = True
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
        """Sends today's at or after the set time, once a day, with the morning switch on and a phone topic."""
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
        """Sends an article to the phone as asked, noting it so the set time sends no second."""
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
            if article is not None:
                # Marked spoken, so it isn't added after his next reply too.
                self._mark_spoken(article["day"])
                return self._spoken(article)
        if not self._start_write(("say", satellite)):
            return ON_ITS_WAY
        return AGAIN if then == "again" else GIVE_ME_A_MINUTE

    def take_spoken(self) -> Optional[str]:
        """
        The spoken version, once a day, for adding after his first reply: None if it's off, unwritten, said,
        or the set time hasn't come.
        """
        settings = self._settings() or {}
        if settings.get("enabled") is not True or settings.get("spoken", True) is False:
            return None
        now = self._now()
        article = self.store.for_day(now.date())
        # Written early only so it lands on time: not added before the set time.
        if article is None or now < self._due(now):
            return None
        with self._lock:
            if self.store.spoken_on == article["day"]:
                return None
            self._before_take = (self.store.spoken_on,)
            self.store.spoken_on = article["day"]
        return self._spoken(article)

    def give_back_spoken(self) -> None:
        """
        Gives back the spoken version take_spoken last gave, which wasn't heard - he woke Nova again before any of
        it was said - so it's added after his next reply instead. Kept, so a restart has it back too.
        """
        with self._lock:
            if self._before_take is None:
                return
            before, self._before_take = self._before_take[0], None
            self.store.spoken_on = before

    def rest(self) -> str:
        """Every section's said, in order: what "tell me more" reads. Today's only, so never yesterday's."""
        article = self.today()
        if article is None:
            return ""
        return " ".join(section["said"].strip() for section in article["sections"]
                        if isinstance(section, dict) and isinstance(section.get("said"), str)
                        and section["said"].strip())
