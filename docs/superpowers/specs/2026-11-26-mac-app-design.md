# Nova on the Mac, as an app

Phase 6 piece 4 of 4. Decision record to be 0040.

## Why

His words, 26 Nov 2026: "just get to work", "I want it like the PC app". The Windows PC has a full Nova (0026 push-to-talk, 0031 media controls, 0034 opening things and commands, the mic and audio mutes, 0035 the orb, 0037 approvals, 0038 the app). The MacBook Pro (M4 Pro, for uni and travel) gets the same, the Mac way. He opted out of further questions, so every how below is my call, listed at the end for him to overturn.

## What it is

The same satellite (`satellite.py`), running on macOS, with a menu-bar app around it, mirroring 0038.

- **Push-to-talk.** A global shortcut of its own (default Ctrl+Option+N, set per computer on the settings page as the PC's is) makes it listen; the same press semantics as Numpad 3 (press again ends, press over a reply talks over it).
- **The orb** on screen while listening and speaking, drawn from `orb_drawing.py`, in a borderless click-through window above everything, on the screen with the menu bar, clear of the Dock.
- **The menu-bar icon** (the orb, tight at small sizes, a template-style monochrome variant if it reads better on a light bar), same menu as 0038: Listen (with its shortcut), Play / Pause, Next, Mute microphone (ticked while muted), a line, Settings, Start at login (ticked while on), Restart Nova, Quit. States: ready, muted (red slash), not connected (grey). No Dock icon, no window.
- **One name, "Nova", wherever macOS shows it**: the menu bar, the microphone-in-use indicator and its prompt, Activity Monitor, Now Playing. Done by running the satellite inside `Nova.app`, a small app bundle (LSUIElement, the orb icon, bundle id `uk.amondsen.nova`) whose executable is a tiny launcher compiled on the Mac at install (`swiftc`, from the Command Line Tools) that runs the venv's Python with the satellite. macOS asks for the microphone once, for Nova.
- **Music on the Mac** with Now Playing (the menu-bar's Now Playing and the media keys): song, artist, cover, play/pause/next/previous, as 0031 on Windows.
- **Opening, closing, searching** (0034's protocol, `computer` actions): the catalogue is the apps in /Applications, /System/Applications and ~/Applications (by bundle name; Steam and Epic games installed as apps are among them); open by bundle id (`open -b`, then brought to the front); close politely (quit via the app itself, never kill); "close this" quits the frontmost app's front window (Cmd+W equivalent via System Events) or, if that can't be done, says so; search and web pages in the default browser.
- **Volume and mute** (sound): macOS output volume and output mute. **Microphone mute** for an hour with the same rules as the PC (a press opens it for the turn; the hour; a hand unmute ends it): macOS has no input mute, so the input volume is set to 0 and put back.
- **Power words** said at the Mac, whole request only, confirmed with the chime (0037's change): sleep, lock (screen lock), screen off (display sleep), shut down and restart (no question, as 0037). Done by the satellite itself (no HASS.Agent on the Mac); "turn my Mac on" can't be done (no Wake-on-LAN over Wi-Fi) and says so.
- **Notes** into ~/Downloads (0032, already macOS-aware via `downloads_folder`).
- **Approvals with Touch ID** (0037): the satellite says `approves` when LocalAuthentication can do biometrics; an `approval` shows the Touch ID prompt with the description; only success approves, only his own Cancel refuses, anything else sends no answer; withdraw cancels the prompt (`LAContext.invalidate`). "Can approve" defaults per 0037's final rules (off once a way exists, switched on with an approval).
- **Away from home.** The Mac reaches the brain over Tailscale wherever it is (`backend.address` is the brain's tailnet name). A satellite whose connection comes from outside the home network (its peer address is a Tailscale address, not the LAN) is away: timers and alarms set at it ring on it, not on the bedroom Pi, and room-wide stop/pause/volume don't reach the house. At home it behaves as the PC does (Bedroom area via its own Nova device, timers on the Pi).

## Non-goals

- Travels with me's location features (0025's parked privacy points): not this piece.
- An installer, the App Store, signing or notarisation: Nova.app is built on the Mac, for this Mac.
- A wake word on the Mac.

## Anti-goals

- A second Python install fighting Apple's, or anything installed without his named job (his Mac rule).
- Reading the Keychain or touching Hammerspoon's setup.
- A press, chime, reply or music waiting on the menu bar, the orb or Touch ID.
- Stealing focus from typing (the orb never takes focus; only an opened app or the Touch ID prompt does).
- Quit leaving anything running or the microphone held.

## Constraints

- Only Apple's Python 3.9 is on the Mac. Nova needs Python 3.11+ (as the PC's 3.13): install python.org's signed 3.13 package (his named job; a system-wide framework in /Library/Frameworks, nothing touched in Apple's). The venv lives in `~/Library/Application Support/Nova/app/venv`.
- New packages (pinned, Mac only, `requirements-mac.txt`): PyObjC's framework wrappers needed (Cocoa, Quartz, LocalAuthentication, MediaPlayer, CoreAudio as needed) plus the PC's audio stack (sounddevice, soundfile, numpy...). sounddevice's macOS wheel bundles PortAudio.
- `swiftc` needs the Command Line Tools (check; if missing, his named job `xcode-select --install`, or fall back to a shell-script executable and accept macOS naming the process "Python").
- Permissions macOS asks once: Microphone (for Nova), Accessibility or Automation only if needed for "close this"/lock (asked when first used; the design avoids them where it can: lock via `pmset displaysleepnow` with "require password immediately", or `CGSession -suspend`).
- Deploy: `scripts/deploy_mac.sh` from CT 109 over `ssh mac`, as deploy_pc.sh (the brain's commit only), a LaunchAgent `uk.amondsen.nova` at login (KeepAlive like the PC's launcher, with Quit's exit code honoured), Start at login as Nova's own mark. The Mac is often asleep: the deploy says so and stops.
- Tests run on the Pi (Linux): every macOS call behind replaceable functions, as the Windows modules are.

## Approaches considered

1. **The satellite with PyObjC inside Nova.app (chosen).** One codebase with the PC; the menu bar, orb, shortcut, Touch ID and Now Playing through Apple's own frameworks from Python; the app bundle makes macOS name it Nova and ask for the mic once.
2. **Hammerspoon as the shell** (its menubar, hotkey and canvas for the orb) talking to a headless satellite: no PyObjC, but two languages and processes, no Touch ID API, the mic attributed to Python, and it ties Nova to his Hammerspoon setup (which he edits for other things).
3. **A native Swift app** wrapping the satellite: best fit for macOS, but a second codebase to keep in step forever.

## Order of work

0. A throwaway test on the Mac (his named job, once Python is installed): Nova.app with a compiled launcher running the venv's Python: menu-bar icon, the shortcut, an orb window, the mic prompt naming Nova, a Touch ID prompt, Now Playing showing a song. Proves the route before the build relies on it.
1. Shared pieces made Mac-aware (machine "mac", names "computer"/"shortcut" already generic).
2. Mac modules mirroring the Windows ones: `mac_app.py` (menu bar), `mac_orb.py`, `mac_hotkey.py`, `mac_media.py`, `mac_apps.py`, `mac_windows.py` (close), `mac_volume.py`, `mac_power.py`, `mac_auth.py` (Touch ID).
3. Brain: power words at a Mac go to the satellite (not HASS.Agent); away detection and ring-on-itself; "Can approve" for mac.
4. Install and deploy scripts, Nova.app, the LaunchAgent.
5. Decision 0040, checklist, hand checks.

## My calls (his to overturn)

- Approach 1 (PyObjC inside a built Nova.app).
- Default shortcut Ctrl+Option+N.
- python.org's Python 3.13 package as the Mac's Python for Nova.
- Away from home = connected over Tailscale; then timers ring on the Mac.
- Mic mute by input volume 0 (macOS has none other).
- Power words done by the Mac itself; "turn my Mac on" isn't possible.
- "Close this" quits the frontmost window politely, needing macOS's Automation permission the first time.
