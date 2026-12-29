"""
Article Parts Module.

Gathers the seven parts of the daily article from Nova's own modules: the lab, Nova herself, what's
coming up, the time to leave, the weather, the football and the news. Each part is a Part, made on a
daemon thread against a deadline, and never raises: one that fails or is slow is left empty with a
line saying so, so one broken source never stops the article or makes it late.

A part whose source isn't set up on this install (a module given as None, or a helper with no address)
is left out silently: no facts and no failed line, so it has no section. The failed line is for a source
which is there and failed.

Text from alerts, feeds, calendars and the helper is data written by something else: it is marked
quoted for the writer. None of it, and none of a part's facts, is ever logged.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as day_time, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from voice_assistant import helper as helper_module
from voice_assistant.football_words import called_off_words
from voice_assistant.google_calendar import SignInNeeded

logger = logging.getLogger(__name__)

PART_ORDER = ("lab", "nova", "coming_up", "leaving", "weather", "football", "news")
TITLES = {"lab": "The lab", "nova": "Nova", "coming_up": "Coming up", "leaving": "Leaving",
          "weather": "Weather", "football": "Football", "news": "The news"}
LAB_JOB = ("What went wrong in the home lab since {since}, and is anything wrong now? Check each quoted "
           "alert: is it still wrong or put right? Then up to two ideas for making something better.")
LAB_ABOUT = "the home lab"
LAB_WAIT, PART_WAIT = 480, 20   # seconds
# Nova's own part has its own short wait, so a slow calendar before it can't starve it.
NOVA_WAIT = 5

# What a part says when it couldn't be had.
FAILED = {
    "lab": "The lab couldn't be had.",
    "nova": "Nova's own news couldn't be had.",
    "coming_up": "The calendar couldn't be had.",
    "leaving": "The time to leave couldn't be worked out.",
    "weather": "The weather couldn't be had.",
    "football": "The football couldn't be reached.",
    "news": "The news couldn't be had.",
}
LAB_NOT_ASKED = "My helper couldn't be asked, so these are the alerts alone."
# The same with no ntfy here, so there are no alerts to fall back on.
LAB_NOT_REACHED = "My helper couldn't be asked."
# The helper answered that it stopped at one of its limits (spend, day, time or steps), with and without alerts to fall back on.
LAB_LIMIT = "My helper stopped at one of its limits, so these are the alerts alone."
LAB_LIMIT_ALONE = "My helper stopped at one of its limits."
# The helper took longer than the lab's time, so only the alerts could be used.
LAB_LATE = "My helper didn't answer in time, so these are the alerts alone."
# The most of one alert's details handed to the helper, and the room kept for the left-out line.
ALERT_DETAILS = 500
LEFT_OUT_ROOM = 60
# A "since" further back than this is said with its date, so the weekday can't mean two days.
SINCE_DAYS = 6
NO_ALERTS = "No alerts came in."
SIGN_IN = "Google needs you to sign in again on the settings page."
STATES = {"still_wrong": "still wrong", "put_right": "put right"}
ACTIVITIES = ("work", "uni")
MOST_NEWS = 5


@dataclass
class Part:
    key: str
    facts: List[str]
    failed: str = ""          # one line when it couldn't be had, e.g. "The football couldn't be reached."
    quoted: bool = False      # facts written by something else: alerts, headlines, the helper
    jobs: List[str] = field(default_factory=list)   # helper job ids, linked on the page
    needs_look: bool = False  # the lab has something still wrong


def _failed(key: str) -> Part:
    return Part(key, [], failed=FAILED[key])


def _safe(key: str):
    """Makes a part method return its failed Part for anything it raises, logging only the kind."""
    def wrap(method):
        def run(self, *args, **kwargs):
            try:
                return method(self, *args, **kwargs)
            except Exception as error:
                logger.warning("Article part %s failed: %s", key, type(error).__name__)
                return _failed(key)
        run.__name__ = method.__name__
        run.__doc__ = method.__doc__
        return run
    return wrap


def _clock_time(when: datetime) -> str:
    return when.astimezone().strftime("%H:%M") if when.tzinfo else when.strftime("%H:%M")


def _day_words(day: date, today: date) -> str:
    """Says which day: today, yesterday, a weekday within a week, else the weekday and date."""
    back = (today - day).days
    if back <= 0:
        return "today"
    if back == 1:
        return "yesterday"
    if back < 7:
        return f"on {day:%A}"
    return f"on {day:%A} {day.day} {day:%B}"


class Parts:
    """Gathers the article's parts from the modules it is given."""

    def __init__(self, *, helper, ntfy, calendar, clock, journeys, weather, football, news, usage,
                 version: Callable[[], str], unclean_since: Callable[[float], List[str]],
                 pis_away: Callable[[], List[str]], now: Callable[[], datetime] = datetime.now):
        self._helper = helper
        self._ntfy = ntfy
        self._calendar = calendar
        self._clock = clock
        self._journeys = journeys
        self._weather = weather
        self._football = football
        self._news = news
        self._usage = usage
        self._version = version
        self._unclean_since = unclean_since
        self._pis_away = pis_away
        self._now = now

    def gather(self, keys: Sequence[str], since: float, last_version: str,
               reuse_lab: Optional[Part] = None) -> List[Part]:
        """
        The parts asked for, in PART_ORDER. Each runs on a daemon thread; one not done by its deadline
        is left empty with its failed line, and left behind. The lab has LAB_WAIT, the rest PART_WAIT
        together. Nova's part starts once coming_up has said whether Google needs a sign-in.
        """
        wanted = [key for key in PART_ORDER if key in keys]
        made: Dict[str, Part] = {}
        sign_in = [False]

        def run(key: str, work: Callable[[], Part]) -> None:
            try:
                made[key] = work()
            except Exception as error:
                logger.warning("Article part %s failed: %s", key, type(error).__name__)

        def coming() -> Part:
            part, needed = self.coming_up()
            sign_in[0] = needed
            return part

        work: Dict[str, Callable[[], Part]] = {
            "lab": (lambda: reuse_lab) if reuse_lab is not None else (lambda: self.lab(since)),
            "coming_up": coming,
            "leaving": self.leaving,
            "weather": self.weather,
            "football": lambda: self.football(since),
            "news": self.news,
        }
        threads: Dict[str, threading.Thread] = {}
        for key in wanted:
            if key in work:
                threads[key] = threading.Thread(target=run, args=(key, work[key]), daemon=True)
                threads[key].start()
        started = time.monotonic()
        deadline = started + PART_WAIT
        if "coming_up" in threads:
            threads["coming_up"].join(max(0.0, deadline - time.monotonic()))
        if "nova" in wanted:
            threads["nova"] = threading.Thread(
                target=run, args=("nova", lambda: self.nova(since, last_version, sign_in[0])), daemon=True)
            threads["nova"].start()
        for key, thread in threads.items():
            if key == "nova":
                thread.join(NOVA_WAIT)
            elif key != "lab":
                thread.join(max(0.0, deadline - time.monotonic()))
        if "lab" in threads:
            threads["lab"].join(max(0.0, started + LAB_WAIT + PART_WAIT - time.monotonic()))
        parts = []
        for key in wanted:
            part = made.get(key)
            if part is None or threads[key].is_alive():
                logger.warning("Article part %s left out: too slow or failed", key)
                part = self._lab_alone(since, LAB_LATE) if key == "lab" else _failed(key)
            elif key == "lab" and part == _failed("lab"):
                part = self._lab_alone(since, LAB_LATE)
            parts.append(part)
        return parts

    def _lab_alone(self, since: float, failed: str) -> Part:
        """The lab from the alerts alone, with the line saying why; with no ntfy there are none, so it's failed."""
        if self._ntfy is None:
            return _failed("lab")
        try:
            alerts = self._ntfy.since(since)
        except Exception as error:
            logger.warning("Article part lab failed: %s", type(error).__name__)
            return _failed("lab")
        return Part("lab", [alert.headline for alert in alerts] or [NO_ALERTS], failed=failed,
                    quoted=bool(alerts), needs_look=bool(alerts))

    def alerts_since(self, since: float) -> List[str]:
        """The headlines of the alerts which came in at or after since, or none with no ntfy."""
        return [alert.headline for alert in self._ntfy.since(since)] if self._ntfy is not None else []

    @staticmethod
    def _quoted_alerts(alerts) -> str:
        """
        The alerts' details for the helper, newest first, each cut short, and only as many as fit in what the
        helper keeps; the rest are counted in a last line, so the newest are never the ones dropped.
        """
        newest = sorted(alerts, key=lambda alert: alert.at, reverse=True)
        lines, size = [], 0
        for alert in newest:
            details = alert.details[:ALERT_DETAILS]
            if size + len(details) + 1 + LEFT_OUT_ROOM > helper_module.MOST_QUOTED:
                break
            lines.append(details)
            size += len(details) + 1
        left = len(newest) - len(lines)
        if left:
            lines.append("1 earlier alert was left out." if left == 1 else f"{left} earlier alerts were left out.")
        return "\n".join(lines)

    @_safe("lab")
    def lab(self, since: float) -> Part:
        """
        The alerts since, checked by the helper where it can be asked, else the alerts alone. With no ntfy the
        helper is still asked, with no alerts; with neither set up there's no lab part.
        """
        helper_set_up = self._helper is not None and self._helper.set_up
        if self._ntfy is None and not helper_set_up:
            return Part("lab", [])
        alerts = self._ntfy.since(since) if self._ntfy is not None else []
        if not helper_set_up:
            # No helper here, so the alerts alone are all there is, and no line says otherwise.
            return Part("lab", [alert.headline for alert in alerts] or [NO_ALERTS], quoted=bool(alerts),
                        needs_look=bool(alerts))
        then = datetime.fromtimestamp(since)
        long_ago = self._now().timestamp() - since > SINCE_DAYS * 86400
        said = then.strftime("%A %-d %B %H:%M" if long_ago else "%A %H:%M")
        # Less than the lab's time, so the helper gives up before the article stops waiting for it.
        answer = self._helper.ask_quietly(LAB_JOB.format(since=said), LAB_ABOUT, self._quoted_alerts(alerts),
                                          LAB_WAIT - 30)
        if not isinstance(answer, dict) or answer.get("status") != "done":
            limit = isinstance(answer, dict) and answer.get("status") == "limit"
            if self._ntfy is None:
                return Part("lab", [], failed=LAB_LIMIT_ALONE if limit else LAB_NOT_REACHED)
            headlines = [alert.headline for alert in alerts]
            return Part("lab", headlines or [NO_ALERTS], failed=LAB_LIMIT if limit else LAB_NOT_ASKED,
                        quoted=bool(alerts), needs_look=bool(alerts))
        job = [answer["id"]]
        items = answer.get("items")
        if not isinstance(items, dict):
            # The helper's model ended in plain text: what it said, with the alerts beside it.
            said_by_it = str(answer.get("say") or "").strip()
            facts = ([said_by_it] if said_by_it else []) + [alert.headline for alert in alerts]
            return Part("lab", facts or [NO_ALERTS], quoted=True, jobs=job, needs_look=bool(alerts))
        facts = []
        needs_look = False
        for item in items.get("items") or []:
            state = STATES.get(item.get("state"), "unclear")
            needs_look = needs_look or item.get("state") == "still_wrong"
            facts.append(f"{str(item.get('what', '')).strip().rstrip('.')}: {state} ({item.get('sure')}).")
        for idea in items.get("ideas") or []:
            if isinstance(idea, str) and idea.strip():
                facts.append(f"Idea: {idea.strip()}")
        return Part("lab", facts or ["Nothing in the lab needs a look."], quoted=True, jobs=job,
                    needs_look=needs_look)

    @_safe("nova")
    def nova(self, since: float, last_version: str, signin_needed: bool) -> Part:
        """Only what happened: an update, an unclean start, a Pi away, a sign-in, spending over the limit."""
        facts: List[str] = []
        version = self._version()
        if last_version and version and version != last_version:
            facts.append(f"Nova updated to {version}.")
        facts += list(self._unclean_since(since))
        facts += [f"The Pi called {name} isn't connected." for name in self._pis_away()]
        if signin_needed:
            facts.append(SIGN_IN)
        if self._usage is not None:
            yesterday = self._now().date() - timedelta(days=1)
            limit = self._usage.summary().get("daily_limit_pounds") or 0
            spent = self._usage.spent_on(yesterday)
            if limit > 0 and spent > limit:
                facts.append(f"Yesterday Claude cost £{spent:.2f}, over your £{limit:.2f} limit.")
        return Part("nova", facts)

    def coming_up(self) -> Tuple[Part, bool]:
        """Today's and tomorrow's events, and what is due on the clock today. True if Google needs a sign-in."""
        try:
            today = self._now().date()
            # With no Google calendar here, only what's due on the clock; with neither, no part.
            events = (self._calendar.events(today, 2, leave_out=self._calendar.left_out())
                      if self._calendar is not None else [])
            facts = []
            for event in events:
                start = event["start"]
                timed = isinstance(start, datetime) and not event.get("all_day")
                day = start.date() if isinstance(start, datetime) else start
                if day < today:
                    # Google's window keeps what began earlier and runs into today, with its real start.
                    until = event.get("end")
                    if timed and until is not None:
                        if until.astimezone() <= self._now().astimezone():
                            continue
                        # On a later day, the weekday too, so it isn't taken as today's end.
                        ends = (f"{until.astimezone().strftime('%A')} " if until.astimezone().date() > today else "")
                        facts.append(f"Today: {event['summary']}, until {ends}{_clock_time(until)}.")
                    else:
                        facts.append(f"Still on: {event['summary']}.")
                    continue
                until = event.get("end")
                if timed and day == today and until is not None:
                    now = self._now().astimezone()
                    if until.astimezone() <= now:
                        # Over: an article written again later in the day doesn't give it as coming.
                        continue
                    if start.astimezone() <= now:
                        ends = (f"{until.astimezone().strftime('%A')} " if until.astimezone().date() > today else "")
                        facts.append(f"Today: {event['summary']}, on now until {ends}{_clock_time(until)}.")
                        continue
                word = "Today" if day == today else "Tomorrow"
                when = f" at {_clock_time(start)}" if timed else ""
                facts.append(f"{word}{when}: {event['summary']}.")
            if self._clock is not None:
                midnight = datetime.combine(today + timedelta(days=1), day_time()).timestamp()
                facts += [f"Due today: {line}." for line in self._clock.due_by(midnight)]
            return Part("coming_up", facts, quoted=bool(events)), False
        except SignInNeeded:
            return _failed("coming_up"), True
        except Exception as error:
            logger.warning("Article part coming_up failed: %s", type(error).__name__)
            return _failed("coming_up"), False

    @_safe("leaving")
    def leaving(self) -> Part:
        """When to leave for Work or Uni, only if the calendar has one today."""
        if self._calendar is None or self._journeys is None:
            return Part("leaving", [])
        today = self._now().date()
        # Read again as Journeys does, so a failed read at startup doesn't leave the part silent.
        try:
            self._calendar.calendars()
        except SignInNeeded:
            # Coming up already says Google needs a sign-in.
            return Part("leaving", [])
        activities = self._calendar.activity_calendars()
        now = self._now().astimezone()
        facts, failed = [], ""
        for word in ACTIVITIES:
            if word not in activities:
                continue
            events = self._calendar.events(today, 1, calendar_ids=[activities[word]["id"]])
            # As Journeys counts them: timed, starting later today (an earlier start isn't the day's).
            coming = [e for e in events if not e.get("all_day") and isinstance(e["start"], datetime)
                      and now < e["start"].astimezone() and e["start"].astimezone().date() == today]
            if not coming:
                continue
            answer = self._journeys.ask(word.title(), mode="driving", leave=True, day=today.isoformat(), offer=False)
            if answer.get("ask_first"):
                # Whether the place is the one, which nobody is there to say. So the article says nothing of it.
                continue
            if answer.get("success") and answer.get("message"):
                facts.append(answer["message"])
            else:
                failed = FAILED["leaving"]
        return Part("leaving", facts, failed=failed)

    @_safe("weather")
    def weather(self) -> Part:
        if self._weather is None:
            return Part("weather", [])
        answer = self._weather.forecast("today")
        if not answer.get("success"):
            return _failed("weather")
        return Part("weather", [answer["message"]], quoted=True)

    @_safe("football")
    def football(self, since: float) -> Part:
        """Matches today and results since the last article, for the teams whose copy is fresh."""
        if self._football is None:
            return Part("football", [])
        teams = list(self._football.read().teams)
        today = self._now().date()
        today_lines, result_lines, seen = [], [], set()
        for team in teams:
            if team.stale:
                continue
            matches = ([team.now] if team.now else []) + list(team.next) + list(team.last)
            for match in matches:
                if match.id in seen:
                    continue
                seen.add(match.id)
                kickoff = match.kickoff.astimezone()
                league = f" ({match.league})" if match.league else ""
                when = _day_words(kickoff.date(), today)
                if match.phase == "off":
                    # Postponed, abandoned or cancelled, in any state: never a score, in play or a kick-off.
                    if kickoff.date() == today or since <= kickoff.timestamp() <= self._now().timestamp():
                        (today_lines if kickoff.date() == today else result_lines).append(
                            f"{match.home} v {match.away}{'' if when == 'today' else ', due ' + when + ','} "
                            f"{called_off_words(match.clock)}{league}.")
                elif match.state == "post":
                    if kickoff.timestamp() >= since and match.home_score is not None:
                        result_lines.append(f"{match.home} {match.home_score}, {match.away} "
                                            f"{match.away_score}, full time {when}{league}.")
                elif match.state == "in":
                    if match.home_score is not None:
                        today_lines.append(f"{match.home} {match.home_score}, {match.away} "
                                           f"{match.away_score}, in play{league}.")
                elif kickoff.date() == today:
                    today_lines.append(f"{match.home} play {match.away} at {kickoff.strftime('%H:%M')}{league}.")
        if teams and all(team.stale for team in teams):
            return _failed("football")
        lines = today_lines + result_lines
        return Part("football", lines, quoted=bool(lines))

    @_safe("news")
    def news(self) -> Part:
        """A few headlines, taken in turn from each outlet so one doesn't fill them."""
        if self._news is None:
            return Part("news", [])
        by_outlet: Dict[str, list] = {}
        for story in self._news.headlines():
            by_outlet.setdefault(story.outlet, []).append(story)
        chosen = []
        while len(chosen) < MOST_NEWS and any(by_outlet.values()):
            for stories in by_outlet.values():
                if stories and len(chosen) < MOST_NEWS:
                    chosen.append(stories.pop(0))
        facts = [f"{story.outlet}: {story.title.rstrip('.')}." + (f" {story.summary}" if story.summary else "")
                 for story in chosen]
        return Part("news", facts, quoted=True) if facts else _failed("news")
