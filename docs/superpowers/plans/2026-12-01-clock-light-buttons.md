# Light buttons on the clock display: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The clock's Home page gets a button for each light in its satellite's room (two at most): tap to switch, drag to dim.

**Architecture:** The display feed reads Home Assistant's lights every 5 seconds and puts the room's in each satellite's state. A new keyed route on the display server switches or dims one of those lights through `HomeAssistant.set_light`. The page draws the buttons from the state and gives touches that start on one to the light instead of the page.

**Tech stack:** Python 3 (the brain, `http.server`), plain JavaScript and CSS (the clock's page, no framework), pytest on the Pi through `.superpowers/tools/pi_test.sh`, Node's test runner for `tests/web`.

**Spec:** `docs/superpowers/specs/2026-12-01-clock-light-buttons-design.md`

## Global constraints

- Branch `clock-lights`, worktree `/home/nathaniel/work/Home-Assistant-lights`. Nothing is pushed or deployed without his word.
- British spelling in code and comments. Comments short, one line above, saying why, in the file's own voice.
- The page's Content-Security-Policy allows nothing inline: markup in `display.html`, styles in `display.css`, run-time styles through the CSSOM only. Only `transform` and `opacity` change at run time.
- Anything from Home Assistant goes on the page with `setText`, never as HTML.
- No entity id, light name or room of his in the code or tests' fixtures beyond made-up ones ("light.desk", "Office").
- CT 109 load: check `/proc/loadavg` first (wait above 3), every test run under `nice -n 19 timeout 600`, one run at a time, no repeats. Node: `~/tools/node/bin/node --max-old-space-size=768 --test --test-concurrency=1 tests/web/*.test.mjs`; never an equality assert on a stand-in node or a large object.
- Python tests: `NOVA_TREE=/home/nathaniel/work/Home-Assistant-lights NOVA_CHECK=lights nice -n 19 timeout 600 bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/pi_test.sh <args>`.
- Release 0.9.6 (VERSION), decision record 0045.

## Review focus

1. A light renamed, moved or removed between the state the clock holds and its tap: 404, and the button goes back to what Nova has. (Tasks 2 and 4.)
2. Home Assistant failing or slow on a switch: 502, the button put back, never left showing what was asked. (Tasks 2 and 4.)
3. Two taps close together: each says what it wants, and only the last answer counts. (Task 4.)
4. A state arriving while a finger is dragging: the fill stays under the finger until it lifts. (Task 4.)
5. Home Assistant blipping on a read: the last lights are kept, so Home's tiles don't jump. (Task 1.)

---

### Task 1: The room's lights in each satellite's state

**Files:**
- Modify: `voice_assistant/display_feed.py`
- Test: `tests/test_display_feed.py`

**Interfaces:**
- Consumes: `brain.home.lights()` (list of dicts with `id`, `name`, `area`, `on`, `reachable`, `brightness`, `colour_modes`), `brain.rooms.area(satellite) -> Optional[str]`, `home_assistant._dims(light) -> bool`.
- Produces: `state["lights"]`, a list of at most `LIGHTS_SHOWN = 2` dicts `{"id": str, "name": str, "on": bool, "brightness": Optional[int], "dims": bool, "reachable": bool}`, the lights whose `area` is the satellite's room, by `name.lower()`. `DisplayFeed.lights_changed()`: has the lights read at the feed's next pass whatever is due, without reading or waiting itself (changed after the final review; it first read at once, which made a clock's tap wait on a whole pass). Constant `LIGHTS_EVERY = 5.0`.

- [ ] **Step 1: Write the failing tests.** Give `FakeHome` a `lights()` (a list a test sets, counting asks, raising `self.lights_fail` if set) and `FakeBrain` a `rooms` whose `area("pi")` is "Office". Add `"lights"` to `KEYS`. Tests:
  - `test_the_rooms_lights_are_carried_by_name`: Office has "Lamp" (off) and "Desk light" (on, 60, dims), Kitchen has one: `[l["id"] for l in state["lights"]] == ["light.desk", "light.lamp"]`, the first is `{"id": "light.desk", "name": "Desk light", "on": True, "brightness": 60, "dims": True, "reachable": True}`.
  - `test_two_lights_at_most`: three in the Office give the first two by name.
  - `test_no_room_or_no_home_assistant_means_no_lights`: `rooms.area` None gives `[]`; `brain.home = None` gives `[]`.
  - `test_the_lights_stay_while_the_satellite_is_away`: no session for "pi", the room still known: the lights are there and `connected` is False.
  - `test_a_light_changing_makes_a_new_version`: switch one in the fake, `rig.later(5)`: version is one more; `rig.later(1)` before that doesn't ask Home Assistant again.
  - `test_a_failed_read_keeps_the_last_lights`: `lights_fail = requests.ConnectionError()`, `rig.later(5)`: same lights, same version, one warning logged.
  - `test_lights_changed_reads_at_once`: change the fake, call `feed.lights_changed()` with no time passing: the state has the change.
- [ ] **Step 2: Run them, see them fail.** `pi_test.sh tests/test_display_feed.py`. Expected: the new tests fail on the missing key.
- [ ] **Step 3: Implement.** `_read` reads the lights when `_is_due("lights", now, LIGHTS_EVERY)` through `_attempt("the lights", home.lights, HOME_FAILURES)`, keeping the last on `_FAILED` and `[]` with no Home Assistant. `_contents` adds `"lights": self._lights_of(satellite)`. `lights_changed()` clears the due time under `_reading`'s rules and builds each state through `_attempt`, as `check` does.
- [ ] **Step 4: Run the file again.** Expected: all pass, the old ones included.
- [ ] **Step 5: Commit.** `git commit -m "Clock: the room's lights in each satellite's state"`

### Task 2: Switching and dimming a light from a clock

**Files:**
- Modify: `voice_assistant/display_server.py`
- Test: `tests/test_display_server.py`

**Interfaces:**
- Consumes: `feed.state(satellite)["lights"]`, `feed.lights_changed()`, `brain.home.set_light(entity_id, on=None, brightness=None) -> {"success": bool, "message": str}`.
- Produces: `POST /display/api/light`, body `{"id": str, "on": bool}` or `{"id": str, "brightness": int 1 to 100}`, exactly one of the two. Answers: 200 `{"on": bool, "brightness": int or None}` (what was asked: `on` true with the brightness for a dim, `brightness` None for a switch); 400 `{"message": 'A light is switched with "on", true or false, or set with "brightness", 1 to 100.'}`; 404 for a light not in the clock's state; 409 `{"message": "Home Assistant isn't set up."}`; 502 `{"message": <set_light's message>}`. `DisplayServer.set_light(display, light_id, on, brightness) -> Tuple[int, Dict]`.

- [ ] **Step 1: Write the failing tests.** `FakeHome` gains `set_light` (records calls, answers `self.light_answer`), `FakeFeed` states gain `"lights"` (one, `light.desk`) and a counted `lights_changed()`. Tests:
  - `test_a_tap_switches_the_light`: `{"id": "light.desk", "on": false}` gives 200 `{"on": False, "brightness": None}`, `set_light` called with `("light.desk", on=False, brightness=None)`, `lights_changed` called once.
  - `test_a_drag_sets_the_brightness`: `{"id": "light.desk", "brightness": 40}` gives 200 `{"on": True, "brightness": 40}`.
  - `test_a_light_outside_the_clocks_state_is_not_found`: `light.kitchen` gives 404 and no call (review focus 1).
  - `test_a_bad_light_body_is_refused`, parametrised: no id, both `on` and `brightness`, neither, `on` as "yes", `brightness` 0, 101, 40.5, true: each 400, no call.
  - `test_home_assistant_failing_is_said`: `light_answer = {"success": False, "message": "Home Assistant can't be reached."}` gives 502 with that message, and `lights_changed` is not called (review focus 2).
  - `test_a_light_without_home_assistant`: `brain.home = None` gives 409.
  - `test_a_light_needs_the_clocks_key`: no key gives 401, as the mute test does.
- [ ] **Step 2: Run them, see them fail** (404 from the route check).
- [ ] **Step 3: Implement** `DisplayServer.set_light` and the route in `do_POST` beside `mute`, logging `Clock display: <name> switched <id> on|off` or `set <id> to <n>%` at info.
- [ ] **Step 4: Run the file.** Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "Clock: a route to switch or dim one of the room's lights"`

### Task 3: What a touch on a light button was

**Files:**
- Modify: `voice_assistant/web/display-gestures.js`
- Test: `tests/web/display_gestures.test.mjs`

**Interfaces:**
- Produces: `NovaGestures.dimTo(x, box) -> integer 1..100`, where `box` is `{left, width}`: `round((x - left) / width * 100)` kept to 1 to 100. `NovaGestures.isDrag(points) -> boolean`: the furthest point is past `STILL_PX` and the last is further sideways than up or down from the first. `NovaGestures.onLight(points, box, dims) -> {kind: "tap"} | {kind: "dim", percent} | {kind: "none"}`: still and lasting under `HOLD_MS` is a tap; a drag on a light that dims is `dim` with `dimTo(last.x, box)`; anything else is none.

- [ ] **Step 1: Write the failing tests:** a 100 ms still touch is a tap; a 440 ms one is a tap and a 460 ms one is none; a drag from x 540 to 645 in a box `{left: 520, width: 250}` is `dim` at 50; one ending left of the box is 1 and right of it 100; the same drag with `dims` false is none; a drag mostly downwards is none; no points is none.
- [ ] **Step 2: Run** the web tests, see them fail.
- [ ] **Step 3: Implement** the three functions and add them to the `gestures` object.
- [ ] **Step 4: Run** the web tests. Expected: pass.
- [ ] **Step 5: Commit.** `git commit -m "Clock: tell a tap on a light button from a drag along it"`

### Task 4: The buttons on Home

**Files:**
- Modify: `voice_assistant/web/display.html`, `voice_assistant/web/display.css`, `voice_assistant/web/display.js`
- Create: `tests/web/display_lights.test.mjs`
- Modify: `tests/web/display_mic.test.mjs` only if its stand-in page is moved to a shared `tests/web/display_standin.mjs` (do that rather than copy it, if it moves cleanly)

**Interfaces:**
- Consumes: `state.lights` (task 1), `POST /display/api/light` (task 2), `NovaGestures.onLight`, `isDrag`, `dimTo` (task 3).
- Produces: in `#home`, `<div id="lights" class="lights" hidden>` holding `#light-0` and `#light-1`, each a `<button class="light" type="button" hidden>` with `.light-fill` (`#light-N-fill`), `.light-icon` (two SVGs, `.icon-bulb` and `.icon-lamp`), `#light-N-name` and `#light-N-state`. Classes: `has-lights` on `#home`; `one` on `#lights` with a single light; on a button `on`, `lamp` (name has "lamp", any case), `away` (not reachable).

The look is the approved mock-up's. Sizes: with `has-lights`, `.next-tile` is 215 wide and `.later-tile` is at left 265, 235 wide; buttons at left 520, 250 wide, 65 high at top 300 and 385, or 150 high at top 300 with `one`. Button: the tiles' glass (`rgba(8, 18, 12, 0.55)`, 1px `rgba(255, 255, 255, 0.14)` border, radius 22, the tiles' shadow), flex, gap 14, padding 0 16. Fill: full size, `rgba(255, 255, 255, 0.2)`, `transform-origin: left`, `scaleX(brightness / 100)` (1 for an on light that can't dim or gives no brightness, 0 when off). Icon: 42 round, `rgba(255, 255, 255, 0.1)` and `rgba(232, 240, 228, 0.6)`; on: `rgba(255, 207, 122, 0.24)` and `#ffcf7a`; SVG 24, filled. Name 19px, one line with an ellipsis. State 14px, `rgba(232, 240, 228, 0.72)`: "On · 60%", "On", "Off" or "Unavailable" (ordinary spaces round the dot). `away` is at opacity 0.5. No transition on the fill, so it stays under a finger.

Behaviour:
- `drawLights()` runs from `show()`. A button shows what was asked of it while a request is out or a finger is dragging it, else what the state says.
- `touchstart` on a button (`$("light-N").contains(event.target)`, the button showing, reachable) marks the touch as that light's and sets no hold timer. While Nova is offline or the blob shows, the touch is nothing at all: no light, no page turn, no hold.
- `touchmove` on a light's touch: once `isDrag` and the light dims, the fill and the state line follow `dimTo` of the finger.
- `touchend`: `onLight` decides. A tap asks for the opposite of what's shown (`{id, on}`); a dim asks `{id, brightness}`. Either is shown at once, sent with `ask(API + "light", {body})`, and on any answer but 200, or none, the button goes back to the state's. Each request carries a count per button, and only the last one's answer clears what was asked. A 200 also writes the answer into `state.lights[N]`, so the button doesn't flick back before the next state arrives.
- A second finger abandons the touch, as now.

- [ ] **Step 1: Write the failing tests** in `display_lights.test.mjs`, comparing only strings, numbers and booleans:
  - no lights: `#lights` hidden, `#home` without `has-lights`.
  - two lights (one on at 60, one off): both buttons shown, names and states "On · 60%" and "Off", the first's fill `scaleX(0.6)`, `on` on the first only, `lamp` on one named "Lamp".
  - one light: `one` on `#lights`, the second button hidden. An unreachable one says "Unavailable" and a tap on it sends nothing.
  - a tap on an on light sends `{id, on: false}`, shows "Off" before the answer, and doesn't turn the page; a 502 puts "On · 60%" back (review focus 2); a 404 does too (review focus 1).
  - two taps before either answers send `on: false` then `on: true`, and the first's answer arriving last doesn't change what's shown (review focus 3).
  - a drag along a dimmable light sends `{id, brightness: 50}` and no `on`; a state arriving mid-drag leaves the fill where the finger has it (review focus 4); a held finger on a button never sends a hold.
  - offline, a tap on a button sends nothing and the page doesn't turn.
- [ ] **Step 2: Run** the web tests, see them fail.
- [ ] **Step 3: Implement** the markup, the styles and the script.
- [ ] **Step 4: Run** the web tests and `node --check` on both scripts. Expected: pass.
- [ ] **Step 5: Draw it.** Screenshots at 800 x 480 of the real page with made-up states (two lights, one light, none, one unavailable) with the local Playwright (`~/work/bench/node_modules/playwright`, `~/tools/node/bin/node`), and look at each: nothing cut off, Home without lights identical to today's.
- [ ] **Step 6: Commit.** `git commit -m "Clock: light buttons on Home, tap to switch and drag to dim"`

### Task 5: The record, the guide and the version

**Files:**
- Create: `docs/decisions/0045-light-buttons-on-the-clock.md`
- Modify: `docs/clock-display.md` (Home's description, and the hand checks), `VERSION` (0.9.6), `README.md` only where it lists what the clock shows

- [ ] **Step 1: Write decision 0045** in 0044's shape, short: context, the decision (room's lights, two at most, tap and drag, the keyed route that only works lights in the clock's state), not part of this, must not happen (the spec's anti-goals), hardware.
- [ ] **Step 2: Add to `docs/clock-display.md`**: Home's line, and hand checks: the buttons show the room's lights; a tap switches; a drag dims and the fill follows; a touch on a button never turns the page or shows the blob; a light switched by voice or phone changes on the clock within about five seconds; Home Assistant stopped: a tap goes back; a clock in a room with no lights looks as before.
- [ ] **Step 3: Bump `VERSION`** to 0.9.6.
- [ ] **Step 4: The whole suite, once:** `pi_test.sh` with no arguments, then again with `TZ_OVERRIDE=UTC` only if a test touched times (none here should), ruff on the Pi's copy, and the web tests. Expected: all pass, ruff clean.
- [ ] **Step 5: Commit.** `git commit -m "0045: light buttons on the clock, 0.9.6"`
