"""
Tests for the Wrapped: making one from the listening snapshot, keeping them, the watcher which makes each when its
time comes and tells the phone, and filling in the songs and covers of one made without them from Navidrome. The
data is SoulSync's answers from tests/fixtures, with made-up names.
"""

import copy
import json
import os
import re
import threading
import time
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
import requests

from voice_assistant import wrapped as wrapped_module
from voice_assistant.actions import Action, ActionExecutor
from voice_assistant.listening import Snapshot, ListeningUnavailable
from voice_assistant.navidrome import NavidromeError
from voice_assistant.wrapped import (WrappedStore, WrappedWatcher, fill_in, make, make_with_pictures,
                                     time_of_day)

ARTIST_ONE = "/api/navidrome/cover/artist-one"


def _fixture(name):
    with open(os.path.join(os.path.dirname(__file__), "fixtures", name), encoding="utf-8") as f:
        return json.load(f)


def _days(first, last, plays=5):
    """SoulSync's timeline from one date to another: an entry for each day, each with the same plays."""
    day, out = first, []
    while day <= last:
        out.append({"date": day.isoformat(), "plays": plays})
        day += timedelta(days=1)
    return out


def _snapshot(pictures=None):
    """A snapshot as SoulSync's fixtures give it, the 30 days different from the 12 months where it matters."""
    cached = _fixture("soulsync_stats_cached.json")
    windows = {window: copy.deepcopy(cached) for window in ("7d", "30d", "12m", "all")}
    month = windows["30d"]
    month["overview"].update(total_plays=480, total_time_ms=26_400_000, unique_artists=14, unique_albums=18,
                             unique_tracks=60)
    # Hour 3 has the most plays over the week, though SoulSync's own peak, one weekday's busiest hour, is 6pm.
    month["clock"]["grid"] = [[1] * 3 + [3] + [1] * 20 for _ in range(7)]
    # November day by day, the 20th the busiest.
    month["timeline"] = _days(date(2026, 11, 1), date(2026, 11, 30), plays=10)
    month["timeline"][19]["plays"] = 41
    month["rhythm"].update(longest_streak=9, active_days=21, busiest_day={"date": "2026-11-20", "plays": 41})
    month["genres"] = [{"genre": "Jazz", "play_count": 90, "percentage": 70.0}, {"genre": "Pop", "play_count": 40,
                                                                                "percentage": 30.0}]
    windows["12m"]["rhythm"].update(longest_streak=31)
    # Hour 18 has the most plays over the 12 months' week, as the year's own top hour says too (the fixture's own
    # grid has its tallest hour at 1).
    windows["12m"]["clock"]["grid"] = [[1] * 18 + [3] + [1] * 5 for _ in range(7)]
    return Snapshot(windows=windows, year=_fixture("soulsync_stats_year.json"), pictures=pictures or {}, at=1.0)


# The very start of 1 December, just after SoulSync's last rebuild of November.
DECEMBER = datetime(2026, 12, 1, 0, 10)


def test_make_year_from_fixture():
    snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg"),
                          "/api/navidrome/cover/artist-seven": (b"seven", "image/png")})
    wrapped = make(snapshot, "year", DECEMBER)

    assert wrapped["key"] == "2026" and wrapped["kind"] == "year"
    assert wrapped["made"] == "2026-12-01T00:10:00"
    assert wrapped["period"] == {"start": "2025-12-01", "end": "2026-11-15"}
    assert (wrapped["minutes"], wrapped["plays"], wrapped["artists"], wrapped["albums"], wrapped["tracks"],
            wrapped["active_days"]) == (3000, 900, 30, 40, 200, 90)
    assert [(a["name"], a["plays"]) for a in wrapped["top_artists"]] == [
        ("Artist One", 200), ("Artist Two", 170), ("Artist Three", 140), ("Artist Four", 110), ("Artist Five", 80)]
    # Only the pictures the snapshot has are saved, in the order they are found.
    assert [a["picture"] for a in wrapped["top_artists"]] == [0, None, None, None, None]
    # The snapshot has no cover, and nothing is fetched by make, so a song and an album have none.
    assert wrapped["top_tracks"][0] == {"name": "Song A", "artist": "Artist One", "plays": 40, "album": "Album One",
                                        "song": "trk-a", "picture": None}
    assert wrapped["top_albums"][0] == {"name": "Album One", "artist": "Artist One", "plays": 80, "picture": None}
    assert [(track["album"], track["song"]) for track in wrapped["top_tracks"]] == [
        ("Album One", "trk-a"), ("Album Two", "trk-b"), ("Album Three", "trk-c"), ("Album Four", "trk-d"),
        ("Album Five", "trk-e")]
    assert len(wrapped["top_tracks"]) == len(wrapped["top_albums"]) == 5
    assert len(wrapped["discoveries"]) == 5
    assert wrapped["discoveries"][0] == {"name": "Artist Seven", "plays": 20, "picture": 1}
    # Oldest first, as the story goes through the year.
    assert wrapped["months"] == [{"label": "Oct 2026", "minutes": 700, "top_artist": None},
                                 {"label": "Nov 2026", "minutes": 900, "top_artist": "Artist One"}]
    # The 12 months' genres and rhythm, and the year's own peak hour and day.
    assert wrapped["top_genre"] == {"name": "Pop", "percentage": 58.3}
    assert wrapped["peak_hour"] == 18 and wrapped["time_of_day"] == "an evening listener"
    assert wrapped["hours"][18] == 21 and len(wrapped["hours"]) == 24
    assert wrapped["longest_streak"] == 31
    assert wrapped["busiest_day"] == {"date": "2026-11-13", "plays": 30}
    json.dumps(wrapped)


def test_the_pictures_come_with_the_wrapped_in_the_order_its_indexes_say():
    snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg"),
                          "/api/navidrome/cover/artist-seven": (b"seven", "image/png")})
    wrapped, pictures = make_with_pictures(snapshot, "year", DECEMBER)
    assert pictures == [(b"one", "image/jpeg"), (b"seven", "image/png")]
    assert pictures[wrapped["top_artists"][0]["picture"]] == (b"one", "image/jpeg")
    # The same picture for an artist who is both a top artist and a discovery is kept once.
    snapshot.year["discoveries"][0]["image_url"] = ARTIST_ONE
    wrapped, pictures = make_with_pictures(snapshot, "year", DECEMBER)
    assert pictures == [(b"one", "image/jpeg")]
    assert wrapped["discoveries"][0]["picture"] == 0


def test_make_month_covers_last_30_days():
    snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg")})
    wrapped = make(snapshot, "month", DECEMBER)

    # The month being covered, not the one it's made in, and the real dates of the 30 days.
    assert wrapped["key"] == "2026-11" and wrapped["kind"] == "month"
    assert wrapped["period"] == {"start": "2026-11-01", "end": "2026-11-30"}
    assert (wrapped["minutes"], wrapped["plays"], wrapped["artists"], wrapped["albums"], wrapped["tracks"],
            wrapped["active_days"]) == (440, 480, 14, 18, 60, 21)
    assert [a["plays"] for a in wrapped["top_artists"]] == [30, 26, 22, 18, 14]
    assert wrapped["top_artists"][0]["picture"] == 0 and wrapped["top_artists"][1]["picture"] is None
    # The month's list is SoulSync's cached one, which has fewer than five tracks and albums to give.
    assert wrapped["top_tracks"][0] == {"name": "Song A", "artist": "Artist One", "plays": 12, "album": "Album One",
                                        "song": "trk-a", "picture": None}
    assert wrapped["top_albums"][0] == {"name": "Album One", "artist": "Artist One", "plays": 20, "picture": None}
    assert wrapped["top_genre"] == {"name": "Jazz", "percentage": 70.0}
    assert wrapped["peak_hour"] == 3 and wrapped["time_of_day"] == "a night owl"
    assert wrapped["longest_streak"] == 9
    assert wrapped["busiest_day"] == {"date": "2026-11-20", "plays": 41}
    assert "months" not in wrapped and "discoveries" not in wrapped
    json.dumps(wrapped)

    # Made in the middle of a month, it is the month before's, with the 30 days back from then.
    late = make(snapshot, "month", datetime(2026, 12, 9, 12, 0))
    assert late["key"] == "2026-11" and late["period"] == {"start": "2026-11-09", "end": "2026-12-08"}
    # And in January it is December's, of the year before.
    assert make(snapshot, "month", datetime(2027, 1, 1, 0, 10))["key"] == "2026-12"


def test_a_year_made_on_the_1st_leaves_out_the_month_just_begun_and_goes_oldest_first():
    # As SoulSync answers just after midnight on 1 December: its period ends today, and its months come
    # newest first with the hour of December so far at the head.
    snapshot = _snapshot()
    snapshot.year["period"]["end"] = "2026-12-01"
    snapshot.year["months"] = [
        {"label": "Dec 2026", "month": "2026-12", "minutes": 20, "plays": 6, "top_artist": "Artist Nine"},
        {"label": "Nov 2026", "month": "2026-11", "minutes": 900, "plays": 300, "top_artist": "Artist One"},
        {"label": "Sep 2026", "month": "2026-09", "minutes": 500, "plays": 150, "top_artist": "Artist Two"},
        {"label": "Oct 2026", "month": "2026-10", "minutes": 700, "plays": 250, "top_artist": None},
        # One with no month, or one which isn't a month, can't be placed, so it is left out.
        {"label": "Mystery", "minutes": 10, "plays": 3, "top_artist": None},
        {"label": "Mystery", "month": "Nov", "minutes": 10, "plays": 3, "top_artist": None},
        {"label": "Mystery", "month": "2026-13", "minutes": 10, "plays": 3, "top_artist": None},
        "not a month"]
    wrapped = make(snapshot, "year", DECEMBER)
    assert [month["label"] for month in wrapped["months"]] == ["Sep 2026", "Oct 2026", "Nov 2026"]
    assert wrapped["period"] == {"start": "2025-12-01", "end": "2026-11-30"}
    # Made late, in a later month, every month from then on is left out too.
    late = make(snapshot, "year", datetime(2026, 11, 3, 9, 0))
    assert [month["label"] for month in late["months"]] == ["Sep 2026", "Oct 2026"]
    assert late["period"]["end"] == "2026-10-31"


def test_the_year_is_named_for_the_year_it_covers():
    snapshot = _snapshot()
    assert make(snapshot, "year", datetime(2027, 1, 1, 0, 10))["key"] == "2026"
    assert make(snapshot, "year", datetime(2026, 12, 1, 0, 10))["key"] == "2026"


