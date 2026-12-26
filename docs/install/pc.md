# The PC

This page takes a Windows 11 PC from a fresh Windows account to Nova's app in the system tray. A PC has no wake word: you press a shortcut, speak, and Nova answers through the PC's speakers.

## Before you start

- A PC with Windows 11 on an x64 processor. That is what is promised to work.
- [The brain](brain.md) running, on this release or a newer one, with its settings page open. If it may be older, press Update Nova there first, under Updates.
- [Tailscale](tailscale.md) installed and signed in on the PC, in the same account as the brain.
- Python 3.13 (64-bit) with the `py` launcher. The installer checks for it and never fetches it. Step 3 has the line that installs it.
- A name for this PC that no other computer of yours uses, in lower-case letters, digits and hyphens, such as `study-pc`.

Nova installs for the Windows account you are logged in to. It needs no administrator rights and never asks for them. Use an ordinary PowerShell window throughout, not one run as administrator.

## Steps

1. On the settings page, open Set-up and choose PC. It shows these same steps in short, with a download button for the release your brain is on and the brain's address. It is the quickest route.
2. Still under Set-up, at "Its password", type the PC's name and press Add a satellite. The page shows the password for it once. Leave it on the screen, or copy it: you paste it in at step 6.
3. Open PowerShell and check Python with `py -3.13 --version`. If it does not answer with a 3.13 version, install Python with this line, or from python.org, then open a new PowerShell window. A newer Python beside it is fine.

   ```powershell
   winget install -e --id Python.Python.3.13
   ```
4. Get Nova's code. Press the download button under Set-up, or on Nova's page on GitHub open Releases and take "Source code (zip)". Your browser may ask whether to keep the zip: keep it. Unpack all of it (right-click the zip, Extract All), open the folder that has `satellite.py` in it, right-click an empty part of it and choose Open in Terminal.

   If you have git, a clone at the release's tag works too. For release 1.0.0:

   ```powershell
   git clone --branch v1.0.0 https://github.com/NAmondsenn/nova.git
   cd nova
   ```
5. In that window, run the installer:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\windows\setup.ps1
   ```
6. Answer its three questions, which are listed below, and wait while it installs. That takes a few minutes and needs the internet.
7. Press Ctrl+Alt+N and ask the time.

## What the installer asks

It first checks the PC and writes nothing until every check has passed. Then it asks these, in this order. Pressing Enter takes the answer in square brackets.

| It asks | What to answer |
|---|---|
| `The brain's address [nova:10400]` | Enter, if the brain is called `nova` on your tailnet. Otherwise the address Set-up shows under "The brain's address". |
| `This PC's name for the brain` | The name you added it under at step 2. The installer offers the PC's own name. |
| `The password the settings page shows for this PC` | Paste the password from step 2. It is not shown as you type or paste. |

It then copies the code, makes a Python environment, installs the packages, builds `Nova.exe` on the PC and sets Nova to start when you log on. Last it tries the three answers against the brain. When they are right it says "The brain at nova:10400 knows the study-pc satellite and its password.", with your own address and name, and starts Nova.

If the brain turns one of them down, the installer says which and asks for that one again:

- **"Nothing answers at"** or **"No computer called"** the address: check the address, that Tailscale is on and signed in on this PC, and that the brain is running.
- **"The brain doesn't know a satellite called"** the name: add it on the settings page, or give the name it was added as.
- **"This satellite's password isn't the one the brain has for it"**: press New password beside the PC on the settings page, under Satellites, and paste the one it shows.

Enter alone tries the same again, and `skip` finishes without it.

## What Windows asks

