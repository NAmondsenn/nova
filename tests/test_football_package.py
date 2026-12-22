"""
Tests for football's Home Assistant pieces, home-assistant/football: that the script answers in the shape Nova reads,
and that the package has the names Nova asks for.

Nothing here goes on the network. The two feeds are stood in for by a few made-up matches between made-up teams, with
only what the script reads of each; no page of ESPN's or the BBC's is kept.
"""

import importlib.util
import json
import re
import socket
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from voice_assistant.football import BOX_HOLDS, Football
from voice_assistant.football_words import describe
from voice_assistant.home_assistant import FOOTBALL_BOX, FOOTBALL_TEAMS, RETURNS

PIECES = Path(__file__).resolve().parent.parent / "home-assistant" / "football"

# ESPN's id for each made-up team, and its short name.
NORTHTOWN, EASTFIELD, WESTHAVEN = ("9001", "Northtown"), ("9002", "Eastfield"), ("9003", "Westhaven")
CUP = {"slug": "made.cup", "name": "Moorland Cup"}


def _kickoff(days):
    """Three in the afternoon, so many days from now, as ESPN writes a time."""
    return f"{datetime.now(timezone.utc) + timedelta(days=days):%Y-%m-%d}T15:00Z"


def _espn_match(event_id, kickoff, state, home, away, score=(None, None), details=()):
    """A match as ESPN lists one, between two of the teams above."""
    name, words = {"pre": ("STATUS_SCHEDULED", "Scheduled"), "post": ("STATUS_FULL_TIME", "FT")}[state]
    return {
        "id": event_id, "date": kickoff, "league": CUP,
        "competitions": [{
            "status": {"period": 0 if state == "pre" else 2, "type": {"name": name, "state": state, "shortDetail": words}},
            "competitors": [
                {"homeAway": side, "score": goals, "team": {"id": team[0], "displayName": team[1]}}
                for side, team, goals in (("home", home, score[0]), ("away", away, score[1]))],
            "details": list(details),
        }],
    }


def _espn_fixture():
    return _espn_match("501", _kickoff(3), "pre", NORTHTOWN, EASTFIELD)


def _espn_result():
    goal = {"type": {"text": "Goal"}, "clock": {"displayValue": "67'"}, "team": {"id": NORTHTOWN[0]},
            "athletesInvolved": [{"displayName": "Sam Winger"}]}
    return _espn_match("500", _kickoff(-4), "post", WESTHAVEN, NORTHTOWN, ("0", "1"), [goal])


def _bbc_page():
    """A page of BBC Sport's as the script reads one: a script in it holds JSON in a JSON string. Its one match is in a
    league which ESPN's stand-in hasn't got."""
    match = {
        "id": "b7", "status": "PreEvent", "startDateTime": _kickoff(6), "periodLabel": {"value": "Scheduled"},
        "home": {"id": "side-s", "shortName": "Southmere", "fullName": "Southmere Rovers"},
        "away": {"id": "side-n", "shortName": "Northtown", "fullName": "Northtown"},
        "tournament": {"name": "Moorland League", "urn": "urn:made-up:moorland-league"},
    }
    found = {"data": {"sport-data-scores-fixtures?made-up": {
        "data": {"eventGroups": [{"secondaryGroups": [{"events": [match]}]}]}}}}
    return f"<html><script>window.__INITIAL_DATA__={json.dumps(json.dumps(found))};</script></html>"


def _feeds(url):
    """What each address the script asks answers with. One which isn't here fails the test."""
    address = urllib.parse.urlsplit(url)
    asked = urllib.parse.parse_qs(address.query)
    if address.netloc == "www.bbc.co.uk" and "/teams/northtown/scores-fixtures" in address.path:
        return _bbc_page()
    if address.path.endswith("/search"):
        return {"items": [{"type": "team", "sport": "soccer", "id": NORTHTOWN[0], "displayName": NORTHTOWN[1]}]}
    if address.path.endswith("/all/teams/9001/schedule"):
        return {"events": [_espn_fixture() if "fixture" in asked else _espn_result()]}
    if address.path.endswith("/all/teams/9001"):
        return {"team": {"id": NORTHTOWN[0], "displayName": NORTHTOWN[1]}}
    if address.path.endswith("/made.cup/scoreboard"):
        return {"leagues": [CUP], "events": [
            event for event in (_espn_fixture(), _espn_result())
            if event["date"][:10].replace("-", "") == asked["dates"][0]]}
    if address.path.endswith("/all/summary"):
        return {}
    raise AssertionError(f"the script asked for {url}")


