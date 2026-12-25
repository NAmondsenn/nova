# 0034: Opening things and commands at the computer

20 November 2026 · Status: In use (changed by [0037](0037-approval-for-big-actions.md)) · Asked for by the user in chat, widened in his second message

**Context.** The PC is a push-to-talk satellite (0026), but there was nothing to say at a desk that the PC itself did: opening a game, a page, closing a program, putting the PC to sleep, volume. He wanted to drive it by voice the way he drives the house, and asked for it from the Pi too ("open Fortnite on my PC").

**What he decided.**

1. **The PC satellite opens things itself** (approach 1). HASS.Agent stays for power.
2. **Opening** apps, games and web pages by voice, at the PC and, with the PC named, from the Pi. **Closing** by "close X" and "close this". **Searching:** "search Google for X" opens a new tab in the default browser (his is Firefox) with the window brought to the front.
3. **Power words at the PC** ("go to sleep", "lock", "turn the screen off", "shut down", "restart") act on the PC spoken to, only as the whole request, never from a word inside a sentence. Shut down and restart act at once, with the chime, like the rest (decided 20 Nov; see the note at the end).
4. **Volume and mute** work for any device he names and, with none named, for the device spoken to only. At the PC that is Windows' own volume, at the Pi the Pi's own Nova volume. Stop and pause stay room-wide. This replaces 0026's "volume acts on every satellite in the room".

**What was built.**

- **The list.** The PC builds a list of what it can open (Start menu, Epic Games manifests, Steam libraries; Uninstall entries dropped, duplicates keep one) at start and every 10 minutes, and sends it up when it changes, names and ids only. The launch target never leaves the PC, and the id is looked up again there. A second list, of programs with a visible window, is sent when it changes and dropped on disconnect.
- **`open_url`** takes only `https://`, no user:password part, at most 2,000 characters. Searches are one the brain builds, on a search site set on the settings page (Google by default; DuckDuckGo and Bing).
- **Close** posts `WM_CLOSE` and never terminates a process, never Nova itself, Explorer, the desktop or the taskbar. (Since 24 December 2026 a folder's window counts as File Explorer's, and closes: the rest of Explorer is still never touched.) Whatever Nova opens is brought to the front.
- **Volume on the PC** is Windows' master volume through Core Audio on the satellite (the step comes from the brain; changing the level unmutes; the level is clamped 0 to 100).
- **Settings page**, per satellite that opens things: an "Opens apps and pages" switch (on by default, live), "Found N apps and games.", "Also called" names for apps, the search site, and the PC's HASS.Agent entity when there is more than one PC.
- **Claude's tools** `open_on_computer`, `open_web_page`, `search_on_computer`, `close_on_computer`, and `set_volume` with `where` and `mute`, offered once a satellite that opens things has been seen since the brain started. Claude never sees a launch target.

**My calls (his to overturn).** From the spec:

- "Start X" is an opening word only when X is an item on the list, by its whole name (see the final rulings). "Play X" stays music.
- At the Pi, "open X" with no device named uses the only satellite that opens things, and says where.
- Close acts on every window of that program; Steam and Discord minimise to the tray, as their X does.
- The list refreshes every 10 minutes and at start; there is no refresh button.
- "Close X" for something not open falls through unless the PC was named.
- The last list is kept after the PC disconnects (not saved to disk), so "open Fortnite" at the Pi with the PC asleep says "Your PC's off." rather than going to Claude.
- Volume follows his rule for Claude's wordings and "turn the music up" as well as the short ones; the alarm volume stays Nova's; "volume up" at the Pi now changes only the Pi's music, not the PC's Nova music in the same room.
- "Mute" at the Pi mutes its music only, never alarms, timers or Nova's voice; while something rings, "mute" still stops it.
- "Close this" from the Pi works only with the PC named.
- The search site is a setting; the browser is Windows' default.
- The settings switch covers opening, closing and searching, not power or volume.
- Windows volume goes through the satellite, not HASS.Agent (see the reading below).

From the build (rulings while it was made):