- **`-ExecutionPolicy Bypass`** lets Windows run this one script, this once. Without it Windows runs no script at all. A PC whose PowerShell policy is fixed by its administrator refuses the installer in PowerShell's own words, and Nova cannot be installed there.
- **Nova is not signed.** Nova's own program is not downloaded: `Nova.exe` is built on your PC from the code you unpacked. The installer does fetch Python's packages and one library, which [Privacy](../privacy.md#what-leaves-your-network) lists. Windows may still ask before it runs something it does not know. If it does, that is why.

## How to tell it worked

- The installer ends with "Nova is installed and running."
- Nova's icon is in the system tray, by the clock. Windows tucks a new icon behind the arrow there until it is dragged out once.
- On the settings page, under Set-up, "See it connect" lists the PC as "Connected. Its settings are under Satellites."
- You press Ctrl+Alt+N, ask "what time is it?", and Nova answers.

Next: [What it can do](../what-it-can-do.md).

The icon has three states. Rest the pointer on it to read which:

| Icon | It says | Meaning |
|---|---|---|
| The orb | "Nova" | Ready. |
| The orb with a red slash | "Nova: microphone muted" | Nova has muted the PC's microphone. |
| The orb in grey | "Nova: not connected" | Nova cannot reach the brain. |

When something else is wrong, the words after "Nova:" say what, and so does the menu's first line.

## Using it

Click the icon, left or right, for its menu:

- **Listen** does what the shortcut does. The shortcut is changed on the settings page, under Satellites, at "Shortcut to listen".
- **Play** or **Pause**, and **Next song**.
- **Mute the microphone** mutes the PC's own microphone, for every program, not only for Nova. Nova turns it back on by itself after an hour, with a sound. The length is "Minutes a computer's microphone stays muted", under Satellites. A press of the shortcut still listens while it is muted, for that turn only.
- **Open the settings page**.
- **Start with Windows** is ticked while Nova starts when you log on.
- **Restart Nova on this computer** restarts the app here, not the brain.
- **Quit** stops Nova until you next log on or choose "Nova" in the Start menu, which also opens the settings page while Nova runs.

Everything Nova keeps on the PC is under `%LOCALAPPDATA%\nova`. Its logs are in `data\logs` there: `satellite.log` and `launcher.log`.

## If something stops you

Every way the installer stops is one sentence saying what to do, and "Nothing was installed." where that is so.

- **"Nova needs Python 3.13 (64-bit) with the py launcher, and this PC doesn't have it."** Step 3, then a new PowerShell window.
- **"This PowerShell window is running as administrator."** Press Enter to stop, and run the installer from an ordinary window.
- **"This folder doesn't say which release of Nova it is"**. The folder is neither a release's zip nor a git clone. Download the release again as in step 4.
- **"Windows didn't let this PowerShell replace Nova's tasks"**. An earlier install made them from an administrator's window. The sentence ends with one line to run in an administrator's PowerShell. Run it, then run the installer again.
- **You left the password blank.** Nova is installed and started, but it can't answer, and its icon says so. Run the installer again and paste the password.

Running the installer again is safe: it keeps the address, the name and the password unless you ask to give them again. It is what the settings page means by "run Nova's installer again on that PC". [Troubleshooting](../troubleshooting.md) has the rest.

## Good to know

- **Smart App Control.** A PC with it switched on is not supported. The installer stops there and says: "Nova can't run on this PC while Smart App Control is on: Windows then blocks every program it doesn't know, and Nova is not signed." It also says where Windows switches it off, and that Windows may not let it be switched back on.
- **One Windows account per PC.** Nova installs for the account that ran the installer. A second account's Nova on the same PC is not supported.
- **Starting at logon.** The installer says which of two ways it used: a scheduled task called "Nova satellite", or, where Windows did not allow that, your account's own Run entry in the registry.
- **A PC stays at home, as far as Nova knows.** A timer or alarm set at a PC rings on the always-on satellite in its room, or else on the default satellite, and on the PC only where there is no other, unless you say where: "set a timer for ten minutes on the PC". That holds wherever the PC is: a laptop taken out of the house still sets its timers at home. [The Mac](mac.md) is the one that knows when it is away.
- **Spotify.** Navidrome's music plays through Nova on the PC. Spotify's does not: it plays on the Spotify speaker named in this PC's settings, which is `Voice-Assistant` unless changed, and that is a Pi's speaker. To hear Spotify at the PC, open the Spotify app there and add its name for this PC to `%LOCALAPPDATA%\nova\config\config.yaml` as `device_name` under `spotify`, then restart Nova. The PC's row under Satellites says which speaker Spotify plays on. [Music](../music.md) has the rest.
- **Feishin.** Navidrome's music can play in the Feishin app on the PC instead of in Nova itself. It is off until you switch it on: see [Feishin on a computer](../music.md#feishin-on-a-computer).
- **How far the PC trusts the brain.** Update Nova on the settings page updates the PC too, with nothing run on the PC by hand. The code comes from your brain and runs as your Windows account, never as an administrator. The PC's password for the brain is kept in `%LOCALAPPDATA%\nova\config\.env`, in your account's own folder.
- **Shut down, restart and wake by voice** need a little set-up in Home Assistant: see [Home Assistant](../home-assistant.md). Big actions can ask for Windows Hello first: see [Notifications and approvals](../notifications-and-approvals.md).

## Removing it

Open Windows' Settings, Apps, Installed apps, and choose Uninstall beside Nova. Or, in the folder Nova's code is in:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\uninstall.ps1
```

It asks before it removes anything, and asks again before the settings, the password and the logs go: kept, they are used if Nova is installed again. Python is left as it is. Then, on the settings page, under Satellites, press Remove beside the PC, so the brain stops letting it in. [Updating and removing](../updating-and-removing.md) covers every machine.
