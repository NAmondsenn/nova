# The PC

A Windows PC can be a satellite too, in the same room as a Pi: it listens only when a key is pressed (Numpad 3, from the user's AutoHotkey script, or Nova's own shortcut, Ctrl+Alt+N until it is changed on the settings page), plays replies and music on its own speakers, and hands the timers and alarms set at it to the Pi, which is always on. It has no wake word, so it needs no model, and its microphone and speaker are open only while it's in use. See [docs/decisions/0026](../decisions/0026-the-pc-as-a-push-to-talk-satellite.md).

It's installed from a machine which can `ssh pc` to the PC and `ssh nova` to the brain (CT 109, here), with this repository checked out:

1. On the brain, `add-satellite pc` gives its password. Put it on the PC in `%LOCALAPPDATA%\nova\config\.env` as `NOVA_BACKEND_TOKEN=<the password>`; the install never writes that file.
2. `bash scripts/deploy_pc.sh` sends the commit the brain is running (never anything newer) and installs it: the code, a Python environment from the `py` launcher, the packages in `requirements-pc.txt`, the echo canceller's library (conda-forge's `speexdsp` for Windows, checked against its hash and unpacked by a small helper, which is what `zstandard` in the packages is for; if it can't be fetched the satellite has no echo canceller, and says so), a settings file if there is none (the brain at `nova:10400`, the name `pc`, `satellite.trigger: push_to_talk`; the echo canceller is left on, and only runs while a conversation holds the speaker and microphone open - a file from before that, which says it off, is put right), a small `Nova.exe` in the venv (compiled on the PC by Windows' own compiler, so Windows names the process Nova, with the orb's icon, where it would say Python), a Start-menu shortcut `Nova`, and two Task Scheduler tasks which run the launcher through `Nova.exe` (through `pythonw.exe` if it couldn't be built): `Nova satellite`, which starts it when the user logs on, and `Nova start`, which has no trigger and is what a deploy starts. The launcher runs the satellite with no window, and starts it again if it stops, apart from after Quit in the tray menu. Run the deploy again to update: it notes whether Nova was running, stops both tasks, the launcher and the satellite (the running satellite holds the packages' files open, and `Nova.exe` can't be replaced while it runs), installs packages only when `requirements-pc.txt` changed, builds `Nova.exe` again only when its source changed, and starts `Nova start` again only if Nova was running or this is the first install: Nova which was quit stays quit. `scripts/windows/check_app.ps1` shows how it stands afterwards. See [docs/decisions/0038](../decisions/0038-nova-on-the-computer-as-an-app.md).

   The satellite puts Nova's icon in the system tray (Windows tucks a new icon behind the arrow until it is dragged out once); clicking it, left or right, opens a menu: Listen, Play / Pause, Next, Mute microphone, Settings (the settings page), Start with Windows, Restart Nova and Quit.
3. In Home Assistant, give the PC's Nova device (`nova_` and the machine's name) the area of the room it's in, which is how Nova knows which Pi it shares a room with.
4. The key's script posts to the satellite, which listens on this machine only: `POST http://127.0.0.1:10401/press` (`satellite.press_port`) with the header `X-Nova-Press: 1`. It must be that address, not `localhost`, and with that header, or the satellite refuses it. In AutoHotkey 1.1, as for any other webhook, with a short timeout and the error caught, so a stopped satellite neither holds up the key nor pops up an error box:

```ahk
try {
    request := ComObjCreate("WinHttp.WinHttpRequest.5.1")
    request.SetTimeouts(1000, 1000, 1000, 1000)
    request.Open("POST", "http://127.0.0.1:10401/press", false)
    request.SetRequestHeader("X-Nova-Press", "1")
    request.Send()
}
catch {
}
```

A press starts listening; a press while listening stops it and sends what was said; a press over a reply stops it and listens. Mute doesn't block a press.

Nova's own shortcut, which needs no script, is set per computer on the settings page under Satellites ("Shortcut to listen", `ctrl+alt+n` until changed, empty for none): a press of it is the same press. It takes Ctrl, Alt, Shift or Win with one letter, digit or the space bar, or a function key alone; Shift on its own goes only with a function key, so no capital or symbol stops being typed. If another program holds it, the page says so and Numpad 3 and the tray menu still work.

Everything is under `%LOCALAPPDATA%\nova`: `app` (the code and its `venv`), `config` (`config.yaml` and `.env`) and `data`, whose `logs` folder has `smart_assistant.log`, the launcher's `launcher.log` and `satellite-stderr.log`, what the satellite writes to stderr (an error before its own log starts, say) along with a copy of its log, kept to about 2 MB (the launcher moves it to `satellite-stderr.log.1` each time it reaches 1 MB, as the satellite runs). To restart the satellite, choose Restart Nova in the tray menu (or end its `Nova.exe`, the one running `satellite.py`, or its `pythonw.exe` if `Nova.exe` couldn't be built) and the launcher starts it again; to stop it for good, choose Quit in the tray menu, which ends the launcher too and leaves nothing to start it until the next logon or the Start menu's `Nova`. Start with Windows in the menu is Nova's own note (the file `no_logon_start` in `data`): the logon task stays, and starts nothing while it is there. Windows never tells a program it's shutting down, so the launcher takes away the satellite's running mark as it starts, after a logon or a deploy: only a crash while it runs reaches the brain as an unclean stop.