@pytest.mark.parametrize("hour, said", [
    (4, "a night owl"), (5, "an early bird"), (11, "an early bird"), (12, "an afternoon listener"),
    (17, "an afternoon listener"), (18, "an evening listener"), (22, "an evening listener"), (23, "a night owl"),
    (0, "a night owl")])
def test_time_of_day_edges(hour, said):
    assert time_of_day(hour) == said


def test_no_peak_hour_says_nothing_of_the_time_of_day():
    snapshot = _snapshot()
    # Neither the week's hours nor SoulSync's own peak, so no hour to name.
    snapshot.windows["30d"]["clock"].update(grid=None, peak=None)
    wrapped = make(snapshot, "month", DECEMBER)
    assert wrapped["peak_hour"] is None and wrapped["time_of_day"] is None


# A month's days, hours and songs

def _month_with(timeline=None, grid=None, busiest=None):
    """A snapshot whose 30 days have this timeline, clock grid and SoulSync's busiest day, as far as they are given."""
    snapshot = _snapshot()
    month = snapshot.windows["30d"]
    if timeline is not None:
        month["timeline"] = timeline
    if grid is not None:
        month["clock"]["grid"] = grid
    if busiest is not None:
        month["rhythm"]["busiest_day"] = busiest
    return snapshot


def test_a_month_keeps_only_its_own_days_inside_the_window():
    timeline = _days(date(2026, 10, 31), date(2026, 12, 1))
    wrapped = make(_month_with(timeline), "month", DECEMBER)
    assert wrapped["days"] == _days(date(2026, 11, 1), date(2026, 11, 30))


def test_a_month_made_late_leaves_out_the_days_before_its_window_and_after_the_month():
    timeline = _days(date(2026, 11, 2), date(2026, 12, 3))
    wrapped = make(_month_with(timeline), "month", datetime(2026, 12, 3, 9, 0))
    assert wrapped["period"]["start"] == "2026-11-03"
    assert wrapped["days"][0]["date"] == "2026-11-03" and wrapped["days"][-1]["date"] == "2026-11-30"
    assert wrapped["days"] == _days(date(2026, 11, 3), date(2026, 11, 30))


@pytest.mark.parametrize("made, first, last", [
    # The 30 days back from 1 January start on 2 December, so the 1st of the 31 isn't in the window.
    pytest.param(datetime(2027, 1, 1, 0, 10), date(2026, 12, 2), date(2026, 12, 31), id="december"),
    # The window starts in January, and those two days aren't February's.
    pytest.param(datetime(2027, 3, 1, 0, 10), date(2027, 2, 1), date(2027, 2, 28), id="february")])
def test_a_months_days_stop_where_its_window_or_its_month_does(made, first, last):
    wrapped = make(_month_with(_days(date(2026, 11, 20), date(2027, 3, 5))), "month", made)
    assert wrapped["days"] == _days(first, last)


def test_the_days_come_in_date_order_and_only_well_formed_entries_are_kept():
    timeline = [{"date": "2026-11-05", "plays": 3}, {"date": "2026-11-02", "plays": 7},
                # Not an entry, or with no date or number of plays which can be read.
                "not a day", None, {"date": "2026-11-09"}, {"plays": 4}, {"date": "soon", "plays": 4},
                {"date": 20261110, "plays": 4}, {"date": "2026-11-12", "plays": "5"},
                {"date": "2026-11-13", "plays": 5.5}, {"date": "2026-11-14", "plays": True},
                {"date": "2026-11-16", "plays": -2},
                # A day with no plays is still a day.
                {"date": "2026-11-15", "plays": 0}]
    wrapped = make(_month_with(timeline), "month", DECEMBER)
    assert wrapped["days"] == [{"date": "2026-11-02", "plays": 7}, {"date": "2026-11-05", "plays": 3},
                               {"date": "2026-11-15", "plays": 0}]


@pytest.mark.parametrize("timeline", [None, [], {}, "later", [{"date": "2026-10-31", "plays": 4}]],
                         ids=["none", "empty", "a-dict", "text", "only-days-outside-the-month"])
def test_with_no_days_to_keep_a_month_has_none_and_its_busiest_day_is_soulsyncs_as_before(timeline):
    snapshot = _snapshot()
    snapshot.windows["30d"]["timeline"] = timeline
    wrapped = make(snapshot, "month", DECEMBER)
    assert "days" not in wrapped
    assert wrapped["busiest_day"] == {"date": "2026-11-20", "plays": 41}


def test_hours_are_summed_over_the_week_and_the_peak_is_the_tallest():
    grid = [[0] * 24 for _ in range(7)]
    grid[4][20] = 45            # one weekday's busiest slot, as SoulSync's clock.peak names it
    for row in grid:
        row[11] += 10           # every day at 11am: 70 in all
    snapshot = _month_with(grid=grid)
    snapshot.windows["30d"]["clock"]["peak"] = {"weekday": 4, "hour": 20, "plays": 45}
    wrapped = make(snapshot, "month", DECEMBER)
    assert wrapped["hours"][11] == 70 and wrapped["hours"][20] == 45 and len(wrapped["hours"]) == 24
    assert wrapped["peak_hour"] == 11 and wrapped["time_of_day"] == time_of_day(11)


def test_a_tie_for_the_peak_hour_takes_the_earlier_hour():
    grid = [[0] * 24 for _ in range(7)]
    grid[2][21] = 6             # the busiest single slot, as SoulSync's clock.peak names it
    grid[5][9] = 4
    grid[6][9] = 2              # 9am and 9pm have 6 plays each over the week
    snapshot = _month_with(grid=grid)
    snapshot.windows["30d"]["clock"]["peak"] = {"weekday": 2, "hour": 21, "plays": 6}
    wrapped = make(snapshot, "month", DECEMBER)
    assert wrapped["hours"][9] == wrapped["hours"][21] == 6
    assert wrapped["peak_hour"] == 9 and wrapped["time_of_day"] == time_of_day(9)


def test_without_a_grid_the_peak_is_soulsyncs_slot_as_before():
    snapshot = _snapshot()
    del snapshot.windows["30d"]["clock"]["grid"]
    snapshot.windows["30d"]["clock"]["peak"] = {"weekday": 4, "hour": 20, "plays": 3}
    wrapped = make(snapshot, "month", DECEMBER)
    assert "hours" not in wrapped
    assert wrapped["peak_hour"] == 20 and wrapped["time_of_day"] == time_of_day(20)


@pytest.mark.parametrize("grid", [
    None, [], "grid", [[1] * 24] * 6, [[1] * 24] * 8, [[1] * 23] * 7, [[1] * 25] * 7, [None] * 7,
    [["1"] * 24] * 7, [[True] * 24] * 7, [[1.5] * 24] * 7, [[-1] * 24] * 7],
    ids=["none", "empty", "text", "six-rows", "eight-rows", "23-hours", "25-hours", "rows-not-lists", "text-cells",
         "bool-cells", "fraction-cells", "negative-cells"])
def test_a_grid_which_isnt_seven_rows_of_24_play_counts_is_not_used(grid):
    snapshot = _snapshot()
    snapshot.windows["30d"]["clock"].update(grid=grid, peak={"weekday": 4, "hour": 20, "plays": 3})
    wrapped = make(snapshot, "month", DECEMBER)
    assert "hours" not in wrapped and wrapped["peak_hour"] == 20


def test_a_grid_with_no_plays_in_it_names_no_peak_hour():
    wrapped = make(_month_with(grid=[[0] * 24 for _ in range(7)]), "month", DECEMBER)
    assert wrapped["hours"] == [0] * 24
    assert wrapped["peak_hour"] is None and wrapped["time_of_day"] is None


def test_the_busiest_day_is_always_one_of_the_months_days():
    # Busier days outside the month and the window, and SoulSync's own busiest day, which is outside them too.
    timeline = _days(date(2026, 10, 30), date(2026, 12, 1), plays=4)
    timeline[0]["plays"], timeline[-1]["plays"], timeline[20]["plays"] = 77, 88, 30
    wrapped = make(_month_with(timeline, busiest={"date": "2026-12-01", "plays": 99}), "month", DECEMBER)
    assert wrapped["busiest_day"] == {"date": "2026-11-19", "plays": 30}


def test_a_tie_for_the_busiest_day_takes_the_earlier_day():
    timeline = _days(date(2026, 11, 1), date(2026, 11, 30), plays=4)
    for day in (3, 11, 25):
        timeline[day]["plays"] = 30
    # In the order SoulSync might give them in, which isn't the point.
    wrapped = make(_month_with(timeline[::-1]), "month", DECEMBER)
    assert wrapped["busiest_day"] == {"date": "2026-11-04", "plays": 30}


def test_days_with_no_plays_have_no_busiest_day():
    # SoulSync's own is not one of the days, so it isn't used in their place.
    wrapped = make(_month_with(_days(date(2026, 11, 1), date(2026, 11, 30), plays=0)), "month", DECEMBER)
    assert len(wrapped["days"]) == 30 and wrapped["busiest_day"] is None


def test_top_songs_keep_their_navidrome_id_and_album():
    track = make(_snapshot(), "month", DECEMBER)["top_tracks"][0]
    fixture = _fixture("soulsync_stats_cached.json")["top_tracks"][0]
    assert track["song"] == fixture["id"] and track["album"] == fixture["album"]


def test_a_song_with_no_usable_id_has_none_and_an_album_given_as_a_dict_is_its_name():
    snapshot = _snapshot()
    snapshot.windows["30d"]["top_tracks"] = [
        {"name": "Song One", "artist": "Artist One", "play_count": 9, "album": {"name": "Album Nine"}, "id": "t1"},
        {"name": "Song Two", "artist": "Artist One", "play_count": 8, "album": 7, "id": ""},
        {"name": "Song Three", "artist": "Artist Two", "play_count": 7, "id": 12},
        {"name": "Song Four", "artist": "Artist Two", "play_count": 6, "album": {"title": "Album Ten"}, "id": None}]
    tracks = make(snapshot, "month", DECEMBER)["top_tracks"]
    assert [(track["album"], track["song"]) for track in tracks] == [
        ("Album Nine", "t1"), (None, None), (None, None), (None, None)]
    # Nothing else about a song changes.
    assert [(track["name"], track["artist"], track["plays"]) for track in tracks] == [
        ("Song One", "Artist One", 9), ("Song Two", "Artist One", 8), ("Song Three", "Artist Two", 7),
        ("Song Four", "Artist Two", 6)]


