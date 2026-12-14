# Music search in Home Assistant and on the page: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Search SoulSync for songs from Home Assistant's Music view (phone and desktop) and from Nova's page, pick one, and have Nova fetch it into Navidrome through the voice path, with a phone note when it lands.

**Architecture:** A new `music_search.py` on the brain turns SoulSync's search into rows (clean versions dropped by words and by Deezer's "edited" mark, other versions labelled, Nova's best match first) and keeps every track it showed by id. A Get hands that exact track to `Downloads` with a new phone-only target, so 0044's checks and swaps run unchanged and every message goes to ntfy. Home Assistant sees one shared search through 8 fixed slots on the "Nova music" MQTT device; the page asks the brain over its own endpoints.

**Tech Stack:** Python 3 (requests, paho-mqtt, pytest), plain JavaScript and CSS on the page (node's test runner), Home Assistant YAML dashboards with bubble-card and auto-entities, SoulSync's REST API, Deezer's public search API.

**Spec:** `docs/superpowers/specs/2026-12-13-music-search-design.md` (read it first; this plan argues from it). Mock-up, for look only: `/home/nathaniel/work/Home-Assistant/.superpowers/mockups/2026-12-10-wrapped/Search.dc.html`. Decisions it builds on: `docs/decisions/0012-music-fetched-by-voice.md`, `0022-clean-songs-by-ear.md`, `0044-no-clean-songs-ever.md`, `0027-ask-nova-by-typing.md`, `0017-listening-stats.md`.

## Global Constraints

- Work in the worktree `/home/nathaniel/work/Home-Assistant-search`, branch `music-search` (from GitHub main 017fd1c). Dashboards in a new worktree `/home/nathaniel/work/ha-dashboard-search`, branch `music-search`, from ha-dashboard `main`. Never push, never touch the brain or Home Assistant except in Task 0's read-only check and Task 10's deploy with his word; never switch or merge other branches (`feishin`, `polish`, `satellite` belong to other sessions).
- Songs only. Clean, edited, censored and radio-edit versions never appear in a list. Live, remix, acoustic, sped-up, instrumental, demo, unplugged and mix versions do, labelled.
- Nothing is downloaded without a tap on Get (Home Assistant's button, the page's Get). Nothing is spoken on any satellite for a search or a Get; every outcome goes to the phone through ntfy, at any hour.
- Nothing is deleted. 0044's swap (setting a clean copy aside to `.nova-held`) is the voice path's and runs unchanged.
- A Get names a row by slot (Home Assistant) or by track id (the page). Track data is never taken from the phone or the page.
- The page's Content-Security-Policy is `default-src 'self'`: covers go through the brain; no inline style or script; everything from SoulSync reaches the page through `textContent`, never `innerHTML`. Home Assistant templates escape SoulSync's text.
- No real artist, song or album name in code, tests, docs or commits: use "Artist One", "Song One", "Album One".
- Search words are logged only with `extra=TRANSCRIPT` (the transcripts setting decides); other log lines say "searched, N songs".
- House style: British spelling, short why-comments, docstrings in the Args/Returns/Raises form, plain commit messages ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Python tests on the Pi, one suite at a time: `NOVA_TREE=/home/nathaniel/work/Home-Assistant-search NOVA_CHECK=search bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/pi_test.sh <pytest args>`, and once more with `TZ_OVERRIDE=UTC` before the final commit. Ruff after a pi_test run: `ssh -o BatchMode=yes pi 'cd /tmp/nova-check/search && /tmp/nova-check-pytest/bin/ruff check .'`.
- Node on CT 109: check `cat /proc/loadavg` and wait if the first number is above 3; then `nice -n 19 timeout 600 ~/tools/node/bin/node --max-old-space-size=768 --test --test-concurrency=1 tests/web/<file>.test.mjs` (name each file). `node --check` every script touched. No equality asserts on DOM nodes or large objects. No repeat runs, no stress loops, never two suites at once.
- Version 0.9.10 (`VERSION`); decision record 0048 (0046 is taken by the unmerged `feishin` branch).
- Values: 8 rows a page, 24 tracks a search (`SEARCH_MOST`), 200 tracks remembered (`REMEMBERED`), 64 covers cached (`COVERS_KEPT`), Deezer given 5 seconds (`DEEZER_WAIT`), the page polls states every 5 seconds while a row is Getting.

## Review Focus

1. **A second search while a Get is waiting**: the Get carries on and its phone note still comes; if the same track shows in the new rows, it shows Getting. Tested in Task 4 (`test_getting_survives_a_new_search`).
2. **Get pressed twice, or Get on a song voice is already fetching**: one request only; the row shows Getting. Tested in Task 4 (`test_get_twice_requests_once`, `test_voice_wait_shows_getting`).
3. **Deezer slow or down**: the search still answers within SoulSync's time plus `DEEZER_WAIT`, with the words rule alone. Tested in Task 4 (`test_deezer_down_falls_back_to_words`).
4. **A slot pressed after Clear or a new search, or a forged payload on a command topic**: nothing is requested. Tested in Task 5 (`test_get_on_empty_slot_does_nothing`, `test_retained_command_ignored`).
5. **A swap resumed after a brain restart that started from a Get**: its message goes to the phone, never to the default satellite. Tested in Task 3 (`test_phone_target_survives_a_saved_swap`).

---

### Task 0: Confirm the live shapes, read-only

**Files:**
- Create: `/home/nathaniel/work/Home-Assistant/.superpowers/sdd/2026-12-13-music-search/shapes.md` (outside git; may hold real names)

**Interfaces:**
- Produces: the facts Tasks 1, 2 and 4 build fixtures from: the keys of one track in `POST /api/v1/search/tracks`'s `data.tracks` (expected: `id`, `name`, `artists`, `album`, `duration_ms`, `release_date`, `image_url`, `popularity`, and `source` on `data`), whether a `limit` of 24 is honoured, whether an `offset` is taken, whether `id` equals Deezer's track id for the same song, and whether Deezer's `https://api.deezer.com/search` results carry `explicit_content_lyrics` and `album.cover_medium`.

- [ ] **Step 1: Run one search on the brain, as the service user, read-only.** A short script piped to `ssh nova 'sudo -n -u nova env HOME=/home/nova /home/nova/Home-Assistant/venv/bin/python -I -'` that loads the brain's config and key the way `SoulSync.from_config` does, searches a common song with `limit` 24, and prints only key names, counts, types, one `image_url` host and whether ids are numeric. Then the same words to Deezer's search, printing the same. Mask the output through `python3 ~/work/homelab/tools/labmask.py --mask`. If auto mode refuses, stop and give him the sentence to send naming this job.
- [ ] **Step 2: Write `shapes.md`** with what was found. If the ids don't match Deezer's, note that Task 2 matches by normalised title, first artist and album instead.

### Task 1: SoulSync search and version labels

**Files:**
- Modify: `voice_assistant/soulsync.py` (beside `find_song`, about line 766; constants near `SEARCH_LIMIT`)
- Test: `tests/test_soulsync.py`

**Interfaces:**
- Produces: `SEARCH_MOST = 24`; `SoulSync.search_tracks(query: str, limit: int) -> List[Dict]` (the search's `data.tracks`, dicts only; raises `SoulSyncError` as `find_song` does); `version_label(track: Dict) -> Optional[str]` (a short capitalised word: "Live", "Remix", "Acoustic", "Sped up", "Instrumental", "Demo", "Unplugged", or the mix's own words title-cased, e.g. "Extended Mix"; None for the plain song, a credit, or an original mix); `is_clean_track(track: Dict) -> bool` (`is_clean({"title": name, "album": album})`, as `pick_track` reads it). `find_song` is rewritten to call `search_tracks(..., SEARCH_LIMIT)` with no change in behaviour.

- [ ] **Step 1: Write the failing tests**

```python
def test_search_tracks_sends_the_words_and_limit():
    # The fake HTTP of this file's other search tests answers with two tracks.
    assert [t["name"] for t in soulsync.search_tracks("Song One", 24)] == ["Song One", "Song Two"]
    assert http.posted[0][1] == {"query": "Song One", "limit": 24}

def test_search_tracks_drops_non_dicts(): ...        # [track, "junk", None] -> [track]
def test_search_tracks_raises_on_refusal(): ...      # 401 -> SoulSyncError(KEY_REFUSED)

@pytest.mark.parametrize("name,album,label", [
    ("Song One (Live)", "Album One", "Live"),
    ("Song One", "Album One (Live at Somewhere)", "Live"),
    ("Song One - Made Up Remix", "Album One", "Remix"),
    ("Song One (Extended Mix)", "Album One", "Extended Mix"),
    ("Song One (Original Mix)", "Album One", None),
    ("Song One (feat. Live Artist)", "Album One", None),
    ("Song One (Sped Up)", "Album One", "Sped up"),
    ("Song One", "Album One", None),
])
def test_version_label(name, album, label):
    assert version_label({"name": name, "album": {"name": album}}) == label

def test_is_clean_track_reads_title_and_album():
    assert is_clean_track({"name": "Song One (Clean)", "album": "Album One"})
    assert is_clean_track({"name": "Song One", "album": {"name": "Album One (Edited)"}})
    assert not is_clean_track({"name": "Song One (feat. Clean Artist)", "album": "Album One"})
```

- [ ] **Step 2: Run** pi_test.sh `tests/test_soulsync.py -q`. Expected: the new tests FAIL (names not defined).
- [ ] **Step 3: Implement** `search_tracks`, `version_label` and `is_clean_track` in `soulsync.py`. `version_label` walks `_parts(name) + _parts(album)` with the same rules as `_another_version` (skip `ORIGINALS` and `CREDITS`; first of `SONG_VERSIONS` named, else a part ending in "mix"), returning a display word from a small `LABELS` dict keyed by the version word ("sped up" -> "Sped up"). Refactor `find_song` onto `search_tracks`.
- [ ] **Step 4: Run** pi_test.sh `tests/test_soulsync.py -q`. Expected: PASS, old tests included.
- [ ] **Step 5: Commit** — `git commit -m "SoulSync: a plain track search, and a song's version as a label"`

### Task 2: Deezer's marks and covers

**Files:**
- Modify: `voice_assistant/deezer.py`
- Test: `tests/test_deezer.py`

**Interfaces:**
- Produces: `marks(query: str, session=None, timeout: float = DEEZER_WAIT) -> Dict[int, int]` (Deezer track id -> `explicit_content_lyrics`, from one `GET SEARCH` with `q=query`, `limit=LIMIT`; raises `DeezerError` as `_search` does); `DEEZER_WAIT = 5`; `cover(url: str, session=None) -> Tuple[bytes, str]` (https on `COVER_HOSTS = ("dzcdn.net", "deezer.com")` only, at most `COVER_MOST = 512 * 1024` bytes, content type one of `image/jpeg`, `image/png`, `image/webp`; raises `DeezerError` otherwise). If Task 0 found SoulSync's ids aren't Deezer's, `marks` returns a `Dict[Tuple[str, str, str], int]` keyed by `(normalise(title), normalise(first artist), normalise(album))` instead, and Task 4 matches the same way.

- [ ] **Step 1: Write the failing tests**: `test_marks_maps_ids_to_labels` (two results, labels 1 and 3 -> `{1: 1, 2: 3}`), `test_marks_skips_bad_rows` (no id, a string label), `test_marks_raises_when_unreachable` (`requests.ConnectionError` -> `DeezerError`), `test_marks_uses_the_short_timeout` (the fake session sees `timeout=5`), `test_cover_refuses_other_hosts` (`https://example.com/x.jpg` -> `DeezerError`, nothing fetched), `test_cover_refuses_http`, `test_cover_refuses_too_big` (`COVER_MOST + 1` bytes), `test_cover_refuses_svg` (`image/svg+xml`), `test_cover_gives_bytes_and_type`.
- [ ] **Step 2: Run** pi_test.sh `tests/test_deezer.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `marks` and `cover`. `cover` reuses `_allowed`'s host test with `COVER_HOSTS` and streams with the same byte cap and deadline pattern as `preview`.
- [ ] **Step 4: Run** pi_test.sh `tests/test_deezer.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Deezer: its explicit marks for a search, and a cover fetched safely"`

### Task 3: Downloads take a chosen track, and the phone as a target

**Files:**
- Modify: `voice_assistant/downloads.py` (`start` line 702, `_watch` 829, `_follow` 859), `voice_assistant/brain.py` (`_say_download` line 2261)
- Test: `tests/test_downloads.py`, `tests/test_brain.py`

**Interfaces:**
- Produces: `PHONE = "@phone"` in `downloads.py` (no satellite name can start with "@"); `Downloads.start(wanted, satellite, unless_large=False, chosen: Optional[SongRequest] = None, done: Optional[Callable[[str], None]] = None) -> Optional[bool]`; `Downloads.is_waiting_for(title: str, artist: Optional[str]) -> bool` (a song waiting by that `Wanted("...", ..., "track").key`); `Downloads.already_have(title: str, artist: Optional[str]) -> bool` (`_as_had(wanted, self._had(library, wanted), self._heard_clean) is not None`, False with no library or when Navidrome can't be asked); `Brain._say_download(PHONE, message)` sends straight to ntfy's phone topic with the title "Music download" and never to a satellite.

- [ ] **Step 1: Write the failing tests**:
  - `test_chosen_track_skips_the_search` — with `chosen`, `soulsync.find_song` is never called and `request_song` gets that request.
  - `test_chosen_track_still_looks_in_navidrome_first` — had a non-clean copy -> "You've already got Song One by Artist One.", nothing requested.
  - `test_chosen_track_only_clean_runs_the_swap` — had only a copy heard clean -> `_swap_had` path, as voice.
  - `test_done_gets_the_last_message` — `done` called once with what `_tell` said last, including on an unforeseen exception.
  - `test_is_waiting_for`.
  - `test_already_have` — a non-clean copy -> True; only a copy heard clean -> False; Navidrome unreachable -> False.
  - In `test_brain.py`: `test_phone_target_goes_to_ntfy_only` (no session looked up, `ntfy.send_soon(phone, message, title="Music download")`), `test_phone_target_with_no_ntfy_is_logged`, `test_phone_target_survives_a_saved_swap` (a swap saved with `satellite: "@phone"` resumed -> ntfy, never the default satellite).
- [ ] **Step 2: Run** pi_test.sh `tests/test_downloads.py tests/test_brain.py -q -k "chosen or done or waiting_for or already_have or phone_target"`. Expected: FAIL.
- [ ] **Step 3: Implement.** Pass `chosen` and `done` through `start` -> `_watch` -> `_follow`; in `_follow`'s song branch use `chosen` in place of `soulsync.find_song(...)` when given; call `done(last)` in `_watch`'s `finally` (guarded so a failing `done` is only logged). In `_say_download`, an early branch for `PHONE`.
- [ ] **Step 4: Run** pi_test.sh `tests/test_downloads.py tests/test_brain.py tests/test_clean_swap.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Downloads: a track already chosen, and the phone as where to say how it went"`

### Task 4: The search itself (music_search.py)

**Files:**
- Create: `voice_assistant/music_search.py`
- Test: `tests/test_music_search.py`

**Interfaces:**
- Consumes: Task 1's `search_tracks`, `version_label`, `is_clean_track`, `SEARCH_MOST`; Task 2's `marks`, `cover`, `DeezerError`; `navidrome.split_by`, `soulsync.pick_track`; Task 3's `Downloads.start(..., chosen=, done=)`, `Downloads.is_waiting_for(title, artist) -> bool`, `Downloads.already_have(title, artist) -> bool`, `PHONE`.
- Produces:
  - `@dataclass Row`: `id: str`, `title: str`, `artists: List[str]`, `album: str`, `label: Optional[str]`, `best: bool`, `cover: bool` (has a cover URL), `state: str` (one of `GET`, `GETTING`, `IN_LIBRARY`, `FAILED` = `"get"`, `"getting"`, `"in_library"`, `"failed"`), `reason: Optional[str]`; `Row.as_dict() -> Dict`.
  - `@dataclass Found`: `rows: List[Row]`, `problem: Optional[str]` (`NOT_SET_UP`, `NOT_ANSWERING`, `KEY_REFUSED` or `NOTHING_FOUND = "No songs found."`).
  - `class MusicSearch(soulsync: Callable[[], Optional[SoulSync]], downloads: Downloads, marks=deezer.marks, fetch_cover=deezer.cover, on_change: Callable[[], None] = lambda: None)` with `find(query: str) -> Found`, `look_up(rows: List[Row]) -> None` (fills In library, in place), `get(track_id: str) -> Row` (raises `KeyError` for an id it never showed), `state_of(track_id: str) -> Tuple[str, Optional[str]]`, `cover_of(track_id: str) -> Optional[Tuple[bytes, str]]`.
  - `class Board(search: MusicSearch, rows_per_page: int = 8)`, Home Assistant's one shared search: `search(query: str) -> None` (runs `find` then `look_up` on a thread of its own, one at a time, a newer search replacing an older one's result), `more() -> None`, `clear() -> None`, `get_slot(n: int) -> None` (1-based; nothing for an empty slot), `view() -> BoardView` with `query: str`, `status: str` ("Searching", "8 of 19", "No songs found." or a problem), `slots: List[Optional[Row]]` (always 8 long).

- [ ] **Step 1: Write the failing tests** with a fake SoulSync, fake marks and a fake Downloads:

```python
def test_clean_rows_dropped_by_words(): ...          # "Song One (Clean)" gone, "Song One" kept
def test_clean_rows_dropped_by_deezer_mark(): ...    # same title, mark 3 -> gone
def test_duplicate_keeps_the_explicit_one():
    # Two rows, same title, artists and album; SoulSync lists the edited one first.
    found = search.find("Song One")
    assert [r.id for r in found.rows] == ["2"]       # id 2 has mark 1
def test_versions_kept_and_labelled(): ...           # Live row present, label "Live"
def test_best_match_first_and_marked():
    found = search.find("Song One by Artist One")
    assert found.rows[0].best and found.rows[0].title == "Song One"
    assert soulsync.queries == ["Artist One - Song One"]
def test_no_best_match_keeps_soulsync_order(): ...   # "Song One Artist One" -> no row best
def test_at_most_24_rows(): ...
def test_deezer_down_falls_back_to_words(): ...      # marks raises DeezerError -> words rule only, rows shown
def test_not_set_up(): ...                           # soulsync() is None -> problem NOT_SET_UP, no rows
def test_soulsync_error_is_the_problem(): ...        # SoulSyncError(NOT_ANSWERING)
def test_nothing_found(): ...                        # all clean -> problem "No songs found."
def test_in_library_from_navidrome(): ...            # downloads.already_have -> True -> IN_LIBRARY
def test_clean_copy_is_not_in_library(): ...         # only a copy heard clean -> GET
def test_get_requests_that_exact_track():
    row = search.get("2")
    assert downloads.started[0].chosen.track["id"] == "2"
    assert downloads.started[0].satellite == PHONE and row.state == GETTING
def test_get_unknown_id_raises_keyerror(): ...
def test_get_twice_requests_once(): ...
def test_voice_wait_shows_getting(): ...             # downloads.is_waiting_for -> True -> GETTING
def test_done_sets_in_library_or_failed(): ...       # done("...") then library has it -> IN_LIBRARY; else FAILED with the message as reason
def test_getting_survives_a_new_search(): ...
def test_remembers_at_most_200_tracks(): ...         # oldest id forgotten -> get raises KeyError
def test_board_pages_of_8_and_wraps(): ...           # 19 rows: more() -> 9..16, more() -> 17..19 + 5 None, more() -> 1..8
def test_board_status_words(): ...                   # "Searching", "8 of 19", problem text
def test_board_clear_empties(): ...
def test_board_newer_search_wins(): ...              # first search finishes after the second -> second's rows shown
def test_board_get_slot_empty_does_nothing(): ...
def test_cover_cached_and_capped(): ...              # fetched once per id, at most 64 kept
def test_cover_none_without_url(): ...
def test_on_change_called_when_states_change(): ...
```

- [ ] **Step 2: Run** pi_test.sh `tests/test_music_search.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `music_search.py`.** `find`: `title, artist = split_by(query)`; ask `search_tracks(f"{artist} - {title}" if artist else query, SEARCH_MOST)`; ask `marks(query)` in parallel on a short thread, waiting at most `DEEZER_WAIT`; drop `is_clean_track` rows and rows marked 3; fold duplicates by `(normalise(title), normalise(", ".join(artists)), normalise(album))`, keeping the one marked 1 if any, else the first; the best is `pick_track(tracks, title, artist)` among what's left, moved first; remember each track by `str(id)` in an `OrderedDict` capped at `REMEMBERED = 200`. `get`: if already Getting, return it; build `SongRequest(title, artists[0] or None, track)` and `Wanted(title, artists[0] or None, "track")`, call `downloads.start(wanted, PHONE, chosen=request, done=...)`; `look_up` asks `downloads.already_have` for each row on show. `Board.search` calls `on_change()` once the rows are found and again after `look_up`, so Home Assistant shows the list at once and the ticks a moment later. `done` asks `already_have` again and sets IN_LIBRARY or FAILED (reason = the last message), then `on_change()`. Covers come from `cover_of`, cached in an `OrderedDict` of `COVERS_KEPT = 64`. Everything shared is under one lock.
- [ ] **Step 4: Run** pi_test.sh `tests/test_music_search.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Music search: rows from SoulSync, clean dropped, versions labelled, best match first"`

### Task 5: The search on the "Nova music" device

**Files:**
- Modify: `voice_assistant/music_device.py`
- Test: `tests/test_music_device.py`

**Interfaces:**
- Consumes: Task 4's `Board` and `BoardView`, `MusicSearch.cover_of`.
- Produces: `MusicDevice(..., board: Optional[Board] = None)` and `from_config(config, password, listening, board=None)`. Entities (when `board` is given):
  - `text.nova_music_search` ("Find music", `mode: text`, `max: 100`, state topic `{base}/search` showing `view().query`, command `{base}/search/set`),
  - `sensor.nova_music_search_status` ("Search", `mdi:magnify`),
  - for n in 1..8: `sensor.nova_music_result_{n}` (state the title; attributes `artists` joined ", ", `album`, `label`, `best`, `state`, `reason`, `has_cover`), `image.nova_music_result_{n}`, `button.nova_music_result_{n}_get` ("Get", command `{base}/result_{n}/get`),
  - `button.nova_music_search_more`, `button.nova_music_search_clear`.
  - Each slot's three entities carry their own availability topic `{base}/result_{n}/available` (`online` with a row, `offline` empty) with `availability_mode: all` beside the device's.

- [ ] **Step 1: Write the failing tests**: `test_discovery_has_search_entities` (ids above, 8 slots), `test_no_board_no_search_entities` (stats-only discovery unchanged), `test_search_command_starts_a_search` (payload "Song One" -> `board.search("Song One")`, logged with TRANSCRIPT), `test_blank_search_ignored`, `test_get_command_presses_the_slot` (`board.get_slot(3)`), `test_get_on_empty_slot_does_nothing`, `test_more_and_clear`, `test_retained_command_ignored`, `test_slot_state_and_attributes`, `test_empty_slot_offline`, `test_cover_bytes_on_image_topic`, `test_query_over_100_chars_cut`.
- [ ] **Step 2: Run** pi_test.sh `tests/test_music_device.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Subscribe to the command topics as well as `HA_STATUS`; route commands through `NovaDevice._queue` as `ha_device._command` does, ignoring retained ones; add the board's view to `_state()` (search entities are sent even before the listening snapshot is read). The board's `on_change` calls `publish_state`.
- [ ] **Step 4: Run** pi_test.sh `tests/test_music_device.py tests/test_ha_device.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Nova music device: a search box, eight results with Get, More and Clear"`

### Task 6: Brain wiring and the page's endpoints

**Files:**
- Modify: `voice_assistant/brain.py` (where `self.downloads` and the music device are made, about lines 480 to 600), `voice_assistant/settings_page.py` (`ACTIONS` about line 3375, `do_GET` about line 3494)
- Test: `tests/test_brain.py`, `tests/test_settings_page.py`

**Interfaces:**
- Consumes: Tasks 3 to 5.
- Produces: `brain.music_search: MusicSearch`, `brain.music_board: Board` (given to `MusicDevice.from_config`); on `SettingsPage`: `search_music(query: str) -> Dict` (`{"rows": [...], "problem": ...}`, query at most 100 characters, blank -> `{"rows": [], "problem": None}`), `get_music(track_id: str, who: str) -> Dict` (`{"success": True, "row": {...}}`, or `success: False` with "That song isn't in a recent search." for an unknown id), `music_search_states(ids: List[str]) -> Dict` (`{"states": {id: {"state", "reason"}}}`), `music_cover(track_id: str) -> Optional[Tuple[bytes, str]]`. Routes: `GET /api/music/search?q=`, `POST /api/music/get` (`{"id": ...}`), `GET /api/music/search/state?ids=a,b`, `GET /api/music/search/cover?id=`. All behind `_let_in`; none in `OPEN_THROUGH_NPM`.

- [ ] **Step 1: Write the failing tests**: page methods (each case above), route tests through the test HTTP harness this file already uses (logged out -> refused; cover 404 when none), and `test_brain_makes_search_and_board`.
- [ ] **Step 2: Run** pi_test.sh `tests/test_settings_page.py tests/test_brain.py -q -k "music_search or search_music or get_music or music_cover or search_and_board"`. Expected: FAIL.
- [ ] **Step 3: Implement** the wiring and routes.
- [ ] **Step 4: Run** pi_test.sh `tests/test_settings_page.py tests/test_brain.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Music search: made by the brain, and asked for by the page"`

### Task 7: The page's Find music section

**Files:**
- Create: `voice_assistant/web/music_search.js` (pure: rows to a view model; no DOM)
- Modify: `voice_assistant/web/settings.html` (a `find-music` block in `#music`, after the player), `voice_assistant/web/settings.js` (wiring), `voice_assistant/web/settings.css`, `voice_assistant/settings_page.py` (`FILES` gets `/music_search.js`)
- Modify: `/home/nathaniel/work/Home-Assistant/.superpowers/tools/page-preview/stub.js` (local only, made-up rows) and its shot list (`?find=` variants)
- Test: `tests/web/music_search.test.mjs`

**Interfaces:**
- Consumes: Task 6's routes.
- Produces: `rowView(row) -> {title, sub, label, action}` where `sub` is "Artist One, Artist Two · Album One" and `action` is one of `"get"`, `"getting"`, `"in_library"`, `"failed"`; `needsPolling(rows) -> boolean`.

- [ ] **Step 1: Write the failing tests** for `rowView` (sub-line joining, no label, best match flag, each state) and `needsPolling` (true only with a Getting row).
- [ ] **Step 2: Run** the node test for `tests/web/music_search.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement** the module, the markup (search box with clear, the hint line "Songs found by SoulSync. Tap Get and Nova downloads it.", the list, More results showing the next 8 of what came back), the wiring (search on enter, Get posts `{id}`, poll `/api/music/search/state` every 5 seconds while `needsPolling`), and the CSS after the mock-up (48 px cover tile, Get as a green outline pill, a spinner for Getting, a tick and "In library" in grey, "Best match" and the version label as small chips). Every SoulSync string through `textContent`.
- [ ] **Step 4: Run** the node test, `node --check` on `music_search.js` and `settings.js`, then `NOVA_TREE=/home/nathaniel/work/Home-Assistant-search bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/page-preview/shoot.sh` and read the `?find=` shots (phone 400 px and wide 1300 px). Expected: PASS, and rows that match the mock-up's spacing with no overflow on long titles.
- [ ] **Step 5: Commit** (not the stub) — `git commit -m "The page: a Find music section"`

### Task 8: The dashboards

**Files (in `/home/nathaniel/work/ha-dashboard-search`):**
- Modify: `phone.yaml` and `config.yaml` (a new first section on the Music view), `homeassistant/packages/music_stats.yaml` (recorder glob `text.nova_music_*`), `README.md` (one line under the Music view)

**Interfaces:**
- Consumes: Task 5's entity ids.

- [ ] **Step 1: Create the worktree** `git -C ~/work/ha-dashboard worktree add -b music-search ~/work/ha-dashboard-search main`.
- [ ] **Step 2: Write the section**: a bubble-card separator "Find music" (`mdi:magnify`); an entities-style row for `text.nova_music_search` styled as the mock-up's box; a markdown line showing `sensor.nova_music_search_status` and the hint; an `auto-entities` card over `sensor.nova_music_result_*` that skips unavailable ones and draws each as a bubble-card button (image `image.nova_music_result_N` when `has_cover`, else the music-note tile; name the title; sub-line "artists · album" with the label and "Best match" as chips; the right-hand sub-button "Get" pressing `button.nova_music_result_N_get`, swapped by template for a spinner "Getting", a tick "In library" or "Couldn't get"); tapping the row itself does nothing (`tap_action: none`); then a full-width "More results" button pressing `button.nova_music_search_more`, shown when the status has "of". Same on both dashboards, two columns wide on the desktop.
- [ ] **Step 3: Check** the YAML loads (`python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]" phone.yaml config.yaml homeassistant/packages/music_stats.yaml`). Expected: no error.
- [ ] **Step 4: Commit** in the dashboard worktree — `git commit -m "Music view: Find music, from Nova's search"`.

