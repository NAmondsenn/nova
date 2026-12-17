# Music search in Home Assistant and on the page: design

13 December 2026. Asked for in chat: "I search for a song, tap a result (or just type the name) and Nova downloads it into Navidrome." He'll mostly use it on his phone when he's out, looking for a specific song, choosing the right one from what comes up. The mock-up is `Search.dc.html` in `.superpowers/mockups/2026-12-10-wrapped/` of the main checkout (kept out of git). Every how below that he didn't say is my call, and is marked as such.

## Intent

Downloading by voice ([0012](../../decisions/0012-music-fetched-by-voice.md)) works when you can say the title and Nova's pick is the one you meant. Out of the house there's no Nova to talk to, and for a specific song you often want to see the versions and choose. This puts SoulSync's search in front of him, on his phone, with one tap to fetch the one he wants and a phone note when it's in Navidrome.

## Goals

- A "Find music" card at the top of the Music view on the phone dashboard (`phone.yaml`) and the desktop dashboard (`config.yaml`), and a "Find music" section on Nova's settings page under Music.
- Type a search, see up to 8 songs SoulSync found, each with its title, artists, album and cover, and a label when it's another version (Live, Remix, Acoustic, Sped up, Instrumental and the like). "More results" shows the next 8.
- Each row says where that song stands: **Get**, **Getting**, **In library** or **Couldn't get**. Tapping Get requests that exact track.
- Nova's own best match (as `pick_track` would choose it for the words typed) is the first row, marked "Best match", so typing a name and tapping once gets what voice would have.
- When the song lands in Navidrome, or Nova gives up, a note goes to his phone through ntfy.

## Non-goals

- Albums and artists: songs only (his word). A request by voice for an album keeps working as it does.
- Playing the song, adding it to a playlist, or anything after it lands.
- Search results by voice, or Nova reading results out.
- Rack, planner and homepage dashboards: no Music view there (my call; he can ask for it).
- Changing how voice requests choose, wait or report.

## Anti-goals (a failure even if it works)

- A clean, edited, censored or radio-edit version shown in the results (his word, and [0044](../../decisions/0044-no-clean-songs-ever.md)), or one called downloaded when it came down clean.
- Anything downloaded without a tap on Get.
- Nova speaking at home because of a search or a Get from the phone.
- Anything deleted from the library. A clean copy set aside to `.nova-held` by 0044's swap, as voice already does, is not a deletion.
- Real artist or song names in this public repo's code, tests or docs: tests and the page preview use made-up names.

## Constraints

- One search engine, in Nova. Home Assistant and the page only show it and pass taps back.
- Home Assistant is reached over Tailscale when he's out; so is the page (or through NPM behind its own password).
- The page's Content-Security-Policy is `default-src 'self'`: covers go through the brain, never straight from Deezer's servers.
- Everything from SoulSync is shown as text, never as HTML, on the page and in Home Assistant's templates.
- SoulSync changes often: the builder confirms the search response's shape (and whether it takes an offset) against the running version, read-only, with the key, before writing the client.
- Builds and tests on CT 109 keep to its load limits. Dashboard changes are previewed with screenshots and saved live only after his OK.

## Approaches

Three were weighed; he picked A.

- **A. Nova searches; Home Assistant and the page show it (picked).** The search and the clean rule live once, beside the download code in `soulsync.py`. Home Assistant gets a search box and 8 fixed result slots on the "Nova music" MQTT device, drawn with bubble-card like the rest of the Music view; the page asks the brain directly. Cost: Home Assistant shows a fixed number of rows, hence "More results".
- **B. Home Assistant calls SoulSync itself, Nova only watches the download.** Dropped: the clean and version rules would be written twice (once in Jinja), and SoulSync's key would sit in Home Assistant.
- **C. Build it only on Nova's page and show the page inside the Music views.** Dropped: it looks foreign on the dashboard, may ask for the page's password inside the app when he's out, and is awkward on a phone.