# Covers, and the year's hours

def _fetcher(answer=lambda url: (url.encode(), "image/jpeg")):
    """
    A fetch for make_with_pictures, and the list of the addresses it is asked for. It answers as the function
    says: by default with a cover whose bytes are its address, so that a test can tell which cover a number holds.
    """
    asked = []

    def fetch(url):
        asked.append(url)
        return answer(url)

    return fetch, asked


def test_covers_are_fetched_once_when_made_and_numbered_after_the_artists():
    snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg")})
    fetch, asked = _fetcher()
    wrapped, pictures = make_with_pictures(snapshot, "month", DECEMBER, fetch)
    numbers = [t["picture"] for t in wrapped["top_tracks"]] + [a["picture"] for a in wrapped["top_albums"]]
    assert all(isinstance(n, int) for n in numbers) and min(numbers) >= 1
    assert len(asked) == len(set(asked))                    # each address once
    assert ARTIST_ONE not in asked                          # the snapshot's own picture isn't fetched again
    # The artists' pictures come first, those the snapshot had and those it hadn't.
    assert [a["picture"] for a in wrapped["top_artists"]] == [0, 1, 2, 3, 4] and pictures[0] == (b"one", "image/jpeg")
    # A song and its album have the same cover, which is kept once.
    assert [t["picture"] for t in wrapped["top_tracks"]] == [a["picture"] for a in wrapped["top_albums"]] == [5, 6, 7]
    assert len(pictures) == 8
    # Each number is the picture of its own address.
    first = snapshot.windows["30d"]["top_tracks"][0]["image_url"]
    assert pictures[wrapped["top_tracks"][0]["picture"]] == (first.encode(), "image/jpeg")


def test_a_cover_which_cant_be_fetched_is_none():
    fetch, asked = _fetcher(lambda url: None)
    wrapped, pictures = make_with_pictures(_snapshot({ARTIST_ONE: (b"one", "image/jpeg")}), "month", DECEMBER, fetch)
    assert [t["picture"] for t in wrapped["top_tracks"]] == [None] * 3
    assert [a["picture"] for a in wrapped["top_albums"]] == [None] * 3
    # What the snapshot had is kept, and a miss is remembered: a cover a song and its album share is asked for once.
    assert pictures == [(b"one", "image/jpeg")]
    assert "/api/navidrome/cover/album-one" in asked and len(asked) == len(set(asked))


@pytest.mark.parametrize("fetched", [
    (b"a gif", "image/gif"), (b"a page", "text/html"), ("not bytes", "image/jpeg"), (b"no type", None)],
    ids=["gif", "page", "text-not-bytes", "no-content-type"])
def test_a_fetched_cover_which_isnt_a_picture_the_page_could_show_is_none(fetched):
    fetch, asked = _fetcher(lambda url: fetched)
    wrapped, pictures = make_with_pictures(_snapshot(), "month", DECEMBER, fetch)
    assert [t["picture"] for t in wrapped["top_tracks"]] == [None] * 3 and pictures == []
    assert len(asked) == len(set(asked))


def test_a_fetched_cover_is_kept_as_the_snapshots_pictures_are():
    # Its content type is cut down to the type itself, as for one the snapshot had.
    fetch, _ = _fetcher(lambda url: (b"cover", "IMAGE/PNG; charset=binary"))
    wrapped, pictures = make_with_pictures(_snapshot(), "month", DECEMBER, fetch)
    assert pictures and set(pictures) == {(b"cover", "image/png")}
    assert isinstance(wrapped["top_tracks"][0]["picture"], int)


def test_without_fetch_covers_not_in_the_snapshot_are_none():
    wrapped = make(_snapshot({ARTIST_ONE: (b"one", "image/jpeg")}), "month", DECEMBER)
    assert [t["picture"] for t in wrapped["top_tracks"]] == [None] * 3
    assert [a["picture"] for a in wrapped["top_albums"]] == [None] * 3
    # One the snapshot does have is used, and kept once for a song and its album.
    snapshot = _snapshot({"/api/navidrome/cover/album-one": (b"album", "image/png")})
    wrapped, pictures = make_with_pictures(snapshot, "month", DECEMBER)
    assert pictures == [(b"album", "image/png")]
    assert wrapped["top_tracks"][0]["picture"] == wrapped["top_albums"][0]["picture"] == 0
    assert wrapped["top_tracks"][1]["picture"] is None and wrapped["top_albums"][1]["picture"] is None


def test_an_entry_with_no_usable_cover_address_has_no_picture_and_nothing_is_asked_for_it():
    snapshot = _snapshot()
    song = {"name": "Song One", "artist": "Artist One", "play_count": 9, "id": "t1"}
    snapshot.windows["30d"]["top_tracks"] = [
        dict(song, image_url="/api/navidrome/cover/album-nine"), dict(song), dict(song, image_url=None),
        dict(song, image_url=""), dict(song, image_url=7)]
    fetch, asked = _fetcher()
    wrapped, _ = make_with_pictures(snapshot, "month", DECEMBER, fetch)
    numbers = [track["picture"] for track in wrapped["top_tracks"]]
    assert isinstance(numbers[0], int) and numbers[1:] == [None] * 4
    assert all(isinstance(url, str) and url for url in asked)


def test_a_years_pictures_are_numbered_artists_then_songs_then_albums_then_discoveries():
    snapshot = _snapshot()
    # Covers of their own, so that the order shows: the fixture's albums share their songs' covers.
    for album in snapshot.year["top_albums"]:
        album["image_url"] += "-b"
    fetch, asked = _fetcher()
    wrapped, pictures = make_with_pictures(snapshot, "year", DECEMBER, fetch)
    assert [a["picture"] for a in wrapped["top_artists"]] == [0, 1, 2, 3, 4]
    assert [t["picture"] for t in wrapped["top_tracks"]] == [5, 6, 7, 8, 9]
    assert [a["picture"] for a in wrapped["top_albums"]] == [10, 11, 12, 13, 14]
    assert [d["picture"] for d in wrapped["discoveries"]] == [15, 16, 17, 18, 19]
    # Fetched in that order, each address once, and kept as fetched.
    wanted = [entry["image_url"] for name in ("top_artists", "top_tracks", "top_albums", "discoveries")
              for entry in snapshot.year[name][:5]]
    assert len(set(wanted)) == 20
    assert asked == wanted and [data.decode() for data, _ in pictures] == wanted
    json.dumps(wrapped)


def test_the_year_keeps_its_hours_and_its_peak_is_the_tallest():
    grid = [[0] * 24 for _ in range(7)]
    grid[4][20] = 45            # one weekday's busiest slot
    for row in grid:
        row[11] += 10           # every day at 11am: 70 in all
    snapshot = _snapshot()
    snapshot.windows["12m"]["clock"]["grid"] = grid
    wrapped = make(snapshot, "year", DECEMBER)
    # The 12 months' week, not the 30 days' (whose tallest hour is 3am) and not the year's own top hour, 6pm.
    assert wrapped["hours"][11] == 70 and wrapped["hours"][20] == 45 and len(wrapped["hours"]) == 24
    assert wrapped["peak_hour"] == 11 and wrapped["time_of_day"] == time_of_day(11)
    json.dumps(wrapped)


@pytest.mark.parametrize("clock", [None, {}, {"grid": None}, {"grid": [[1] * 24] * 6}, {"grid": [["1"] * 24] * 7}],
                         ids=["no-clock", "empty-clock", "no-grid", "six-rows", "text-cells"])
def test_a_year_without_a_usable_grid_has_no_hours_and_keeps_the_years_top_hour(clock):
    snapshot = _snapshot()
    snapshot.windows["12m"]["clock"] = clock
    wrapped = make(snapshot, "year", DECEMBER)
    assert "hours" not in wrapped
    assert wrapped["peak_hour"] == 18 and wrapped["time_of_day"] == "an evening listener"


def test_a_years_grid_with_no_plays_in_it_names_no_peak_hour():
    snapshot = _snapshot()
    snapshot.windows["12m"]["clock"]["grid"] = [[0] * 24 for _ in range(7)]
    wrapped = make(snapshot, "year", DECEMBER)
    assert wrapped["hours"] == [0] * 24
    assert wrapped["peak_hour"] is None and wrapped["time_of_day"] is None


def test_empty_month_not_made():
    snapshot = _snapshot()
    snapshot.windows["30d"]["overview"]["total_plays"] = 0
    assert make(snapshot, "month", DECEMBER) is None
    snapshot.year["totals"]["plays"] = 0
    assert make(snapshot, "year", DECEMBER) is None
    assert make(Snapshot(), "year", DECEMBER) is None and make(Snapshot(), "month", DECEMBER) is None


# The store

def _wrapped(key, kind=None):
    return {"key": key, "kind": kind or ("year" if len(key) == 4 else "month"), "plays": 1}


def test_store_round_trip_and_key_checked(tmp_path):
    store = WrappedStore(str(tmp_path / "wrapped"))
    assert store.load("2026-11") is None and store.keys() == []
    store.save(_wrapped("2026-11"), [(b"jpeg bytes", "image/jpeg"), (b"png bytes", "image/png"),
                                     (b"webp bytes", "image/webp")])

    assert store.load("2026-11") == _wrapped("2026-11")
    assert store.keys() == ["2026-11"]
    assert store.picture("2026-11", 0) == (b"jpeg bytes", "image/jpeg")
    assert store.picture("2026-11", 1) == (b"png bytes", "image/png")
    assert store.picture("2026-11", 2) == (b"webp bytes", "image/webp")
    assert store.picture("2026-11", 3) is None and store.picture("2026-10", 0) is None
    assert sorted(os.listdir(tmp_path / "wrapped")) == [
        "2026-11-0.jpg", "2026-11-1.png", "2026-11-2.webp", "2026-11.json"]

    # Nothing outside the folder, and nothing which isn't a key, is ever read or written.
    (tmp_path / "x.json").write_text('{"key": "x"}')
    for bad in ("../x", "..", "", "2026-1", "2026-11.json", "20261", "2026-11/../x", "2026-11\n", None):
        assert store.load(bad) is None and store.picture(bad, 0) is None
        with pytest.raises(ValueError):
            store.save({"key": bad}, [])
    assert store.picture("2026-11", -1) is None and store.picture("2026-11", "0") is None
    assert store.keys() == ["2026-11"]


