#!/usr/bin/env python3
"""
The followed football teams for Home Assistant, from ESPN's free feed (no key; unofficial, so its shape can change).
Run by the command_line sensor in packages/football.yaml. Prints one JSON object: each team's match today,
next fixtures and last results, and the rows the football card shows. A match called off
(postponed, cancelled or abandoned) that kicks off today or tomorrow is kept, with its phase "off" and the word for it
as its clock, as the team's match today or at the head of its next fixtures, and in the rows; one further off or past is not.

--teams takes what the Football teams helper holds: names or ESPN ids, separated by commas. --card-days (1 to 60,
14 unless given) is how far ahead the football card looks for each team's next match.

With --ask team, competition, table, left, lineups or match it answers that one question instead, for Nova, through shell_command.football_ask:
--name is the team or competition asked about, --date (YYYYMMDD) matters to competition and match, --days only to competition, and --against (a team's name) only to match,
which with no date then gives the last time the two teams played, back five seasons. For a followed team whose league matches come from BBC Sport, such a match, and one on a day
further back than the pages the sensor keeps, is also looked for on BBC Sport's month pages for the team, newest first and back to August five seasons ago, as far as the ask's time
allows; bbc_since (YYYY-MM) says how far they were read, and none of them is kept.
Where such an ask finds no meeting it also gives nearest, up to three names of the team's opponents in the matches it looked through (the kept ones, ESPN's seasons, BBC Sport's pages) closest to the name asked, so a name misheard can be asked back.
Every ask answer carries stale, true where an old copy stood in for something the answer is built from.
"""

import argparse
import difflib
import functools
import gzip
import http.client
import json
import os
import re
import socket
import time
import unicodedata
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SITE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
STANDINGS = "https://site.api.espn.com/apis/v2/sports/soccer"
SEARCH = "https://site.web.api.espn.com/apis/common/v3/search"
LEAGUE_LIST = "https://site.api.espn.com/apis/site/v2/leagues/dropdown?sport=soccer&limit=500"
BBC = "https://www.bbc.co.uk/sport/football"
# Each site is told what is reading it, and where that comes from
USER_AGENT = "Nova (https://github.com/NAmondsenn/nova)"
# BBC's pages are an extra: each read gives up after BBC_TIMEOUT seconds, and none starts once BBC_BUDGET seconds have passed since the script started
BBC_TIMEOUT = 6
BBC_BUDGET = 20
# Nova waits 20 seconds for an ask, with ESPN's part to come too, so main gives an ask this much of them
BBC_ASK_BUDGET = 5
CREST = "https://a.espncdn.com/i/teamlogos/soccer/500/{}.png"
CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".football_cache.json")
MINUTE, HOUR, DAY = 60, 3600, 86400
# HA's recorder refuses attributes over 16 KB, so the answer is trimmed to fit under this
MAX_BYTES = 14000
# An answer about a whole competition is cut to this many matches, so a month of them is not read out
MOST_MATCHES = 40
# A cup's round can run for months; one ask reads this many months of a cup at most
MOST_MONTHS = 4
# Matches of one team that kick off this close are one match, which ESPN and BBC both list
SAME_MATCH = 12 * HOUR
# The sensor renews a BBC page's copy each minute, so one up to this far past its life, which an ask uses, is the last run's and not an old one
ASK_GRACE = MINUTE
# A match BBC lists as still to come this long after its kick-off is an old copy's, for one that had started would read in play
LATE_PRE = 3 * HOUR
# A team's fixtures and results are cut to this many, which is as many as ESPN's lists for it go to
KEPT = 5
# The last time two teams played is looked for in this many seasons, this one and the five before it
SEASONS = 6
# A team asked against that was never met is answered with the names of the opponents looked through that come this close to it, by difflib's ratio of the plain names, closest first and no more than NEAREST of them
NEAR = 0.6
NEAREST = 3
# The short name of a team whose full name is given counts at this ratio instead: it is the name people say, but a short name is nearer to any word
NEAR_SHORT = 0.7
# An ask reads no season after its first once this many seconds have passed since the script started, and its answer is then stale; Nova waits 20 for an answer. No older month of BBC Sport's starts after it either, though BBC's answer is never stale, for it says how far it got
SEASON_BUDGET = 10
# A season's schedule waits at most this many seconds on any part of its read (the connection, or each piece of the answer), so the last read an ask starts inside its budget ends inside Nova's wait unless ESPN sends the season slowly rather than not at all; BBC_TIMEOUT is as long, so a month page is as safe
SEASON_TIMEOUT = 6
# A team whose league matches come from BBC Sport is remembered as one this long after the sensor last saw a match of BBC's own among its matches, which is longer than a close season, when no page BBC has for it holds one
BBC_FILLED_LIFE = 120 * DAY
# BBC Sport is a British site, so its days are London's
BBC_ZONE = ZoneInfo("Europe/London")
# The older months of BBC Sport's pages are read this many together, newest first: sixty-odd one after another would not fit in SEASON_BUDGET, and a meeting is nearly always in the first few
BBC_WAVE = 6
# The line-ups asked for are those of a match that kicks off, or kicked off, within this long of now, when none is in play
LINEUP_WINDOW = DAY
# The football card shows a team's next match only when it kicks off within this many days
CARD_DAYS = 14
# A name that is only part of several competitions' finds these first, England's and then Europe's and the world's; a competition elsewhere is found by its fuller name
PREFERRED = ("eng.", "uefa.", "fifa.")
# A name people use that ESPN's list has no exact name for, each with the competition it means: ESPN lists the EFL Cup as the Carabao Cup, after its sponsor, and by no other name; "WSL" is in no exact name, and in NWSL's and the WSL Players Cup's, which a partial match finds first
UNUSED_NAMES = {"EFL Cup": "eng.league_cup", "WSL": "eng.w.1"}
# A year (2028), or a season (2025/26, 2025-26, 2025/2026, or short, 25/26) with a slash, a hyphen or an en dash, which a competition's name can start or end with
YEAR = r"(?:20\d\d\s*[/\u2013-]\s*(?:20)?\d\d|\d\d\s*[/\u2013-]\s*\d\d|\d{4})"
# What a failed fetch or a changed feed can raise, which ends as an error in the answer and not a traceback
FEED_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, http.client.HTTPException, EOFError, zlib.error)
# Where a match is, by ESPN's status name. A status not listed here goes by its period
PHASES = {
    "STATUS_FIRST_HALF": "first_half",
    "STATUS_HALFTIME": "half_time",
    "STATUS_SECOND_HALF": "second_half",
    "STATUS_FULL_TIME": "full_time",
    "STATUS_FINAL_AET": "full_time",
    "STATUS_FINAL_PEN": "full_time",
    "STATUS_FINAL_AGT": "full_time",
    "STATUS_POSTPONED": "off",
    "STATUS_CANCELED": "off",
    "STATUS_ABANDONED": "off",
}
# The word for a match ESPN has called off, by its status name: its own detail for it is whatever ESPN writes ("Canceled")
ESPN_OFF_WORDS = {"STATUS_POSTPONED": "Postponed", "STATUS_CANCELED": "Cancelled", "STATUS_ABANDONED": "Abandoned"}
# BBC's status for an event, as the state a match has. Postponed is a match called off, which counts as over
BBC_STATES = {"PreEvent": "pre", "MidEvent": "in", "PostEvent": "post", "Postponed": "post"}
# The word for a match called off, by the stem of the words a source says it in ("Match Postponed" on BBC, "Canceled" on ESPN, which spells it the American way)
OFF_WORDS = {"postpone": "Postponed", "cancel": "Cancelled", "abandon": "Abandoned"}
OFF_STEMS = re.compile("|".join(OFF_WORDS), re.IGNORECASE)
# A BBC page's script assigns its data, a JSON string that holds JSON, to this
BBC_DATA = re.compile(r'window\.__INITIAL_DATA__\s*=\s*(?=")')
# The kind of event ESPN's detail type and BBC's action type make; a type that is not here is left out, an ESPN type that starts "Goal - " is a goal, and ESPN's red-card, own-goal and penalty flags count whatever the type
ESPN_KINDS = {"Goal": "goal", "Penalty - Scored": "penalty", "Own Goal": "own_goal", "Penalty - Saved": "penalty_missed", "Penalty - Missed": "penalty_missed", "Red Card": "red_card"}
# A second yellow card is a sending-off
BBC_KINDS = {"Goal": "goal", "Penalty": "penalty", "Own Goal": "own_goal", "Red Card": "red_card", "Two Yellow Cards": "red_card"}
# A line of ESPN's commentary whose text holds one of these, in any case, is a note on the match: something its events do not say
NOTES = ("Penalty conceded", "VAR Decision", "Penalty saved", "Penalty missed", "hits the", "Own Goal by", "Second yellow")

# ESPN's address is looked up once per run. Several lookups at once can make a home's DNS server drop some,
# and each dropped one costs five seconds
socket.getaddrinfo = functools.lru_cache(maxsize=None)(socket.getaddrinfo)

cache = {}
# Set when an old copy had to stand in for a fetch that failed
stale = []
# Every BBC page read in this run, by address: its events, or the error that reading it raised, so no page is read twice
bbc_store = {}
# Whether a BBC page has been fetched in this process, which is when the host's address is known
bbc_known = False
# When the script started, for BBC's time budget
STARTED = time.monotonic()