### Task 9: Decision, docs and version

**Files:**
- Create: `docs/decisions/0048-music-search-in-home-assistant.md`
- Modify: `README.md` (a bullet after "New music"), `docs/release-checklist.md` (hand checks for this), `docs/troubleshooting.md` (search says "Downloading isn't set up" / "No songs found."), `VERSION` (0.9.10), `docs/roadmap.md` if it lists 0.9.x pieces

- [ ] **Step 1: Write 0048** in the house form (Context, Decision, How it's put together, Not part of this, Must never happen, Done when), from the spec, noting that results going to Home Assistant are SoulSync's data and keep 0005.
- [ ] **Step 2: Add the hand checks** to the release checklist: a search from the phone out of the house over Tailscale; Get on a Live row; Get on a song already held (In library, no request); a phone note when it lands; nothing spoken on the Pi; More and Clear; the same on the desktop and the page; a second search while one is Getting.
- [ ] **Step 3: Run the whole suite**, London then `TZ_OVERRIDE=UTC`, then ruff, then every `tests/web/*.test.mjs` file one at a time. Expected: all pass, ruff clean.
- [ ] **Step 4: Commit** — `git commit -m "0048: music search in Home Assistant and on the page, 0.9.10"`

### Task 10: Preview, his OK, deploy (with his word at each step)

- [ ] **Step 1: Preview the dashboards.** A hidden admin-only preview dashboard with the new section, Playwright screenshots at phone and desktop widths with made-up rows published on a preview topic, then delete the preview. Send him the screenshots and the page's `?find=` shots. Wait for his OK; change and reshoot as he asks.
- [ ] **Step 2: Whole-branch review** on the chat's model (Opus minimum) of both branches; one fix wave; re-review.
- [ ] **Step 3: On his word:** squash-merge `music-search` onto GitHub main, push, pull on the brain, restart nova-backend (`sudo systemctl restart nova-backend`), check the log for the new device and no errors.
- [ ] **Step 4: On his word:** save `phone.yaml` and `config.yaml` live (compare with the live copies first), copy `music_stats.yaml` into `/config`, check config, reload; merge and push ha-dashboard.
- [ ] **Step 5: Live check with him:** one search and one Get of a song he picks, from his phone; the phone note arrives; nothing spoken. Then the vault log and index, and remove both worktrees once his hand checks pass.
