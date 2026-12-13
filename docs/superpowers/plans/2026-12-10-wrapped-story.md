# The Wrapped as a story to watch: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the Wrapped page as mock-up C's animated story (ten cards a month, eleven a year), with his songs playing from Navidrome, built only from true, saved figures.

**Architecture:** `wrapped.py` saves more with each Wrapped (days, hours, covers, song ids) and fills in old ones from Navidrome; the settings page serves a clip endpoint that passes 30-second MP3 bits through from Navidrome. The page is rewritten as five small scripts: a pure module that turns a Wrapped into cards and words, the cards' drawing, the sound, the saved image, and the player that runs the story.

**Tech Stack:** Python 3 (requests, pytest), plain JavaScript and CSS (no framework, no build step), node's test runner for the page's pure parts, Navidrome's Subsonic API, SoulSync's stats API.

**Spec:** `docs/superpowers/specs/2026-12-10-wrapped-story-design.md` (read it first; this plan argues from it). Mock-up C, for look and motion only: `/home/nathaniel/work/Home-Assistant/.superpowers/mockups/2026-12-10-wrapped/Wash.dc.html` with its pictures in `img/` beside it. It holds his real listening: never copy a name from it into code, tests, docs or commit messages.

## Global Constraints

- Work in the worktree `/home/nathaniel/work/Home-Assistant-wrapped`, branch `wrapped-redesign`. Never push, never touch the brain, never switch or merge other branches (`feishin`, `polish`, `satellite` belong to other sessions).
- The page's Content-Security-Policy is `default-src 'self'`: no `style` attributes or `<style>` in markup, no inline script, no `data:` or `blob:` in `<img>`, no outside fonts or files. Per-element values go through the CSSOM (`el.style.setProperty("--delay", "0.4s")`).
- Everything from a Wrapped reaches the page through `textContent`, never `innerHTML`.
- Only `transform` and `opacity` animate. Glows are `radial-gradient` backgrounds; no `filter: blur` or `backdrop-filter`.
- No artist, song or album name in logs, code, tests, docs or commits. Tests and the preview use made-up names ("Artist One", "Song One", "Album One").
- House style: British spelling in code and comments; a short comment above a line says why; docstrings in the existing Args/Returns/Raises form; commit messages short and plain ("Wrapped: songs keep their Navidrome id"), ending with the Co-Authored-By line from the session.
- Python tests run on the Pi, one suite at a time: `NOVA_TREE=/home/nathaniel/work/Home-Assistant-wrapped NOVA_CHECK=wrapped bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/pi_test.sh <pytest args>`. Ruff: `ssh -o BatchMode=yes pi 'cd /tmp/nova-check/wrapped && /tmp/nova-check-pytest/bin/ruff check .'` after a pi_test run.
- Node on CT 109 (two cores): check `cat /proc/loadavg` first and wait if the first number is above 3; then `nice -n 19 timeout 600 ~/tools/node/bin/node --max-old-space-size=768 --test --test-concurrency=1 tests/web/<file>.test.mjs` (name each file; the folder form fails). `node --check voice_assistant/web/<script>.js` for every script touched. Never assert equality on DOM nodes or large objects. No repeat runs, no stress loops.
- The story column is `min(100vw, 430px)` wide and the full dynamic height (`100dvh`), centred on black; on a wide screen it is a phone-shaped stage (`height: min(100dvh, 932px)`, `aspect-ratio: 9 / 19.5`). Cards lay out with flex columns, not mock-up C's fixed pixel positions, so tall and short phones both work.
- Version 0.9.9; decision record 0047.
- Tasks 1 to 5 are the data part and stand alone. December's Wrapped (made at 00:05 on 1 January) only gets its days and hours if they are live by then, so if the page isn't ready by late December, they go out first, with his word and a version number agreed then.

## Review Focus

1. **A Wrapped saved before this change** (no `days`, `hours`, `song`, cover `picture`, `filled`): the story plays through with Days and the hour's bars left out, no sound button and no errors. Tested in Task 6 (story) and Task 4 (clip 404).
2. **Thin or tied data**: one or two top songs, a tie for the top song, fewer than five artists, an artist or album without a picture, a top song by several artists that include the top artist. Cards fall back or are left out by the spec's rules. Tested in Task 6.
3. **A window that crosses months**: a Wrapped made late, February, a 31-day month whose 1st falls outside the 30 days. Days stay inside the month and the window, "<n> of <m>" counts only counted days, the biggest day is always a tile. Tested in Task 1 and Task 6.
4. **The clip endpoint asked for anything else**: a place out of range or not a digit, a bad key, an entry with no song, a song Navidrome no longer has, Navidrome down, a very long song. It answers 404 or 502 and never sends more than 30 seconds. Tested in Tasks 3 and 4.
5. **Sound on his phone**: nothing before his first tap, mute remembered (and the page still working when storage throws), pause silences it, a failing clip hides the chip while the story goes on. Tested in Task 11.

---

### Task 1: A month's days, hours, peak hour, busiest day and song ids

**Files:**
- Modify: `voice_assistant/wrapped.py` (`_with_artist`, `make_with_pictures`, new helpers beside `_busiest_day`)
- Test: `tests/test_wrapped.py`

**Interfaces:**
- Produces, in a month's Wrapped: `"days": [{"date": "YYYY-MM-DD", "plays": int}]`, `"hours": [24 ints, midnight first]` or absent when the grid isn't one, `"peak_hour"` and `"time_of_day"` from `hours`, `"busiest_day"` from `days`; `top_tracks` entries `{"name", "artist", "plays", "album", "song"}` (`song` is SoulSync's `id`, which is Navidrome's song id, or None).
- Produces helpers used by Task 2: `_hours(clock) -> Optional[List[int]]` (None unless `clock["grid"]` is 7 lists of 24 numbers), `_tallest(hours) -> Optional[int]` (earliest hour of the most plays; None when all are 0), `_tracks(items, plays: str, pictures) -> List[Dict]`.