def test_store_saves_again_over_the_same_key(tmp_path):
    store = WrappedStore(str(tmp_path))
    store.save(_wrapped("2026-11"), [(b"a", "image/jpeg"), (b"b", "image/jpeg")])
    store.save({**_wrapped("2026-11"), "plays": 2}, [(b"c", "image/jpeg")])
    assert store.load("2026-11")["plays"] == 2
    assert store.picture("2026-11", 0) == (b"c", "image/jpeg") and store.picture("2026-11", 1) is None


def test_store_newest_first_and_a_year_before_its_months(tmp_path):
    store = WrappedStore(str(tmp_path))
    for key in ("2025", "2026-01", "2026-12", "2026", "2025-12", "2026-02"):
        store.save(_wrapped(key), [])
    assert store.keys() == ["2026", "2026-12", "2026-02", "2026-01", "2025", "2025-12"]


def test_store_ignores_files_which_arent_a_wrapped(tmp_path):
    store = WrappedStore(str(tmp_path))
    store.save(_wrapped("2026-11"), [])
    (tmp_path / "notes.json").write_text("{}")
    (tmp_path / "2026-10.json").write_text("not json")
    (tmp_path / ".2026-09-abc.tmp").write_text("{")
    assert store.keys() == ["2026-11"]
    assert store.load("2026-10") is None


def test_store_keeps_24_months_and_every_year(tmp_path):
    assert wrapped_module.KEEP_MONTHS == 24
    store = WrappedStore(str(tmp_path))
    months = [f"{year}-{month:02d}" for year in (2023, 2024, 2025, 2026) for month in range(1, 13)]
    for key in ("2022", "2023", "2024", "2025"):
        store.save(_wrapped(key), [(b"y", "image/jpeg")])
    for key in months:
        store.save(_wrapped(key), [(b"m", "image/jpeg")])

    kept = [key for key in store.keys() if len(key) == 7]
    assert kept == sorted(months, reverse=True)[:24] and kept[-1] == "2025-01"
    assert [key for key in store.keys() if len(key) == 4] == ["2025", "2024", "2023", "2022"]
    # What went took its pictures with it.
    assert not [name for name in os.listdir(tmp_path) if re.match(r"2024-[0-9]{2}", name)]
    assert os.path.exists(tmp_path / "2024-0.jpg")
    assert os.path.exists(tmp_path / "2025-01-0.jpg") and os.path.exists(tmp_path / "2022-0.jpg")


def test_store_gives_every_picture_in_number_order(tmp_path):
    store = WrappedStore(str(tmp_path))
    assert store.pictures_of("2026-11") == [] and store.pictures_of("../x") == [] and store.pictures_of(None) == []
    pictures = [(f"picture {number}".encode(), "image/png" if number % 2 else "image/jpeg") for number in range(12)]
    store.save(_wrapped("2026-11"), pictures)
    store.save(_wrapped("2026-10"), [(b"other", "image/webp")])
    # In the order of their numbers, not of their file names, which has the 10th before the 2nd, and only its own.
    assert store.pictures_of("2026-11") == pictures
    assert store.pictures_of("2026-10") == [(b"other", "image/webp")]
    # As save takes them, so that a Wrapped saved again with more is numbered on from the ones it had.
    store.save(_wrapped("2026-11"), store.pictures_of("2026-11") + [(b"new", "image/jpeg")])
    assert store.picture("2026-11", 12) == (b"new", "image/jpeg") and store.picture("2026-11", 3) == pictures[3]


def test_a_picture_which_cant_be_read_is_an_error_not_left_out(tmp_path):
    store = WrappedStore(str(tmp_path))
    store.save(_wrapped("2026-11"), [(b"a", "image/jpeg"), (b"b", "image/jpeg"), (b"c", "image/jpeg")])
    os.remove(tmp_path / "2026-11-1.jpg")
    os.mkdir(tmp_path / "2026-11-1.jpg")
    assert store.picture("2026-11", 1) is None
    # Leaving it out would number the pictures after it again, and so point their entries at the wrong ones.
    with pytest.raises(OSError):
        store.pictures_of("2026-11")


@pytest.mark.parametrize("remove, add", [
    ("2026-11-1.jpg", None), ("2026-11-0.jpg", None), (None, "2026-11-1.png"), (None, "2026-11-5.jpg")],
    ids=["a middle one gone", "the first gone", "two for one number", "one past a gap"])
def test_pictures_which_arent_numbered_from_0_each_once_are_an_error(tmp_path, remove, add):
    store = WrappedStore(str(tmp_path))
    store.save(_wrapped("2026-11"), [(b"a", "image/jpeg"), (b"b", "image/jpeg"), (b"c", "image/jpeg")])
    store.save(_wrapped("2026-10"), [(b"other", "image/webp")])
    if remove:
        os.remove(tmp_path / remove)
    if add:
        (tmp_path / add).write_bytes(b"extra")
    # Saved again, they would be numbered afresh, and the entries which point at them would show other pictures.
    with pytest.raises(OSError):
        store.pictures_of("2026-11")
    # Another Wrapped's are its own.
    assert store.pictures_of("2026-10") == [(b"other", "image/webp")]


# The watcher

class FakeListening:
    def __init__(self, snapshot=None, now=lambda: 0.0):
        self.snapshot = snapshot or _snapshot()
        self.fail = None
        self.asked = 0
        # When the snapshot was taken, or None for just now, as the test's clock has it.
        self.at = None
        self._now = now

    def require(self):
        self.asked += 1
        if self.fail:
            raise self.fail
        return replace(self.snapshot, at=self._now() if self.at is None else self.at)


class FakeNtfy:
    def __init__(self, phone="the-phone"):
        self.phone = phone
        self.sent = []
        self.works = True
        # Whether it is the user's night, as the settings page sets it.
        self.night = False

    def quiet(self):
        return self.night

    def send(self, topic, message, title="", priority=0, click=""):
        self.sent.append({"topic": topic, "message": message, "title": title, "click": click})
        return self.works


class FakeSoulSync:
    """SoulSync's pictures, as the watcher fetches covers through it: one for every address, each address noted."""

    def __init__(self):
        self.asked = []

    def picture(self, url):
        self.asked.append(url)
        return b"cover", "image/jpeg"


class FakeLibrary:
    """
    Navidrome's library, as filling in a Wrapped asks it: the copies of each song by its title, the tracks of each
    album by its name and each cover by its id, as a test gives them, and nothing for what it doesn't. An answer
    which is an exception is raised when asked for, as Navidrome failing would be. Each question is noted, with
    the size a cover was asked for.
    """

    def __init__(self, songs=None, albums=None, covers=None):
        self.songs, self.albums, self.covers = songs or {}, albums or {}, covers or {}
        self.asked = []

    @staticmethod
    def _answer(answer):
        if isinstance(answer, Exception):
            raise answer
        return answer

    def find_songs(self, title, artist, also=None):
        self.asked.append(("song", title, artist))
        return self._answer(self.songs.get(title, []))

    def find_album_tracks(self, title, artist):
        self.asked.append(("album", title, artist))
        return self._answer(self.albums.get(title, []))

    def cover_art(self, art_id, size=300):
        self.asked.append(("cover", art_id, size))
        return self.covers.get(art_id)


SETTINGS = {"enabled": True, "monthly": True, "yearly_month": 12, "link": "https://nova.example.com"}


class Setup:
    """A watcher over a store in the test's folder, with a clock the test sets."""

    def __init__(self, tmp_path, at=DECEMBER, **settings):
        # Its snapshot, unless a test says otherwise, is Nova's read just after the month's last rebuild.
        self.listening = FakeListening(
            now=lambda: max(self.at, self.at.replace(day=1, hour=0, minute=40)).timestamp())
        self.ntfy = FakeNtfy()
        # The SoulSync and the Navidrome library the watcher is given at a look - None is one which isn't set up -
        # and how often each was made.
        self.soulsync = FakeSoulSync()
        self.soulsyncs_made = 0
        self.library = None
        self.libraries_made = 0
        self.store = WrappedStore(str(tmp_path / "wrapped"))
        self.settings = dict(SETTINGS, **settings)
        self.at = at
        self.watcher = self.new()

    def _soulsync(self):
        self.soulsyncs_made += 1
        return self.soulsync

    def _library(self):
        self.libraries_made += 1
        return self.library

    def new(self):
        return WrappedWatcher(self.listening, self.store, self.ntfy, lambda: self.settings,
                              clock=lambda: self.at.timestamp(), soulsync=self._soulsync, library=self._library)

    def messages(self):
        return [(sent["message"], sent["click"]) for sent in self.ntfy.sent]


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path)


def test_made_when_the_month_is_over_and_the_phone_told(setup):
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"]
    assert setup.store.load("2026-11")["kind"] == "month" and setup.store.load("2026")["kind"] == "year"
    assert setup.ntfy.sent == [
        {"topic": "the-phone", "message": "Your November Wrapped is ready.", "title": "Wrapped",
         "click": "https://nova.example.com/wrapped?key=2026-11"},
        {"topic": "the-phone", "message": "Your 2026 Wrapped is ready.", "title": "Wrapped",
         "click": "https://nova.example.com/wrapped?key=2026"}]


def test_the_pictures_are_saved_with_it(setup):
    setup.listening.snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg")})
    setup.watcher.look()
    assert setup.store.picture("2026-11", 0) == (b"one", "image/jpeg")
    assert setup.store.load("2026-11")["top_artists"][0]["picture"] == 0


def test_the_watcher_fetches_covers_through_soulsync(setup):
    setup.listening.snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg")})
    setup.watcher.look()
    # The songs' and albums' covers came from SoulSync as each Wrapped was made, and are kept with it.
    assert "/api/navidrome/cover/album-one" in setup.soulsync.asked and ARTIST_ONE not in setup.soulsync.asked
    for key in ("2026-11", "2026"):
        wrapped = setup.store.load(key)
        numbers = [entry["picture"] for entry in wrapped["top_tracks"] + wrapped["top_albums"]]
        assert numbers and None not in numbers
        assert all(setup.store.picture(key, number) == (b"cover", "image/jpeg") for number in numbers)
    # SoulSync was made once for the look, though two were due, and isn't made at a look with none due.
    assert setup.soulsyncs_made == 1
    setup.watcher.look()
    assert setup.soulsyncs_made == 1


