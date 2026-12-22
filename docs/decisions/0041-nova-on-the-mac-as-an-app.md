# 0041: Nova on the Mac as an app

26 November 2026 · Status: In use (changed by [0043](0043-the-mac-updates-itself.md), [0046](0046-music-in-feishin.md)) · Asked for by the user in chat ("I want it like the PC app"), with every how left to the designer

**Context.** The PC has the whole of Nova: push-to-talk (0026), its media controls (0031), opening things and commands (0034), the microphone's mute, the orb (0035), approvals (0037) and the app around it all (0038). 0038 left the Mac's menu-bar app as the last piece, to be made to the same shape. The MacBook is for uni and travel, so unlike the PC it is often away from home, asleep in a bag and woken somewhere else. Before this, Nova didn't run on it at all, and the only Python on it was Apple's 3.9, too old for Nova.

**What he decided.** On 26 November: "just get to work" and "I want it like the PC app". He opted out of further questions, so everything below, the menu's look aside (0038's, with "Start at login" for "Start with Windows"), was the designer's call, listed in the spec's "My calls" for him to overturn.

**What was decided, and why.**

- **The satellite with PyObjC inside a built `Nova.app` (approach 1 of the spec).** One codebase with the PC: the menu-bar icon, the orb, the shortcut, Touch ID and Now Playing are made through Apple's own frameworks from Python, each in a module of its own (`mac_app.py`, `mac_orb.py`, `mac_hotkey.py`, `mac_media.py`, `mac_apps.py`, `mac_windows.py`, `mac_volume.py`, `mac_power.py`, `mac_auth.py`, with `mac_main.py` for the main thread). The others, and why not:
  - *Hammerspoon as the shell* (its menu bar, hotkey and canvas, talking to a headless satellite): no PyObjC, but two languages and two processes, no Touch ID, the microphone put down to Python, and Nova tied to his own Hammerspoon setup, which he edits for other things.
  - *A native Swift app wrapped round the satellite*: the best fit for macOS, but a second codebase to keep in step for ever.