- [ ] **Step 1: Write the failing tests** (in `tests/test_wrapped.py`, using `_snapshot()` and overwriting `windows["30d"]` fields)

```python
def _month_with(timeline=None, grid=None, busiest=None):
    snapshot = _snapshot()
    month = snapshot.windows["30d"]
    if timeline is not None:
        month["timeline"] = timeline
    if grid is not None:
        month["clock"]["grid"] = grid
    if busiest is not None:
        month["rhythm"]["busiest_day"] = busiest
    return snapshot

def _days(first, last, plays=5):
    day, out = first, []
    while day <= last:
        out.append({"date": day.isoformat(), "plays": plays})
        day += timedelta(days=1)
    return out

def test_a_month_keeps_only_its_own_days_inside_the_window():
    timeline = _days(date(2026, 10, 31), date(2026, 12, 1))
    wrapped = make(_month_with(timeline), "month", DECEMBER)
    assert [d["date"] for d in wrapped["days"]] == [d["date"] for d in _days(date(2026, 11, 1), date(2026, 11, 30))]

def test_a_month_made_late_leaves_out_the_days_before_its_window_and_after_the_month():
    timeline = _days(date(2026, 11, 2), date(2026, 12, 3))
    wrapped = make(_month_with(timeline), "month", datetime(2026, 12, 3, 9, 0))
    assert wrapped["days"][0]["date"] == "2026-11-03" and wrapped["days"][-1]["date"] == "2026-11-30"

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

def test_a_tie_for_the_peak_hour_takes_the_earlier_hour(): ...      # 9 and 21 equal -> 9
def test_without_a_grid_the_peak_is_soulsyncs_slot_as_before(): ... # grid missing -> clock.peak.hour, no "hours"

def test_the_busiest_day_is_always_one_of_the_months_days():
    timeline = _days(date(2026, 11, 1), date(2026, 11, 30), plays=4)
    timeline[18]["plays"] = 30
    wrapped = make(_month_with(timeline, busiest={"date": "2026-12-01", "plays": 99}), "month", DECEMBER)
    assert wrapped["busiest_day"] == {"date": "2026-11-19", "plays": 30}

def test_top_songs_keep_their_navidrome_id_and_album():
    track = make(_snapshot(), "month", DECEMBER)["top_tracks"][0]
    fixture = _fixture("soulsync_stats_cached.json")["top_tracks"][0]
    assert track["song"] == fixture["id"] and track["album"] == fixture["album"]
```

Fill in the two stubbed tests in the same style.

- [ ] **Step 2: Run them and see them fail**

Run: `NOVA_TREE=/home/nathaniel/work/Home-Assistant-wrapped NOVA_CHECK=wrapped bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/pi_test.sh tests/test_wrapped.py -q`
Expected: the new tests FAIL (KeyError "days", "hours", "song").

- [ ] **Step 3: Implement in `voice_assistant/wrapped.py`**

`_days(timeline, start: date, end: date, year: int, month: int) -> List[Dict]`: the timeline's well-formed entries whose date is within `start..end` and in that year and month, in date order. The month's key gives year and month; `start` and `end` are the period already worked out. `_busiest_of(days)` is the first entry with the most plays, or None when none has plays; with days, it replaces `rhythm.busiest_day`. Peak: `_tallest(hours)` when there are hours, else `clock.peak.hour` as now. `_tracks` saves `song` only when SoulSync's `id` is a non-empty string, and `album` as a string (a dict's `name`). Keep `_with_artist` for albums. Update `make`'s docstring with the new keys.

- [ ] **Step 4: Run the file's tests again**

Same command. Expected: all of `tests/test_wrapped.py` PASS.

- [ ] **Step 5: Commit**

```bash
git add voice_assistant/wrapped.py tests/test_wrapped.py
git commit -m "Wrapped: a month keeps its days, hours and song ids; its peak is the busiest hour of the week"
```

---

### Task 2: Covers fetched when a Wrapped is made, and the year's hours