def test_the_watcher_with_no_soulsync_still_makes_it(setup):
    setup.soulsync = None
    setup.listening.snapshot = _snapshot({ARTIST_ONE: (b"one", "image/jpeg")})
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"] and len(setup.ntfy.sent) == 2
    # The covers can't be had, so they are left out; the artist's picture, which the snapshot had, is kept.
    month = setup.store.load("2026-11")
    assert [entry["picture"] for entry in month["top_tracks"] + month["top_albums"]] == [None] * 6
    assert month["top_artists"][0]["picture"] == 0 and setup.store.picture("2026-11", 0) == (b"one", "image/jpeg")


def test_a_watcher_given_no_way_to_make_soulsync_at_all_still_makes_it(tmp_path):
    made = Setup(tmp_path)
    made.watcher = WrappedWatcher(made.listening, made.store, made.ntfy, lambda: made.settings,
                                  clock=lambda: made.at.timestamp())
    made.watcher.look()
    assert made.store.keys() == ["2026", "2026-11"] and made.soulsyncs_made == 0
    assert made.store.load("2026-11")["top_tracks"][0]["picture"] is None


def test_a_link_with_a_slash_on_the_end_still_makes_one_slash(setup):
    setup.settings["link"] = "https://nova.example.com/"
    setup.watcher.look()
    assert setup.messages()[0][1] == "https://nova.example.com/wrapped?key=2026-11"


def test_nothing_before_five_past_midnight_on_the_1st(setup):
    setup.at = datetime(2026, 12, 1, 0, 4, 59)
    setup.watcher.look()
    assert setup.store.keys() == [] and setup.ntfy.sent == [] and setup.listening.asked == 0
    setup.at = datetime(2026, 12, 1, 0, 5)
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"]


def test_made_once_after_restart(setup):
    setup.watcher.look()
    sent = list(setup.ntfy.sent)
    # Nova restarted: a new watcher over the same store, on the same day.
    setup.at = datetime(2026, 12, 1, 9, 0)
    setup.new().look()
    assert setup.ntfy.sent == sent and setup.store.keys() == ["2026", "2026-11"]


def test_made_late_if_missed(setup):
    setup.at = datetime(2026, 12, 9, 12, 0)
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"]
    assert len(setup.ntfy.sent) == 2


def test_not_made_in_a_later_month_for_a_month_which_has_gone(setup):
    # On 2 January the month to make is December's, not the November which wasn't made.
    setup.at = datetime(2027, 1, 2, 12, 0)
    setup.watcher.look()
    assert setup.store.keys() == ["2026-12"]


def test_retries_after_failure(setup):
    setup.listening.fail = ListeningUnavailable("SoulSync can't be reached.")
    setup.watcher.look()
    assert setup.store.keys() == [] and setup.ntfy.sent == []
    setup.listening.fail = None
    setup.at = datetime(2026, 12, 1, 1, 10)
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"] and len(setup.ntfy.sent) == 2


def test_soulsyncs_own_words_are_never_logged(setup, caplog):
    # Why listening isn't available can be SoulSync's free text, which can hold anything, so it isn't logged.
    setup.listening.fail = ListeningUnavailable("SoulSync said: Artist One the-key.")
    with caplog.at_level("INFO", logger="voice_assistant.wrapped"):
        setup.watcher.look()
    assert setup.store.keys() == []
    assert "listening isn't available" in caplog.text
    assert "Artist One" not in caplog.text and "the-key" not in caplog.text


def test_a_snapshot_from_before_the_months_last_rebuild_isnt_used(setup):
    # SoulSync's last rebuild of the month is at 00:30 at the latest, and Nova reads it by 00:35.
    assert wrapped_module.SNAPSHOT_READY_AFTER == timedelta(minutes=35)
    setup.listening.at = datetime(2026, 11, 28, 12, 0).timestamp()
    for hour, minute in ((0, 10), (3, 0)):
        setup.at = datetime(2026, 12, 1, hour, minute)
        setup.watcher.look()
        assert setup.store.keys() == [] and setup.ntfy.sent == []
    assert setup.listening.asked == 2
    # Once Nova has read SoulSync again, the next look makes it.
    setup.listening.at = datetime(2026, 12, 1, 3, 20).timestamp()
    setup.at = datetime(2026, 12, 1, 4, 0)
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"] and len(setup.ntfy.sent) == 2


def test_the_snapshot_must_be_from_after_00_35_on_the_1st(setup):
    setup.listening.at = datetime(2026, 11, 30, 23, 50).timestamp()
    setup.at = datetime(2026, 12, 1, 0, 10)
    setup.watcher.look()
    assert setup.store.keys() == []
    setup.listening.at = datetime(2026, 12, 1, 0, 34, 59).timestamp()
    setup.watcher.look()
    assert setup.store.keys() == []
    setup.listening.at = datetime(2026, 12, 1, 0, 40).timestamp()
    setup.at = datetime(2026, 12, 1, 1, 5)
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"]


def test_a_snapshot_with_no_time_isnt_used(setup):
    setup.listening.snapshot = replace(setup.listening.snapshot, at=None)
    setup.listening.require = lambda: setup.listening.snapshot
    setup.watcher.look()
    assert setup.store.keys() == []


def test_made_late_from_a_fresh_snapshot(setup):
    setup.at = datetime(2026, 12, 9, 12, 0)
    setup.listening.at = datetime(2026, 12, 9, 11, 40).timestamp()
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"]


def test_a_failure_to_make_is_tried_again_and_never_ends_the_look(setup, monkeypatch):
    calls = []

    def broken(*args):
        calls.append(args)
        raise KeyError("odd shape")

    monkeypatch.setattr(wrapped_module, "make_with_pictures", broken)
    setup.watcher.look()
    assert setup.store.keys() == [] and len(calls) == 2


def test_nothing_made_when_there_were_no_plays(setup):
    setup.listening.snapshot.windows["30d"]["overview"]["total_plays"] = 0
    setup.listening.snapshot.year["totals"]["plays"] = 0
    setup.watcher.look()
    assert setup.store.keys() == [] and setup.ntfy.sent == []


def test_not_made_when_off(tmp_path):
    off = Setup(tmp_path, enabled=False)
    off.watcher.look()
    assert off.store.keys() == [] and off.ntfy.sent == [] and off.listening.asked == 0

    # Monthly off skips the months only.
    no_months = Setup(tmp_path / "b", monthly=False)
    no_months.watcher.look()
    assert no_months.store.keys() == ["2026"]
    assert no_months.messages() == [("Your 2026 Wrapped is ready.", "https://nova.example.com/wrapped?key=2026")]


def test_a_change_of_settings_is_used_at_the_next_look(setup):
    setup.settings["enabled"] = False
    setup.watcher.look()
    assert setup.store.keys() == []
    setup.settings["enabled"] = True
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"]


def test_year_only_in_yearly_month(tmp_path):
    november = Setup(tmp_path, at=datetime(2026, 11, 1, 0, 10))
    november.watcher.look()
    assert november.store.keys() == ["2026-10"]

    # Moved to November on the settings page, the year is made then.
    moved = Setup(tmp_path / "b", at=datetime(2026, 11, 1, 0, 10), yearly_month=11)
    moved.watcher.look()
    assert moved.store.keys() == ["2026", "2026-10"]

    # In January the year is the one which has just ended.
    january = Setup(tmp_path / "c", at=datetime(2027, 1, 1, 0, 10), yearly_month=1)
    january.watcher.look()
    assert january.store.keys() == ["2026", "2026-12"]


def test_a_bad_yearly_month_makes_no_year_and_still_makes_the_month(tmp_path):
    odd = Setup(tmp_path, yearly_month="soon")
    odd.watcher.look()
    assert odd.store.keys() == ["2026-11"]


def test_with_no_phone_topic_it_is_made_and_nothing_is_sent(setup):
    setup.ntfy.phone = ""
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"] and setup.ntfy.sent == []


def test_with_no_ntfy_it_is_made(tmp_path):
    made = Setup(tmp_path)
    made.watcher = WrappedWatcher(made.listening, made.store, None, lambda: made.settings,
                                  clock=lambda: made.at.timestamp())
    made.watcher.look()
    assert made.store.keys() == ["2026", "2026-11"]


def test_the_notification_links_to_the_address_the_brain_gives_the_page(tmp_path):
    # Not only one set under Wrapped, which a stranger with no interest in Wrapped never sets.
    made = Setup(tmp_path, link="")
    made.watcher = WrappedWatcher(made.listening, made.store, made.ntfy, lambda: made.settings,
                                  clock=lambda: made.at.timestamp(), page_url=lambda: "https://nova.tail1234.ts.net/")
    made.watcher.look()
    assert made.messages()[0][1] == "https://nova.tail1234.ts.net/wrapped?key=2026-11"


def test_no_link_no_click(setup):
    setup.settings["link"] = ""
    setup.watcher.look()
    assert setup.messages() == [("Your November Wrapped is ready.", ""), ("Your 2026 Wrapped is ready.", "")]


def test_a_notification_which_failed_is_sent_again_at_the_next_look_and_after_a_restart(setup):
    setup.ntfy.works = False
    setup.watcher.look()
    assert len(setup.ntfy.sent) == 2
    # Still untold, as the file says, so a restart doesn't lose it.
    assert setup.store.load("2026-11")["told"] is False
    setup.ntfy.works = True
    setup.at = datetime(2026, 12, 1, 1, 10)
    setup.new().look()
    assert len(setup.ntfy.sent) == 4 and setup.ntfy.sent[2:] == setup.ntfy.sent[:2]
    assert setup.store.load("2026-11")["told"] is True and setup.store.load("2026")["told"] is True
    setup.watcher.look()
    setup.new().look()
    assert len(setup.ntfy.sent) == 4


def test_made_in_quiet_hours_is_told_at_the_first_look_outside_them(setup):
    setup.ntfy.night = True
    setup.at = datetime(2026, 12, 1, 0, 50)
    setup.watcher.look()
    assert setup.store.keys() == ["2026", "2026-11"] and setup.ntfy.sent == []
    assert setup.store.load("2026-11")["told"] is False
    setup.at = datetime(2026, 12, 1, 3, 5)
    setup.watcher.look()
    assert setup.ntfy.sent == []
    setup.ntfy.night = False
    setup.at = datetime(2026, 12, 1, 8, 0)
    setup.watcher.look()
    assert [message for message, _ in setup.messages()] == ["Your November Wrapped is ready.",
                                                            "Your 2026 Wrapped is ready."]
    setup.at = datetime(2026, 12, 1, 9, 0)
    setup.watcher.look()
    assert len(setup.ntfy.sent) == 2