- `safe_url` and `search_url` live in `voice_assistant/computers.py` with only standard-library imports at module level, so the satellite, which has no brain dependencies, can use them. The satellite re-checks every address itself.
- The executor knows whether the request came from a PC (`at_pc`), so a power word at a PC waits until the reply has been heard before the button is pressed.
- Tests which asserted room-wide volume were changed to the new rule; the pause and stop ones were not.
- A device he names is checked before the one spoken at: "open Steam on the Mac", said at the PC, goes to the Mac.
- A named PC or Mac which is not connected gets "Your PC's off." or "Nova isn't running on ...", not "can't open things", which would mislead after a brain restart with the PC asleep.
- Refusals say "I can't find X on <its spoken name>." using 0032's names, so nothing is hard-coded to a person.
- With no device named, the local open and close rules count only an exact or "Also called" match, plus a single every-word fit when spoken at a computer. A partial or ambiguous request falls through to Assist or Claude, whose tools still ask "Which one". Why: "open the windows", "start the music" and "open the garage" must keep their meaning. The cost is that some partial names go through Claude, which is slower.
- Search words are in the transcript line "Handled locally" as he said them (the existing transcript design, off with transcripts); the spec's host-only rule covers addresses Nova builds.
- Ruling D, bringing things to the front. The throwaway foreground test on the PC (the plan's Task 0) was not run, as there was no named job for it. The satellite was built on the likely answer: `AllowSetForegroundWindow(ASFW_ANY)` before the launch, then the new (or the browser's) window restored with `SW_RESTORE` and raised with `SetForegroundWindow`, joining the input of the thread in front with `AttachThreadInput` for a moment if Windows refuses. Check 48 is the first real test of it. The cost if it's wrong: things open but only flash in the taskbar until it's changed.

From the final review (rulings for the last fixes):

- **Close by the name in the list.** A game's window is often named nothing like the game ("FortniteClient-Win64-Shipping"), so "close Fortnite" found nothing. The satellite now lists a window under its name in the list of things to open when its exe lies in that Epic or Steam game's install folder; the folders stay on the PC and are never sent. Its own name still closes it too. The cost: a few path checks per window, every 3 seconds.
- **Search at the Pi.** A plain "search for X" at a satellite which doesn't open things (the Pi) goes to Claude's own web search and is answered aloud, as before. It opens the browser on the PC only with the PC named ("search for X on the PC") or with Google said ("search Google for X", "google X", "look up X on Google"). At the PC, every form opens the browser. "Search for it" (or "that", "this") always goes to Claude, which knows what it was. The cost: "search for X" at the Pi no longer opens the PC.
- **A named device's volume.** "Volume down on the Pi", said elsewhere, changes the Pi's music if its music is playing now, else its Nova voice. Before, it went by whether the music had been paused for him to speak, which is only true of the satellite he spoke to. The cost: none expected.
- **"Start" needs the whole name.** With no device named, the single app with every word said counts only after "open", "launch" or "load up", never "start", so "start the music" at the PC keeps its meaning (check 58). "Start" opens an app by its whole name or his own name for it. The cost: "start rocket" goes to Claude rather than opening Rocket League.

Smaller fixes from the same review: matching a request against a computer's list never asks Home Assistant (only the reply "Your PC's off." does), so an asleep PC's apps still match from the Pi; a named computer that has just connected says "I'm still finding the apps on ..."; a bare power word at one of several PCs acts on the HASS.Agent PC chosen for it; "quit it" and "exit that" never close the window in front (only "close this" does), and "restart it" isn't a power word; a removed satellite's apps are forgotten; a Start menu shortcut whose AppID is a `steam://` or Epic link is launched as that link; the PC keeps its switch and "Also called" box on the settings page after a brain restart.

**Things to know.**

- A satellite given a room-like name ("Bedroom") would take "set the bedroom to 30" as a volume for it.
- Windows mute at the PC silences Nova's own PC sounds too; alarms ring on the Pi (0026), so they are still heard.

**The reason for Windows volume going through the satellite, corrected by check 62.** On 20 November 2026 check 62 read HASS.Agent's `media_player.windows_pc` with the PC on: `volume_level` 0.46, not muted, while Windows was at 47 percent. So HASS.Agent's reading is right now; the 0.0 of 19 November was most likely taken while the PC was asleep or waking. (An earlier read at 01:53 that day, with the PC off, showed `unavailable` and settled nothing.) The satellite path is kept because it works, reads and sets in one step, and does not depend on HASS.Agent or MQTT being up.

**His ruling of 20 November: a press unmutes Windows.** When Windows is muted and he presses Numpad 3, Nova unmutes it first (the level stays as it is), before the press sound, so he hears the sound and the reply. A press which ends a recording or talks over a reply does not touch the volume. Saying "unmute the sound" to Nova works too.

**Mute means the microphone, 20 Nov.** Changed after this record: plain "mute", "mute the mic" and "stop listening" now turn Nova's listening off (at the PC, the room's always-on Pi's), and the sound mute above needs the word ("mute the sound", "turn the audio off"). Nova confirms with a sound (mic_off.wav, mic_on.wav), not words; refusals still speak. This replaces "mute" in point 4, the call that "mute" at the Pi mutes its music, and the microphone in the anti-goals.