**Files:**
- Modify: `voice_assistant/wrapped.py` (`_Pictures`, `make_with_pictures`, `WrappedWatcher.__init__` and `_make`)
- Modify: `voice_assistant/brain.py:482-484` (the watcher's construction)
- Test: `tests/test_wrapped.py`

**Interfaces:**
- Consumes: `_hours`, `_tallest`, `_tracks` (Task 1); `SoulSync.picture(url) -> Optional[Tuple[bytes, str]]` (exists).
- Produces: `make_with_pictures(snapshot, kind, now, fetch: Optional[Callable[[str], Optional[Tuple[bytes, str]]]] = None)`; `top_tracks` and `top_albums` entries gain `"picture"` (a number or None), numbered after the artists' in the order first wanted (artists, then tracks, then albums, then discoveries for a year); a year gains `"hours"` from `windows["12m"]["clock"]` and its `peak_hour` is `_tallest(hours)` when there are hours, else `top_hour` as now; a year's `top_tracks` gain `song` and `album` too.
- Produces: `WrappedWatcher(listening, store, ntfy, settings, clock=time.time, soulsync: Optional[Callable[[], Optional[SoulSync]]] = None, library: Optional[Callable[[], Optional[NavidromeLibrary]]] = None)` (`library` is used by Task 5).

- [ ] **Step 1: Write the failing tests**

```python
def test_covers_are_fetched_once_when_made_and_numbered_after_the_artists():
    asked = []
    def fetch(url):
        asked.append(url)
        return (url.encode(), "image/jpeg")
    wrapped, pictures = make_with_pictures(_snapshot({ARTIST_ONE: (b"one", "image/jpeg")}), "month", DECEMBER, fetch)
    numbers = [t["picture"] for t in wrapped["top_tracks"]] + [a["picture"] for a in wrapped["top_albums"]]
    assert all(isinstance(n, int) for n in numbers) and min(numbers) >= 1
    assert len(asked) == len(set(asked))                    # each address once
    assert ARTIST_ONE not in asked                          # the snapshot's own picture isn't fetched again

def test_a_cover_which_cant_be_fetched_is_none(): ...        # fetch returns None -> "picture": None
def test_without_fetch_covers_not_in_the_snapshot_are_none(): ...
def test_the_year_keeps_its_hours_and_its_peak_is_the_tallest(): ...
def test_the_watcher_fetches_covers_through_soulsync(setup): ...   # Setup gains a fake soulsync maker
def test_the_watcher_with_no_soulsync_still_makes_it(setup): ...
```

`Setup.new()` passes `soulsync=lambda: self.soulsync` with `self.soulsync` a fake whose `picture(url)` records the address and returns `(b"cover", "image/jpeg")`; None makes the second test.

- [ ] **Step 2: Run them and see them fail** (pi_test.sh `tests/test_wrapped.py -q`; expected FAIL on the new tests).

- [ ] **Step 3: Implement**

`_Pictures(available, fetch=None)`: an address not in `available` is fetched once with `fetch` (a miss is remembered so it isn't asked again); the result is checked as the snapshot's are. In `WrappedWatcher._make`, `client = self._soulsync() if self._soulsync else None` once per look, passing `client.picture` as `fetch` (None without a client). In `brain.py`: `soulsync=lambda: SoulSync.from_config(self.config, os.getenv("SOULSYNC_API_KEY"))` and `library=lambda: self.downloads.library()` (`self.downloads` is made later in `__init__`, which is fine for a lambda).

Extend the brain's test at `tests/test_brain.py:3905` to check the watcher was given both makers (`brain.wrapped_watcher._soulsync` and `._library` are callables).

- [ ] **Step 4: Run** pi_test.sh `tests/test_wrapped.py tests/test_brain.py -q`. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -m "Wrapped: covers are fetched when it's made; a year keeps its hours"`

---

### Task 3: Navidrome gives a song, a clip and a cover

**Files:**
- Modify: `voice_assistant/navidrome.py` (`NavidromeLibrary`; constants near `COVER_SIZE`)
- Test: `tests/test_navidrome.py`

**Interfaces:**
- Produces: `CLIP_SECONDS = 30`, `CLIP_BITRATE = 192` (kbit/s).
- Produces: `NavidromeLibrary.song(song_id: str) -> Optional[Dict]`: `getSong`'s `song`, or None when Navidrome says it has no such song (error code 70); raises `requests.RequestException` / `NavidromeError` otherwise.
- Produces: `NavidromeLibrary.clip(song_id: str, start: int, seconds: int = CLIP_SECONDS) -> bytes`: `stream` with `format=mp3`, `maxBitRate=CLIP_BITRATE`, `timeOffset=start` (checked on 10 December against this Navidrome, 0.64.2: it starts part-way in), streamed and cut at `seconds * CLIP_BITRATE * 1000 // 8` bytes (720,000 for 30 seconds). Raises `NavidromeError` for anything but `audio/...` or when Navidrome can't be asked, with no address or token in the message (as `audio()` does).
- Produces: `NavidromeLibrary.cover_art(art_id: str, size: int = COVER_SIZE) -> Optional[Tuple[bytes, str]]`: `getCoverArt`, None on any failure or a non-image. `NavidromePlayer.cover()` uses it for its fetch, keeping its own cache.

- [ ] **Step 1: Write the failing tests** (fake the session as the file already does for `audio()`, e.g. `FakeHttp`)

```python
def test_a_clip_is_mp3_from_its_start_and_stops_at_30_seconds():
    library, asked = _library_answering(FakeHttp(200, content=b"x" * 2_000_000, content_type="audio/mpeg"))
    clip = library.clip("song-one", 80)
    assert len(clip) == 720_000
    assert (asked[0]["format"], asked[0]["maxBitRate"], asked[0]["timeOffset"], asked[0]["id"]) == ("mp3", 192, 80, "song-one")

def test_a_clip_which_isnt_audio_is_an_error_naming_no_address(): ...
def test_a_clip_navidrome_cant_be_asked_for_is_an_error_naming_no_token(): ...
def test_a_song_navidrome_hasnt_got_is_none(): ...            # error code 70
def test_cover_art_is_the_image_or_none(): ...                 # image/png -> (bytes, type); JSON error -> None
```

`_library_answering` is a small helper: a `NavidromeLibrary` whose `_session.get` records `params` and returns the fake.

- [ ] **Step 2: Run** pi_test.sh `tests/test_navidrome.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the three methods and the constants; make `NavidromePlayer.cover()` call `cover_art`.
- [ ] **Step 4: Run** the same. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Navidrome: a song's details, a 30-second clip and a cover"`

---

### Task 4: The clip endpoint

**Files:**
- Modify: `voice_assistant/settings_page.py` (`SettingsPage.wrapped_clip` beside `wrapped_picture`; the route beside `/api/wrapped/picture`)
- Test: `tests/test_settings_page.py` (the Wrapped section, from `_wrapped_store`)

**Interfaces:**
- Consumes: `NavidromeLibrary.song`, `.clip` (Task 3); `brain.downloads.library()` (exists).
- Produces: `GET /api/wrapped/clip?key=<key>&n=<place>`, `place` 0 to 4 (a place in `top_tracks`, from 0, as picture numbers are). 200 `audio/mpeg` with the clip; 404 JSON `{"success": False, "message": "There's no such song."}` for a bad key, a place that isn't one digit or isn't in the list, an entry without `song`, Navidrome not set up, or a song it hasn't got; 502 JSON `{"success": False, "message": "Navidrome couldn't play it."}` when it fails. The clip starts at `duration // 3` (0 without a duration). Behind `_let_in` like the rest.
- Produces: `SettingsPage.wrapped_clip(key: Optional[str], place: Optional[str]) -> Tuple[int, Optional[bytes]]`.

- [ ] **Step 1: Write the failing tests**

```python
class FakeClipLibrary:
    def __init__(self, songs=None, fails=False):
        self.songs, self.fails, self.asked = songs or {}, fails, []
    def song(self, song_id):
        if self.fails:
            raise NavidromeError("down")
        return self.songs.get(song_id)
    def clip(self, song_id, start):
        self.asked.append((song_id, start))
        return b"mp3 " + song_id.encode()

def test_wrapped_clip_plays_the_wrappeds_own_song_from_a_third_in(wrapped_served): ...
    # the store's 2026-11 gains top_tracks [{"name": "Song One", ..., "song": "s1"}, {"name": "Song Two", ..., "song": "s2"}]
    # library songs {"s2": {"duration": 240}} -> GET ?key=2026-11&n=1 is 200 audio/mpeg b"mp3 s2", asked == [("s2", 80)]

def test_wrapped_clip_404s(wrapped_served): ...
    # n=5, n=-1, n=x, n=, n missing, key=../x, an entry without "song", song unknown, downloads None

def test_wrapped_clip_502_when_navidrome_fails(wrapped_served): ...
```

Add `/api/wrapped/clip?key=2026-11&n=0` to the paths `test_wrapped_needs_login` expects 401 for, and its 200 with the cookie.

- [ ] **Step 2: Run** pi_test.sh `tests/test_settings_page.py -q -k wrapped`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `wrapped_clip` and the route (`self._send(200, data, "audio/mpeg")`; JSON errors as the picture route sends them). Catch `requests.RequestException`, `NavidromeError` and `ValueError` as 502, logging only the kind of error.
- [ ] **Step 4: Run** the same. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Wrapped: its songs play through the page, 30 seconds at a time"`

---

### Task 5: Filling in the Wrapped saved before this change

**Files:**
- Modify: `voice_assistant/wrapped.py` (new `fill_in`; `WrappedStore.pictures_of`; `WrappedWatcher.look`)
- Test: `tests/test_wrapped.py`

**Interfaces:**
- Consumes: `NavidromeLibrary.find_songs(title, artist)`, `.find_album_tracks(title, artist)` (exist), `.cover_art(art_id, size)` (Task 3), `navidrome.is_clean(song)` (exists); the watcher's `library` (Task 2).
- Produces: `WrappedStore.pictures_of(key) -> List[Tuple[bytes, str]]`, every saved picture in number order.
- Produces: `fill_in(store: WrappedStore, key: str, library) -> bool`. For a Wrapped without `"filled"` whose top songs lack `"song"`: each song is looked for with `find_songs` (an explicit copy before a clean one), and gains `song`, `album` and `picture` (its cover, `cover_art(coverArt, 600)`); each album gains `picture` from its first track's `coverArt` via `find_album_tracks`. New pictures are numbered after the saved ones and saved with them; every figure, `told` included, stays as it was; `"filled": True` is set even when some weren't found. Returns whether it saved. Navidrome failing raises, so nothing is marked.
- `WrappedWatcher.look()` ends by calling `fill_in` for each key in `store.keys()` that needs it, when `library()` gives one; a failure logs `"Couldn't fill in the Wrapped <key> yet"` (the key only) and waits for the next look.

- [ ] **Step 1: Write the failing tests**

```python
def test_fill_in_adds_songs_and_covers_and_keeps_every_figure(tmp_path): ...
    # an old-style month (top_tracks without song/picture, one artist picture saved) and a FakeLibrary
    # finding "Song One" as [{"id": "c", "title": "Song One", "explicitStatus": "clean", ...}, {"id": "e", ..., "coverArt": "al-1"}]
    # -> song == "e", picture == 1, pictures_of(key)[0] is the artist's, every other field unchanged, filled True
def test_fill_in_happens_once(tmp_path): ...
def test_fill_in_waits_when_navidrome_is_down_and_marks_nothing(tmp_path): ...
def test_the_watcher_fills_in_old_ones_and_logs_no_names(setup, caplog): ...
def test_a_new_wrapped_is_never_filled_in(tmp_path): ...       # has "song" keys -> fill_in returns False, library not asked
```

- [ ] **Step 2: Run** pi_test.sh `tests/test_wrapped.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** as described. `fill_in` holds no lock of its own: it loads, builds and calls `store.save`, which is atomic.
- [ ] **Step 4: Run** the same. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Wrapped: old ones get their covers and songs from Navidrome"`

---

### Task 6: The story's cards and words

**Files:**
- Create: `voice_assistant/web/wrapped_story.js`
- Create: `tests/web/wrapped_story.test.mjs`
- Modify: `voice_assistant/settings_page.py` (`FILES`: `"/wrapped_story.js"`)
- Test: `tests/test_settings_page.py` (the file is served)

**Interfaces:**
- Produces `globalThis.NovaWrappedStory = { story, minutesSaid, hourSaid, dateSaid, periodSaid, oneInEvery, choicesFor, songFor }`, run as `plans.js` is (no page needed at load).
- `story(wrapped, keys) -> { key, kind: "month" | "year", label: "November 2026" | "2026", hasSound: boolean, cards: Card[], others: [{ key, label }] }`. `hasSound` is whether any top song has a `song` id.
- Every card has `kind`, `length` (ms, or null for a card that waits) and `song` (a place 0 to 4, or null). Kinds in order, a month: `intro, minutes, days, guess, songs, artist, five, album, hour, summary`; a year: `intro, minutes, months, guess, songs, artist, five, new, album, hour, summary`. Lengths: intro null (his tap), minutes 6500, days 7000, months 7000, guess null (then 5000 after the answer, in the player), songs 7500, artist 8500, five 7500, new 7000, album 7500, hour 6500, summary null.
- Card fields, by kind (words exactly as the spec gives them; `<...>` from the Wrapped):
  - `intro`: `pill` ("<Month> <year>" or "<year>"), `dates` (`periodSaid`), `line` ("Your month in music. Tap to start." / "Your year in music. Tap to start."), `covers` (up to 8 distinct picture numbers from songs then albums).
  - `minutes`: `figure` ("5,237"), `label` ("minutes of music"), `sentence` (`minutesSaid`), `tiles` ([{figure, label}] for plays, songs, artists; "play"/"song"/"artist" for 1).
  - `days`: `headline`, `cells` (Monday-first: `{ blank: true }` before the 1st, then `{ day, level, biggest }` with `level` null for a day outside the saved days, 0 for no plays, else 1 to 5 as `Math.ceil(plays / most * 5)`), `biggest` ("<plays> plays on <dateSaid>, your biggest day." or null).
  - `months`: `bars` ([{ label, minutes, artist, biggest }]), `biggest` ("Your biggest month: <label>, <minutes> minutes."), `day` ("Your biggest day: <dateSaid>, <plays> plays." or null).
  - `guess`: `pill` ("Quick question"), `lines` (one or two), `choices` (`choicesFor`: three `{ title, artist, picture, right }`), `verdicts` ({ right: "Nailed it.", wrong: "Close, but no." }), `reveal` ("<title>, <plays> plays."), `afterAnswer` (a place or null).
  - `songs`: `kicker` ("Number one"), `title`, `line` ("<artist> · <plays> plays"), `picture`, `fan` (the five picture numbers, number one last), `rest` ([{ place: 2..5, title, line: "<artist> · <plays>" }]).
  - `artist`: `tease` ("Your top artist is..."), `kicker` ("Your top artist"), `name`, `line` (`oneInEvery`), `picture`.
  - `five`: `kicker` ("Your top five" when the headline is the name line, else null), `headline` ("<name>, then everyone else." or "Your top five"), `bubbles` ([{ name, plays, picture, size }], `size` = `Math.sqrt(plays / topPlays)`), `caption` ("Circles sized by plays").
  - `new`: `headline` ("New to you this year"), `artists` (up to five { name, plays, picture }).
  - `album`: `kicker` ("Your top album"), `title`, `line` ("<artist> · <plays> plays"), `pictures` (up to three), `panel` ("<artist> took your top three albums." / "Then <second>, <plays> plays, and <third>, <plays> plays." / "Then <second>, <plays> plays." / null).
  - `hour`: `kicker` ("Your music peaked at"), `hour` (`hourSaid`), `listener` ("An evening listener.": `time_of_day` capitalised with a full stop, or null), `line` ("That's the hour you pressed play the most." only with hours), `bars` ([{ height: plays / most, peak }] or null).
  - `summary`: `banner` ("NOVA WRAPPED · NOVEMBER 2026" / "NOVA WRAPPED · 2026"), `picture`, `artists` (names), `songs` (titles), `stats` ([{ label: "Minutes", value }, { label: "Top album", value }, { label: "Peak hour", value }], each only when there).
- Left out: minutes without minutes; days without `days`; months without `months`; guess with fewer than three songs or a tie at the top; songs, artist, album without entries; five with fewer than two artists; new without discoveries; hour without a `peak_hour` of 0 to 23.
- Rules: "by a mile" when the top artist's plays are at least twice the second's. A top song is the top artist's when its artist, lower-cased, contains the top artist's name, lower-cased; then the guess's one line is "Can you guess your top song?", else the lines are "<name> was your top artist[ by a mile]." and "But your top song was someone else's. Can you guess it?". `choicesFor`: the top song and the first two of the next four with fewer plays, other artists than the top song's before the same artist; the right one's slot is the sum of the key's character codes mod 3, the other two keep their rank order. `oneInEvery(total, plays)`: `n = Math.round(total / plays)`; "<plays> plays. One in every <n> songs you played." when `n >= 2` and `Math.abs(total / plays - n) / (total / plays) <= 0.05`, else "<plays> plays, <p>% of everything you played." with `p` rounded, or "<plays> plays." without a total. "<name>, then everyone else." when the top artist's plays are more than the rest of the five together. Three albums by one artist: their artists equal ignoring case and spaces.
- `minutesSaid(minutes)`: null under 60; else "That's " + the non-zero parts of days, hours and minutes ("1 day", "2 days" ...) joined with ", " and a final " and " + ", back to back.". `hourSaid`: 0 "midnight", 12 "noon", 1-11 "<h>am", 13-23 "<h-12>pm". `dateSaid("2026-11-22")`: "Sunday 22 November". `periodSaid({start, end})`: "1 to 30 November" in one month, "3 November to 2 December" across two, with the year added for a year ("1 January to 30 November 2026").
- `songFor(kind, wrapped) -> place | null` is the table, and `story` sets each `card.song` from it, except the guess, whose `song` is null and whose `afterAnswer` is `songFor("guess", wrapped)`: intro, minutes, days, months 1; guess 0 (after the answer); songs 0; artist the first song with an id whose artist contains the top artist's name, else 2; five and new 2; album the first song with an id whose `album` is the top album's (ignoring case), else 3; hour 4; summary 0. A place whose song has no id falls to the next place with one, wrapping round; null when none has.

- [ ] **Step 1: Write the failing tests** (`tests/web/wrapped_story.test.mjs`, loading the script as `plans.test.mjs` does; made-up Wrapped built by a `month()` and `year()` helper)

```js
test("a month has its ten cards in order", () => {
  assert.deepEqual(story(month(), ["2026-11"]).cards.map((c) => c.kind),
    ["intro", "minutes", "days", "guess", "songs", "artist", "five", "album", "hour", "summary"]);
});
test("a year has months instead of days, and new to you", ...);
test("a Wrapped saved before the change has no days card, no hour bars and no sound", ...);
test("minutes are said in days, hours and minutes, the zero parts left out", () => {
  assert.equal(minutesSaid(5237), "That's 3 days, 15 hours and 17 minutes, back to back.");
  assert.equal(minutesSaid(917), "That's 15 hours and 17 minutes, back to back.");
  assert.equal(minutesSaid(1500), "That's 1 day and 1 hour, back to back.");
  assert.equal(minutesSaid(59), null);
});
test("hours are said as people say them", () => { /* 0 midnight, 12 noon, 9 9am, 16 4pm, 23 11pm */ });
test("by a mile only at twice the second artist's plays", ...);           // 100 v 50 yes, 100 v 51 no
test("the top song is the top artist's when it names them among others", ...);
test("the guess is left out for a tie at the top, or fewer than three songs", ...);
test("the guess's choices are fixed by the key and always hold the right one", ...);
test("one in every n only when it is nearly exact", () => {
  assert.equal(oneInEvery(1482, 150), "150 plays. One in every 10 songs you played.");
  assert.equal(oneInEvery(1000, 300), "300 plays, 30% of everything you played.");
});
test("then everyone else only when the top artist beats the other four together", ...);
test("the top three albums by one artist, else the next two with their plays", ...);
test("days: not one day off, or n of m; levels 1 to 5; days outside the window are not counted", ...);
test("a month starting on a Sunday opens with six blanks", ...);
test("each card's song follows the table, and a song without an id falls to the next", ...);
test("an artist or album without a picture keeps its card, with picture null", ...);
test("the summary lists the other Wrapped by name", ...);
```

- [ ] **Step 2: Run** `nice -n 19 timeout 600 ~/tools/node/bin/node --max-old-space-size=768 --test --test-concurrency=1 tests/web/wrapped_story.test.mjs`. Expected: FAIL (the script doesn't exist).
- [ ] **Step 3: Implement** `wrapped_story.js`, and add `"/wrapped_story.js": ("wrapped_story.js", "text/javascript; charset=utf-8")` to `FILES` with its served test.
- [ ] **Step 4: Run** the node tests, `node --check voice_assistant/web/wrapped_story.js`, and pi_test.sh `tests/test_settings_page.py -q -k wrapped`. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Wrapped: the story's cards and words, from the saved figures"`

---

### Task 7: The player: page, stage, chrome and moving between cards

**Files:**
- Rewrite: `voice_assistant/web/wrapped.html`, `voice_assistant/web/wrapped.js`, `voice_assistant/web/wrapped.css`
- Create: `voice_assistant/web/wrapped_cards.js` (each kind drawn plainly for now: its words in place, no motion; Tasks 9 and 10 dress them)
- Create: `voice_assistant/web/BricolageGrotesque.woff2`, `voice_assistant/web/BricolageGrotesque-OFL.txt`
- Modify: `voice_assistant/settings_page.py` (`FILES`: `/wrapped_cards.js`, `/wrapped_sound.js`, `/wrapped_image.js`, `/BricolageGrotesque.woff2`; the last two scripts are created empty-but-valid here, filled in Tasks 11 and 12)
- Test: `tests/test_settings_page.py` (`test_wrapped_files_served`, `test_wrapped_needs_login`)

**Interfaces:**
- Consumes: `NovaWrappedStory.story` (Task 6).
- Produces: `globalThis.NovaWrappedCards = { make(card, context) -> HTMLElement, answer(element, chosen) }`, where `context = { picture(n) -> address | null, reduced: boolean }`. Each card's root is `<section class="card card-<kind>">`. Tasks 9 and 10 replace each kind's drawing inside `make`.
- Produces, in `wrapped.js`: global functions `pictureAddress(key, n)` and `clipAddress(key, n)` (the preview replaces them), the player (`go(index, forward)`, `pause()`, `resume()`), and the hooks Tasks 11 and 12 use: `sound` (made from `NovaWrappedSound.create` when it exists) and the summary's Save image button calling `NovaWrappedImage.save(card, pictureAddress, key)`.
- Page script order in `wrapped.html`, all `defer`: `wrapped_story.js`, `wrapped_cards.js`, `wrapped_sound.js`, `wrapped_image.js`, `wrapped.js`. The font is preloaded and declared in `wrapped.css` (`@font-face` "Bricolage Grotesque", `font-weight: 300 800`).
- Behaviour (from the spec's "Around the cards"): the stage described in Global Constraints; progress segments (`--fill` from 0 to 1 on a `scaleX`); the top row (star, "Nova Wrapped", pause, sound); taps (right 70% on, left 30% back, below the top row), swipes as today (`SWIPE` 40 px, `AFTER_SWIPE` 500 ms), arrow keys, space for pause; the intro waits for the first tap, which moves on; the guess waits for a choice (choices sit above the tap areas), then 5000 ms; the summary stops; the next card slides up over the last (`.card.in`), the last shrinks back and dims (`.card.out`, removed after 1000 ms), back slides down (`.card.back`); reduced motion gives the stage the class `still`, where cards cross-fade and nothing floats or scrolls. `?card=<n>` opens at card n, paused and silent, for the preview. `?key=` picks a Wrapped as today. The login and none-yet messages keep today's wording.

- [ ] **Step 1: Write the failing Python tests**: `test_wrapped_files_served` expects exactly the five `<script src="..." defer>` tags in that order and still nothing inline; `test_wrapped_needs_login` expects the new scripts and the font open before a login.
- [ ] **Step 2: Run** pi_test.sh `tests/test_settings_page.py -q -k wrapped`. Expected: FAIL.
- [ ] **Step 3: Get the font.** Fetch `https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,300..800&display=swap` with a current Chrome user agent, take the `latin` block's woff2 address, download it to `voice_assistant/web/BricolageGrotesque.woff2`, and save `https://raw.githubusercontent.com/google/fonts/main/ofl/bricolagegrotesque/OFL.txt` as `BricolageGrotesque-OFL.txt`. Note the source in a comment beside the `FILES` entry, as Outfit's is.
- [ ] **Step 4: Implement** the page, the player and the plain cards.
- [ ] **Step 5: Run** the Python tests again, `node --check` on every script, and the story's node tests. Expected: PASS.
- [ ] **Step 6: Commit** `git commit -m "Wrapped: the new story page, its stage and moving between cards"`

### Task 8: Seeing it drawn: the preview

**Files (tooling, kept out of git under `.superpowers/` of the main checkout):**
- Create: `/home/nathaniel/work/Home-Assistant/.superpowers/tools/page-preview/build-wrapped.py`, `wrapped-stub.js`, `wrapped-addresses.js`, `shoot-wrapped.sh`

**Interfaces:**
- Consumes: `pictureAddress`, `clipAddress` (Task 7), `?card=<n>`.
- `build-wrapped.py` copies the page's files (from `NOVA_TREE`'s `voice_assistant/web`) into `site-wrapped/`, writes made-up covers and pictures as plain coloured PNGs (standard library only: `zlib` and `struct`), and makes `wrapped.html` load `wrapped-stub.js` first (it answers `fetch("/api/wrapped...")` with a made-up month, a made-up year, and an old-style month with none of the new fields, chosen by `?which=month|year|old`) and `wrapped-addresses.js` last (it replaces the two address functions with the PNGs' relative paths; no sound in the preview). `shoot-wrapped.sh` follows `shoot.sh` exactly (one shot at a time, `nice -n 19`, the Pi's chromium, wrapper pages for 400 px, `crop.py`, never `ps` on the Pi), with `--virtual-time-budget=5000` so each card has finished moving: the month's ten cards and the old month's intro, minutes and hour at 400 by 860, the year's months and new-to-you cards, and two cards at 1300 by 900.

- [ ] **Step 1: Make the preview tools.**
- [ ] **Step 2: Shoot** (`NOVA_TREE=/home/nathaniel/work/Home-Assistant-wrapped bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/page-preview/shoot-wrapped.sh`) and read every PNG and `shots/console.txt`. Expected: Task 7's plain cards, each with its words and no console errors. Nothing to commit (the tools are outside git).

---

---

### Task 9: Cards dressed I: intro, minutes, days, months, guess

**Files:**
- Modify: `voice_assistant/web/wrapped_cards.js`, `voice_assistant/web/wrapped.css`

**Interfaces:**
- Consumes: the card fields of Task 6; `NovaWrappedCards.make` and `answer` (Task 7).

Each as mock-up C draws it, with each card's glow pair from it (intro green and blue, minutes pink and violet, days and months blue and cyan, guess orange and pink), drifting (`float`, `float2`):

- **Intro**: the tilted cover wall (`rotate(-14deg)`, four columns, the covers repeated three times so it never runs out, `translateY` scroll over 26 s, linear, infinite), the dark fade over it, the pill, "Nova" and "Wrapped" rising in, the line. Without covers, no wall.
- **Minutes**: the odometer: one reel per digit of 30 figures (0 to 9 three times) in a `1em` window, each reel's target set with `style.setProperty("--to", 20 + digit)` and one `@keyframes roll { to { transform: translateY(calc(var(--to) * -1em)); } }`, durations 1.4 s plus 0.4 s per digit from the left, `cubic-bezier(.12, .75, .2, 1)`; separators stand still. Then the label, the sentence and the three glass tiles popping in.
- **Days**: the weekday letters and the tiles; each tile's fill fades and scales in, 0.05 s apart; its brightness by `level` (five steps of the blue-cyan gradient's opacity, 0.25 to 1), level 0 dark glass, `level` null outlined only; the biggest day yellow with a ring pulse; then the line under it.
- **Months**: a bar per month growing up (`scaleY` from the bottom), the biggest bright, each with its month and artist under it; the two lines.
- **Guess**: the pill, the lines, the three choices as buttons with their covers; `answer(element, chosen)` marks the right one (green edge and tick), shakes a wrong pick (red edge), dims the other, then shows the verdict and the reveal.

- [ ] **Step 1: Draw them**, then `node --check` both scripts.
- [ ] **Step 2: Look**: shoot the preview (Task 8), read the shots of these cards and `shots/console.txt`, fix what's off, and shoot once more.
- [ ] **Step 3: Commit** `git commit -m "Wrapped: the intro, minutes, days, months and guess cards"`

---

### Task 10: Cards dressed II: songs, artist, five, new to you, album, hour, summary

**Files:**
- Modify: `voice_assistant/web/wrapped_cards.js`, `voice_assistant/web/wrapped.css`

**Interfaces:**
- Consumes: as Task 9. The summary's buttons call the hooks Task 7 made.

As mock-up C, each with its glow pair (songs violet and pink, five yellow and orange, new green and cyan, album cyan and blue, summary green and pink):

- **Songs**: the five covers stacked, fanning to -26, -13, 0, 13 and 26 degrees about a point below them (`transform-origin: 50% 170%`), number one last and lifting (`translateY(-22px) scale(1.1)`) with a white ring; then the words and the glass tiles. A missing cover is a gradient tile with a note drawn in SVG.
- **Artist**: the black curtain with the tease for about 1.9 s, lifting (`translateY(-100%)` over 1.1 s); under it the picture filling the card with a slow zoom (`scale(1.25)` to none over 9 s), the dark fade, the words rising at 2.4 s and 2.6 s. Without a picture, no curtain: the name on a green glow.
- **Five**: the bubbles, the top one 220 px across and the rest `220 * size` px, laid out in two rows under it, each bobbing (4 s, offsets apart); the top one's pill; the names and plays; the caption. A missing picture is a tinted circle with the initials.
- **New to you**: the pictures popping in one by one with names and plays.
- **Album**: the second and third covers spreading out behind the first (`translateX(-82px) rotate(-12deg) scale(.86)` and its mirror), the words, the glass panel.
- **Hour**: the dark-to-amber background, the sun rising (`translateY(300px)` to none over 2.6 s), the horizon, and the 24 bars along it (`scaleY` from the bottom, the peak bright), the words.
- **Summary**: the glass card with the banner picture (`object-position: 50% 28%`), the two lists, the three figures; Save image and Watch again; the other Wrapped as small links to `/wrapped?key=<key>`.

- [ ] **Step 1: Draw them**, then `node --check`.
- [ ] **Step 2: Look** through the preview (Task 8), fix, and shoot once more.
- [ ] **Step 3: Commit** `git commit -m "Wrapped: the songs, artist, five, new to you, album, hour and summary cards"`

---

### Task 11: Sound

**Files:**
- Modify: `voice_assistant/web/wrapped_sound.js` (made empty in Task 7), `voice_assistant/web/wrapped.js` (wiring, the chip)
- Create: `tests/web/wrapped_sound.test.mjs`

**Interfaces:**
- Produces: `globalThis.NovaWrappedSound = { create }`; `create({ audio, address, storage, every, stop })` returns `{ start(), play(place), pause(), resume(), muted(), setMuted(on), onSong(fn) }`. `audio` is an `HTMLAudioElement`-like object; `address(place)` gives the clip's address; `storage` is `localStorage` or null; `every(fn, ms)` and `stop(id)` default to `setInterval` and `clearInterval` (tests pass fakes).
- Rules: nothing plays before `start()` (his first tap). `play(place)`: the same place as now carries on; another fades the current out over 450 ms, then sets `src`, sets `volume` 0 and fades in to 0.9 over 450 ms; null fades out. `setMuted(true)` fades out and stops; muted state is saved under `"nova-wrapped-muted"` (`"1"` or removed), every storage call in try/catch, so the page works when storage throws. `pause()` pauses at once; `resume()` plays on. An `error` or `ended` event, or `play()`'s promise rejecting, calls `onSong(null)` and leaves the story alone. `onSong(fn)` is told the place now audible, or null (for the chip).
- Wiring in `wrapped.js`: one `new Audio()`; `start()` on the intro's tap; `play(card.song)` at every card change, `play(card.afterAnswer)` on the guess's answer; pause and resume with the story; the sound button hidden when `story.hasSound` is false; the chip shows `"<title> · <artist>"` of the place `onSong` gives, hidden for null.

- [ ] **Step 1: Write the failing tests** with a fake audio (records `src`, `volume`, `play`, `pause`; `play()` returns a resolved or rejected promise as the test sets) and fake timers:

```js
test("nothing plays before the first tap", ...);
test("the same song carries on across cards", ...);
test("a new song fades the old one out, then in", ...);
test("mute is remembered, and storage that throws changes nothing else", ...);
test("pause stops it at once and resume carries on", ...);
test("a clip that fails or ends tells the chip there is nothing", ...);
```

- [ ] **Step 2: Run** `... node --test tests/web/wrapped_sound.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement** and wire.
- [ ] **Step 4: Run** the sound and story tests and `node --check`. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Wrapped: his songs play as he watches"`

---

### Task 12: Save image

**Files:**
- Modify: `voice_assistant/web/wrapped_image.js` (made empty in Task 7)
- Create: `tests/web/wrapped_image.test.mjs`

**Interfaces:**
- Produces: `globalThis.NovaWrappedImage = { fileName(key), fit(measure, text, width), save(card, pictureAddress, key) }`. `fileName("2026-11")` is `"nova-wrapped-2026-11.png"`. `fit(measure, text, width)` gives the text, or its longest start that fits with "..." added, by `measure(text) -> px`. `save` draws the summary on a 1080 by 1920 canvas (black; a green glow top left and a pink one lower right as radial gradients; the banner picture across the top 760 px, cover-cropped at 28% down, with the dark fade and the banner words; the two lists in two columns from y 860, 44 px type; the three figures from y 1460; "Nova Wrapped" small at the foot), after `document.fonts.load("800 44px 'Bricolage Grotesque'")`; then offers it with `navigator.share({ files: [file] })` when `navigator.canShare({ files })` says it can, else downloads it through an `<a download>` with an object address. Resolves to `"shared"`, `"saved"` or `"failed"`.

- [ ] **Step 1: Write the failing tests** for `fileName` and `fit` (a fake `measure` of 10 px a character: "Song One" in 100 px stays; "A very long song title" in 100 px becomes "A very ..." or the longest start that fits).
- [ ] **Step 2: Run** `... node --test tests/web/wrapped_image.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement**, and make the summary's Save image button call `save`, showing "Saved" or "Couldn't save it" for two seconds after.
- [ ] **Step 4: Run** the image tests and `node --check`. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Wrapped: save the summary as a picture"`

---

### Task 13: The last look

**Files:**
- Modify: `voice_assistant/web/wrapped*.{js,css}`, only to fix what the shots show

- [ ] **Step 1: Shoot everything** with the preview (Task 8): all three made-up Wrapped, phone and wide, and read every shot and `shots/console.txt`.
- [ ] **Step 2: Fix** anything cut off, overlapping, unreadable or erroring, and shoot once more.
- [ ] **Step 3: Commit** `git commit -m "Wrapped: fixes from the last look"`

---

### Task 14: Release

**Files:**
- Create: `docs/decisions/0047-the-wrapped-as-a-story.md` (in the form of 0045: context, the decision and why, the approaches turned down, what changes, the by-hand checks)
- Modify: `VERSION` (`0.9.9`), and where `README.md`, `docs/roadmap.md` or `docs/troubleshooting.md` describe the Wrapped, those lines (a clip that won't play: check Navidrome is set up and reachable from the brain)
- Modify: `docs/release-checklist.md`: the by-hand checks, beside the Music ones: open the newest Wrapped from the notification's link on the phone; nothing sounds before the first tap; each card's song plays and changes; mute, pause, back and the guess work; Save image shares; an old Wrapped plays through with its covers

- [ ] **Step 1: Write** the decision record and the doc lines; bump `VERSION`.
- [ ] **Step 2: Run everything once**: pi_test.sh `-q` (London), then `TZ_OVERRIDE=UTC` pi_test.sh `-q`, then ruff, then each `tests/web/*.test.mjs` file one at a time, then `node --check` on every `voice_assistant/web/*.js`. Expected: all pass, ruff clean.
- [ ] **Step 3: Commit** `git commit -m "Nova 0.9.9: the Wrapped is a story to watch, with his songs"`
- [ ] **Step 4: Stop.** Report the branch and its commits. Pushing main, the brain's pull and the nova-backend restart wait for his word.