def test_a_restart_between_making_it_and_telling_still_tells_once(setup):
    setup.ntfy.night = True
    setup.at = datetime(2026, 12, 1, 0, 50)
    setup.watcher.look()
    setup.ntfy.night = False
    setup.at = datetime(2026, 12, 1, 8, 0)
    restarted = setup.new()
    restarted.look()
    assert len(setup.ntfy.sent) == 2
    setup.new().look()
    assert len(setup.ntfy.sent) == 2


def test_an_untold_one_from_an_earlier_month_is_left_alone(setup):
    setup.store.save({"key": "2026-10", "kind": "month", "plays": 1, "told": False}, [])
    # And one this month's from before there was a told field is taken as told.
    setup.store.save({"key": "2026-11", "kind": "month", "plays": 1}, [])
    setup.at = datetime(2026, 12, 9, 12, 0)
    setup.watcher.look()
    assert [message for message, _ in setup.messages()] == ["Your 2026 Wrapped is ready."]
    assert setup.store.load("2026-10")["told"] is False


def test_what_the_store_says_of_being_told_is_kept_with_the_rest(setup):
    setup.store.save({"key": "2026-11", "kind": "month", "plays": 7, "told": False}, [(b"x", "image/png")])
    setup.store.mark_told("2026-11")
    assert setup.store.load("2026-11") == {"key": "2026-11", "kind": "month", "plays": 7, "told": True}
    assert setup.store.picture("2026-11", 0) == (b"x", "image/png")
    # One which isn't there, or isn't a key, is left alone.
    setup.store.mark_told("2026-10")
    setup.store.mark_told("../x")
    assert setup.store.keys() == ["2026-11"]


def test_the_thread_looks_at_once_and_stops(setup):
    looked = threading.Event()
    setup.watcher.look = looked.set
    setup.watcher.start()
    try:
        assert looked.wait(5)
        assert [t for t in threading.enumerate() if t.name == "wrapped" and t.daemon]
    finally:
        setup.watcher.stop()
    assert not [t for t in threading.enumerate() if t.name == "wrapped"]
    assert wrapped_module.LOOK_EVERY == 3600


def test_a_look_which_fails_doesnt_end_the_thread(setup, monkeypatch):
    looks = []

    def look():
        looks.append(1)
        raise RuntimeError("boom")

    setup.watcher.look = look
    monkeypatch.setattr(wrapped_module, "LOOK_EVERY", 0.01)
    setup.watcher.start()
    try:
        give_up = time.monotonic() + 5
        while len(looks) < 3 and time.monotonic() < give_up:
            time.sleep(0.01)
        assert len(looks) >= 3
    finally:
        setup.watcher.stop()


# Filling in the songs and covers of a Wrapped made without them

def _old(kind="month", told=True):
    """
    A Wrapped as it was saved before songs had ids and covers, a song or an album being only its name, artist and
    plays, and the one picture it had, an artist's, which is picture 0.
    """
    made, pictures = make_with_pictures(_snapshot({ARTIST_ONE: (b"artist one", "image/jpeg")}), kind, DECEMBER)
    plain = ("name", "artist", "plays")
    return {**made, "told": told, "top_tracks": [{key: song[key] for key in plain} for song in made["top_tracks"]],
            "top_albums": [{key: album[key] for key in plain} for album in made["top_albums"]]}, pictures


def _saved_old(tmp_path):
    """A store with November's Wrapped saved the old way, and the Wrapped as it was saved."""
    store = WrappedStore(str(tmp_path / "wrapped"))
    old, pictures = _old()
    store.save(old, pictures)
    return store, old


def _library_with_everything():
    """
    A FakeLibrary with every song and album the fixtures name, Song A to E and Album One to Five, each song on the
    album of its place in the list and with that album's cover, whose bytes are its id.
    """
    numbers = ["One", "Two", "Three", "Four", "Five"]
    songs = {f"Song {letter}": [{"id": f"nav-{letter}", "title": f"Song {letter}", "album": f"Album {number}",
                                 "coverArt": f"art-{number}"}] for letter, number in zip("ABCDE", numbers)}
    albums = {f"Album {number}": [{"id": f"track-{number}", "album": f"Album {number}", "coverArt": f"art-{number}"}]
              for number in numbers}
    covers = {f"art-{number}": (f"art-{number}".encode(), "image/jpeg") for number in numbers}
    return FakeLibrary(songs, albums, covers)


def _not_in(wrapped, *names):
    """A Wrapped's fields apart from the named ones."""
    return {key: value for key, value in wrapped.items() if key not in names}


def test_fill_in_adds_songs_and_covers_and_keeps_every_figure(tmp_path):
    store, old = _saved_old(tmp_path)
    library = FakeLibrary(
        songs={
            # A clean copy listed before an explicit one: the explicit one is the song.
            "Song A": [{"id": "c", "title": "Song A", "album": "Album One", "explicitStatus": "clean",
                        "coverArt": "al-clean"},
                       {"id": "e", "title": "Song A", "album": "Album One", "explicitStatus": "explicit",
                        "coverArt": "al-1"}],
            # Only a clean copy: it is the song, there being no other.
            "Song B": [{"id": "only-clean", "title": "Song B", "album": "Album Two", "explicitStatus": "clean",
                        "coverArt": "al-2"}]},
        albums={"Album One": [{"id": "t1", "coverArt": "al-1"}, {"id": "t2", "coverArt": "al-other"}],
                # The first track which has a cover gives the album's.
                "Album Two": [{"id": "t3"}, {"id": "t4", "coverArt": "al-2"}]},
        covers={"al-1": (b"cover one", "image/jpeg"), "al-2": (b"cover two", "image/png")})

    assert fill_in(store, "2026-11", library) is True

    filled = store.load("2026-11")
    # Song C and Album Three aren't in Navidrome: they have none, as one made now would have.
    assert [(song["song"], song["album"], song["picture"]) for song in filled["top_tracks"]] == [
        ("e", "Album One", 1), ("only-clean", "Album Two", 2), (None, None, None)]
    assert [album["picture"] for album in filled["top_albums"]] == [1, 2, None]
    # The covers are numbered after the artist's picture, and a song's and its album's, being one, are kept once.
    assert store.pictures_of("2026-11") == [
        (b"artist one", "image/jpeg"), (b"cover one", "image/jpeg"), (b"cover two", "image/png")]
    assert store.picture("2026-11", 1) == (b"cover one", "image/jpeg")
    # Each cover is asked for once, at the size the story's cards want, and a song's goes before the next song.
    assert library.asked == [
        ("song", "Song A", "Artist One"), ("cover", "al-1", 600), ("song", "Song B", "Artist Two"),
        ("cover", "al-2", 600), ("song", "Song C", "Artist Three"), ("album", "Album One", "Artist One"),
        ("album", "Album Two", "Artist Two"), ("album", "Album Three", "Artist Three")]
    # Every figure is as it was, told included, and each song and album is the same one.
    assert filled["filled"] is True
    assert _not_in(filled, "top_tracks", "top_albums", "filled") == _not_in(old, "top_tracks", "top_albums")
    plain = ("name", "artist", "plays")
    assert [{key: song[key] for key in plain} for song in filled["top_tracks"]] == old["top_tracks"]
    assert [{key: album[key] for key in plain} for album in filled["top_albums"]] == old["top_albums"]


def test_fill_in_happens_once(tmp_path):
    store, old = _saved_old(tmp_path)
    # Nothing is found, but it is filled in all the same, so it isn't looked for again, however often it is looked at.
    library = FakeLibrary()
    assert fill_in(store, "2026-11", library) is True
    asked = list(library.asked)
    assert asked and store.load("2026-11")["filled"] is True
    assert fill_in(store, "2026-11", library) is False and library.asked == asked
    # Nor by a library which has everything.
    later = _library_with_everything()
    assert fill_in(store, "2026-11", later) is False and later.asked == []
    filled = store.load("2026-11")
    assert [(song["song"], song["album"], song["picture"]) for song in filled["top_tracks"]] == [(None, None, None)] * 3
    assert [album["picture"] for album in filled["top_albums"]] == [None] * 3
    assert store.pictures_of("2026-11") == [(b"artist one", "image/jpeg")]
    assert _not_in(filled, "top_tracks", "top_albums", "filled") == _not_in(old, "top_tracks", "top_albums")


_SONG_A = [{"id": "e", "title": "Song A", "album": "Album One", "explicitStatus": "explicit", "coverArt": "al-1"}]


@pytest.mark.parametrize("songs, albums", [
    ({"Song A": requests.ConnectionError("down")}, {}),
    ({"Song A": _SONG_A, "Song B": NavidromeError("broken")}, {}),
    ({"Song A": _SONG_A}, {"Album One": requests.Timeout("slow")})],
    ids=["at the first song", "at the second song, after the first's cover", "at an album, after every song"])
def test_fill_in_waits_when_navidrome_is_down_and_marks_nothing(tmp_path, songs, albums):
    store, old = _saved_old(tmp_path)
    library = FakeLibrary(songs, albums, {"al-1": (b"cover one", "image/jpeg")})
    with pytest.raises((requests.RequestException, NavidromeError)):
        fill_in(store, "2026-11", library)
    # Nothing was saved: not that it is filled, nor the songs and covers found before Navidrome failed.
    assert store.load("2026-11") == old
    assert sorted(os.listdir(tmp_path / "wrapped")) == ["2026-11-0.jpg", "2026-11.json"]
    # Asked again once it answers, it is filled in.
    assert fill_in(store, "2026-11", FakeLibrary()) is True
    assert store.load("2026-11")["filled"] is True


def test_an_albums_cover_is_an_explicit_editions_before_a_clean_ones(tmp_path):
    store, _ = _saved_old(tmp_path)
    library = FakeLibrary(
        albums={
            # The clean edition's track listed first, and the explicit edition's second: the explicit one's cover.
            "Album One": [{"id": "t1", "title": "Song A", "album": "Album One", "albumId": "clean-1",
                           "explicitStatus": "clean", "coverArt": "al-clean"},
                          {"id": "t2", "title": "Song A", "album": "Album One", "albumId": "explicit-1",
                           "explicitStatus": "explicit", "coverArt": "al-explicit"}],
            # Only clean editions, the first track with no cover: the first which has one gives it.
            "Album Two": [{"id": "t3", "title": "Song B", "album": "Album Two (Clean)"},
                          {"id": "t4", "title": "Song B", "album": "Album Two (Clean)", "coverArt": "al-2"}]},
        covers={"al-clean": (b"clean cover", "image/jpeg"), "al-explicit": (b"explicit cover", "image/jpeg"),
                "al-2": (b"cover two", "image/jpeg")})
    assert fill_in(store, "2026-11", library) is True
    filled = store.load("2026-11")
    assert [album["picture"] for album in filled["top_albums"]] == [1, 2, None]
    assert store.picture("2026-11", 1) == (b"explicit cover", "image/jpeg")
    assert store.picture("2026-11", 2) == (b"cover two", "image/jpeg")
    # The clean edition's cover isn't even asked for.
    assert ("cover", "al-clean", 600) not in library.asked


