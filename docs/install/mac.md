# The Mac

This page takes an Apple silicon Mac from a fresh user account to Nova's app in the menu bar. A Mac has no wake word: you press a shortcut, speak, and Nova answers through the Mac's speakers.

## Before you start

- A Mac with Apple silicon (an M1 or later). An Intel Mac is refused. Nova's Mac app has been tried on macOS 26 only: on an older macOS the installer says so and carries on.
- [The brain](brain.md) running, on this release or a newer one, with its settings page open. If it may be older, press Update Nova there first, under Updates.
- [Tailscale](tailscale.md) installed and signed in on the Mac, in the same account as the brain.
- Python 3.13 from python.org, and Apple's Command Line Tools. The installer checks for both and fetches neither. Steps 3 and 4 install them.
- A name for this Mac that no other computer of yours uses, in lower-case letters, digits and hyphens, such as `mac` or `study-mac`.

Nova installs for the user you are logged in as. Everything is typed in Terminal as yourself, never with `sudo`.

## Steps

1. On the settings page, open Set-up and choose Mac. It shows these same steps in short, with the two lines for the release your brain is on and the brain's address. It is the quickest route.
2. Still under Set-up, at "Its password", type the Mac's name and press Add a satellite. The page shows the password for it once. Leave it on the screen, or copy it: you paste it in at step 6.
3. Install Python 3.13 from [python.org's downloads for a Mac](https://www.python.org/downloads/macos/): find the newest release numbered 3.13, press "Download macOS installer" under it, and run what it downloads. The Python at the top of that page is newer, and Nova does not use it. Apple's own Python is not used.
4. Install Apple's Command Line Tools. This line in Terminal opens their installer. Wait for it to finish:

   ```bash
   xcode-select --install
   ```
5. Fetch Nova and run its installer, with the two lines Set-up shows. For release 1.0.0 they are:

   ```bash
   git clone --branch v1.0.0 https://github.com/NAmondsenn/nova.git
   cd nova && bash scripts/mac/setup.sh
   ```

   git says "You are in 'detached HEAD' state", which is how fetching a release looks: nothing is wrong.
6. Answer its three questions, which are listed below, and wait while it installs. That takes a few minutes and needs the internet.
7. Allow the microphone when macOS asks, then press Control+Option+N and ask the time.

## What the installer asks

It first checks the Mac and writes nothing until every check has passed. Under "The brain" it asks these, in this order. Pressing Return takes the answer in square brackets.

| It asks | What to answer |
|---|---|
| `The brain's address, as name:port on your tailnet [nova:10400]` | Return, if the brain is called `nova` on your tailnet. Otherwise the address Set-up shows under "The brain's address". |
| `This Mac's name for the brain, which no other computer of yours has [mac]` | The name you added it under at step 2. |
| `The password` | Paste the password from step 2. It is not shown as you type or paste. |

Under "Installing" it copies the code, makes a Python environment, installs the packages, builds `Nova.app` in your own Applications folder and signs it with a certificate it makes for this Mac alone. Under "Trying the brain" it tries the three answers. When they are right it says "The brain at nova:10400 knows the mac satellite and its password.", with your own address and name. Then it starts Nova and ends with "Nova is installed and running: its icon is in the menu bar. Press Control+Option+N and speak."

If the brain turns one of them down, the installer says which and asks for that one again:

- **"Nothing answers at"** or **"No computer called"** the address: check the address, that Tailscale is on and signed in on this Mac, and that the brain is running.
- **"The brain doesn't know a satellite called"** the name: add it on the settings page, or give the name it was added as.
- **"This satellite's password isn't the one the brain has for it"**: press New password beside the Mac on the settings page, under Satellites, and paste the one it shows.

Return alone leaves it as it is, and Nova starts all the same and keeps trying the brain.

## What macOS asks

Nova asks for three permissions, each at the moment it first needs it. All three are switched back on, if you refused one, under System Settings, Privacy and Security.

| Permission | When macOS asks | Why Nova wants it |
|---|---|---|
| Microphone | As Nova first starts | To hear you. Nova hears nothing until you allow it. |
| Accessibility | The first time you ask Nova to close a window | It closes a window by pressing its close button for you. |
| Automation | The first time you ask Nova to shut down or restart the Mac | It asks macOS to do so, as the Apple menu does. |

macOS also says "Background Items Added" for Nova. Leave Nova's lines switched on under System Settings, General, Login Items, Allow in the Background: they start Nova when you log in and install its updates.

**Nova is not signed by Apple.** Nothing here is downloaded as an app: `Nova.app` is built on your Mac from the code you fetched. macOS may still ask before it opens something it does not know. If it does, that is why.

## How to tell it worked

- The installer ends with "Nova is installed and running: its icon is in the menu bar."
- On the settings page, under Set-up, "See it connect" lists the Mac as "Connected. Its settings are under Satellites."
- You press Control+Option+N, ask "what time is it?", and Nova answers.

Next: [What it can do](../what-it-can-do.md).

The icon has three states. Rest the pointer on it to read which:

| Icon | It says | Meaning |
|---|---|---|
| The orb | "Nova" | Ready. |
| The orb with a red slash | "Nova: microphone muted" | Nova has muted the Mac's microphone. |
| The orb in grey | "Nova: not connected" | Nova cannot reach the brain. |

When something else is wrong, the words after "Nova:" say what, and so does the menu's first line. A refused microphone reads "Nova: not allowed to use the microphone. Allow Nova in System Settings, Privacy and Security, Microphone", and choosing that line of the menu opens the place.

## Using it

Click the icon for its menu:

- **Listen** does what the shortcut does. The shortcut is changed on the settings page, under Satellites, at "Shortcut to listen".
- **Play** or **Pause**, and **Next song**.
- **Mute the microphone** turns the Mac's own microphone down to nothing, for every program, not only for Nova. Nova turns it back up by itself after an hour, with a sound. The length is "Minutes a computer's microphone stays muted", under Satellites. A press of the shortcut still listens while it is muted, for that turn only.
- **Open the settings page**.
- **Start at login** is ticked while Nova starts when you log in.
- **Restart Nova on this computer** restarts the app here, not the brain.
- **Quit** stops Nova until you next log in or open Nova from your Applications folder.

Everything Nova keeps on the Mac is under `~/Library/Application Support/Nova`. Its logs are in `data/logs` there: `satellite.log` and `launcher.log`.

## If something stops you

Every way the installer stops is one sentence saying what to do, and "Nothing was installed." where that is so.

- **"Nova needs Python 3.13 from python.org, and this Mac doesn't have it."** Step 3.
- **"Nova needs Apple's Command Line Tools, and this Mac doesn't have them."** Step 4.
- **"Terminal is running as an Intel program (under Rosetta)"**. The sentence says how to switch that off for Terminal.
- **"This folder doesn't say which version of Nova it holds"**. Fetch Nova again as in step 5.
- **You left the password blank.** The installer says "Nova is installed, but it isn't started: this Mac has no password for the brain yet." Run it again and paste the password.

Running the installer again is safe: it asks whether to keep the address, the name and the password, and macOS asks for no permission a second time. It is what the settings page means by "Run Nova's installer again on that Mac". [Troubleshooting](../troubleshooting.md) has the rest.

## Good to know

- **A Mac knows when it is away from home.** It checks whether it is on the home network, which is the brain's own unless you set "Home network, for telling when a computer is away" on the settings page, under Satellites. At home, a timer or alarm set at the Mac rings on the always-on satellite in its room, or else on the default satellite. Away, it rings on the Mac, and the icon says "Nova: away from home". Say where to have it elsewhere: "set a timer for ten minutes on the Pi". A network elsewhere that uses the same range as yours counts as home.
- **What Nova's permissions mean.** Nova's code lives in your own folder, so a permission you give Nova can be used by any program that runs as you, as with any app built this way.
- **How far the Mac trusts the brain.** Update Nova on the settings page updates the Mac too, with nothing run on the Mac by hand. The code comes from your brain and runs as you, never as root. The Mac's password for the brain is kept in `~/Library/Application Support/Nova/config/.env`, which only you can read.
- **Spotify.** Navidrome's music plays through Nova on the Mac. Spotify's does not: it plays on the Spotify speaker named in this Mac's settings, which is `Voice-Assistant` unless changed, and that is a Pi's speaker. To hear Spotify at the Mac, open the Spotify app there and add its name for this Mac to `~/Library/Application Support/Nova/config/config.yaml` as `device_name` under `spotify`, then restart Nova. The Mac's row under Satellites says which speaker Spotify plays on. [Music](../music.md) has the rest.
- **Feishin.** Navidrome's music can play in the Feishin app on the Mac instead of in Nova itself. It is off until you switch it on: see [Feishin on a computer](../music.md#feishin-on-a-computer).
- **Lock, sleep, shut down and restart**, said at the Mac, are done by the Mac itself. Big actions can ask for Touch ID first: see [Notifications and approvals](../notifications-and-approvals.md).

## Removing it

In the folder Nova's code is in:

```bash
bash scripts/mac/uninstall.sh
```

It asks before it removes anything, and asks again before the settings, the password, Nova's signing certificate and its logs go: kept, a later install picks them up. It also has macOS forget the permissions it kept for Nova. Python 3.13 and Apple's Command Line Tools are left as they are. Then, on the settings page, under Satellites, press Remove beside the Mac, so the brain stops letting it in. [Updating and removing](../updating-and-removing.md) covers every machine.