- **`Nova.app` runs Python inside itself, so macOS names it Nova.** Its executable is a small Swift launcher (`scripts/mac/nova_launcher.swift`), compiled on the Mac at install with `swiftc -O -swift-version 5` from the Command Line Tools. It reads the venv's `pyvenv.cfg`, loads the framework's `Python` library and calls `Py_BytesMain`, with `PYTHONEXECUTABLE` set to the venv's `python3`, which is all `python3` does. Task 0, a throwaway test on the Mac on 27 and 28 November (macOS 27.0.1, Apple silicon), proved this route through launchd: both processes were named after the app, `sys.prefix` was the venv's, and no fallback was needed. The bundle is `LSUIElement` (no Dock icon, no window), with a bundle id of its own (the id in use is below, under "Since") and the orb's icon, and is signed ad hoc. If Python can't be loaded the launcher says why on one line and runs the venv's `python3` instead, so macOS says Python but Nova runs; without the Command Line Tools at all, a first install makes a shell-script `Nova` the same way.
- **python.org's Python 3.13 is the Mac's.** It installs as a framework in `/Library/Frameworks` and leaves Apple's own Python alone. He installed 3.13.17 (3.13.18 is source only), signed by the PSF and notarised. The venv is in `~/Library/Application Support/Nova/app/venv`, with the packages pinned in `requirements-mac.txt`: the PC's audio stack at the PC's versions, and PyObjC 13.0's framework wrappers.
- **The satellite runs beside AppKit's main loop, on a thread of its own.** On a Mac, AppKit must own the main thread, so `mac_main.run` gives it to AppKit and runs the satellite on a worker thread. Every call into AppKit goes through `on_main`, which waits only so long (a second for an orb frame, up to 5 s for the rest) and drops work not yet begun once it has given up, so a menu held open or a Touch ID prompt never hangs a press, the chime, a reply or music. SIGTERM, a logout and the menu's Quit all end the satellite through its own clean-up; a logout is answered once the satellite has stopped, so it isn't held up. macOS ending the app (a logout, a restart, Activity Monitor's Quit) exits with Quit's code, 10, so the launcher ends rather than starting it again; a SIGTERM to the satellite alone exits 0 and the launcher starts it again, as ending `Nova.exe` does on the PC.
- **The menu bar.** The orb as the icon, in its three states (ready, microphone muted with a red slash, not connected in grey) with hover texts "Nova", "Nova: microphone muted" and "Nova: not connected", drawn by `scripts/make_icons.py --mac` and committed in `scripts/mac/icons`. A click, left or right, opens 0038's menu, worked out by the same `app_menu.py`, with Listen's shortcut drawn by macOS in its own symbols (⌃⌥N). The icon is in colour rather than a template image, as on Windows; he can say if he'd rather it tinted with the menu bar.
- **The shortcut is Ctrl+Option+N** ("alt" is Option, "win" is Command), registered with Carbon's `RegisterEventHotKey`, which Task 0 found asks for no permission. One another app has registered through the same API is refused, as on the PC: the page says it is in use and the menu shows none. A shortcut macOS itself holds (Spotlight's Cmd+Space, say) may be accepted, as `RegisterEventHotKey` doesn't see the system's own, but macOS keeps it: choose another. Reading macOS's own shortcuts (`CopySymbolicHotKeys`) to refuse those too is v1 polish. F21 to F24 can't be the Mac's, as its keyboard has none, so one of them is taken the same way.
- **The orb** is a borderless, click-through window above other windows (the status level), on every Space and over full-screen apps, on the screen with the menu bar, and can never become key or main, so it never takes focus.
- **Now Playing and the media keys** (MediaPlayer's `MPNowPlayingInfoCenter` and remote commands) show the song, artist and cover and send play, pause, next and previous, as 0031 does on Windows. Task 0 saw it shown and the keys arrive.
- **Opening, closing and hiding.** The catalogue is the apps in `/Applications`, `/System/Applications` and `~/Applications`, named by their `.app`, built once per start as on the PC. An app is opened by bundle id (`open -b`) and brought to the front; closed politely (`terminate`, so it can ask about unsaved work, never killed); hidden with macOS's own hide. Hidden and minimised apps count as open, as minimised windows do on the PC, so "close Safari" after "hide Safari" works. Finder is left out, as Explorer is on the PC.
- **"Close this" needs Accessibility.** Closing the front window means pressing its close button through the Accessibility API, which macOS asks him to allow the first time. Until he has, Nova says "Nova needs Accessibility, in System Settings, to close a window." rather than "Done." or nothing.
- **Volume, and the microphone's mute by input volume 0.** macOS has no input mute, so "mute the mic" sets the input volume to 0 for the hour (`computer.mic_mute_minutes`) and puts the level back after; the level from before is kept on disk, so a Quit, a Restart or a deploy during the mute can't lose it. A press opens it for one turn, and unmuting by hand ends the hour, with PC rules.
- **Power words said at the Mac are done by the satellite itself**, as there is no HASS.Agent on the Mac: sleep (`pmset sleepnow`), screen off (`pmset displaysleepnow`), lock (`SACLockScreenImmediate`, proved by Task 0, with display sleep as its fallback), shut down and restart (through System Events). Shut down and restart first check, with a harmless Apple Event, that macOS lets Nova tell System Events; if it doesn't, Nova says where to allow it (System Settings, Privacy and Security, Automation) before any chime, rather than "Done." and nothing (ruling M4). "Turn on my Mac" says it can't be done: a Mac can't be woken over Wi-Fi. "The computer" means the computer it is said at (ruling M5): at the Mac, "shut down the computer" or "lock my computer" is the Mac's, as "the Mac" is, while "the PC" is always the Windows PC, from anywhere. At the PC "the computer" is still the PC, and at the Pi or the phone it is the PC as before. "Is the computer on?" stays the PC's, as the Mac answers no such question.
- **Approvals with Touch ID** (0037): LocalAuthentication's biometrics policy only, so the login password is never offered and the Keychain never read. Only a match approves, only his own Cancel refuses, anything else sends no answer, and a withdrawn approval closes the prompt. A Mac with no fingers enrolled, or started with its lid shut on a desk, doesn't offer approvals; one whose lid is shut later sends no answer, and the approval is answered elsewhere.
- **Notes** go into `~/Downloads`, as 0032 already did on a Mac.
- **The Mac tells the brain whether it is at home.** Every connection reaches the brain through Tailscale, so the brain sees 127.0.0.1 or a tailnet address whether the Mac is in the house or a café, and can't tell from that. So the satellite looks for itself: every 30 seconds, at once on each new connection, and whenever the home network it was sent changes, it asks its own routing table which address it would use to reach the home network, and sends `at_home` when the answer changes. The brain sends the home network with the app's state (`computer.home_network` on the settings page, blank for the brain's own directly connected networks). Away, a timer or alarm set at the Mac rings on the Mac, and the room's stop, pause and volume at the Pi don't reach it; at home it is the bedroom's, as the PC is, and its timers ring on the Pi.
- **Two LaunchAgents, as the PC's two tasks.** One, named after the bundle id in use, starts the launcher at login (`--logon`) and keeps it alive unless it ended cleanly; `<id>.start` has no trigger and is what a deploy starts. The launcher (`scripts/mac/launcher.py`) is the PC's for the Mac: one at a time by a lock, exit 10 for Quit and 11 for Restart, "Start at login" as Nova's own mark (`data/no_logon_start`), and opening `Nova.app` while Nova runs opens the settings page instead of a second Nova.
- **The echo canceller's library from conda-forge,** as on the PC: `speexdsp` for macOS on Apple silicon, checked against its pinned hash and unpacked into `data/lib`.
- **`Nova.app` is rebuilt only when its sources change** (the Swift launcher, `Info.plist` or the icons), by a mark in the venv, because macOS ties the microphone, Accessibility and Automation grants to the app's ad-hoc signature, and every rebuild asks for them again.
- **The deploy** is `scripts/deploy_mac.sh` from CT 109, as `deploy_pc.sh`: the brain's commit only, over `ssh mac`. It stops Nova first, installs (`scripts/mac/install.sh`) and starts it again only if it was running or this is the first install. A Mac which is asleep or off Tailscale is said and nothing is sent. `scripts/mac/check_app.sh` shows how it stands and only looks.

**What it costs.**

- About ten Mac-only modules and the Swift launcher, all tested on Linux against stand-ins only; every call into Apple's frameworks needs the Mac to be proven, which is what checks 164 onwards are for.
- `Nova.app` is compiled on the Mac, so the first build is in the first deploy. If it fails, macOS says Python, not Nova, until it is fixed.
- Each rebuild of `Nova.app` (a change to the launcher, its plist or the icons) asks again for the microphone, Accessibility and Automation.
- One more satellite thread looking at the routing table every 30 seconds, and a new message, `at_home`.
- A new setting, `computer.home_network`, for when the brain's own networks aren't the house's.

**Not done** (the spec's non-goals). Travels with me's location features (0025's parked privacy points); an installer, the App Store, signing with a developer identity or notarisation (`Nova.app` is built on the Mac, for this Mac); a wake word on the Mac.

**Anti-goals** (a failure even if it works). A second Python fighting Apple's, or anything installed without his named job; reading the Keychain or touching Hammerspoon's setup; a press, the chime, a reply or music waiting on the menu bar, the orb, Touch ID or the main thread; the orb or the menu taking focus from typing (only an opened app or the Touch ID prompt does); Quit leaving a Nova process running or the microphone held; "Done." for something the Mac refused.

**Things to know.**

- A network elsewhere on the very range of his home's (a café or hotel on the same private range, say) counts as home, so a timer set there would ring on the Pi.
- A rebuilt `Nova.app` asks for the microphone again (and Accessibility and Automation when next needed). Task 0's first microphone prompt waited about four and a half minutes for an answer, and Nova couldn't hear until then.
- F21 to F24 can't be the Mac's shortcut, as a Mac keyboard has none: the page takes one, then says it is in use on that computer, and the menu shows no shortcut.
- The Mac isn't updated by "Update Nova" yet. Its hello takes no update until it has an installer, so the page shows it as "Updated by its own deploy", and `bash scripts/deploy_mac.sh` is how it is updated.
- Task 0 found the orb drawing at about 17 frames a second on the Mac's Retina screen, not the 30 it draws on the PC. It is to be measured after the deploy (the painter against `on_main`'s trip to the main thread) and fixed then.
- The Mac's Python is python.org's 3.13.17. A newer 3.13 needs his named job to install, and `install.sh` refuses to run without a 3.13 framework.
- The first shut down or restart puts up macOS's Automation prompt. Nova's check gives up after 3 seconds while it is up, so he hears where to allow it, allows it, and says it again.
- After the first deploy the logon agent is loaded only from the next login, so `check_app.sh` shows it "not loaded" until he logs out and in.
- "Start at login" off leaves the logon agent in place, starting nothing, as on the PC.
- The first deploy brings macOS's "Background item added" notice for Nova, and Nova appears in System Settings, General, Login Items, under "Allow in the background". That switch must stay on: off, launchd starts neither LaunchAgent, so Nova doesn't start at login and a deploy falls back to opening `Nova.app`.
- A shortcut macOS itself holds may be accepted, though macOS keeps it (see the shortcut above).

**How it went live.** The brain first, which gave the Mac its password, then the Mac by the deploy script of the time, which compiled the launcher there; it was in use there by 1 December 2026.

**Since** (22 December 2026, before 1.0.0). A new install's bundle id is `io.github.namondsenn.nova`. An update never changes the id a Mac has, as macOS keeps the microphone, Accessibility and Automation under it: the code reads whichever id the installed Nova.app gives, and only the installer moves a Mac to the new one, with someone there to say yes and to allow the three again. The Mac is installed by `bash scripts/mac/setup.sh`, run on the Mac itself, and removed by `scripts/mac/uninstall.sh`; "an installer" under "Not done" is that much done, and the rest there still isn't. It updates itself with the others ([0043](0043-the-mac-updates-itself.md)). [The Mac's page](../install/mac.md) is the one to install from.

## Hand checks

The checks this was built against, each with what is on record of it. What every release repeats is in the [release checklist](../release-checklist.md), under the name given here.

- The first deploy to the Mac: passed by 1 December 2026; run once at the build, and the installer has replaced it.
- macOS's background items notice, and Nova on under Login Items: passed by 1 December 2026.
- The Mac's shortcut in its own key names on the page: passed by 1 December 2026. Its line on the Updates row has been untrue since decision 0043.
- The icon and its three states: passed by 1 December 2026.
- The menu: passed by 1 December 2026. Kept in the release checklist as C1.
- Listen from the menu: passed by 1 December 2026.
- Control+Option+N with TextEdit in front, and no permission asked: passed by 1 December 2026. Kept in the release checklist as C2.
- A changed shortcut, and one already taken: passed by 1 December 2026.
- The orb over a full-screen app: passed by 1 December 2026.
- The microphone asked for Nova, and Nova named where macOS lists it: passed by 1 December 2026.
- Music on the Mac, in Now Playing and on its media keys: passed by 1 December 2026.
- Opening, searching and closing an app at the Mac: passed by 1 December 2026. Kept in the release checklist as C3.
- "Hide this", and "close this" asking for Accessibility first: passed by 1 December 2026.
- Volume and mute at the Mac: passed by 1 December 2026. Kept in the release checklist as C4.
- "Mute the mic", a press during the muted time, and a mute kept through Restart Nova: passed by 1 December 2026. Kept in the release checklist as C5.
- Locking the Mac and turning its screen off chime and act, and "the computer" means the one it is said at: passed by 1 December 2026.
- "Turn on my Mac" at the Pi says it can't: passed by 1 December 2026.
- Shutting down and restarting the Mac: proved by `test_power_at_the_mac_chimes_then_asks_it` in `tests/test_computers.py`, `test_each_kind_runs_its_command` in `tests/test_mac_power.py` and the tests beside them; never said as a check.
- An approval with Touch ID, a cancel, and the phone answering instead: passed by 1 December 2026. Kept in the release checklist as A2.
- A note at the Mac is saved to its Downloads: passed by 1 December 2026. Kept in the release checklist as C6.
- The home network set so the Mac at home is never taken for away: passed by 1 December 2026.
- Away from home, a timer set at the Mac rings on the Mac: passed by 1 December 2026.
- Home again, it rings on the Pi as the PC's do: passed by 1 December 2026.
- Start at login off and on, across a log out: passed by 1 December 2026. Kept in the release checklist as C8.
- Quit, and opening Nova again from Spotlight: failed in part on 30 November 2026, mended, and passed by 1 December 2026. Kept in the release checklist as C7.
- Opening Nova from Spotlight while it runs opens the settings page: passed by 1 December 2026.
- Restart Nova on this computer: passed by 1 December 2026.
- A deploy while Nova runs and after Quit: passed by 1 December 2026; the installer has replaced the deploy.
- A deploy while the Mac sleeps: left out on purpose.