## Searching (soulsync.py)

- A new `search_songs(query)` sends the words exactly as typed to `POST /api/v1/search/tracks`, asking for up to 24 tracks (3 pages of 8) in one go, so "More results" needs no second search (my call; if SoulSync takes an offset, the builder may page there instead).
- Clean versions are dropped two ways (my call, from the builder check): by the words rule that steers voice requests today (`_is_clean_edition` and the clean words of 0012 point 4 and 0044), read from the track's title and its album's; and by Deezer's own mark, `explicit_content_lyrics` 3 (edited), as 0044 already trusts it in `deezer.py`. SoulSync's search carries no explicit flag, and Deezer's edited releases usually have the same title and album name as the explicit ones, so words alone would let them through. SoulSync's source is Deezer, so the marks come from one Deezer search of the same words (or Deezer's track lookups, if its ids match SoulSync's), matched by track id; the builder confirms which, read-only. If Deezer can't be reached in a few seconds, the words rule alone applies and the check after landing still catches a clean copy.
- Nothing else is dropped. Live, remix, acoustic, sped-up, instrumental, demo, unplugged and mix versions stay, each labelled with one short word from the same version rules `pick_track` uses (`_another_version` and its word list). A credit ("feat.", "with") is never a label.
- Best match: the words are split on " by " as voice does (`split_by`), so "Song One by Artist One" gives `pick_track(tracks, "Song One", "Artist One")`, and a bare title gives `pick_track(tracks, title, None)` (my call, from the builder check). The words sent to SoulSync are sent as voice sends them: "Artist - Title" when split, as typed otherwise. Words like "Song One Artist One", with no "by", may get no Best match; the rows still show.
- Order: the best match first, marked Best match, then the rest in SoulSync's order. With no best match, SoulSync's order alone, and no row marked.
- Duplicate rows (same title, same artists, same album) are shown once, keeping the one Deezer marks explicit where it differs.

## Where each song stands

- **In library:** looked up in Navidrome by title and first artist, as 0012 point 3 looks before requesting, a clean copy not counting. Looked up for the 8 rows on show, after the rows themselves are published, so the list appears at once and states fill in (my call).
- **Get:** not in the library, not being fetched.
- **Getting:** Get was tapped (from Home Assistant, the page or by voice, if the track is the same) and Nova is still waiting. Keyed by SoulSync's track id.
- **Couldn't get:** Nova gave up or SoulSync refused, with the short reason on the row's second line where there's room.
- A row stays as it is until the next search or a brain restart. What's being fetched is kept in memory only, as for voice (0012 point 8).

## Getting a song

- A tap on Get requests that exact track: `request_song` with the row's track, no new search and no new pick. The row's track is held on the brain from the search, and a tap names it by slot (Home Assistant) or by id (the page), never by track data sent back from the phone.
- From there it is the whole voice path, unchanged (my call, from the builder check, as 0044 is his rule for every download): the Navidrome look first, the wishlist, the same waiting and giving up (10 minutes for a song, the setting under Music), and `downloads.py`'s outcome after it lands, including 0044's swap: a clean or unsure copy is set aside to `.nova-held` and an explicit one fetched. A song held only as a clean copy shows Get, and Get runs the swap for it, as "download X" would.
- Every message the voice path would say goes to his phone instead, in the voice path's own words, through ntfy's phone topic, at any hour. Nothing is spoken anywhere, including a swap resumed after a brain restart, which must not fall back to the default satellite (my call: these requests never came from a satellite).
- With no ntfy set up, the row's state is all there is.
- Several Gets can wait at once, each watched on its own, as for voice.

## In Home Assistant (music_device.py, ha-dashboard)