class _Reply:
    """What urlopen gives: a body, read inside a with."""

    headers = {}

    def __init__(self, body):
        self._body = body if isinstance(body, str) else json.dumps(body)

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def read(self):
        return self._body.encode()


@pytest.fixture
def script(monkeypatch, capsys, tmp_path):
    """Runs the script as Home Assistant's command line does, on the stood-in feeds: gives a function which takes its
    options and gives what it printed. Each request it made is in the function's requests."""
    requests = []

    def urlopen(request, timeout):
        requests.append(request)
        return _Reply(_feeds(request.full_url))

    def run(*options):
        spec = importlib.util.spec_from_file_location("football_script", PIECES / "football.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.CACHE_FILE = str(tmp_path / "cache.json")
        monkeypatch.setattr(sys, "argv", ["football.py", *options])
        module.main()
        return json.loads(capsys.readouterr().out)

    # The script puts a wrapper round this as it starts, which is undone with the rest here.
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    run.requests = requests
    return run


class _Home:
    """Home Assistant with the package in it, as Nova asks it."""

    def __init__(self, script):
        self._script = script

    def state(self, entity_id, timeout=None):
        assert entity_id == FOOTBALL_TEAMS
        printed = self._script("--tz", "UTC", "--teams", "Northtown", "--card-days=14")
        sensor = _package()["command_line"][0]["sensor"]
        # Home Assistant keeps only the attributes the package lists.
        kept = {name: printed[name] for name in sensor["json_attributes"] if name in printed}
        return {"state": str(printed["count"]), "attributes": kept, "last_reported": printed["checked"]}

    def football_ask(self, what, name, date="", days=1, against=""):
        return self._script("--tz", "UTC", "--teams=Northtown", f"--ask={what}", f"--name={name}", f"--date={date}",
                            f"--days={days}", f"--against={against}")


def _package():
    return yaml.safe_load((PIECES / "football.yaml").read_text())


def test_nova_reads_the_followed_team_from_what_the_script_prints(script):
    reading = Football(_Home(script), dict).read()
    team = reading.teams[0]
    assert (team.id, team.name, team.asked, team.stale) == ("9001", "Northtown", "Northtown", False)
    assert (reading.unknown, reading.trimmed) == ((), False)
    # ESPN's cup match first, then the league match only the BBC has.
    assert [(match.home, match.away, match.league, match.state) for match in team.next] == [
        ("Northtown", "Eastfield", "Moorland Cup", "pre"), ("Southmere Rovers", "Northtown", "Moorland League", "pre")]
    last = team.last[0]
    assert (last.home, last.home_score, last.away, last.away_score, last.phase) == ("Westhaven", 0, "Northtown", 1, "full_time")


def test_nova_answers_a_question_from_what_the_script_prints(script):
    answer = describe(Football(_Home(script), dict), team="Northtown", about="match")
    assert answer["success"]
    assert "Westhaven 0, Northtown 1" in answer["message"]
    assert "Sam Winger" in answer["message"]


def test_the_package_has_the_names_and_the_fields_nova_uses():
    package = _package()
    box, = package["input_text"]
    assert f"input_text.{box}" == FOOTBALL_BOX
    assert package["input_text"][box]["max"] == BOX_HOLDS

    sensor = package["command_line"][0]["sensor"]
    # Home Assistant makes a sensor's id from its name.
    assert "sensor." + sensor["name"].lower().replace(" ", "_") == FOOTBALL_TEAMS
    assert {"checked", "teams", "unknown", "stale", "trimmed", "error"} <= set(sensor["json_attributes"])

    command, = package["shell_command"]
    assert ("shell_command", command) in RETURNS
    for field in ("what", "name", "date", "days", "against"):
        assert re.search(rf"{{{{ {field} \|", package["shell_command"][command]), field
    # Both run the script, from where the steps have it put.
    assert "/config/scripts/football.py " in sensor["command"]
    assert "/config/scripts/football.py " in package["shell_command"][command]

    refresh, = package["automation"]
    assert refresh["triggers"][0]["entity_id"] == FOOTBALL_BOX
    assert refresh["actions"][0]["target"]["entity_id"] == FOOTBALL_TEAMS


def test_the_script_says_what_it_is_to_the_sites_it_reads(script):
    script("--tz", "UTC", "--teams", "Northtown")
    hosts = {urllib.parse.urlsplit(request.full_url).netloc for request in script.requests}
    assert {"site.api.espn.com", "www.bbc.co.uk"} <= hosts
    assert {request.get_header("User-agent") for request in script.requests} == {"Nova (https://github.com/NAmondsenn/nova)"}
