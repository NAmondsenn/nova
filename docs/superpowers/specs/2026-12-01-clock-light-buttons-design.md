# Light buttons on the clock display: design

1 December 2026. Asked for in chat: the bedroom's light buttons on the clock, like the ones on his Home Assistant dashboards. He chose the place from two mock-ups (on Home, under the weather tile) and said yes to the build. Every how below that isn't marked as his is my call.

## Intent

His Home Assistant dashboards each have two slider buttons for the bedroom, Bedroom light and Lamp: a tap switches one, a drag along it sets how bright. The clock beside the Pi shows the time, weather and calendar but can't work the lights, so at the bedside he reaches for the phone or asks Nova out loud. The clock should have the same two buttons.

## Goals

- Home shows a button for each light in the clock's satellite's room, up to two, under the weather tile (his pick, mock-up A). Each shows the light's name, "On · 60%", "On" (one that can't dim), "Off" or "Unavailable", and a fill as wide as its brightness.
- A tap switches the light. A drag along a button that dims sets its brightness to where the finger lifts, the fill following the finger.
- The button changes at once under the finger and is put back as Nova has it if Nova or Home Assistant turns the change down.
- A light changed anywhere else (voice, phone, the wall) shows on the clock within about five seconds.
- A clock whose room has no lights, or with no Home Assistant, keeps Home exactly as it is today.

## Non-goals

- No colour or warmth from the clock, and no more than two lights. No scenes, no Goodnight.
- No setting to choose which lights show: they are the room's, in Nova's own order (by name).
- No change to Coming up, Now playing, the blob, the mic button or the volume buttons.

## Anti-goals (a failure even if it works)

- A touch that starts on a light button turning the page or making Nova listen.
- A clock's key working anything but a light in its own satellite's room.
- Home's tiles jumping about as lights come and go while Home Assistant blips.
- His entity names or room in the code: the lights come from Home Assistant at run time.

## Constraints

- The clock's chip is slow: only transforms and opacity animate, nothing is redrawn that hasn't changed (display.css's own rule). The fill is a `scaleX` transform.
- The page's Content-Security-Policy allows nothing inline: markup in display.html, styles in display.css, anything set at run time through the CSSOM.
- Everything from Home Assistant goes on the page as text.
- Nova never works a light it has marked as never to be worked (`_never_worked`); `HomeAssistant.lights()` already leaves those out, and the clock uses that list.

## Approaches

1. **On Home, under the weather tile (chosen, his pick).** Next and Later narrow to make room. Always one touch away, as on his dashboards. Cost: Later shows one event to a line.
2. **A Lights page of its own.** Home untouched, big buttons. Cost: a tap or swipe before every use, and a fourth page to pass through.
3. **Showing Home Assistant's own dashboard in the kiosk app.** Not built: the clock's page is Nova's, with the hold to talk and the blob, and a second page to switch to would lose both.

## The design

**The brain (display_feed.py).** A new source, the lights, read every 5 seconds from `home.lights()` while a clock is asking, like Jellyfin's players. Each satellite's state gains `"lights"`: the lights whose area is the satellite's room, by name, the first two, each as `{"id", "name", "on", "brightness", "dims", "reachable"}`. The room is the one the brain keeps for the satellite (satellite_rooms.json), so the buttons stay while the satellite is away. With no Home Assistant or no room the list is empty. A failed read keeps the last lights, as the weather does.

**The server (display_server.py).** `POST /display/api/light` with `{"id": "light.x", "on": true|false}` or `{"id": "light.x", "brightness": 1 to 100}`, behind the clock's key like the rest. The id must be one of the lights in that clock's state now, else 404. It calls `HomeAssistant.set_light`, has the feed read the lights again at its next pass (within a second; changed after review, as reading before answering made the tap wait on a whole pass and could time out a switch which worked), and answers `{"on", "brightness"}` as asked, or 502 with Home Assistant's failure, or 409 with no Home Assistant.

**The page.** Two buttons in Home's markup, hidden until the state names lights. With lights, Home has the class `has-lights`: Next is 215 wide, Later 235, and the buttons sit at 520, 250 wide: two at 65 high, or one at the full 150. The look is the mock-up's: the tiles' glass, a round icon (a bulb, or a lamp for a light with "lamp" in its name) that turns amber when on, the name, the state line, and a white fill.

**Touch.** A touch that begins on a light button is the light's: no hold timer, no page turn. Still and under the hold time, it is a tap and switches the light. Moved sideways past the still distance on a light that dims, it is a drag: the fill follows the finger and the brightness where it lifts is sent (1 to 100, the button's width). Anything else is nothing. Offline, or while the blob shows, the buttons do nothing. What a touch on a button was is decided in display-gestures.js, so it is tested in Node like the rest.

**Showing a change.** As with the mic button: what was asked is shown until Nova answers, each request says what it wants (never "the other one"), and only the last answer counts.

**Added 3 December (0.9.8), on his word once it was on the clock.** A light set to a colour shows it: each light in the state carries `"colour"`, `[red, green, blue]` from its hue and saturation at full brightness, or null for one that's off, out of reach or set to a white. The page fills the button with it at half strength, grounds the icon in it and draws the icon a quarter of the way to white. With no colour the styles are cleared and display.css's pale fill and amber stand.

## Hardware

Nothing here is shaped by the hardware beyond the clock's slow chip, which is why the fill is a transform and the lights are polled rather than pushed.

## Testing

- test_display_feed.py: the room's lights only, by name, two at most; none without a room or Home Assistant; a failed read keeps the last; a change makes a new version.
- test_display_server.py: on, off and brightness reach `set_light`; a light outside the room is 404; bad bodies are 400; no Home Assistant is 409; a failure is 502.
- tests/web: the gesture on a button (tap, drag, neither), and the page drawing, tapping, dragging and putting back.
- By hand on the clock: the list added to docs/clock-display.md.

## Release

0.9.7. Decision record 0045. Main is pushed on his word and goes out with his Update Nova press; the clock reloads the page from the brain.