On the "Nova music" device, alongside the stats (names are the builder's to settle, these are my proposal):

- `text.nova_music_search`: the search box. Pressing enter sends the words on its command topic and Nova searches. Its state shows the words last searched, which Home Assistant already has.
- `sensor.nova_music_search_status`: Searching, "8 of 19", No songs found, Downloading isn't set up, Couldn't reach SoulSync.
- For each of 8 slots: `sensor.nova_music_result_N` (state the title; attributes artists, album, label, best match, where it stands, reason), `image.nova_music_result_N` (the cover, fetched by the brain), and `button.nova_music_result_N_get`.
- `button.nova_music_search_more` (next 8, wrapping to the first page after the last) and `button.nova_music_search_clear` (empties the slots and the box).
- Empty slots are unavailable and hidden on the dashboard with auto-entities.

One shared set of results: the phone and the desktop show the same search, as they are the same entities (my call; he's the only user).

On the dashboards, a "Find music" section first on the Music view of `phone.yaml` and `config.yaml`, as the mock-up: the box, a line under it ("Songs found by SoulSync. Tap Get and Nova downloads it."), the rows as bubble-card buttons (cover, title, artists · album, the label as a small chip, Get / spinner / tick on the right), then More results. The Get button is the only thing that downloads; tapping the rest of the row does nothing. The recorder's `sensor.nova_music_*` and `image.nova_music_*` globs already keep these out of the history database.

## On the page (settings_page.py)

- A "Find music" section under Music: a search box, the rows as in Home Assistant (best match first, label, state, Get), More results.
- `GET /api/music/search?q=` returns the rows; `POST /api/music/get` takes a row's id; `GET /api/music/search/state` lets the page refresh the rows' states every few seconds while any row is Getting. Covers come through the brain (`/api/music/cover/<id>`). All behind the page's login, as `/api/wrapped` is.
- The page's search is its own: searching there doesn't change what Home Assistant shows, but a song being fetched shows as Getting in both.

## Logging

Searches are logged as typed text is: the words only when `logging.log_transcripts` is on, otherwise "searched, N songs". Requests and outcomes are logged as voice requests already are.

## Testing

- `tests/test_soulsync.py`: search shape, clean rows dropped, labels, best match first, duplicates, 24 cap, errors.
- A new `tests/test_music_search.py`: states (In library, Getting, Couldn't get), Get by slot and by id, the voice path reused, phone notes in place of speech, no ntfy, More and Clear, a new search while one is Getting.
- `tests/test_music_device.py`: discovery for the new entities, slots unavailable when empty, nothing published from a slot that isn't on show.
- The page's JavaScript tests and the page preview (`?find=` variants with made-up names).
- Dashboard screenshots, phone and desktop, before anything is saved live.
- A live check with his OK: one search and one Get of a song he picks, from his phone.

## Release

Built on GitHub main (017fd1c, which has the Wrapped and polish wave 0). Whichever of this, the unmerged `feishin` branch and polish wave 1 merges second rebases onto the first; `navidrome.py`, `settings_page.py` and `settings.js` are the shared files to watch. It ships as 0.9.10, live as soon as it's built and checked, without waiting for the polish pass (his call, 13 Dec). Deploy as ever: merge to main with his OK, push, pull on the brain, restart nova-backend, and push ha-dashboard.

## Settled with him

- Use: on his phone when out, for specific songs, choosing from the options.
- Songs only.
- Hide clean versions only; other versions shown and labelled.
- On the phone's Music view, the desktop's Music view, and Nova's page.
- Approach A.
- The "done" message goes to his phone.
- Version 0.9.10, shipped on its own ahead of the polish pass.

## Left to the builder

- Entity and topic names, slot count if 8 proves too tall on the phone (not fewer than 5).
- The exact label words and which version words map to which.
- How covers are cached on the brain, and for how long.
- Keying Getting by track id while voice keys its waits by title and artist: a voice request for the same song should show as Getting where it can be matched.
- Adding `text.nova_music_*` to the recorder exclude list; restricting cover fetches to Deezer's picture hosts.
- Whether "In library" lookups go to Navidrome or SoulSync's library rows, whichever is quicker and still ignores clean copies.