@pytest.mark.parametrize("cover", [None, (b"a gif", "image/gif")], ids=["none", "a type the page can't show"])
def test_a_cover_which_cant_be_had_leaves_the_picture_none_and_the_song_found(tmp_path, cover):
    store, _ = _saved_old(tmp_path)
    library = FakeLibrary(songs={"Song A": _SONG_A}, albums={"Album One": [{"id": "t1", "coverArt": "al-1"}]},
                          covers={"al-1": cover} if cover else {})
    assert fill_in(store, "2026-11", library) is True
    filled = store.load("2026-11")
    assert [(song["song"], song["album"], song["picture"]) for song in filled["top_tracks"][:1]] == [
        ("e", "Album One", None)]
    assert filled["top_albums"][0]["picture"] is None
    # The song and its album share the cover: it is asked for once, and a miss isn't asked again.
    assert library.asked.count(("cover", "al-1", 600)) == 1
    assert store.pictures_of("2026-11") == [(b"artist one", "image/jpeg")] and filled["filled"] is True


def test_a_new_wrapped_is_never_filled_in_when_every_song_and_album_has_its_cover(tmp_path):
    complete, pictures = make_with_pictures(_snapshot({ARTIST_ONE: (b"one", "image/jpeg")}), "month", DECEMBER,
                                            _fetcher()[0])
    assert None not in [entry["picture"] for entry in complete["top_tracks"] + complete["top_albums"]]
    store, library = WrappedStore(str(tmp_path)), FakeLibrary()
    # An artist with no picture, or a song SoulSync gave no id for, is not for Navidrome to put right.
    for changed in ({}, {"top_artists": [{"name": "Artist One", "plays": 3, "picture": None}]},
                    {"top_tracks": [{**song, "song": None} for song in complete["top_tracks"]]}):
        saved = {**complete, **changed, "told": True}
        store.save(saved, pictures)
        assert fill_in(store, "2026-11", library) is False
        assert store.load("2026-11") == saved
    assert library.asked == [] and store.pictures_of("2026-11") == pictures


def _save_without_one_cover(store):
    """
    Saves November's Wrapped to a store as it is made now but for the one cover which Song B and Album Two share,
    which SoulSync couldn't give. Returns the Wrapped as it was made, and its pictures: the seven it has.
    """
    fetch, _ = _fetcher(lambda url: None if url.endswith("album-two") else (url.encode(), "image/jpeg"))
    new, pictures = make_with_pictures(_snapshot({ARTIST_ONE: (b"one", "image/jpeg")}), "month", DECEMBER, fetch)
    assert [song["picture"] for song in new["top_tracks"]] == [5, None, 6] and len(pictures) == 7
    store.save({**new, "told": True}, pictures)
    return new, pictures


def test_a_new_wrapped_with_a_missing_cover_gets_it_once_and_keeps_everything_else(tmp_path):
    store = WrappedStore(str(tmp_path))
    new, pictures = _save_without_one_cover(store)
    library = FakeLibrary(
        songs={"Song B": [{"id": "other-id", "title": "Song B", "album": "Other Album", "coverArt": "al-2"}]},
        albums={"Album Two": [{"id": "t", "coverArt": "al-2"}]}, covers={"al-2": (b"cover two", "image/png")})

    assert fill_in(store, "2026-11", library) is True

    # Only the missing cover is looked for, and found once, for the song and the album which share it.
    assert library.asked == [("song", "Song B", "Artist Two"), ("cover", "al-2", 600),
                             ("album", "Album Two", "Artist Two")]
    expected = copy.deepcopy({**new, "told": True, "filled": True})
    expected["top_tracks"][1]["picture"] = expected["top_albums"][1]["picture"] = 7
    # The song keeps SoulSync's id and its album, not the library's; every picture number is as it was.
    assert store.load("2026-11") == expected and expected["top_tracks"][1]["song"] == "trk-b"
    assert store.pictures_of("2026-11") == pictures + [(b"cover two", "image/png")]
    assert fill_in(store, "2026-11", library) is False


@pytest.mark.parametrize("status", ["explicit", "clean", None], ids=["explicit", "clean", "unmarked"])
def test_a_new_wrappeds_missing_cover_is_of_the_copy_with_the_id_it_keeps(tmp_path, status):
    store = WrappedStore(str(tmp_path))
    _, pictures = _save_without_one_cover(store)
    # An explicit copy on a single is listed first, and then the copy whose id SoulSync gave, which is on the album,
    # however it is marked: it is the song which the Wrapped plays, so its cover is the one to show with it.
    library = FakeLibrary(
        songs={"Song B": [
            {"id": "single-b", "title": "Song B", "album": "Single Two", "explicitStatus": "explicit",
             "coverArt": "al-single"},
            {"id": "trk-b", "title": "Song B", "album": "Album Two", "explicitStatus": status, "coverArt": "al-2"}]},
        albums={"Album Two": [{"id": "t", "coverArt": "al-2"}]},
        covers={"al-single": (b"single", "image/jpeg"), "al-2": (b"cover two", "image/png")})
    assert fill_in(store, "2026-11", library) is True
    assert library.asked == [("song", "Song B", "Artist Two"), ("cover", "al-2", 600),
                             ("album", "Album Two", "Artist Two")]
    filled = store.load("2026-11")
    assert (filled["top_tracks"][1]["song"], filled["top_tracks"][1]["picture"]) == ("trk-b", 7)
    assert store.pictures_of("2026-11") == pictures + [(b"cover two", "image/png")]


def test_a_new_wrappeds_missing_cover_is_of_a_copy_on_its_album_when_its_id_isnt_listed(tmp_path):
    store = WrappedStore(str(tmp_path))
    _, pictures = _save_without_one_cover(store)
    # No copy has the id SoulSync gave. The copies on the album it keeps, Album Two, are the ones to choose from, an
    # explicit one before a clean one, though a compilation's explicit copy is listed first.
    library = FakeLibrary(
        songs={"Song B": [
            {"id": "hits-b", "title": "Song B", "album": "Hits", "explicitStatus": "explicit", "coverArt": "al-hits"},
            {"id": "clean-b", "title": "Song B", "album": "Album Two", "explicitStatus": "clean",
             "coverArt": "al-clean"},
            {"id": "new-b", "title": "Song B", "album": "album two", "explicitStatus": "explicit",
             "coverArt": "al-2"}]},
        covers={"al-hits": (b"hits", "image/jpeg"), "al-clean": (b"clean", "image/jpeg"),
                "al-2": (b"cover two", "image/png")})
    assert fill_in(store, "2026-11", library) is True
    assert ("cover", "al-2", 600) in library.asked and not [ask for ask in library.asked if ask[1] in (
        "al-hits", "al-clean")]
    # The id it keeps is still its own, and so is its album.
    filled = store.load("2026-11")["top_tracks"][1]
    assert (filled["song"], filled["album"], filled["picture"]) == ("trk-b", "Album Two", 7)
    assert store.pictures_of("2026-11") == pictures + [(b"cover two", "image/png")]


def test_a_new_wrapped_gets_the_album_and_song_it_lacks_and_keeps_the_ones_it_has(tmp_path):
    new, _ = make_with_pictures(_snapshot(), "month", DECEMBER)
    new["top_tracks"][0].update(album=None, song="trk-a")
    new["top_tracks"][1].update(album="Album Two", song=None)
    store = WrappedStore(str(tmp_path))
    store.save(new, [])
    # Each has an explicit copy on a compilation listed first. The first song is found by the id it keeps, and the
    # second, which has no id, by the album it keeps.
    library = FakeLibrary(songs={
        "Song A": [{"id": "hits-a", "title": "Song A", "album": "Hits", "explicitStatus": "explicit",
                    "coverArt": "al-hits"},
                   {"id": "trk-a", "title": "Song A", "album": "Found One", "coverArt": "al-1"}],
        "Song B": [{"id": "hits-b", "title": "Song B", "album": "Hits", "explicitStatus": "explicit",
                    "coverArt": "al-hits"},
                   {"id": "found-b", "title": "Song B", "album": "Album Two", "coverArt": "al-2"}]},
        covers={"al-hits": (b"hits", "image/jpeg"), "al-1": (b"cover one", "image/jpeg"),
                "al-2": (b"cover two", "image/jpeg")})
    assert fill_in(store, "2026-11", library) is True
    first, second, third = store.load("2026-11")["top_tracks"]
    assert (first["song"], first["album"], first["picture"]) == ("trk-a", "Found One", 0)
    assert (second["song"], second["album"], second["picture"]) == ("found-b", "Album Two", 1)
    assert ("cover", "al-hits", 600) not in library.asked
    # Song C, which had its album and id, is looked for only for its cover, which Navidrome hasn't got.
    assert (third["song"], third["album"], third["picture"]) == ("trk-c", "Album Three", None)


def _everything_in(folder):
    """Every file in a folder, by name, with what is in it."""
    return {name: (folder / name).read_bytes() for name in os.listdir(folder)}


def test_fill_in_leaves_a_wrapped_alone_whose_pictures_have_a_gap(tmp_path):
    store = WrappedStore(str(tmp_path))
    _save_without_one_cover(store)
    os.remove(tmp_path / "2026-11-3.jpg")
    before = _everything_in(tmp_path)
    library = _library_with_everything()
    with pytest.raises(OSError):
        fill_in(store, "2026-11", library)
    # Navidrome wasn't asked, and neither the Wrapped nor any picture was written: its entries still point at the
    # pictures they did, which a new cover numbered 3 would have taken the place of.
    assert library.asked == [] and _everything_in(tmp_path) == before
    assert "filled" not in store.load("2026-11")


def test_the_watcher_leaves_a_wrapped_with_a_gap_in_its_pictures_as_it_is_and_logs_its_key(setup, tmp_path, caplog):
    setup.settings["yearly_month"] = 6
    setup.at = datetime(2026, 12, 9, 12, 0)
    _save_without_one_cover(setup.store)
    os.remove(tmp_path / "wrapped" / "2026-11-3.jpg")
    before = _everything_in(tmp_path / "wrapped")
    setup.library = _library_with_everything()
    with caplog.at_level("INFO", logger="voice_assistant.wrapped"):
        setup.watcher.look()
    assert "Couldn't fill in the Wrapped 2026-11 yet (OSError)" in caplog.text
    assert setup.library.asked == [] and _everything_in(tmp_path / "wrapped") == before