**The PC's own microphone, 20 Nov (his rulings, later the same day).** At the PC, "mute the mic" (and "unmute mic", "turn the mic off") is the PC's own microphone in Windows, for everything, confirmed by mic_off.wav or mic_on.wav; "mute the audio" stays Windows' sound; a plain "mute" or "unmute" asks "The mic or the audio?" and takes the next thing said as the answer, anything else being a fresh request. "Stop listening" and a device named are unchanged, and at the Pi plain "mute" is still the Pi's. A mute by Nova lasts `computer.mic_mute_minutes` (an hour by default, on the settings page), timed on the PC so a restart keeps it, then the PC turns it back on with mic_on.wav, unless he already had. A press while it's muted opens it for that turn only, so the answer to a question is heard too, and mutes it again when the turn ends (or the brain is lost), the hour carrying on. Hand check: the hour still ends on time after the PC has slept through it (the satellite looks at the clock every 30 seconds). This replaces "the microphone ... stays the Pi's switch" in the anti-goals for the PC's own microphone.

**Muting the sound sounds like the mic, 20 Nov (his ruling, later still).** "Mute the sound/audio" and its unmute, the "audio" answer and Claude's set_volume mute play mic_off.wav or mic_on.wav, not "Muted."/"Unmuted."; failures speak. At the PC the satellite plays mic_off.wav itself and waits for it (at most 1.5 s) before Windows mutes, as Windows' mute would silence it; the brain then adds nothing. An unmute plays mic_on.wav after Windows is unmuted. "Unmute everything/all/both" (also an answer to plain "unmute") unmutes the PC's microphone and sound together with one mic_on.wav; if one half fails, the words say which.

**Anti-goals** (a failure even if it works). A spoken word becoming a shell command or a path; opening anything named Uninstall; "mute" silencing an alarm or timer, or the microphone (that stays the Pi's switch); force-killing, losing unsaved work, or closing Nova, Explorer or the desktop; "go to sleep", "restart" or "shut down" acting from inside a longer sentence ("I'm going to sleep after this match", "restart the song") or at the Pi without naming the PC; shutting down or restarting on the strength of a word inside a longer sentence (they used to need a question and a yes; see the note at the end). Not built: running commands, opening documents or folders, typing and clicking, waking a sleeping PC, the Mac.

**How it went live.** On 20 November 2026, on the brain, then the Pi, then the PC.

**Power commands act at once, 20 Nov (his ruling, [0037](0037-approval-for-big-actions.md)).** "Shut down" and "restart" no longer ask "Shut down the PC?": they press the button straight away, and every PC power command confirms a success with the chime instead of words. Sleep, screen off and lock play the chime and then press. Failures still speak. A press which fails after the chime is only logged, not spoken. They are not big actions: no approval is asked. Hand checks 53 and 54 above are superseded by 0037's (76 to 85).

## Hand checks

The checks this was built against, each with what is on record of it. What every release repeats is in the [release checklist](../release-checklist.md), under the name given here.

- The PC's row has its "Opens apps and pages" switch and how many apps it found, the search site, and "Also called" names for apps: partly run: the count was seen on 20 November 2026; the rest are not on record.
- Opening a game, a Steam game and a Store app by name at the PC, in front: passed 20 November 2026. Kept in the release checklist as C3.
- Opening an app on the PC from the Pi, and with the PC asleep: passed 20 November 2026; the asleep half is not on record.
- Opening a website, and an app for a site where the PC has one: passed 20 November 2026; the app half is not on record.
- Searching the web, another search site chosen on the page, and only the site's name in the log: partly run: searching passed 20 November 2026; the rest are not on record.
- Closing an app by name and "close this", tray apps to the tray, and a game: passed 20 November 2026. Its line that Notepad asks to save was untrue: Windows 11's Notepad asks nothing. Kept in the release checklist as C3.
- "Restart" or "shut down" inside a longer request never reaches the PC: proved by `test_power_words_only_whole` in `tests/test_intents.py`; never said as a check.
- Volume at the PC and on a named satellite: passed 20 November 2026. Kept in the release checklist as C4.
- "Mute" and "unmute" at the PC and the Pi: passed 20 November 2026 as then built, and changed the same day: a plain "mute" at a computer now asks "The microphone or the sound?". Kept in the release checklist as C5.
- Volume at the PC leaves the Pi's music in the same room alone: not on record.
- What mustn't open anything still does what it did, and an app that isn't installed is said so: not on record.
- Claude's own wording opens things the patterns miss, and asks which of two: not on record.
- "Opens apps and pages" switched off, with no restart: never run.
- No traceback from the volume calls, and the volume still works after a sleep: never run.
- Home Assistant's reading of Windows' volume: run once on 20 November 2026; it read the real level, which corrected this record. It can't be run again to any purpose.
- "Hide" an app, and "hide this", which minimise without closing anything: not on record. Kept in the release checklist as C3.