def get_body(url, timeout=12):
    """What the address answers with, un-gzipped."""
    request = urllib.request.Request(url, headers={"Accept-Encoding": "gzip", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        body = reply.read()
        if reply.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return body


def fetch(url, timeout=12):
    return json.loads(get_body(url, timeout))


def fetch_page(url):
    """A web page as text, in BBC's time; a stray byte becomes a replacement character and not an error."""
    return get_body(url, BBC_TIMEOUT).decode("utf-8", errors="replace")


def fresh(entry, extra=0):
    """Whether a cache entry, or None for none, is still within its life, and extra seconds more."""
    return bool(entry) and time.time() - entry["at"] < entry["life"] + extra


def remembered(key, life, build, reuse=False):
    """(build()'s answer, whether it is an old copy), kept for life seconds, which can be a function of the answer; an old copy stands in for a build that fails, unmarked. With reuse a copy of any age stands and nothing is built, and it is old once it is ASK_GRACE past its life."""
    entry = cache.get(key)
    if fresh(entry):
        return entry["data"], False
    if entry and reuse:
        return entry["data"], not fresh(entry, ASK_GRACE)
    try:
        data = build()
    except FEED_ERRORS:
        if not entry:
            raise
        return entry["data"], True
    cache[key] = {"at": time.time(), "life": life(data) if callable(life) else life, "data": data}
    return data, False


def cached(key, life, build):
    """build()'s answer, kept for life seconds; life can be a function of the answer."""
    data, old = remembered(key, life, build)
    if old:
        stale.append(key)
    return data


def load_cache():
    try:
        with open(CACHE_FILE) as file:
            cache.update(json.load(file))
    except (OSError, ValueError):
        pass


def save_cache():
    # Old entries stay two more days as a fallback for when the feed is down
    keep = {k: v for k, v in cache.items() if time.time() - v["at"] < v["life"] + 2 * DAY}
    # Its own name, for the sensor and an ask can save at the same time
    temporary = f"{CACHE_FILE}.{os.getpid()}.tmp"
    try:
        with open(temporary, "w") as file:
            json.dump(keep, file)
        os.replace(temporary, CACHE_FILE)
    except OSError:
        # No other run would ever clear it away
        try:
            os.remove(temporary)
        except OSError:
            pass


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def logo(team):
    """None for a crest at the usual address, which the dashboard builds from the team's id; "" for no crest.
    slim() then leaves the None ones out altogether."""
    url = team.get("logo") or (team.get("logos") or [{}])[0].get("href") or ""
    # Nearly every club's crest sits at one address, and leaving those out keeps the answer small
    return None if url == CREST.format(team["id"]) else url


def score(side):
    value = side.get("score")
    # The scoreboard gives "2"; a team's schedule gives {"displayValue": "2"}
    if isinstance(value, dict):
        value = value.get("displayValue")
    return int(value) if str(value).isdigit() else None


def names(team):
    """A team's short name and its full one, which is None where the two are the same."""
    short = team.get("shortDisplayName") or team["displayName"]
    full = team.get("displayName")
    return short, None if full == short else full


def shootout_score(side):
    value = side.get("shootoutScore")
    # The scoreboard keeps it beside the score; a team's schedule keeps it inside
    if value is None and isinstance(side.get("score"), dict):
        value = side["score"].get("shootoutScore")
    # The schedule gives 4.0
    return int(value) if isinstance(value, (int, float)) else None


def phase(status):
    """Where a match is: "first_half", "half_time", "full_time", "off" and so on; None before kick-off or when unsure."""
    kind = status["type"]
    # Period 5 is the shoot-out, and ESPN can go on calling it by a half's name or one not known here; a status ESPN names as over or called off keeps that meaning, and a match over at period 5 was settled on penalties and is full time
    if kind.get("state") == "in" and status.get("period") == 5 and PHASES.get(kind.get("name")) not in ("full_time", "off"):
        return "penalties"
    if kind.get("name") in PHASES:
        return PHASES[kind["name"]]
    if kind.get("state") != "in":
        return None
    if kind.get("shortDetail") == "HT":
        return "half_time"
    return {1: "first_half", 2: "second_half", 3: "extra_time", 4: "extra_time"}.get(status.get("period"))


def off_word(text):
    """The word for a match called off that the words of a source hold: Postponed, Cancelled or Abandoned; the words as they are where they hold none."""
    found = OFF_STEMS.search(text)
    return OFF_WORDS[found[0].lower()] if found else text


def percentages(moneyline):
    """Home, draw and away as whole percentages adding up to 100, from the closing American prices; None unless all three are numbers."""
    chances = {}
    for side in ("home", "draw", "away"):
        price = ((moneyline.get(side) or {}).get("close") or {}).get("odds")
        # A whole number, never zero, which is no price
        if not re.fullmatch(r"[+-]?[1-9]\d*", str(price)):
            return None
        price = int(price)
        chances[side] = 100 / (price + 100) if price > 0 else -price / (-price + 100)
    total = sum(chances.values())
    shares = {side: 100 * chance / total for side, chance in chances.items()}
    whole = {side: int(share) for side, share in shares.items()}
    # The points lost to rounding down go to the largest remainders
    for side in sorted(shares, key=lambda side: whole[side] - shares[side])[: 100 - sum(whole.values())]:
        whole[side] += 1
    return whole


def venue(competition):
    """The ground and its town, or None where ESPN names none or gives it in a shape that cannot be read."""
    try:
        ground = competition.get("venue") or {}
        if not ground.get("fullName"):
            return None
        return {"name": ground["fullName"], "city": (ground.get("address") or {}).get("city")}
    except FEED_ERRORS:
        # An extra for an ask only, so an odd shape must not fail the match and with it the whole board
        return None


def odds(competition):
    """The bookmakers' chances for a match, or None where ESPN lists none or gives them in a shape that cannot be read."""
    try:
        # An entry can be null, and the list can be missing or empty
        entry = (competition.get("odds") or [None])[0] or {}
        chances = percentages(entry.get("moneyline") or {})
        return {**chances, "source": (entry.get("provider") or {}).get("name")} if chances else None
    except FEED_ERRORS:
        # An extra for an ask only, as the venue is
        return None


def espn_kind(detail):
    """The kind of event an ESPN detail is, or None for a yellow card, a substitution or anything else."""
    # Only a plain true counts, as for a winner; a sending-off for a second yellow can come with another text
    if detail.get("redCard") is True:
        return "red_card"
    # An own goal comes with whatever text ESPN gives the goal
    if detail.get("ownGoal") is True:
        return "own_goal"
    text = (detail.get("type") or {}).get("text") or ""
    kind = ESPN_KINDS.get(text) or ("goal" if text.startswith("Goal - ") else None)
    # A goal from the spot can come with the text of any goal, and a penalty missed or saved is no goal
    return "penalty" if kind == "goal" and detail.get("penaltyKick") is True else kind


def past_ninety(minute):
    """Whether an event's minute is later than the ninetieth: "91'" is, "90'+3'" is not."""
    found = re.match(r"(\d+)'", minute)
    return bool(found) and int(found[1]) > 90


def events(competition, home_id, away_id):
    """The goals, penalties, own goals, penalties missed and red cards in ESPN's details of a match between the sides home_id and away_id, in the order they happened; None where it lists no details or gives them in a shape that cannot be read, a detail of another team included."""
    try:
        details = competition.get("details")
        if not isinstance(details, list):
            return None
        # A shoot-out's kicks can come among the details; in a summary's commentary they are clocked from 91' on, and carry no flag; period 5 is a shoot-out under way, with no score yet
        settled = any(shootout_score(side) is not None for side in competition["competitors"]) or (competition.get("status") or {}).get("period") == 5
        found = []
        for detail in details:
            kind = espn_kind(detail)
            if not kind:
                continue
            minute = (detail.get("clock") or {}).get("displayValue")
            # Nova refuses an answer with an event that has no minute
            if not (isinstance(minute, str) and minute.strip()):
                continue
            # A kick of a shoot-out is no event of the match: the flag marks one, and so does a penalty clocked past ninety minutes where it was settled on penalties (which loses the rarer penalty of extra time)
            if detail.get("shootout") is True or (settled and kind in ("penalty", "penalty_missed") and past_ninety(minute)):
                continue
            athletes = detail.get("athletesInvolved") or []
            team = str(detail["team"]["id"])
            # A team that is neither side is a shape that cannot be read, not the away side
            if team not in (home_id, away_id):
                raise ValueError(f"a detail's team is neither side: {team}")
            # The detail's team is the side a goal, penalty or own goal counts for (an own goal's player is on the other), and the player's side for the rest
            event = {"minute": minute, "kind": kind, "side": "home" if team == home_id else "away"}
            player = athletes[0].get("displayName") if athletes else None
            if isinstance(player, str) and player.strip():
                event["player"] = player
            found.append(event)
        return found
    except FEED_ERRORS:
        # An extra for an ask only, as the venue is
        return None


def with_events(m, found):
    """m with its events where it has started and its source gave them. None is none given; an empty list is no events unless the match has goals, for a source that lists none of them has not given its events."""
    goals = (m["home_score"] or 0) + (m["away_score"] or 0)
    if found is not None and m["state"] != "pre" and m["phase"] != "off" and (found or not goals):
        m["events"] = found
    return m


def match(event, league=None):
    """One match in the short form the sensor uses."""
    competition = event["competitions"][0]
    status = competition.get("status") or event["status"]
    kind = status["type"]
    sides = {side["homeAway"]: side for side in competition["competitors"]}
    home, away = sides["home"], sides["away"]
    league = league or event.get("league") or {}
    state = kind["state"]
    scheduled = kind.get("name") == "STATUS_SCHEDULED"
    home_short, home_full = names(home["team"])
    away_short, away_full = names(away["team"])
    shootout = [shootout_score(home), shootout_score(away)]
    m = {
        "id": event["id"],
        "kickoff": when(event["date"]).isoformat(),
        "state": state,
        # "67'", "HT" or "FT" once it starts; before that only something unusual, such as "Postponed"
        "clock": "" if scheduled else kind.get("shortDetail") or kind.get("description") or "",
        "home": home_short,
        "away": away_short,
        "home_name": home_full,
        "away_name": away_full,
        "home_id": str(home["team"]["id"]),
        "away_id": str(away["team"]["id"]),
        "home_score": None if state == "pre" else score(home),
        "away_score": None if state == "pre" else score(away),
        "home_logo": logo(home["team"]),
        "away_logo": logo(away["team"]),
        "league": league.get("abbreviation") or league.get("shortName") or league.get("name") or "",
        "slug": league.get("slug") or "",
        "phase": phase(status),
        # Only a plain true counts: another program says the winner aloud
        "winner": "home" if home.get("winner") is True else "away" if away.get("winner") is True else None,
        "shootout": None if None in shootout else shootout,
        "extra_time": True if kind.get("name") in ("STATUS_FINAL_AET", "STATUS_FINAL_AGT") else None,
        "venue": venue(competition),
        # Prices only matter before kick-off
        "odds": odds(competition) if state == "pre" else None,
    }
    # For team_view to word a match called off from; the underscore keeps it out of what is printed
    if kind.get("name") in ESPN_OFF_WORDS:
        m["_off_word"] = ESPN_OFF_WORDS[kind["name"]]
    return with_events(m, events(competition, m["home_id"], m["away_id"]))


def bbc_events(page):
    """Every event in a BBC Sport page's scores and fixtures data; a ValueError where the page has none."""
    found = BBC_DATA.search(page)
    if not found:
        raise ValueError("No data in the page")
    # The string is read where it starts, as the rest of the page is not JSON, and what it holds is JSON again
    text, _ = json.JSONDecoder().raw_decode(page, found.end())
    data = json.loads(text)["data"]
    scores = next((value for key, value in data.items() if key.startswith("sport-data-scores-fixtures")), None)
    if scores is None:
        raise ValueError("No scores and fixtures in the page")
    return [event for group in scores["data"]["eventGroups"] for second in group["secondaryGroups"] for event in second["events"]]


def bbc_label(event):
    """BBC's words for where a match is: "Scheduled", "67'", "HT", "FT"; "" where it says none."""
    return (event.get("periodLabel") or {}).get("value") or (event.get("statusComment") or {}).get("value") or ""


def bbc_phase(event):
    """Where a match is: "first_half", "half_time", "full_time", "off" and so on; None before kick-off or when unsure."""
    label = bbc_label(event)
    comment = (event.get("statusComment") or {}).get("value") or ""
    # Whatever the status, a match said to be postponed, abandoned or cancelled is off
    if event["status"] == "Postponed" or OFF_STEMS.search(f"{label} {comment}"):
        return "off"
    if event["status"] == "PostEvent":
        # BBC says PENS for a match settled on penalties
        return "full_time" if label in ("FT", "PENS") else None
    if event["status"] != "MidEvent":
        return None
    if label == "HT":
        return "half_time"
    # "89'" or "90'+1"; no extra time has been seen, so a minute past ninety is taken for it
    minute = re.fullmatch(r"(\d+)'(?:\+\d+)?", label)
    if not minute:
        return None
    return "first_half" if int(minute[1]) <= 45 else "second_half" if int(minute[1]) <= 90 else "extra_time"


def bbc_shootout(side):
    # BBC keeps the shoot-out in each side's runningScores.penaltyShootout
    value = (side.get("runningScores") or {}).get("penaltyShootout")
    return int(value) if str(value).isdigit() else None


def bbc_full_name(side):
    """A side's full name, which is None where it is the short name, empty or not given."""
    full = side.get("fullName")
    return None if not full or full == side["shortName"] else full


def bbc_minute(entry):
    """Where an event's minute puts it: by the minute, then the added time; one that cannot be read comes last."""
    found = re.match(r"(\d+)'?(?:\+(\d+))?", entry["minute"])
    return (int(found[1]), int(found[2] or 0)) if found else (10**6, 0)


def bbc_actions(event):
    """The goals, penalties, own goals and sendings-off in a BBC event's sides' actions, in the order they happened; None where it gives them in a shape that cannot be read. An own goal is listed under the side it counts for."""
    try:
        found = []
        for side in ("home", "away"):
            for action in event[side].get("actions") or []:
                for one in action.get("actions") or []:
                    kind = BBC_KINDS.get(one.get("type"))
                    if not kind:
                        continue
                    minute = (one.get("timeLabel") or {}).get("value")
                    # Nova refuses an answer with an event that has no minute
                    if not (isinstance(minute, str) and minute.strip()):
                        continue
                    entry = {"minute": minute, "kind": kind, "side": side}
                    player = action.get("playerName")
                    if isinstance(player, str) and player.strip():
                        entry["player"] = player
                    found.append(entry)
        # Each side's actions are listed apart; the sort keeps the order of ties
        return sorted(found, key=bbc_minute)
    except FEED_ERRORS:
        # An extra for an ask only, as the venue is
        return None


def bbc_match(event, side_id, team_id):
    """One BBC event in the short form match() gives, without venue and odds. side_id is BBC's id for the followed team, whose side carries team_id; None for a status not known."""
    where = bbc_phase(event)
    # A match called off is over whatever BBC's status says, even one not seen before, or an abandoned one in play would be read again every minute
    state = "post" if where == "off" else BBC_STATES.get(event["status"])
    if state is None:
        return None
    home, away = event["home"], event["away"]
    followed = home["id"] == side_id, away["id"] == side_id
    if not any(followed):
        raise ValueError(f"{side_id} plays in neither side of {event['id']}")
    # One odd event is left out and cannot blank a card row or an announcement: a side or the competition with no name, or a kick-off with no time zone
    if not all(side.get("shortName") or side.get("fullName") for side in (home, away)):
        raise ValueError(f"A side of {event['id']} has no name")
    kickoff = when(event["startDateTime"])
    if kickoff.tzinfo is None:
        raise ValueError(f"No time zone in the kick-off of {event['id']}")
    label = bbc_label(event)
    # A match called off says so in its clock, which the card shows where a score would go: where BBC's label is a minute, or says something else, its comment or its status has the word
    if where == "off" and not OFF_STEMS.search(label):
        label = next((text for text in ((event.get("statusComment") or {}).get("value") or "", str(event["status"])) if OFF_STEMS.search(text)), label)
    tournament = event["tournament"]
    if not tournament["name"]:
        raise ValueError(f"No competition name for {event['id']}")
    shootout = [bbc_shootout(home), bbc_shootout(away)]
    # BBC sets a winner on a match in play too, where it settles nothing
    winner = event.get("winner") if event["status"] == "PostEvent" else None
    m = {
        "id": "bbc:" + event["id"],
        "kickoff": kickoff.isoformat(),
        "state": state,
        # "67'", "HT" or "FT" once it starts; before that only something unusual, such as a postponement
        "clock": "" if state == "pre" and label.lower() == "scheduled" else label,
        "home": home["shortName"],
        "away": away["shortName"],
        "home_name": bbc_full_name(home),
        "away_name": bbc_full_name(away),
        "home_id": team_id if followed[0] else "bbc:" + home["id"],
        "away_id": team_id if followed[1] else "bbc:" + away["id"],
        "home_score": None if state == "pre" else score(home),
        "away_score": None if state == "pre" else score(away),
        # No crest on either side: ESPN has none at its usual address for some lower-league clubs, and None would draw a broken image
        "home_logo": "",
        "away_logo": "",
        "league": tournament["name"],
        "slug": "bbc:" + tournament["urn"].rsplit(":", 1)[-1],
        "phase": where,
        "winner": winner if winner in ("home", "away") else None,
        "shootout": None if None in shootout else shootout,
        # Nothing BBC has given shows a match that ended in extra time
        "extra_time": None,
    }
    return with_events(m, bbc_actions(event))


def bbc_address(text):
    """A name as BBC writes it in an address: lower case, apostrophes dropped, "&" as "and", any other run that is not a letter or digit one hyphen."""
    # Accents are folded first, so "Atlético" is "atletico"; a letter with none to fold, such as ø, becomes a hyphen
    text = "".join(letter for letter in unicodedata.normalize("NFKD", text) if not unicodedata.combining(letter))
    text = re.sub(r"['\u2019]", "", text.lower()).replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def bbc_pages(address, today):
    """The five pages read for a team: today's, this month's fixtures and results, and next month's and last month's."""
    base = f"{BBC}/teams/{address}/scores-fixtures"
    # From the first of the month, so a 31st never skips a month
    first = today.replace(day=1)
    this, following, last = (day.strftime("%Y-%m") for day in (first, first + timedelta(days=32), first - timedelta(days=1)))
    return [base, f"{base}/{this}?filter=fixtures", f"{base}/{this}?filter=results", f"{base}/{following}", f"{base}/{last}"]


def bbc_key(address, url, today):
    """What a team's page is kept under: its address after the team's, and for the team's own page the day, so yesterday's copy never stands in for today's."""
    return f"bbc:{address}:{url.rpartition('/scores-fixtures')[2].lstrip('/') or today.isoformat()}"


def bbc_due(address, today, reuse=False):
    """The team's pages whose copy has run out, which are the ones to read; with reuse, only those with no copy at all."""
    due = []
    for url in bbc_pages(address, today):
        entry = cache.get(bbc_key(address, url, today))
        if not entry or not (reuse or fresh(entry)):
            due.append(url)
    return due


def bbc_load(url, budget=None):
    """Reads one BBC page into the run's store, as its events or as the error that reading it raised. No read starts once BBC's time is spent: BBC_BUDGET seconds after the script started, or budget."""
    global bbc_known
    if url in bbc_store:
        return
    try:
        if time.monotonic() - STARTED >= (BBC_BUDGET if budget is None else budget):
            raise TimeoutError(f"No time left for {url}")
        text = fetch_page(url)
        bbc_known = True
        bbc_store[url] = bbc_events(text)
    except FEED_ERRORS as error:
        bbc_store[url] = error


def bbc_read(url):
    """The events on a BBC page, read once in a run: a page that failed raises the same error again."""
    bbc_load(url)
    found = bbc_store[url]
    if isinstance(found, Exception):
        raise found
    return found


def bbc_prefetch(urls, budget=None):
    """Reads the BBC pages not yet read side by side, for bbc_read to find in the store. Nothing is read, and no pool opened, for pages already there. budget is bbc_load's."""
    todo = [url for url in dict.fromkeys(urls) if url not in bbc_store]
    load = functools.partial(bbc_load, budget=budget)
    # As warm does, the first goes alone until the host's address is known, so the rest do not all look it up at once
    if todo and not bbc_known:
        load(todo.pop(0))
    if todo:
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(load, todo))


def quiet_full_name(team):
    """full_name(team), leaving nothing in stale that was not there before: ESPN's copy standing in is not something BBC's answer is built from."""
    key = "full:" + team["id"]
    was_there = key in stale
    full = full_name(team)
    if not was_there and key in stale:
        stale.remove(key)
    return full


def bbc_team(team, today, reuse=False):
    """BBC Sport's address and id for a followed team, found by its names; None where it has no team by any of them. Kept for a day; with reuse, a copy of any age stands and no page is read for it."""

    def build():
        addresses = []
        for name in (quiet_full_name(team), team["name"], team.get("asked")):
            address = bbc_address(name or "")
            if address and address not in addresses:
                addresses.append(address)
        def side_of(event, address):
            """The id of the side of the event that goes by address, or None."""
            for side in (event["home"], event["away"]):
                if address in (bbc_address(side.get("shortName") or ""), bbc_address(side.get("fullName") or "")):
                    return side["id"]
            return None

        # Every address's page of a kind before the next kind, so a spelling that is wrong costs one page of each kind read before the team is found, and not all five of its own pages first
        # Today's page comes after this month's, for its fixtures start tomorrow and its results end yesterday; last month's and next month's follow
        for page in (1, 2, 0, 4, 3):
            for address in addresses:
                url = bbc_pages(address, today)[page]
                events = bbc_read(url)
                unread = 0
                for event in events:
                    try:
                        side = side_of(event, address)
                    except FEED_ERRORS:
                        # An event that does not read is left out, as bbc_matches leaves it out, and not the look-up
                        unread += 1
                        continue
                    if side:
                        return {"address": address, "id": side}
                # A page of events that none can be read from is a page BBC changed, not one with no such team on it
                if events and unread == len(events):
                    raise ValueError(f"No event on {url} can be read")
        # Only pages read and understood get here; one that failed or changed has raised, and the last answer stands in
        return None

    return remembered(f"bbcteam:{team['id']}", DAY, build, reuse)[0]


def bbc_life(matches):
    """How long a BBC page's matches can be kept: 45 seconds while one is in play or kicks off within two hours (or kicked off within three, and is still to come); six hours once all are over; else half an hour."""
    now = datetime.now(timezone.utc)
    for m in matches:
        ahead = when(m["kickoff"]) - now
        if m["state"] == "in" or (m["state"] == "pre" and timedelta(hours=-3) < ahead < timedelta(hours=2)):
            return 45
    if matches and all(m["state"] == "post" for m in matches):
        return 6 * HOUR
    return 30 * MINUTE


def until_midnight(zone):
    """The seconds until the next midnight in zone."""
    now = datetime.now(zone)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    # In UTC, for the same zone's two times are taken apart by their wall clocks, which is an hour out on the day the clocks change
    return int((midnight.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds())


def bbc_page_matches(events, url, side_id, team_id):
    """The matches in the events of the BBC page at url, for the team that BBC calls side_id and ESPN team_id; a ValueError where it holds events and none of them can be read."""
    matches = []
    for event in events:
        try:
            one = bbc_match(event, side_id, team_id)
        except FEED_ERRORS:
            # An event that does not read, such as one without the team in it, is left out and not its page
            continue
        if one:
            matches.append(one)
    # A page of events that none can be read from is a page BBC changed, not one with nothing on it
    if events and not matches:
        raise ValueError(f"No event on {url} can be read")
    return matches


def bbc_matches(team, today, zone, reuse=False, found=None, unread=None, budget=None):
    """The team's matches on BBC Sport from its five pages, one per id, by kick-off; today is a local day in zone. BBC fails quietly, so a page that cannot be had is left out and stale is never touched. With reuse, a page is read only where there is no copy of it at all. found is BBC's address and id for the team where they are known, which spares looking them up. unread, a list, gets the address of each page that could not be had. budget is bbc_load's."""
    if not found:
        try:
            found = bbc_team(team, today, reuse)
        except FEED_ERRORS:
            return []
        if not found:
            return []
    address = found["address"]

    def read(url):
        def build():
            return bbc_page_matches(bbc_read(url), url, found["id"], team["id"])

        try:
            # Not past midnight, for yesterday's result is on none of today's pages until they are read again
            matches, old = remembered(bbc_key(address, url, today), lambda found: min(bbc_life(found), until_midnight(zone)), build, reuse)
        except FEED_ERRORS:
            if unread is not None:
                unread.append(url)
            return []
        if not old:
            return matches
        # An old copy cannot say who is in play now, nor that a match is still to come once its kick-off has passed
        now = datetime.now(timezone.utc)
        return [m for m in matches if m["state"] == "post" or (m["state"] == "pre" and when(m["kickoff"]) > now)]

    bbc_prefetch(bbc_due(address, today, reuse), budget)
    merged = {}
    for url in bbc_pages(address, today):
        for m in read(url):
            merged.setdefault(m["id"], m)
    return sorted(merged.values(), key=lambda m: m["kickoff"])


def bbc_months(today):
    """The first days of the months an older match is looked for in on BBC Sport's pages, newest first: from the month before last month, whose page the sensor keeps, back to August of the season SEASONS - 1 before this one, which is as far back as ESPN's seasons are looked through, a league's season beginning in August. today is a date."""
    oldest = datetime(season_of(f"{today:%Y%m%d}") - (SEASONS - 1), 8, 1).date()
    month = today.replace(day=1)
    # The sensor's pages are this month's and last month's, so the first month read is the one before them
    for _ in range(2):
        month = (month - timedelta(days=1)).replace(day=1)
    months = []
    while month >= oldest:
        months.append(month)
        month = (month - timedelta(days=1)).replace(day=1)
    return months


def bbc_month(url, month, found, team):
    """The team's matches on the BBC Sport page at url for the month whose first day is month, newest first, or the error that reading it raised, which includes a page with matches and none in that month. Never kept, for an older month is read for the one ask; found is BBC's address and id for the team."""
    global bbc_known
    try:
        events = bbc_events(fetch_page(url))
        bbc_known = True
        matches = bbc_page_matches(events, url, found["id"], team["id"])
        # An address answered with another month's page would be counted as read, and say it was searched; a match is in the month by London's day or UTC's, which month pages end on is not known
        if matches and not any(f"{month:%Y%m}" in (when(m["kickoff"]).astimezone(timezone.utc).strftime("%Y%m"), when(m["kickoff"]).astimezone(BBC_ZONE).strftime("%Y%m")) for m in matches):
            raise ValueError(f"No match on {url} is in the month")
        return sorted(matches, key=lambda m: m["kickoff"], reverse=True)
    except FEED_ERRORS as error:
        return error


def bbc_history(found, team, months):
    """Each of months (first days, newest first) with the team's matches on BBC Sport's page for it, as many pages together as BBC_WAVE says. It ends where a month cannot be read, and where SEASON_BUDGET seconds have passed since the script started before a wave, and says nothing of either, for BBC fails quietly; the last month it gave is how far it got."""
    for start in range(0, len(months), BBC_WAVE):
        if time.monotonic() - STARTED >= SEASON_BUDGET:
            return
        wave = months[start : start + BBC_WAVE]
        urls = [f"{BBC}/teams/{found['address']}/scores-fixtures/{month:%Y-%m}" for month in wave]
        read = functools.partial(bbc_month, found=found, team=team)
        pages = []
        # As bbc_prefetch does, the first goes alone until the host's address is known, so the rest do not all look it up at once
        if not bbc_known:
            pages.append(read(urls.pop(0), wave[0]))
            if isinstance(pages[0], Exception):
                return
            # A page started after the time is spent could end after Nova stops waiting, so the rest of the wave goes unread if that one took it
            if time.monotonic() - STARTED >= SEASON_BUDGET:
                urls = []
        if urls:
            with ThreadPoolExecutor(BBC_WAVE) as pool:
                pages.extend(pool.map(read, urls, wave[len(pages):]))
        for month, matches in zip(wave, pages):
            if isinstance(matches, Exception):
                return
            yield month, matches


def womens(league):
    """Whether an ESPN league slug is a women's competition, such as eng.w.1 or fifa.wworldq.uefa."""
    return any(part in ("w", "nwsl") or part.startswith(("ww", "wchampions", "weuro")) for part in league.split("."))


def search(text):
    # The search finds nothing for a name with a slash in it, such as Bodo/Glimt
    query = urllib.parse.urlencode({"query": text.replace("/", " "), "type": "team", "sport": "soccer", "limit": 8})
    items = fetch(f"{SEARCH}?{query}").get("items") or []
    items = [item for item in items if item.get("type") == "team" and item.get("sport") == "soccer"]
    # ESPN lists the best-known side first, but for a small club that can be the women's team.
    # A women's side is still followed by typing its ESPN id
    men = [item for item in items if not womens(item.get("league") or "")]
    for sides in (men, items):
        # A name typed in full means that side, though ESPN lists "Stafford Rangers" before "Rangers"
        exact = [item for item in sides if (item.get("displayName") or "").lower() == text.lower()]
        if exact or sides:
            return (exact or sides)[0]
    return None


def find_team(text):
    def build():
        if text.isdigit():
            team = fetch(f"{SITE}/all/teams/{text}")["team"]
        else:
            # ESPN can find nothing for a name with "FC" after it and find the team without
            team = search(text) or search(re.sub(r"\ba?fc\b", "", text, flags=re.IGNORECASE).strip())
        if not team:
            return None
        return {"id": str(team["id"]), "name": team.get("shortDisplayName") or team["displayName"], "logo": logo(team)}

    # A name that finds nothing is asked again within the hour, in case it was the feed and not the spelling
    return cached("team:" + text.lower(), lambda found: 30 * DAY if found else HOUR, build)


def all_leagues():
    """ESPN's soccer competitions as [slug, short name, full name], the biggest first."""

    def build():
        leagues = fetch(LEAGUE_LIST).get("leagues") or []
        return [[league["slug"], league.get("abbreviation") or league["name"], league["name"]] for league in leagues]

    return cached("leagues", 30 * DAY, build)


def plain(text):
    # "La Liga" has to find "Spanish LALIGA"
    return "".join(letter for letter in text.lower() if letter.isalnum())


def find_league(text):
    """A competition's slug and short name from what was said of it, or None."""

    def look(said):
        wanted = plain(said)
        # Every name contains nothing, which would find the first league in the list
        if not wanted:
            return None
        leagues = all_leagues()
        exact = [l for l in leagues if wanted in (plain(l[0]), plain(l[1]), plain(l[2]))]
        if exact:
            return exact[0]
        # After ESPN's own exact names and before its partial ones, which find a wrong competition for these; and only a competition that is in its list
        slug = next((slug for name, slug in UNUSED_NAMES.items() if plain(name) == wanted), None)
        named = [l for l in leagues if l[0] == slug]
        if named:
            return named[0]
        # The slug counts too, its dots and underscores dropped, so "League Cup" finds eng.league_cup
        partial = [l for l in leagues if any(wanted in plain(part) for part in l)]
        # The list runs from the biggest leagues down, so "Premier League" finds England's first; the sort keeps that order within a kind
        partial.sort(key=lambda l: next((place for place, start in enumerate(PREFERRED) if l[0].startswith(start)), len(PREFERRED)))
        return partial[0] if partial else None

    def tries(name):
        """The names to look for, in order: as said, then without a leading "the", then each of those without a closing plural "s"."""
        # "the Champions League" is in no league's name, so a leading "the" is tried without when the name as said finds nothing
        bare = re.sub(r"^\s*the\s+", "", name, flags=re.IGNORECASE)
        names = [name, *([bare] if bare != name else [])]
        # "Euros" is in no name either, ESPN's being "EURO", so a closing plural "s" is tried without once none of those has found anything
        return names + [each[:-1] for each in names if each.lower().endswith("s")]

    def without_years(name):
        """name without a year or season at its end and at its front, behind a "the" or not; name as it is where only years, seasons and a "the" would be left, for a name that is only a year says nothing."""
        # "the 2026 World Cup" keeps its "the", which tries() takes off as it does for any name
        cut = re.sub(rf"^(\s*the\s+)?{YEAR}\s+", r"\1", name, flags=re.IGNORECASE)
        cut = re.sub(rf"\s+{YEAR}$", "", cut)
        return cut if any(letter.isalpha() for letter in re.sub(r"^\s*the\b", "", cut, flags=re.IGNORECASE)) else name

    # "Euro 2028" is in no name either, so a year at the end, and one at the front ("the 2026 World Cup"), goes once nothing found the name with it
    undated = without_years(text)
    found = next(filter(None, map(look, [*tries(text), *(tries(undated) if undated != text else [])])), None)
    return (found[0], found[1]) if found else None


def standings(slug):
    """A league's table as groups of rows (a cup gives none), each row keeping the team's id."""

    def build():
        groups = []
        body = fetch(f"{STANDINGS}/{slug}/standings")
        # A group with no name is called for its league, or its slug: the answers always say what a group is called
        league = body.get("name") or slug
        for child in body.get("children", []):
            rows = []
            for entry in child["standings"]["entries"]:
                stats = {stat["name"]: stat.get("value") for stat in entry["stats"]}
                team = entry["team"]
                short, full = names(team)
                rows.append({
                    "rank": int(stats.get("rank") or 0),
                    "id": str(team["id"]),
                    "team": short,
                    "team_name": full,
                    "played": int(stats.get("gamesPlayed") or 0),
                    "won": int(stats.get("wins") or 0),
                    "drawn": int(stats.get("ties") or 0),
                    "lost": int(stats.get("losses") or 0),
                    "gd": int(stats.get("pointDifferential") or 0),
                    "points": int(stats.get("points") or 0),
                })
            groups.append({"name": child.get("name") or league, "rows": sorted(rows, key=lambda row: row["rank"])})
        return groups

    return cached("table:" + slug, 30 * MINUTE, build)


def team_matches(team):
    """A team's coming fixtures and latest results in every competition, and the leagues they are in."""

    def build():
        base = f"{SITE}/all/teams/{team['id']}/schedule"
        coming = [match(event) for event in fetch(base + "?fixture=true").get("events", [])]
        played = [match(event) for event in fetch(base).get("events", [])]
        # A called-off match is neither a fixture nor a result, but BBC may still show it to come, so its kick-off is kept for fill_in, and the match for team_view, which says one of today or tomorrow
        off = sorted(m["kickoff"] for m in (*coming, *played) if m["phase"] == "off")
        called = sorted({m["id"]: m for m in (*coming, *played) if m["phase"] == "off"}.values(), key=lambda m: m["kickoff"])
        coming = sorted((m for m in coming if m["state"] != "post" and m["phase"] != "off"), key=lambda m: m["kickoff"])
        played = sorted((m for m in played if m["state"] == "post" and m["phase"] != "off"), key=lambda m: m["kickoff"], reverse=True)
        now = datetime.now(timezone.utc)
        before = (cache.get("matches:" + team["id"]) or {}).get("data") or {}
        # ESPN drops a match from the fixtures at kick-off and lists no result until it is over, so its competition is kept for a day from what was known before
        known = [{"kickoff": m["kickoff"], "slug": m.get("slug", ""), "league": m.get("league", "")} for m in before.get("next", [])] + before.get("started", [])
        started = list({(m["kickoff"], m["slug"]): m for m in known if timedelta(0) < now - when(m["kickoff"]) < timedelta(days=1)}.values())
        leagues = {}
        # Only recent results count, so a tournament that ended months ago drops out
        for m in coming + played[:3] + started:
            # Friendlies would pull in hundreds of matches nobody follows
            if m["slug"] and "friendly" not in m["slug"]:
                leagues.setdefault(m["slug"], m["league"])
        # The underscore marks what is only for the script, as a match's round is, and never printed
        return {"next": coming[:KEPT], "last": played[:KEPT], "leagues": list(leagues.items()), "started": started, "_off": off, "_called_off": called}

    return cached("matches:" + team["id"], 30 * MINUTE, build)


def season_results(team, year=None):
    """The team's results in a season, in every competition and newest first as match() gives them, and the season ESPN says it gave (None where it names none); year None is the current season. Never kept, for a season is 600 KB."""
    url = f"{SITE}/all/teams/{team['id']}/schedule" + ("" if year is None else f"?season={year}")
    body = fetch(url, SEASON_TIMEOUT)
    played = [match(event) for event in body.get("events", [])]
    results = sorted((m for m in played if m["state"] == "post" and m["phase"] != "off"), key=lambda m: m["kickoff"], reverse=True)
    given = (body.get("requestedSeason") or {}).get("year")
    return results, given if isinstance(given, int) else None


def season_of(day):
    """The year the season holding a local YYYYMMDD day began in: a season begins in July."""
    year = int(day[:4])
    return year if int(day[4:6]) >= 7 else year - 1


def board_life(matches):
    """How long a scoreboard's matches can be kept: seconds if one is on or about to be, hours if all are played."""
    now = datetime.now(timezone.utc)
    for m in matches:
        ahead = when(m["kickoff"]) - now
        # In play, or about to be: fetch on every scan so the score keeps up
        if m["state"] == "in" or (m["state"] == "pre" and timedelta(hours=-3) < ahead < timedelta(minutes=10)):
            return 45
    if matches and all(m["state"] == "post" for m in matches):
        return 6 * HOUR
    return 10 * MINUTE


def with_no_odds(m, event):
    """m, a match taken from a scoreboard as event, marked no_odds where it is to come and ESPN's list of odds for it is missing, empty or only nulls; odds it lists in a shape that cannot be read are not none, so say neither. A team's schedule is not where odds are looked for, so a match from it is left unmarked."""
    listed = event["competitions"][0].get("odds")
    if m["state"] == "pre" and (not listed or (isinstance(listed, list) and all(entry is None for entry in listed))):
        m["no_odds"] = True
    return m


def scoreboard(slug, date):
    def build():
        body = fetch(f"{SITE}/{slug}/scoreboard?dates={date}")
        league = (body.get("leagues") or [{}])[0]
        return [with_no_odds(match(event, league), event) for event in body.get("events", [])]

    return cached(f"board:{slug}:{date}", board_life, build)


def series(competition):
    """Whether a tie played over several matches is settled and the id of the team through, or None for a match that stands alone."""
    tie = competition.get("series")
    if not tie:
        return None
    # Only a plain true counts, as for a match
    through = [str(side["id"]) for side in tie.get("competitors") or [] if side.get("winner") is True]
    return {"completed": tie.get("completed") is True, "through": through[0] if through else None}


def month_board(slug, month):
    """A competition's matches in a month (YYYYMM), and for a cup its rounds and the one it is on."""

    def build():
        body = fetch(f"{SITE}/{slug}/scoreboard?dates={month}")
        league = (body.get("leagues") or [{}])[0]
        # A league's calendar lists days and its season type names the season, so only a list of rounds gives rounds
        entries = ((league.get("calendar") or [{}])[0].get("entries") or []) if league.get("calendarType") == "list" else []
        rounds = [{key: entry.get(key) for key in ("label", "value", "startDate", "endDate")} for entry in entries]
        stage = (league.get("season") or {}).get("type") or {}
        matches = []
        for event in body.get("events", []):
            found = with_no_odds(match(event, league), event)
            # For the next ask to read: the round the match is in and its tie, which are not printed
            found["_round"] = (event.get("season") or {}).get("type")
            found["_series"] = series(event["competitions"][0])
            matches.append(found)
        return {
            "round": stage.get("name") if rounds else None,
            "round_type": stage.get("type") if rounds else None,
            # ESPN's number for the round, which is a calendar entry's value; a board kept from before this was kept has none
            "_round_id": stage.get("id") if rounds else None,
            "rounds": rounds,
            "knockout": bool(rounds),
            "matches": matches,
        }

    return cached(f"month:{slug}:{month}", lambda board: board_life(board["matches"]), build)


def espn_dates(date):
    """The two ESPN dates a local day's matches can be filed under."""
    before = (datetime.strptime(date, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")
    # ESPN files a match under its US date, so one after the local midnight can sit under the day before
    return before, date


def day_matches(slug, date, zone):
    """A league's matches on one local day."""
    found = {}
    for espn_date in espn_dates(date):
        for m in scoreboard(slug, espn_date):
            if when(m["kickoff"]).astimezone(zone).strftime("%Y%m%d") == date:
                found[m["id"]] = m
    return sorted(found.values(), key=lambda m: m["kickoff"])


def warm(slugs, dates, known=False):
    """Fetches the scoreboards a run needs side by side; one after another takes several seconds. known is for a run that has read from ESPN already, whose address is found."""

    def one(job):
        try:
            scoreboard(*job)
        except FEED_ERRORS:
            # Left for day_matches to meet again and report
            pass

    jobs = sorted({(slug, espn_date) for slug in slugs for date in dates for espn_date in espn_dates(date)})
    # The first goes alone, so the address is known before the rest start together
    alone = [] if known else jobs[:1]
    for job in alone:
        one(job)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(one, jobs[len(alone):]))


def board_match(team, leagues, date, zone):
    """The team's match on one day, looked up on its leagues' scoreboards."""
    for slug, _ in leagues:
        try:
            for m in day_matches(slug, date, zone):
                # ESPN keeps a postponed match on the day's scoreboard; it must not bring the card up as a match to be played
                if team["id"] in (m["home_id"], m["away_id"]) and m.get("phase") != "off":
                    return m
        except FEED_ERRORS:
            stale.append(slug)
    return None


def board_called_off(team, leagues, date, zone):
    """The team's matches called off on one local day, which board_match passes over, from the scoreboards it has read: a copy of any age, so no request is made and nothing is marked stale."""
    found = {}
    for slug, _ in leagues:
        for espn_date in espn_dates(date):
            for m in (cache.get(f"board:{slug}:{espn_date}") or {}).get("data") or []:
                if team["id"] in (m["home_id"], m["away_id"]) and m.get("phase") == "off" and local_day(m, zone) == date:
                    found[m["id"]] = m
    return sorted(found.values(), key=lambda m: m["kickoff"])


def followed(text):
    """The teams the helper asks for, each with the entry that found it, and the entries that found nothing."""
    teams, unknown = [], []
    # A helper nobody has typed in yet reads "unknown" in HA
    for name in (part.strip() for part in text.split(",")):
        if not name or name in ("unknown", "unavailable"):
            continue
        team = find_team(name)
        if team and team["id"] not in [t["id"] for t in teams]:
            # A copy, so the cache never holds what was typed
            teams.append({**team, "asked": name})
        elif not team:
            unknown.append(name)
    return teams, unknown


def team_stale(team, leagues):
    """Whether an old copy stood in for something this team's answer is built from."""
    slugs = {slug for slug, _ in leagues}
    own = {"team:" + team["asked"].lower(), "matches:" + team["id"]}
    boards = tuple(f"board:{slug}:" for slug in slugs)
    return any(key in own or key in slugs or key.startswith(boards) for key in stale)


def line(m, zone, today):
    """A match in a few words, for Nova to read out."""
    kickoff = when(m["kickoff"]).astimezone(zone)
    if m["state"] == "pre":
        day = "" if kickoff.strftime("%Y%m%d") == today else "Tomorrow "
        return f"{day}{kickoff:%H:%M} {m['home']} v {m['away']}"
    return f"{m['home']} {m['home_score']}-{m['away_score']} {m['away']} {m['clock']}".strip()


def days(now, zone):
    """Today, yesterday and tomorrow as local YYYYMMDD days. now is for tests."""
    now = now.astimezone(zone) if now else datetime.now(zone)
    return tuple((now + timedelta(days=offset)).strftime("%Y%m%d") for offset in (0, -1, 1))


def same_match(first, second):
    """Whether two kick-offs are of one match, which ESPN and BBC both list: they are within SAME_MATCH."""
    return abs((when(first) - when(second)).total_seconds()) <= SAME_MATCH


def fill_in(espn, bbc, called_off=()):
    """ESPN's matches for a team, then each of BBC's that ESPN lists no match for within SAME_MATCH of its kick-off; called_off are the kick-offs of ESPN's matches called off, which ESPN lists too, though as nothing (team_view keeps the ones of today and tomorrow apart)."""
    listed = [*(when(m["kickoff"]) for m in espn), *(when(kickoff) for kickoff in called_off)]
    return [*espn, *(m for m in bbc if all(abs((when(m["kickoff"]) - kickoff).total_seconds()) > SAME_MATCH for kickoff in listed))]


def bbc_for(teams, today, zone, reuse=False):
    """Each team's matches on BBC Sport by the team's id, for the teams BBC has; today is a local YYYYMMDD day in zone. BBC fails quietly, so a team it cannot be had for has none and nothing is marked stale. With reuse, only a page with no copy at all is read."""
    day = datetime.strptime(today, "%Y%m%d").date()
    found = {}
    for team in teams:
        try:
            found[team["id"]] = bbc_team(team, day, reuse)
        except FEED_ERRORS:
            # Left to ESPN alone, as for a team BBC has not heard of
            pass
    # Every team's pages at once, in one pool and not one for each
    bbc_prefetch([url for team in teams if found.get(team["id"]) for url in bbc_due(found[team["id"]]["address"], day, reuse)])
    matches = {}
    for team in teams:
        if found.get(team["id"]):
            try:
                matches[team["id"]] = bbc_matches(team, day, zone, reuse)
            except FEED_ERRORS:
                pass
    return matches


def team_view(team, matches, today, yesterday, zone, bbc=(), now=None):
    """A team's match now, and its coming and played matches without that one, from ESPN's fixtures, results and scoreboards, with BBC's matches filled in where ESPN lists none. A match called off that kicks off today is the match now, if no match is to be played, and one that kicks off tomorrow heads the matches to come; one further off or past is neither. now is for tests."""
    # ESPN drops a match from the team's fixtures at kick-off and lists the result hours later,
    # so today's and yesterday's come from the scoreboard
    current = board_match(team, matches["leagues"], today, zone)
    called = board_called_off(team, matches["leagues"], today, zone)
    recent = board_match(team, matches["leagues"], yesterday, zone)
    taken = {m["id"] for m in (current, recent) if m}
    # A match still in play after midnight is the team's match now, not yesterday's
    if not current and recent and recent["state"] == "in":
        current = recent
    coming = [m for m in matches["next"] if m["id"] not in taken]
    played = [m for m in matches["last"] if m["id"] not in taken]
    if recent and recent["state"] == "post":
        played.insert(0, recent)
    listed = [m for m in (current, recent, *matches["next"], *matches["last"]) if m]
    # A full list of ESPN's has been cut, so a match beyond its last is one ESPN has and is not listing, and BBC's copy of it is not one to fill in
    last_fixture = matches["next"][KEPT - 1]["kickoff"] if len(matches["next"]) >= KEPT else None
    last_result = matches["last"][KEPT - 1]["kickoff"] if len(matches["last"]) >= KEPT else None
    bbc = [m for m in bbc if not ((m["state"] == "pre" and last_fixture and m["kickoff"] > last_fixture) or (m["state"] == "post" and last_result and m["kickoff"] < last_result))]
    tomorrow = (datetime.strptime(today, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
    moment = now or datetime.now(timezone.utc)
    # A copy kept from before the kick-offs were kept has none; today's scoreboard may call off a match its schedule does not
    off_kickoffs = [*matches.get("_off", []), *(m["kickoff"] for m in called)]
    # BBC's call-off of a match ESPN does not call off is the one that stands, whether ESPN lists it to come or not at all, so ESPN's copy that is to come goes; ESPN's call-off has BBC's copy of it left out by fill_in
    bbc_off = [m for m in bbc if m["phase"] == "off" and not any(same_match(m["kickoff"], kickoff) for kickoff in off_kickoffs)]
    for m in bbc_off:
        if current and current["state"] == "pre" and same_match(m["kickoff"], current["kickoff"]):
            current = None
        coming = [c for c in coming if not (c["state"] == "pre" and same_match(m["kickoff"], c["kickoff"]))]
    # ESPN's come first in what fill_in gives, so what follows them is BBC's
    added = fill_in(listed, bbc, off_kickoffs)[len(listed):]
    for m in added:
        # A called-off match is neither a fixture nor a result; the ones that are said are kept below
        if m["phase"] == "off":
            continue
        day = local_day(m, zone)
        # Still to come when its day is gone or it kicked off long ago can only be an old copy's
        if m["state"] == "pre" and (day < today or when(m["kickoff"]) < moment - timedelta(seconds=LATE_PRE)):
            continue
        # A match of today is the match now whatever its state, as ESPN's is, so Nova can say full time; so is one in play after midnight
        if not current and (day == today or (m["state"] == "in" and day == yesterday)):
            current = m
        elif m["state"] == "pre":
            coming.append(m)
        elif m["state"] == "post":
            played.append(m)
    # A match called off is neither a fixture nor a result, but one of today's or tomorrow's is said, with its word: ESPN's, from the scoreboard and the schedule, then BBC's. Today's is the match now only where none is to be played, and tomorrow's is sorted in among the matches to come
    off = {m["id"]: m for m in [*matches.get("_called_off", []), *called, *bbc_off] if local_day(m, zone) in (today, tomorrow)}
    # The schedule is kept for half an hour, and the scoreboard can call off a match it still lists to come; but only at the time it was called off, for ESPN rearranges a match under its id, and the one to be played at its new time stays
    coming = [c for c in coming if not (c["id"] in off and same_match(c["kickoff"], off[c["id"]]["kickoff"]))]
    for m in off.values():
        word = m.get("_off_word") or off_word(m.get("clock") or "")
        kept = {key: value for key, value in m.items() if key not in ("odds", "no_odds")}
        # Over, as BBC's is whatever its status says, so the card shows its word and nothing counts it in play
        kept.update(clock=word, state="post")
        # ESPN gives a match that did not start 0-0, and only one abandoned in play has a score
        if word != "Abandoned":
            kept.update(home_score=None, away_score=None)
        if local_day(kept, zone) == today:
            current = current or kept
        else:
            coming.append(kept)
    if added or off:
        coming.sort(key=lambda m: m["kickoff"])
        played.sort(key=lambda m: m["kickoff"], reverse=True)
    # A match of BBC's own in the view is how an ask is told that BBC fills in this team's league matches; no page has one in a close season, so it is remembered, with BBC's address and id, which those pages do not give either
    found = (cache.get("bbcteam:" + team["id"]) or {}).get("data")
    # A friendly is not a league match, and BBC lists the friendlies of any club (by its name for the tournament)
    if found and any(m["id"].startswith("bbc:") and m["phase"] != "off" and "friendl" not in m["league"].lower() for m in [*([current] if current else []), *coming, *played]):
        cache["bbcfilled:" + team["id"]] = {"at": time.time(), "life": BBC_FILLED_LIFE, "data": found}
    return current, coming, played


def answer(text, zone, now=None, card_days=CARD_DAYS):
    """The sensor's answer: each followed team's matches, and the rows for the card, which hold a team's next match only if it is within card_days. now is for tests."""
    teams, unknown = followed(text)
    today, yesterday, tomorrow = days(now, zone)
    moment = now or datetime.now(timezone.utc)
    until = moment + timedelta(days=card_days)
    out = {"count": len(teams), "live": 0, "next_kickoff": None, "soon": [], "rows": [], "teams": [], "unknown": unknown}
    # Changes every run, so Home Assistant writes the sensor each time and its age is when this last answered
    out["checked"] = moment.astimezone(timezone.utc).isoformat(timespec="seconds")
    found = {team["id"]: team_matches(team) for team in teams}
    warm({slug for matches in found.values() for slug, _ in matches["leagues"]}, (yesterday, today))
    # After ESPN's, so BBC's reads never hold up what ESPN gives
    bbc = bbc_for(teams, today, zone)
    soon, later = {}, {}
    views = {team["id"]: team_view(team, found[team["id"]], today, yesterday, zone, bbc.get(team["id"], ()), now) for team in teams}
    called = [m for current, coming, _ in views.values() for m in [current, *coming] if m and m.get("phase") == "off"]

    def place(m):
        """Where a match stands among the card's: by its id, and apart from the same match called off, which ESPN keeps under the id of the match it is rearranged as."""
        return m["id"], m.get("phase") == "off"

    def overruled(m):
        """Whether the match m, to come, is one that another view has called off: the schedules of two followed teams that play each other can disagree, and the call-off wins, as it does in team_view. A match to be played at another time under the id is the match rearranged."""
        return m["state"] == "pre" and any(m["id"] == off["id"] and same_match(m["kickoff"], off["kickoff"]) for off in called)

    for team in teams:
        current, coming, played = views[team["id"]]
        if current and not overruled(current):
            soon[place(current)] = current
        # A match called off, which only today's and tomorrow's are, is a row on the card and no match to come: the next kick-off and the card's next match are the first that will be played
        soon.update({place(m): m for m in coming if m.get("phase") == "off"})
        upcoming = [m for m in ([current] if current and current["state"] == "pre" else []) + coming if m.get("phase") != "off" and not overruled(m)]
        if upcoming:
            out["next_kickoff"] = min(filter(None, [out["next_kickoff"], upcoming[0]["kickoff"]]))
            if when(upcoming[0]["kickoff"]).astimezone(zone).strftime("%Y%m%d") == tomorrow:
                soon[place(upcoming[0])] = upcoming[0]
            # Only a match soon enough is a row, so a team with nothing for months is not on the card
            if when(upcoming[0]["kickoff"]) < until:
                later[place(upcoming[0])] = upcoming[0]
        entry = {**team}
        if current:
            entry["now"] = current
        # Always said, true or false, so a script that marks nothing can be told from one with nothing to mark
        entry.update(next=coming[:3], last=played[:3], stale=team_stale(team, found[team["id"]]["leagues"]))
        out["teams"].append(entry)
    # A match called off is a row on the card and no more: it is neither in play nor among the soon lines
    playing = [m for m in soon.values() if m.get("phase") != "off"]
    # Counted per match, so two followed teams playing each other are one live match
    out["live"] = sum(m["state"] == "in" for m in playing)
    out["soon"] = [line(m, zone, today) for m in sorted(playing, key=lambda m: m["kickoff"])]
    # For the football card: today's and tomorrow's matches, then each team's next match within card_days
    matches = {**soon, **{key: m for key, m in later.items() if key not in soon}}
    out["rows"] = sorted(matches.values(), key=lambda m: (place(m) not in soon, m["kickoff"]))
    out["stale"] = bool(stale)
    return out


def full_name(team):
    """The team's full name from ESPN's page for it, or None where that is the name it goes by or cannot be had."""

    def build():
        return fetch(f"{SITE}/all/teams/{team['id']}")["team"]["displayName"]

    try:
        full = cached("full:" + team["id"], 30 * DAY, build)
    except FEED_ERRORS:
        return None
    return None if full == team["name"] else full


def table_rows(team, leagues):
    """The team's row in each of its leagues' tables, with the league, its group and how many are in the group."""
    found = []
    for slug, league in leagues:
        try:
            groups = standings(slug)
        except FEED_ERRORS:
            # A cup, or a table out of reach, is left out
            continue
        mine = next(((group, row) for group in groups for row in group["rows"] if row["id"] == team["id"]), None)
        if mine:
            group, row = mine
            found.append({
                "league": league,
                "group": group["name"],
                "rank": row["rank"],
                "of": len(group["rows"]),
                **{key: row[key] for key in ("played", "won", "drawn", "lost", "gd", "points")},
            })
    return found


def on_board(team, m, zone):
    """A fixture as its day's scoreboard has it, which carries the odds; as it is where there is no such match or no scoreboard."""
    # BBC's competitions are on no ESPN scoreboard, and BBC gives no ground or prices
    if m["id"].startswith("bbc:"):
        return m
    day = when(m["kickoff"]).astimezone(zone).strftime("%Y%m%d")
    mark = len(stale)
    found = board_match(team, [(m["slug"], m["league"])], day, zone)
    if not (found and found["id"] == m["id"]):
        return m
    # An old copy standing in for the board cannot say there are no odds, and the answer is not marked stale for it; a copy, for the cache holds this one
    if len(stale) > mark:
        return {key: value for key, value in found.items() if key != "no_odds"}
    return found


def followed_entry(team, text):
    """The helper's entry for the team, None where it is not followed; text is the followed teams. An old copy that stood in for the helper's teams is no part of an answer."""
    mark = len(stale)
    try:
        entry = next((t for t in followed(text)[0] if t["id"] == team["id"]), None)
    except FEED_ERRORS:
        # Not known, and the key must always be there; the worst a wrong false does is offer to follow a team already followed
        entry = None
    del stale[mark:]
    return entry


def look_up(name, text, zone, now):
    """The team asked about, the helper's entry for it (None where it is not followed), its matches and leagues, and its match now, coming and played as the sensor works them out; None for a team not found. text is the followed teams, and now is for tests."""
    team = find_team(name)
    if not team:
        return None
    today, yesterday, _ = days(now, zone)
    # Worked out first, for BBC is read for a followed team only
    entry = followed_entry(team, text)
    matches = team_matches(team)
    warm({slug for slug, _ in matches["leagues"]}, (yesterday, today))
    # The helper's entry for the team, for its name is one that BBC may know it by. The sensor keeps BBC's pages, and Nova will not wait for them
    bbc = bbc_for([entry], today, zone, reuse=True).get(team["id"], ()) if entry else ()
    return team, entry, matches, *team_view(team, matches, today, yesterday, zone, bbc, now)


def team_said(team, entry):
    """The answer's team: its id, the name the sensor lists it by, its full name where that differs, and whether the helper follows it."""
    # The name the sensor lists the team by, which finds the same team when it is typed into the helper
    who = {"id": team["id"], "name": team["name"], "full_name": full_name(team), "followed": entry is not None}
    return {key: value for key, value in who.items() if value is not None}


def ask_team(name, text, zone, now=None):
    """The answer to "tell me about this team"; text is the followed teams, and now is for tests."""
    found = look_up(name, text, zone, now)
    if not found:
        return {"unknown": [name]}
    team, entry, matches, current, coming, played = found
    # Only what the answer is built from can make it stale. The rest below is left out or falls back when it fails,
    # and a copy that stood in for it is forgotten
    mark = len(stale)
    coming = coming[:5]
    # The odds are only on the scoreboard, so only the first two fixtures are looked up there, and a match called off, which has none, is not one of them
    for number in [number for number, m in enumerate(coming) if m.get("phase") != "off"][:2]:
        coming[number] = on_board(team, coming[number], zone)
    out = {"team": team_said(team, entry)}
    if current:
        out["now"] = current
    out.update(next=coming, last=played[:5], tables=table_rows(team, matches["leagues"]))
    del stale[mark:]
    return out


def lineup_match(current, coming, played, now):
    """The match whose line-ups are asked for: the one in play; else the next if it kicks off within LINEUP_WINDOW; else the last if it kicked off within it; else the next however far off; None for none. A match called off today is the one, and one called off ahead is the next where it comes first: it has no line-ups, and the answer then says it is off rather than giving another match's."""
    # Asked on its day, the team's line-up is of the match that won't be played, which Nova says is off
    if current and current.get("phase") == "off":
        return current
    if current and current["state"] == "in":
        return current
    # A match of today is the match now whatever its state, so it is the next or the last by that
    upcoming = ([current] if current and current["state"] == "pre" else []) + coming
    over = ([current] if current and current["state"] == "post" else []) + played
    if upcoming and (when(upcoming[0]["kickoff"]) - now).total_seconds() <= LINEUP_WINDOW:
        return upcoming[0]
    if over and (now - when(over[0]["kickoff"])).total_seconds() <= LINEUP_WINDOW:
        return over[0]
    return upcoming[0] if upcoming else None


def summary_life(m):
    """How long ESPN's summary of the match m is kept: a minute while it is in play or kicks off within three hours, six hours once it is over, else half an hour."""
    if m["state"] == "in" or (m["state"] == "pre" and when(m["kickoff"]) - datetime.now(timezone.utc) < timedelta(hours=3)):
        return MINUTE
    return 6 * HOUR if m["state"] == "post" else 30 * MINUTE


def commentary_notes(body):
    """The lines of a summary's commentary that are notes, in order, each with its minute and ESPN's sentence; a line with no minute is left out, for Nova refuses an empty one; none where the commentary is in a shape that cannot be read."""
    try:
        found = []
        for line in body.get("commentary") or []:
            text = line.get("text")
            minute = (line.get("time") or {}).get("displayValue")
            if isinstance(text, str) and isinstance(minute, str) and minute.strip() and any(note.lower() in text.lower() for note in NOTES):
                found.append({"minute": minute, "text": text})
        return found
    except FEED_ERRORS:
        # An extra for an ask only, and the same summary gives the line-ups, which an odd line must not fail
        return []


def summary(event_id, m, read=True):
    """The rosters and the notes in ESPN's summary of the match m, whose id is event_id, with only what the line-ups and the match are read from. Without read, the copy there is, of any age, or None."""

    def build():
        body = fetch(f"{SITE}/all/summary?event={event_id}")
        # The whole summary runs to 200 KB, and the cache file is read and written on every run
        return {"rosters": [
            {
                "team": {"id": str(roster["team"]["id"]), "displayName": roster["team"]["displayName"]},
                "formation": roster.get("formation"),
                "roster": [{"athlete": {"displayName": player["athlete"]["displayName"]}, "starter": player.get("starter") is True} for player in roster.get("roster") or []],
            }
            for roster in body.get("rosters") or []
        ], "notes": commentary_notes(body)}

    if not read:
        return (cache.get(f"summary:{event_id}") or {}).get("data")
    return cached(f"summary:{event_id}", summary_life(m), build)


def sides(body, m):
    """The match m's sides whose line-up is out, from a summary's rosters, named as m names them. A side is its team, the full name where that differs, its formation where given, and the names of its starters, in ESPN's order, and of the rest, its bench."""
    # By id, for the rosters need not come in the match's order; ESPN gives a roster's team no short name, so its own is used only for a team the match does not list
    named = {m["home_id"]: (m["home"], m["home_name"]), m["away_id"]: (m["away"], m["away_name"])}
    found = []
    for roster in body.get("rosters") or []:
        players = roster.get("roster") or []
        starters = [player["athlete"]["displayName"] for player in players if player.get("starter") is True]
        if not starters:
            continue
        team, full = named.get(str(roster["team"]["id"]), (roster["team"]["displayName"], None))
        side = {
            "team": team,
            "team_name": full,
            "formation": roster.get("formation"),
            "starters": starters,
            "bench": [player["athlete"]["displayName"] for player in players if player.get("starter") is not True],
        }
        found.append({key: value for key, value in side.items() if value is not None})
    return found


def find_match(name, text, zone, now, pick):
    """The team asked about, the helper's entry for it and the match pick(current, coming, played) chooses from its matches, None where it has none; None for a team not found. text is the followed teams, and now is for tests."""
    found = look_up(name, text, zone, now)
    if not found:
        return None
    team, entry, _, current, coming, played = found
    return team, entry, pick(current, coming, played)


def without_kicks(notes, m):
    """notes less a shoot-out's kicks: in a match m settled on penalties, or in a shoot-out (its phase), a line on a penalty saved or missed that is clocked past 90' is a kick, as it is among the events; the notes may have been kept from before the shoot-out."""
    if m.get("shootout") is None and m.get("phase") != "penalties":
        return notes
    return [note for note in notes if not (past_ninety(note["minute"]) and any(kick in note["text"].lower() for kick in ("penalty saved", "penalty missed")))]


def match_summary(m, read=True):
    """ESPN's summary of the match m, or None for no match or one of BBC's, which has no summary. Without read, only a copy is used, of any age, as where a read fails."""
    return summary(m["id"], m, read) if m and not m["id"].startswith("bbc:") else None


def team_answer(team, entry):
    """The start of an answer about one of a team's matches, which says who the team is."""
    # The rest falls back when it fails, and a copy that stood in for it is forgotten
    mark = len(stale)
    out = {"team": team_said(team, entry)}
    del stale[mark:]
    return out


def ask_lineups(name, text, zone, now=None):
    """The answer to "who is starting for this team": its match in play, else its next or last, and the sides whose line-up is out; text is the followed teams, and now is for tests."""
    moment = now or datetime.now(timezone.utc)
    found = find_match(name, text, zone, now, lambda current, coming, played: lineup_match(current, coming, played, moment))
    if not found:
        return {"unknown": [name]}
    team, entry, chosen = found
    # The summary is what the answer is built from, so an old copy of it makes the answer stale; a match called off has none to read
    body = match_summary(chosen) if chosen and chosen.get("phase") != "off" else None
    out = team_answer(team, entry)
    if chosen:
        out["match"] = chosen
    lined_up = sides(body, chosen) if body else []
    if lined_up:
        out["sides"] = lined_up
    return out


def happened_match(current, coming, played, date, today, zone):
    """The match asked about: given a day (YYYYMMDD), the team's match on it, the one in play too, None for none; else the one in play; else its last, which is its latest result, or its match of today once that is over. today is a local YYYYMMDD day."""
    # A day asked about is the day's match even while another is in play, which is found by its own day, and a match in play is today's whatever day it kicked off, as the sensor counts it
    if date:
        return next((m for m in [*([current] if current else []), *coming, *played] if local_day(m, zone) == date or (m is current and m["state"] == "in" and date == today)), None)
    if current and current["state"] == "in":
        return current
    # A match called off is no result, and is only found by its day
    over = ([current] if current and current["state"] == "post" and current.get("phase") != "off" else []) + played
    return over[0] if over else None


def opponent(m, team):
    """The side of the match m that is not the team's: its id, short name and full name (None where the same)."""
    side = "away" if m["home_id"] == team["id"] else "home"
    return m[side + "_id"], m[side], m[side + "_name"]


def without_fc(name):
    """name without a closing "FC" or "AFC" word, dots or not, which BBC leaves off ("Oxford City F.C." is "Oxford City"); a leading one, as in "FC United" or "AFC Wimbledon", is part of the name, and a name that is only "FC" stays whole."""
    # The cut needs a space before it, so it is never a name's first word
    return re.sub(r"\s+(?:a\.?)?f\.?c\.?$", "", name.strip(), flags=re.IGNORECASE)


def plays_against(m, team, other, said):
    """Whether the match m is of the team against the team asked about, said in those words and found by ESPN as other (None where it has none): by ESPN's id, or for a match of BBC's, where the other side's id is BBC's own, by its names, which are the other's as said or as found, with or without a closing "FC"."""
    if other and other["id"] in (m["home_id"], m["away_id"]):
        return True
    ident, short, full = opponent(m, team)
    if not ident.startswith("bbc:"):
        return False
    wanted = {plain(without_fc(name)) for name in (said, other["name"] if other else "")} - {""}
    return bool(wanted & ({plain(without_fc(short)), plain(without_fc(full or ""))} - {""}))


def kept_matches(current, played):
    """The matches kept that a meeting is looked for among: the one in play or over, then the latest results; a match called off is no meeting."""
    return ([current] if current and current["state"] in ("in", "post") and current.get("phase") != "off" else []) + played


def kept_meeting(team, other, said, current, played):
    """The match in play of team against the team asked about, else the latest result, among the matches kept; None for none."""
    return next((m for m in kept_matches(current, played) if plays_against(m, team, other, said)), None)


def near_names(rivals, said, other):
    """Up to NEAREST names of the opponents in rivals, each as opponent() gives it (id, short name, full name), that are closest to said, the team asked about as it was asked: those whose name is NEAR or more by difflib's ratio of the plain names with a closing "FC" cut, or whose short name is NEAR_SHORT or more, closest first (a team by the better of its two, equally close by name), each as the full name where it has one. The same team listed twice, as ESPN and BBC list it under ids of their own, is given once, and never the team found as the other team (other, as the answer says it, None for none) or a team that goes by the name asked. An empty list for none."""

    def called(*names):
        """What the names go by: plain, and without a closing "FC"."""
        return {plain(without_fc(name)) for name in names if name} - {""}

    asked = plain(without_fc(said))
    ruled_out = called(said, *((other["name"], other.get("full_name")) if other else ()))
    teams = []
    for ident, short, longer in rivals:
        goes_by = called(short, longer)
        # A fixture or a match called off against the team asked about is no meeting, and its team is no other name for it
        if not goes_by or goes_by & ruled_out or (other and ident == other["id"]):
            continue
        given = (longer if called(longer) else short).strip()
        # ESPN's team and BBC's for the same club have ids of their own, but BBC's full name is ESPN's, or its short name is
        same = next((team for team in teams if ident in team["ids"] or goes_by & team["goes_by"]), None)
        if not same:
            same = {"ids": set(), "goes_by": set(), "shorts": set(), "given": given, "full": bool(called(longer))}
            teams.append(same)
        same["ids"].add(ident)
        same["goes_by"] |= goes_by
        same["shorts"] |= called(short)
        if called(longer) and not same["full"]:
            same.update(given=given, full=True)

    def likeness(name):
        """How close a plain name is to the name asked, from 0 to 1."""
        return difflib.SequenceMatcher(None, asked, name).ratio()

    close = []
    for team in teams:
        # The name given is near at NEAR, and a short name, which may be the name given, at NEAR_SHORT
        given = likeness(plain(without_fc(team["given"])))
        ratios = ([given] if given >= NEAR else []) + [ratio for ratio in map(likeness, team["shorts"]) if ratio >= NEAR_SHORT]
        if ratios:
            close.append((-max(ratios), team["given"].lower(), team["given"]))
    return [name for *_, name in sorted(close)][:NEAREST]


def warm_day(m, zone):
    """Fetches the scoreboards of an older match's day together, for ESPN files it under two dates and on_board would read them one after the other."""
    if m["slug"]:
        warm({m["slug"]}, (local_day(m, zone),), known=True)


def last_meeting(team, other, today, zone, rivals=None):
    """The latest result of team against the ESPN team other, and how many seasons were looked through, in the schedule of this season and of each before it, as many as SEASONS and SEASON_BUDGET allow; None for the match where there is none. rivals, a list, gets the opponent (see opponent) of each result looked through. today is a local YYYYMMDD day."""
    looked, year, seen = 0, None, set()
    while looked < SEASONS:
        # The first season is always read, or the answer would have looked through none; the budget stops the rest, and the answer is then stale, as it could not look as far as it says
        if looked and time.monotonic() - STARTED >= SEASON_BUDGET:
            stale.append(f"seasons:{team['id']}")
            break
        try:
            results, given = season_results(team, year)
        except FEED_ERRORS:
            # With none looked through there is no answer to give, so this is an error; after some, what was looked through stands
            if not looked:
                raise
            stale.append(f"seasons:{team['id']}")
            break
        # For a national side ESPN ignores the season and gives its one list again, which has been looked through: by the season it names, or by every match in it being known already
        if year is not None and (given != year or (results and all(m["id"] in seen for m in results))):
            break
        looked += 1
        found = next((m for m in results if other["id"] in (m["home_id"], m["away_id"])), None)
        if found:
            warm_day(found, zone)
            return found, looked
        if rivals is not None:
            rivals.extend(opponent(m, team) for m in results)
        seen.update(m["id"] for m in results)
        year = (season_of(today) if given is None else given) - 1
    return None, looked


def on_day(results, date, zone):
    """The result on the local YYYYMMDD day date, of those there are, that is not a friendly, else the one that kicked off later; None for none."""
    return max((m for m in results if local_day(m, zone) == date), key=lambda m: ("friendly" not in m["slug"], m["kickoff"]), default=None)


def day_in_season(team, date, zone):
    """The team's result on a local YYYYMMDD day, from the schedule of the season holding that day, and where that has none, from the one of the day's own year, which a league that plays through a calendar year has it in; None for none."""
    season = season_of(date)
    results, given = season_results(team, season)
    found = on_day(results, date, zone)
    year = int(date[:4])
    # A season ESPN did not name is a national side's one list, which has been looked through whole
    if not found and year != season and given == season:
        if time.monotonic() - STARTED >= SEASON_BUDGET:
            stale.append(f"seasons:{team['id']}")
        else:
            try:
                found = on_day(season_results(team, year)[0], date, zone)
            except FEED_ERRORS:
                stale.append(f"seasons:{team['id']}")
    if found:
        warm_day(found, zone)
    return found


def beyond_kept(matches, date, today, zone):
    """Whether a day with no match among the matches kept is to be looked for in a season: it is before today, no further back than the seasons an ask looks through, and older than the fifth latest of ESPN's results, or ESPN lists fewer than five."""
    last = matches["last"]
    return date < today and season_of(today) - SEASONS < season_of(date) and (len(last) < KEPT or date < local_day(last[KEPT - 1], zone))


def opponent_said(m, team):
    """The team the match m is against as its own data names it, for a side that only BBC knows: its id, name and full name where that differs."""
    ident, short, full = opponent(m, team)
    return {key: value for key, value in {"id": ident, "name": short, "full_name": full, "followed": False}.items() if value is not None}


def bbc_older_team(entry):
    """BBC Sport's address and id for a followed team whose league matches come from BBC Sport, which is one with a match of BBC's own among its matches (see team_view) at any run in the last BBC_FILLED_LIFE; None for any other team. entry is the helper's entry for the team, None where it is not followed."""
    marker = cache.get("bbcfilled:" + entry["id"]) if entry else None
    return marker["data"] if fresh(marker) else None


def bbc_kept(entry, here, today, zone):
    """BBC Sport's matches for the followed team on the pages the sensor keeps, whole, and whether the pages that can hold a past meeting could be had, which are today's (this month's results end yesterday, so a result from earlier today is on it alone), this month's results and last month's: team_view leaves out the results older than ESPN's fifth latest, and a meeting can be one of them. They are read by BBC's address and id for the team (here), which the marker has where the pages have no match, as in a close season, and bbc_team finds the team on none of them. Where bbc_team has the address the sensor renews the pages each minute and a copy of any age is taken; where it has not, nothing does, and a copy past its life is read again, and stands in only if that fails. A page with no copy is read inside SEASON_BUDGET, as the older months are, and not BBC's own time, which ESPN's seasons may have used. today is a local YYYYMMDD day."""
    day = datetime.strptime(today, "%Y%m%d").date()
    unread = []
    renewed = bool((cache.get("bbcteam:" + entry["id"]) or {}).get("data"))
    matches = bbc_matches(entry, day, zone, reuse=renewed, found=here, unread=unread, budget=SEASON_BUDGET)
    # Today's page, this month's results page and last month's: this month's fixtures and next month's hold only matches to come
    pages = bbc_pages(here["address"], day)
    return matches, not {pages[0], pages[2], pages[4]} & set(unread)


def bbc_meeting(team, here, other, said, months, kept, rivals=None):
    """The latest result of team against the team asked about, on BBC Sport's pages the sensor keeps (kept, whole) and then its pages for months (first days, newest first), and the month (YYYY-MM) the search of the months ended in: the match's, else the last read, else None. here is BBC's address and id for the team, and other the team as ESPN found it, or None. rivals, a list, gets the opponent (see opponent) of each match on the pages looked through."""

    def meeting(matches):
        # A match called off is no meeting, as it is in ESPN's results
        return next((m for m in matches if m["state"] == "post" and m["phase"] != "off" and plays_against(m, team, other, said)), None)

    # The sensor's pages are newer than any month, and no month page is read for a match on them
    found = meeting(sorted(kept, key=lambda m: m["kickoff"], reverse=True))
    if found:
        return found, None
    if rivals is not None:
        rivals.extend(opponent(m, team) for m in kept)
    since = None
    for month, matches in bbc_history(here, team, months):
        since = f"{month:%Y-%m}"
        found = meeting(matches)
        if found:
            return found, since
        if rivals is not None:
            rivals.extend(opponent(m, team) for m in matches)
    return None, since


def bbc_day(team, here, day, months, zone, kept):
    """The result of team on a local YYYYMMDD day, from BBC Sport's pages the sensor keeps (kept, whole) or the page for the month holding it if that is among months (first days), and the month (YYYY-MM) of the page; None for the month where it was not read. here is BBC's address and id for the team."""
    found = on_day([m for m in kept if m["state"] == "post" and m["phase"] != "off"], day, zone)
    if found:
        return found, None
    for month, matches in bbc_history(here, team, [month for month in months if f"{month:%Y%m}" == day[:6]]):
        return on_day([m for m in matches if m["state"] == "post" and m["phase"] != "off"], day, zone), f"{month:%Y-%m}"
    return None, None


def ask_match(name, date, text, zone, now=None, against=None):
    """The answer to "what happened in this team's match": its match on the day asked about (YYYYMMDD, None for none), else the match in play, else its last, with its events and, for an ESPN match that has started, ESPN's notes on it when its summary can be had. A day further back than the kept results is read from the season holding it. With against (another team's name) and no day, the latest match of the two instead, with against, the other team as found, shaped as team is, seasons, how many were looked through, and unknown instead where that team is not found; where there is no such match, nearest, up to three of the team's opponents' names closest to the name asked, from the matches looked through (see near_names). For a followed team whose league matches come from BBC Sport, a match of the two older than the sensor's pages, or a day older than them, is looked for on BBC Sport's month pages too, and bbc_since is the month they were read back to; text is the followed teams, and now is for tests."""
    found = look_up(name, text, zone, now)
    if not found:
        return {"unknown": [name]}
    team, entry, matches, current, coming, played = found
    today = days(now, zone)[0]
    chosen, extra = None, {}
    # Only a question about two teams or a day reads further back than the sensor's pages, which a team whose league matches come from BBC Sport has older matches beyond on BBC's month pages
    here = bbc_older_team(entry) if against or date else None
    months = bbc_months(datetime.strptime(today, "%Y%m%d").date()) if here else []
    # A day asked about wins over a team asked against
    if against and not date:
        other = find_team(against)
        # Its full name is one more read from ESPN, so it is read here, inside the budget, and not after the seasons that run up to it
        said_other = team_answer(other, followed_entry(other, text))["team"] if other else None
        chosen = kept_meeting(team, other, against, current, played)
        # The opponents in every match looked through, which are no new request, for the names nearest the one asked where no meeting is found
        rivals = []
        if chosen:
            extra["seasons"] = 1
        else:
            rivals.extend(opponent(m, team) for m in kept_matches(current, played))
            # ESPN's seasons are listed by its ids, so a team it does not know has none to look through
            if other:
                chosen, extra["seasons"] = last_meeting(team, other, today, zone, rivals)
            if here:
                # A month before the one ESPN's meeting is in has nothing later
                kept, whole = bbc_kept(entry, here, today, zone)
                # A kept page that could not be had ends the search there: what is before it was not looked at, and nothing may say it was
                wanted = [month for month in months if whole and (not chosen or f"{month:%Y%m}" >= local_day(chosen, zone)[:6])]
                later, since = bbc_meeting(team, here, other, against, wanted, kept, rivals)
                if since:
                    extra["bbc_since"] = since
                # BBC lists the matches ESPN does, and the same match is ESPN's, which has its notes
                if later and (not chosen or (when(later["kickoff"]) - when(chosen["kickoff"])).total_seconds() > SAME_MATCH):
                    chosen = later
                    # No season of ESPN's was looked through for a team it does not know
                    extra.setdefault("seasons", 1)
        if other:
            extra["against"] = said_other
        # A team only BBC knows, found among the matches kept or on BBC's older pages
        elif chosen:
            extra["against"] = opponent_said(chosen, team)
        else:
            extra["unknown"] = [against]
        # A name misheard is one of the team's opponents' near it, for the answer to ask back
        near = []
        if not chosen:
            try:
                near = near_names(rivals, against, said_other)
            except FEED_ERRORS:
                # The names are an extra, and a name of an odd shape in a feed must not turn a true not-found answer into an error
                pass
        if near:
            extra["nearest"] = near
    else:
        chosen = happened_match(current, coming, played, date, today, zone)
        # A day to come has no result, and one before the seasons an ask looks through is left alone, as ESPN may have nothing for it
        if date and not chosen and beyond_kept(matches, date, today, zone):
            chosen = day_in_season(team, date, zone)
        # A day further back than the sensor's pages, which ESPN has no match for, is on BBC's month page for it
        if date and not chosen and here:
            kept, whole = bbc_kept(entry, here, today, zone)
            chosen, since = bbc_day(team, here, date, months if whole else [], zone, kept)
            if since:
                extra["bbc_since"] = since
    body = None
    # Only a match that has started has events or notes, and not one called off. A team's schedule lists a match with no events, so it is taken as its day's scoreboard has it, and an old copy of that, or none, makes the answer stale
    if chosen and chosen["state"] != "pre" and chosen.get("phase") != "off":
        chosen = on_board(team, chosen, zone)
        # The summary gives the notes only, an extra: with no copy the answer has none, and an old copy stands in unmarked
        mark = len(stale)
        try:
            # A read that starts after the budget could end after Nova stops waiting, and the notes are an extra, so after it only a copy is used
            body = match_summary(chosen, read=time.monotonic() - STARTED < SEASON_BUDGET)
        except FEED_ERRORS:
            body = None
        del stale[mark:]
    out = team_answer(team, entry)
    if chosen:
        out["match"] = chosen
    out.update(extra)
    # A summary kept from before the notes were kept has none
    notes = without_kicks((body or {}).get("notes") or [], chosen) if chosen else []
    if notes:
        out["notes"] = notes
    return out


def local_day(m, zone):
    """The local YYYYMMDD day a match kicks off on."""
    return when(m["kickoff"]).astimezone(zone).strftime("%Y%m%d")


def holds(entry, moment):
    """Whether a round's dates hold moment; never for a round that has none."""
    return bool(entry["startDate"] and entry["endDate"] and when(entry["startDate"]) <= moment <= when(entry["endDate"]))


def round_at(rounds, moment):
    """The label of the round whose dates hold moment, or None."""
    return next((entry["label"] for entry in rounds if holds(entry, moment)), None)


def ask_competition(name, date, days, text, zone):
    """The answer to "what is on in this competition": its matches over days days from date; text is the followed teams."""
    league = find_league(name)
    if not league:
        return {"unknown": [name]}
    slug, title = league
    # A window of 31 days touches three months at most, and ESPN answers a month in one request
    days = max(1, min(31, days))
    first = datetime.strptime(date, "%Y%m%d")
    window = [(first + timedelta(days=offset)).strftime("%Y%m%d") for offset in range(days)]
    # ESPN files a match under its US date, so one on the first local day can sit under the day before
    months = []
    for day in [(first - timedelta(days=1)).strftime("%Y%m%d"), *window]:
        if day[:6] not in months:
            months.append(day[:6])
    boards = {month: month_board(slug, month) for month in months}
    # Keyed by id, so a match that two months' boards both list is given once
    inside = {m["id"]: m for board in boards.values() for m in board["matches"] if local_day(m, zone) in window}
    matches = sorted(inside.values(), key=lambda m: (m["kickoff"], m["id"]))
    competition = {"slug": slug, "name": title}
    # The round the first match belongs to, or the first day if there is none. Noon, for ESPN's rounds change in the early morning
    moment = when(matches[0]["kickoff"]) if matches else datetime(first.year, first.month, first.day, 12, tzinfo=zone)
    # Not the board's round, which is the one the competition is on now, whatever month was asked for
    round_name = next(filter(None, (round_at(board["rounds"], moment) for board in boards.values())), None)
    if round_name:
        competition["round"] = round_name
    out = {"competition": competition, "from": date, "days": days}
    # Worked out before anything is cut
    match_days = sorted({local_day(m, zone) for m in matches})
    if len(matches) > MOST_MATCHES:
        out["trimmed"] = True
        # Only what the answer is built from can make it stale, and the followed teams only decide what is kept
        mark = len(stale)
        try:
            mine = {team["id"] for team in followed(text)[0]}
        except FEED_ERRORS:
            # Nobody counts as followed, and the soonest matches are kept
            mine = set()
        del stale[mark:]
        keep = sorted(matches, key=lambda m: (m["home_id"] not in mine and m["away_id"] not in mine, m["kickoff"], m["id"]))
        matches = sorted(keep[:MOST_MATCHES], key=lambda m: (m["kickoff"], m["id"]))
    out.update(matches=matches, match_days=match_days)
    return out


def ask_table(name):
    """The answer to "where are they in the table": a competition's groups of rows, without the team ids."""
    league = find_league(name)
    if not league:
        return {"unknown": [name]}
    slug, title = league
    # New rows, for the ids stay in the table that is kept; a full name is only there where it differs from the short one
    groups = [
        {"name": group["name"], "rows": [{k: v for k, v in row.items() if k != "id" and v is not None} for row in group["rows"]]}
        for group in standings(slug)
    ]
    return {"competition": {"slug": slug, "name": title}, "groups": groups}


def through(matches):
    """The full names of the teams still in after these matches, sorted: a tie's winner once it is settled, else both sides."""
    ties = {}
    # The legs of a tie are the matches between the same two teams
    for m in matches:
        ties.setdefault(frozenset((m["home_id"], m["away_id"])), []).append(m)
    left = set()
    for tie in ties.values():
        sides = {}
        for m in tie:
            sides[m["home_id"]] = m.get("home_name") or m["home"]
            sides[m["away_id"]] = m.get("away_name") or m["away"]
        winner = None
        settled = [m["_series"] for m in tie if m["_series"] and m["_series"]["completed"]]
        if settled:
            winner = settled[0]["through"]
        elif len(tie) == 1 and not tie[0]["_series"] and tie[0]["phase"] == "full_time" and tie[0]["winner"]:
            winner = tie[0]["home_id" if tie[0]["winner"] == "home" else "away_id"]
        # Both stay in where the tie is not settled, or ESPN does not say who won it
        left.update([sides[winner]] if winner in sides else sides.values())
    return sorted(left)


def round_months(entry):
    """The months (YYYYMM) a round's dates run through; none for a round that has no dates."""
    if not (entry["startDate"] and entry["endDate"]):
        return []
    first, last = when(entry["startDate"]), when(entry["endDate"])
    months = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        months.append(f"{year}{month:02d}")
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    return months


def current_round(board, moment):
    """Where in a cup board's rounds the round it is on stands: found by ESPN's number for it, else by its name, else by the dates that hold moment; None if none does."""
    stage = board.get("_round_id")
    tests = (
        # The season type's name is not always the calendar's label ("Group Stage" and "Group"), but its number is the entry's value
        lambda entry: stage is not None and str(entry["value"]) == str(stage),
        lambda entry: board["round"] is not None and entry["label"] == board["round"],
        lambda entry: holds(entry, moment),
    )
    for test in tests:
        for place, entry in enumerate(board["rounds"]):
            if test(entry):
                return place
    return None


def league_phase(matches):
    """Whether a team has two different opponents in matches that are not legs of a tie, as in a league phase, where nobody is knocked out."""
    opponents = {}
    for m in matches:
        if not m["_series"]:
            opponents.setdefault(m["home_id"], set()).add(m["away_id"])
            opponents.setdefault(m["away_id"], set()).add(m["home_id"])
    return any(len(others) > 1 for others in opponents.values())


def ask_left(name, zone, now=None):
    """The answer to "who is left in this cup": the teams in the round it is on, or in the one before when that is not drawn yet. now is for tests."""
    league = find_league(name)
    if not league:
        return {"unknown": [name]}
    slug, title = league
    month = days(now, zone)[0][:6]
    boards = {month: month_board(slug, month)}
    board = boards[month]
    rounds = board["rounds"]
    here = current_round(board, now or datetime.now(timezone.utc))
    competition = {"slug": slug, "name": title}
    # The board's name for the round, which a league has none of, or the calendar's label for the round found by its number, name or dates
    named = board["round"] or (rounds[here]["label"] if here is not None else None)
    if named:
        competition["round"] = named
    # A league, or a competition with no rounds, knocks nobody out
    if not board["knockout"]:
        return {"competition": competition, "knockout": False}
    out = {"competition": competition, "knockout": True}
    if here is None:
        return out

    def read(months):
        for wanted in months:
            if wanted not in boards and len(boards) < MOST_MONTHS:
                boards[wanted] = month_board(slug, wanted)

    def found(keep):
        """The matches of the months read that keep() accepts, once each, soonest first."""
        every = {m["id"]: m for read_board in boards.values() for m in read_board["matches"] if keep(m)}
        return sorted(every.values(), key=lambda m: (m["kickoff"], m["id"]))

    read(round_months(rounds[here]))
    matches = found(lambda m: board["round_type"] is not None and m["_round"] == board["round_type"])
    if matches:
        if league_phase(matches):
            return {"competition": competition, "knockout": False}
        out.update(teams=through(matches), matches=matches)
    elif here > 0:
        before = rounds[here - 1]
        # A match carries the season type's number, which the calendar's entries lack, so the round's dates find its matches; its last months are read first, in case the months run out
        read(reversed(round_months(before)))
        # A match that names no round says nothing of which it is in, and a guess would take every such match in the months read
        kinds = [m["_round"] for m in found(lambda m: holds(before, when(m["kickoff"]))) if m["_round"] is not None]
        if kinds:
            # A rearranged tie of another round can sit in its dates, so the round most of the matches are in is its round
            kind = max(kinds, key=kinds.count)
            earlier = found(lambda m: m["_round"] == kind)
            # A league phase before it knocked nobody out, so there are no winners to name
            if not league_phase(earlier):
                out.update(teams=through(earlier), matches=earlier, from_round=before["label"])
    return out


def walk(node):
    """Every dict inside the answer."""
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for item in node:
            yield from walk(item)


def slim(out):
    """Leaves out what says nothing: no score yet, no clock, a crest at the usual address."""
    for node in walk(out):
        if node is out:
            continue
        for key in [key for key, value in node.items() if value is None or (value == "" and not key.endswith("logo"))]:
            del node[key]


def shorten(out):
    """Cuts the least useful parts first until the answer fits."""
    if len(json.dumps(out)) > MAX_BYTES:
        out["trimmed"] = True
        for team in out["teams"]:
            team.update(next=team["next"][:2], last=team["last"][:2])
    while len(json.dumps(out)) > MAX_BYTES and out["teams"]:
        out["teams"].pop()


def print_ready(out, sensor):
    """A copy of the answer without what says nothing or is the script's own; the sensor's also without venue, odds and events, and small enough."""
    # A copy, so trimming never reaches what the cache holds
    out = json.loads(json.dumps(out))
    # What starts with an underscore is for the script, such as a match's round, and is never printed
    for node in walk(out):
        for key in [key for key in node if key.startswith("_")]:
            del node[key]
    slim(out)
    if sensor:
        # The ground, the odds (and the note that there are none) and the events are for an ask; the sensor's room is for the teams
        for node in walk(out):
            node.pop("venue", None)
            node.pop("odds", None)
            node.pop("no_odds", None)
            node.pop("events", None)
        if "teams" in out:
            shorten(out)
    return out


def clean_date(text, today):
    """text as a YYYYMMDD day where it is exactly eight digits naming a real day; today (YYYYMMDD) where it is not."""
    if re.fullmatch("[0-9]{8}", text):
        try:
            datetime.strptime(text, "%Y%m%d")
        except ValueError:
            return today
        return text
    return today


def clean_days(text):
    """The number of days asked for, from 1 to 31: 1 for anything that is not a whole number."""
    found = re.fullmatch(r"\s*([+-]?)([0-9]+)\s*", text)
    if not found:
        return 1
    sign, digits = found.groups()
    # Zeros in front are no part of its length
    digits = digits.lstrip("0") or "0"
    # A number of any length is kept in bounds, but not worked out: Python will not read thousands of digits
    number = int(digits) if len(digits) < 6 else 99999
    return max(1, min(31, -number if sign == "-" else number))


def clean_card_days(text):
    """The number of days the card looks ahead, a whole number from 1 to 60: CARD_DAYS for anything else."""
    found = re.fullmatch(r"\s*\+?([0-9]+)\s*", text)
    if not found:
        return CARD_DAYS
    # Zeros in front are no part of its length, and a number of three digits or more is out of range without being worked out
    digits = found.group(1).lstrip("0")
    number = int(digits) if 0 < len(digits) < 3 else 0
    return number if 1 <= number <= 60 else CARD_DAYS


def tidy(text):
    """A name with each run of spaces made one, cut to 60 characters, for ESPN's search has use for neither."""
    return " ".join(text.split())[:60].rstrip()


def question(args, zone):
    """The answer to the question on the command line, without stale; a question that is not one, or a name with nothing in it, is not looked up."""
    name = tidy(args.name)
    if args.ask not in ("team", "competition", "table", "left", "lineups", "match"):
        return {"error": f"unknown question: {args.ask}"[:200]}
    if not name:
        return {"unknown": [name]}
    if args.ask == "team":
        return ask_team(name, args.teams, zone)
    if args.ask == "lineups":
        return ask_lineups(name, args.teams, zone)
    if args.ask == "match":
        # No day asked about, or one that is not a day, is the match in play, else the last; a competition takes it for today. No team asked against is none
        return ask_match(name, clean_date(args.date, "") or None, args.teams, zone, against=tidy(args.against) or None)
    if args.ask == "competition":
        return ask_competition(name, clean_date(args.date, days(None, zone)[0]), clean_days(args.days), args.teams, zone)
    if args.ask == "table":
        return ask_table(name)
    return ask_left(name, zone)


def ask(args):
    """The answer to the one question, which always has stale, an error included, for the program that asks takes one without it for football it cannot get."""
    try:
        out = question(args, ZoneInfo(args.tz))
    except (*FEED_ERRORS, OverflowError) as error:
        # An overflow is a date at the end of the calendar, which a window of days is worked out from
        out = {"error": f"{type(error).__name__}: {error}"[:200]}
    # What this run had to use an old copy for: the ask functions leave in the list only what their answer is built from
    return {**out, "stale": bool(stale)}


def main():
    global BBC_BUDGET
    parser = argparse.ArgumentParser()
    parser.add_argument("--tz", default="Europe/London")
    parser.add_argument("--teams", default="")
    # Plain strings, whatever they hold, so that nothing a caller sends can stop the parser; question(), clean_date(), clean_days() and clean_card_days() check them
    parser.add_argument("--ask")
    parser.add_argument("--name", default="")
    parser.add_argument("--date", default="")
    parser.add_argument("--days", default="1")
    parser.add_argument("--against", default="")
    parser.add_argument("--card-days", default=str(CARD_DAYS))
    args = parser.parse_args()
    load_cache()
    # No --ask is the sensor, and --ask with nothing after it is a question that is not one
    if args.ask is None:
        try:
            out = answer(args.teams, ZoneInfo(args.tz), card_days=clean_card_days(args.card_days))
        except FEED_ERRORS as error:
            # Still valid JSON, so the sensor shows 0 with a reason, not "unknown"
            out = {"count": 0, "stale": bool(stale), "error": f"{type(error).__name__}: {error}"[:200]}
    else:
        BBC_BUDGET = BBC_ASK_BUDGET
        out = ask(args)
    save_cache()
    print(json.dumps(print_ready(out, sensor=args.ask is None)))


if __name__ == "__main__":
    main()