@pytest.mark.parametrize("key", ["2026-10", "../x", "", None], ids=["not saved", "a path", "empty", "none"])
def test_fill_in_of_a_wrapped_which_isnt_there_asks_nothing(tmp_path, key):
    store, _ = _saved_old(tmp_path)
    library = FakeLibrary()
    assert fill_in(store, key, library) is False and library.asked == []


def test_a_wrapped_with_no_songs_or_albums_has_nothing_to_fill_in(tmp_path):
    store, library = WrappedStore(str(tmp_path)), FakeLibrary()
    store.save({**_wrapped("2026-11"), "top_tracks": [], "top_albums": []}, [])
    store.save(_wrapped("2026-10"), [])
    assert fill_in(store, "2026-11", library) is False and fill_in(store, "2026-10", library) is False
    assert library.asked == [] and "filled" not in store.load("2026-11") and "filled" not in store.load("2026-10")


def test_the_watcher_fills_in_old_ones_and_logs_no_names(setup, caplog):
    # A month and a year saved the old way, both told of, so that nothing is made or sent.
    for kind in ("month", "year"):
        setup.store.save(*_old(kind))
    setup.at = datetime(2026, 12, 9, 12, 0)
    # With no Navidrome set up they stay as they are, and are looked at again at the next look.
    setup.watcher.look()
    assert not setup.store.load("2026-11").get("filled") and not setup.store.load("2026").get("filled")
    assert setup.libraries_made == 1

    setup.library = _library_with_everything()
    with caplog.at_level("INFO", logger="voice_assistant.wrapped"):
        setup.watcher.look()
    # The library is made once for the look, though two need filling in.
    assert setup.libraries_made == 2
    for key in ("2026-11", "2026"):
        filled = setup.store.load(key)
        assert filled["filled"] is True and filled["told"] is True
        for song in filled["top_tracks"]:
            assert song["song"] == f"nav-{song['name'][-1]}"
            number = song["album"].split()[-1]
            assert setup.store.picture(key, song["picture"]) == (f"art-{number}".encode(), "image/jpeg")
        for album in filled["top_albums"]:
            number = album["name"].split()[-1]
            assert setup.store.picture(key, album["picture"]) == (f"art-{number}".encode(), "image/jpeg")
    assert setup.ntfy.sent == []
    # What is logged is which Wrapped, the year's first, and how much was found: never a song, an album, an artist
    # or an id.
    said = [record.getMessage() for record in caplog.records if record.name == "voice_assistant.wrapped"]
    assert [message.split(",")[0] for message in said] == [
        "Filled in the Wrapped 2026", "Filled in the Wrapped 2026-11"]
    for name in ("Song", "Artist", "Album", "nav-", "art-", "track-"):
        assert name not in caplog.text

    # Once filled in, nothing is made or asked at the next look.
    asked = len(setup.library.asked)
    setup.watcher.look()
    assert setup.libraries_made == 2 and len(setup.library.asked) == asked


def test_a_fill_in_which_fails_is_logged_by_its_key_and_kind_and_tried_again_at_the_next_look(setup, caplog):
    setup.settings["yearly_month"] = 6
    setup.store.save(*_old("month"))
    setup.at = datetime(2026, 12, 9, 12, 0)
    # Navidrome's own errors can hold the address asked, its token and the name looked for.
    setup.library = FakeLibrary(songs={"Song A": requests.ConnectionError(
        "HTTPConnectionPool(host='nav.example'): /rest/search3?u=Artist One&t=secret-token&query=Song A")})
    with caplog.at_level("INFO", logger="voice_assistant.wrapped"):
        setup.watcher.look()
    assert "Couldn't fill in the Wrapped 2026-11 yet" in caplog.text and "ConnectionError" in caplog.text
    for secret in ("nav.example", "secret-token", "Artist One", "Song A", "Traceback"):
        assert secret not in caplog.text
    assert not setup.store.load("2026-11").get("filled")

    setup.library = _library_with_everything()
    setup.watcher.look()
    assert setup.store.load("2026-11")["filled"] is True


def test_one_which_cant_be_filled_in_doesnt_stop_the_others(setup):
    for kind in ("month", "year"):
        setup.store.save(*_old(kind))
    setup.at = datetime(2026, 12, 9, 12, 0)
    # Only the year has a Song D, and the year comes first: it fails, and the month is still filled in.
    setup.library = _library_with_everything()
    setup.library.songs["Song D"] = requests.Timeout("slow")
    setup.watcher.look()
    assert setup.store.load("2026-11")["filled"] is True and not setup.store.load("2026").get("filled")
    setup.library.songs["Song D"] = _library_with_everything().songs["Song D"]
    setup.watcher.look()
    assert setup.store.load("2026")["filled"] is True


def test_a_wrapped_made_without_its_covers_is_filled_in_by_the_look_which_made_it(setup):
    # SoulSync isn't set up, so the covers of the songs and albums couldn't be fetched as they were made.
    setup.soulsync = None
    setup.library = _library_with_everything()
    setup.watcher.look()
    assert [message for message, _ in setup.messages()] == ["Your November Wrapped is ready.",
                                                            "Your 2026 Wrapped is ready."]
    for key in ("2026-11", "2026"):
        wrapped = setup.store.load(key)
        # Told of before it was filled in, which doesn't change that, and the ids it was made with are kept.
        assert wrapped["filled"] is True and wrapped["told"] is True
        letters = "abcde"[:len(wrapped["top_tracks"])]
        assert [song["song"] for song in wrapped["top_tracks"]] == [f"trk-{letter}" for letter in letters]
        for entry in wrapped["top_tracks"] + wrapped["top_albums"]:
            assert isinstance(entry["picture"], int)
        number = wrapped["top_albums"][0]["name"].split()[-1]
        assert setup.store.picture(key, wrapped["top_albums"][0]["picture"]) == (f"art-{number}".encode(), "image/jpeg")


def test_a_look_with_nothing_to_fill_in_doesnt_make_the_library(setup):
    setup.library = _library_with_everything()
    setup.watcher.look()
    # Made with every cover, so there's nothing for Navidrome to find.
    assert setup.store.keys() == ["2026", "2026-11"] and "filled" not in setup.store.load("2026-11")
    assert setup.libraries_made == 0 and setup.library.asked == []


# Nova reading it out

def _saved_store(tmp_path):
    """The store with November's Wrapped and the year's, made from the fixtures, and October's, older."""
    store = WrappedStore(str(tmp_path / "wrapped"))
    october = dict(make(_snapshot(), "month", datetime(2026, 11, 1, 0, 10)), top_artists=[
        {"name": "Artist Nine", "plays": 12, "picture": None}])
    store.save(october, [])
    store.save(make(_snapshot(), "month", DECEMBER), [])
    store.save(make(_snapshot(), "year", DECEMBER), [])
    return store


def _ask_for(store, **params):
    return ActionExecutor(wrapped=store).execute(Action("get_wrapped", params, from_model=True))


def test_get_wrapped_says_top_artist(tmp_path):
    store = _saved_store(tmp_path)
    # The newest is the year's.
    said = _ask_for(store)
    assert said.ok
    assert said.say.startswith("Your 2026 Wrapped, for 1 December 2025 to 15 November 2026.")
    assert "Top artist: Artist One, with 200 plays." in said.say
    assert "Top song: Song A by Artist One, with 40 plays." in said.say
    assert "You listened for 3,000 minutes, about 50 hours, in 900 plays." in said.say
    assert "You're an evening listener: you listen most around 6pm." in said.say
    assert "Busiest day: Friday 13 November, with 30 plays." in said.say
    assert "Artists you found this year: Artist Seven, Artist Eight" in said.say
    # The month's, newest first, by "month" or by its key.
    month = _ask_for(store, which="month")
    assert month.say.startswith("Your November 2026 Wrapped, for 1 November to 30 November 2026.")
    assert "Top artist: Artist One, with 30 plays." in month.say and "You're a night owl" in month.say
    assert "You listened for 440 minutes, about 7 hours, in 480 plays." in month.say
    assert "Top genre: Jazz, 70% of your plays." in month.say and "Longest streak: 9 days in a row." in month.say
    assert _ask_for(store, which="2026-11").say == month.say
    assert _ask_for(store, which="year").say == said.say
    assert "Top artist: Artist Nine, with 12 plays." in _ask_for(store, which="2026-10").say
    # One there isn't, and what isn't one.
    assert _ask_for(store, which="2025-11").say == "There's no Wrapped for November 2025."
    assert _ask_for(store, which="2025").say == "There's no Wrapped for 2025."
    for which in ("../x", "last week", 7):
        assert not _ask_for(store, which=which).ok
    # Claude answers from it, rather than it being said.
    assert "get_wrapped" in ActionExecutor().read_tools()
    offered = {tool["name"]: tool for tool in ActionExecutor(wrapped=store).tool_schemas()}
    assert "four or five sentences" in offered["get_wrapped"]["description"]
    assert offered["get_wrapped"]["input_schema"]["required"] == []


def test_get_wrapped_minutes_under_two_hours_are_only_minutes(tmp_path):
    store = WrappedStore(str(tmp_path / "wrapped"))
    store.save({"key": "2026-11", "kind": "month", "minutes": 95, "plays": 30}, [])
    assert "You listened for 95 minutes, in 30 plays." in _ask_for(store).say


def test_get_wrapped_none_yet(tmp_path):
    store = WrappedStore(str(tmp_path / "wrapped"))
    for which in (None, "year", "month", "2026-11"):
        said = _ask_for(store, which=which)
        assert (said.ok, said.say) == (False, "Your first Wrapped is made on the 1st of next month.")
    # Only monthly ones so far.
    store.save(make(_snapshot(), "month", DECEMBER), [])
    assert _ask_for(store, which="year").say == "There's no yearly Wrapped yet."
    # Not offered without the store.
    assert "get_wrapped" not in {tool["name"] for tool in ActionExecutor().tool_schemas()}
    said = "Wrapped needs SoulSync, which isn't set up. Add its address on the settings page, under Music, and its key under Keys."
    assert ActionExecutor().execute(Action("get_wrapped")).say == said
