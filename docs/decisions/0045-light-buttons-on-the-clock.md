# 0045: Light buttons on the clock

1 December 2026 · Status: In use · Asked for by the user in chat (the bedroom's light buttons on the clock, like the ones on his Home Assistant dashboards) · Builds on 0013 · Release 0.9.7

**Context.** The clock beside a satellite shows the time, the weather, the calendar and what's playing (0013), and takes a hold to talk, a tap on the microphone and the volume buttons. It couldn't work the room's lights, so at the bedside that meant the phone or asking out loud. His Home Assistant dashboards each have a slider button for each bedroom light: a tap switches it, a drag along it sets how bright.

**What he decided.** Shown two mock-ups at the clock's size, the buttons on Home under the weather tile or on a page of their own, he picked Home. The rest is the builder's choice.

**Decision.**

1. **A button for each light in the clock's room, two at most, on Home.** The room is the one Home Assistant has the clock's satellite in, as the brain keeps it, so the buttons stay while the satellite is away. The lights are that room's in Home Assistant, by name, bar any Nova never works. With lights, Next and Later narrow and the buttons sit under the weather tile; a room's only light has the height of both. With none, or no Home Assistant, Home is as it was.
2. **A tap switches, a drag dims.** A still touch shorter than a hold switches the light. A drag along a light which dims sets it to where the finger lifts, 1 to 100 percent across the button, the fill following the finger; once the fill is following, the touch is a drag wherever it ends. Each button says "On · 60%", "On" for a light which only switches, "Off", or "Unavailable" for one Home Assistant can't reach, which can't be pressed.
3. **A touch which begins on a button is the light's.** It never turns the page and never makes Nova listen, however long it lasts. While Nova's blob covers the page a touch is the page's, as before.
4. **Shown at once, put back if it fails.** The button changes under the finger and goes back to what Nova has if Nova or Home Assistant turns the change down or can't be reached. Each ask says what it wants, never "the other way"; a button's asks are sent one at a time, so two taps reach Home Assistant in the order they were made, and one overtaken while it waited is never sent. A touch works the light the finger went down on: if a new state has put another light on that button meanwhile, it does nothing.
5. **A clock's key works its own room's lights and nothing else.** `POST /display/api/light` takes `{"id", "on"}` or `{"id", "brightness"}` and only for a light in that clock's state now; anything else is not found. Nothing else in Home Assistant can be reached with a clock's key.
6. **Read every five seconds.** The brain reads the lights from Home Assistant every 5 seconds while a clock is asking, and again within a second of a clock changing one, so a light changed by voice, the phone or the wall shows within about five seconds. A read which fails keeps the last lights, so Home's tiles don't jump. Five seconds after a clock's change, what's read is sent to every clock whether or not it differs, so a button showing a switch Home Assistant took but the light didn't make is put right within about six seconds - and no sooner, so a light slow to report isn't shown flicking back. A light on at Home Assistant's very lowest setting is shown at 1%, never 0%.

7. **A light set to a colour shows it** (asked for on 3 December, once the buttons were on his clock: "the lamp is pink so the button kind of shows pink ... not just the normal light colour"; release 0.9.8). The fill and the icon take the colour Home Assistant has the light set to, at full brightness, as the fill's width already says how bright. A light set to a white, or one which gives no colour, keeps the pale fill and the amber icon. The colour is worked out from the hue and saturation Nova already reads, so only a light in Home Assistant's hue and saturation mode shows one.

**Not part of this.** Setting a colour or a warmth from the clock. More than two lights, or choosing which. Scenes and scripts. Any change to the other pages.

**Must not happen.** A touch on a button turning the page or starting a recording. A clock's key switching anything but a light in its room. Home's tiles moving about while Home Assistant blips. A light's or a room's name in the code.

**Hardware.** The clock's chip is slow, so the fill is a transform, never a width, and the lights are asked for every five seconds rather than pushed as they change.

**Since** (22 December 2026, before 1.0.0). A clock reloads its own page after an update, about a minute after Nova is back and only while nothing is under way on it, so new buttons no longer wait for someone to refresh it. The update which brings that still needs one refresh by hand, and a kiosk app set to keep nothing never reloads by itself. [The clock's page](../clock-display.md) has the settings.
