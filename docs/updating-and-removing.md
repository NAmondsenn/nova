# Updating and removing

This page is for after the first day: updating Nova, what to do when an update goes wrong, changing what you chose at set-up, backing up, moving the brain to another machine, and removing Nova.

## Before you start

- [The settings page](settings-page.md) open at its Tailscale address.
- For anything typed on the brain: a way to be root there. The examples take Nova's code to be in `/home/nova/nova`, as [The brain](install/brain.md) puts it.

## Updating

1. On the settings page, open Updates and press Update Nova. Or say "Hey Nova, update yourself": Nova asks for your OK first, which needs [approvals](notifications-and-approvals.md#approvals) set up.
2. Wait. Nova waits until it is free, so it never cuts in on you, then updates the brain, restarts it, and updates every satellite. Nothing is run on a satellite by hand. An Android phone's app is the one exception: see [The phone's app](#the-phones-app).
3. Read the rows under Updates. Each machine has one, with its version and a state: "Up to date", "Behind", "Updating", "Failed", "Didn't start" or "Needs you", or that it is too old to update itself.

If you have [a helper which makes changes](helper.md#how-a-change-goes), putting a change to Nova live on its page starts an update as well.

New code can still be taken back in its first minute. Pressed or asked again in that minute, Nova says "I've only just updated, so I'll look for anything newer in a minute.", and does. That isn't kept if Nova is stopped before the minute is over, so press again. After a power cut in the middle of an update it can take up to 30 minutes and not one, but only if systemd doesn't tell Nova whether the updater still runs.

**How to tell it worked:** every row says "Up to date". A satellite that was asleep or switched off says "Behind" with "Not connected", and updates itself when it next connects.

An update changes the code, its Python packages and any new models. It never touches your settings, keys or saved data. If the new code will not start on the brain, or a satellite's new code does not reach the brain within three minutes, that machine is taken back to the code it had.

### What an update brings

"Updates follow", under Updates, has two choices:

- **Releases**: the newest release, and nothing in between. A new install follows releases.
- **Every change**: the newest code on GitHub's `main`, work in progress included.

An install made before Nova had releases follows every change until you switch it. It is changed only at the page's Tailscale address, never at a public one unless you [let that do everything](settings-page.md#letting-the-password-address-do-everything).

### The phone's app

Update Nova can't install the app on an Android phone, as Android asks you about every app itself. When there is a new one, Nova says "There's a new app for your phone: it's under Updates." and the app shows "New version" above "Hands-free mode".

1. On the phone, press "New version" in the app, or "Download app" and its number under Updates.
2. Open the file the browser downloads, and install it. It goes over the old one and keeps the phone's place with Nova.

The app has a number of its own, such as "App 2", and most updates of Nova bring no new one.

### By hand

On the brain, as root, `cd /home/nova/nova && bash update.sh` does what the button does for the brain alone, and follows the same choice. `bash update.sh --no-pull` uses the code as it is, which is for a version you checked out yourself.

Do not run it on a satellite. A satellite follows its brain, and the script says so before it carries on: "This satellite follows its brain, which puts its own version back once it reconnects. Update the brain instead: press Update Nova on the settings page, under Updates."

### When a row says "Needs you"

The row says why and shows the command. An update never does root's work by itself: when a release needs a new system package, or changes the system's service files, the new code is in place and the row asks you to run one line.

- On the brain's row the lines are root's, typed on the brain as they are shown. If you are not root there, put `sudo` in front.
- On a Pi's row the line is typed on that Pi, as its own user.

On the brain, the note goes once the line has run.

Two kinds of install are refused before anything moves. Following releases, a brain whose code was fetched with `--depth 1` is refused, and the row gives the `git fetch --unshallow` line that mends it: "The brain's code is a shallow clone, so Nova can't tell which release is newest." And code that was copied or unzipped onto the brain, not cloned with git, cannot update itself at all.

### Where updates come from, and what is trusted

The brain takes its code from one place: the repository its own clone was made from, over git. Following releases, it moves only to a commit that is on that repository's `main`, carries a release tag there (`v` and three numbers), and says the same number in its own `VERSION` file, and only forwards. No signature is checked. Whoever can push both a commit and a tag to that repository can publish a release, and every brain following it takes that release at its next press. Each satellite then takes its code from its own brain, proved with that satellite's password. Following every change trusts the same people with any commit on `main`. Nothing runs as root by itself. [Privacy](privacy.md#what-each-machine-trusts) says how far each machine trusts the next.

## If an update goes wrong

| What you see | What it means, and what to do |
|---|---|
| "Failed", and a line such as "The update failed at the Python packages." | A step failed, the new code was taken back out, and Nova is running what it ran before. On the brain, `journalctl -u nova-update` shows the step's own words. Put it right, or wait for the next release, and press Update Nova again. |
| "The new code didn't start, so it was taken back." | The brain is on the code from before, but with the newer Python packages: this take-back puts back code only. If Nova misbehaves afterwards, run `cd /home/nova/nova && bash update.sh --no-pull` on the brain, as root, which installs the packages the old code asks for and restarts Nova. The same holds for a Pi that was taken back because it did not reconnect: there it is `cd ~/nova && bash update.sh --no-pull`, as the Pi's user. |
| "The new code couldn't be taken back." | The update failed, and putting the old code back was refused. Nova goes on running the old code, but the new one is there for its next start. Run the command under the line on the brain, as root. Until you have, pressing Update Nova again says the same, unless there is newer code by then. |
| "Nova has restarted twice for this update already, so it doesn't again." | One update restarts Nova once, or twice if it was stopped part way. Something is wrong if that wasn't enough, and Nova won't go on trying. `journalctl -u nova-backend` on the brain says what happened. |
| "Didn't start", and that Nova was busy | Something was playing or ringing for longer than the wait, ten minutes unless you changed it under Updates. Press again when Nova is free. |
| "The update was stopped part way, so it may not be finished." | The brain lost power, or was stopped, while it updated. It runs the new code, but a package or a model may be missing. Run the command under the line on the brain, as root: it finishes the update and restarts Nova. |
| A machine lost power, or was logged off, part way through its own install | A Pi and a Mac have no take-back for this: they come back on whichever code was in place. If one does not connect afterwards, run its set-up again ([a Pi](install/pi.md), [the Mac](install/mac.md)). A PC puts the old code back when Nova next starts. |
| A Mac does not update | A Mac updates only while you are logged in at it. If its row says Nova's updates are switched off on the Mac, switch Nova on in System Settings, General, Login Items, under Allow in the Background, and press Update Nova again. |

For anything else, see [Troubleshooting](troubleshooting.md).

## Changing your mind

**Add another Pi.** Follow [A Raspberry Pi](install/pi.md) again. Give the new Pi a name of its own, add it under that name, and paste its own password. A wake-word model of your own is copied to each Pi. While Nova speaks at one satellite, the others ignore the wake word. While a conversation is on at one, the others ignore it until that ends. For two satellites in different rooms, give each its own area in Home Assistant, and a conversation at one leaves the other listening.

**Choose where Nova speaks by itself.** Alerts from the ntfy topics you named, battery warnings, what happens in a followed team's match and a routine that names no satellite are said at the default satellite: the first one you added. To change it, on the settings page, under Satellites, press Make default at the one you want. It then carries "Default".

**Move a Pi to another room.**

1. Move it and plug it in. Nothing on the Pi changes.
2. In Home Assistant, under Settings > Devices & services > MQTT, open that satellite's Nova device and give it the new area.
3. Check the room on the settings page, under Satellites.

**Give a satellite a new password.**

1. On the settings page, under Satellites, press New password beside it. The page shows the password once. From now the brain turns that satellite away.
2. On a Pi, run `bash setup.sh --new-password` in the `nova` folder and paste it. On a PC or a Mac, run Nova's installer again, as its install page says, and give the new password when it asks. On an Android phone there is nothing to type: open Nova's settings in the app and press "Use phone again", where `phone` is its name.

**Change the wake word.** See [The wake word](wake-word.md#changing-the-wake-word-later).

**Rename Nova.** There is no setting for it: every sentence, page and menu says Nova.

## Backing up

Everything of yours is in two folders on each machine. The brain's are the ones that matter.

| Machine | Settings and keys | What Nova keeps |
|---|---|---|
| The brain | `/home/nova/.config/nova` | `/home/nova/.local/share/nova` |
| A Pi | `~/.config/nova` | `~/.local/share/nova` |
| A PC | `%LOCALAPPDATA%\nova\config` | `%LOCALAPPDATA%\nova\data` |
| A Mac | `~/Library/Application Support/Nova/config` | `~/Library/Application Support/Nova/data` |

- **The brain's first folder** holds your settings, your keys, every satellite's password, the page's password and the clock displays' passwords. Keep a copy as carefully as you keep the keys.
- **The brain's second folder** holds timers, alarms, routines, what Nova remembers about you, your passkeys, the Google and Spotify sign-ins, what Nova has spent, the plans, the wake word model you put there for a phone, and the logs.
- **A satellite** holds its brain's address, its own password, its volumes, a copy of its alarms and its logs. A satellite set up again with a new password loses nothing that matters.
- **An Android phone** has nothing to back up. Set up again, it is added again with a new password.
- **A wake-word model of your own** is in `models/` in the Pi's `nova` folder. Keep a copy: nothing else has it.
- **Not worth keeping:** the code, `venv/` and the other models. Set-up fetches them again.

For a copy that is certainly whole, stop Nova first (`systemctl stop nova-backend`), copy both folders as root, and start it again.

## Moving the brain to another machine

Nobody has yet made this move on a real machine: the steps are written from what set-up and the code do.

Keep the brain's Tailscale name. Every satellite reaches the brain by that name, and your passkeys are tied to the page's address, which is made from it. With the name kept, nothing on any satellite or phone changes.

1. On the old brain, press Update Nova, so both machines will run the same release.
2. Stop it: `systemctl stop nova-backend`.
3. On the new machine, follow [The brain](install/brain.md) as far as making the `nova` user.
4. Copy the two folders from the old brain to the same paths on the new one, and make them the `nova` user's: `chown -R nova:nova /home/nova/.config /home/nova/.local`. Then delete `/home/nova/.local/share/nova/update` on the new machine: it records the old machine's updates, and set-up makes it again.
5. In Tailscale, give the old machine another name or remove it, and give the new machine the name the old one had.
6. Carry on with [The brain](install/brain.md) from fetching Nova. Set-up finds your settings and keys, and does not ask for them again. If a ✗ line says the machine's time zone is UTC, set your own with the line it gives, or every alarm will be out.
7. Run the `tailscale serve` line set-up prints.

**How to tell it worked:** the settings page opens at the address it always had, and each satellite's row under Satellites says it is connected. Then remove Nova from the old machine, as below.

## Removing Nova

Do the machine, then the last step, which is the same for every satellite.

**The brain.** As root, in Nova's folder:

```bash
bash uninstall.sh
```

It stops and removes Nova's services. Then it asks before it removes the Python packages and the models, and asks for `yes` typed in full before your settings, keys and saved data go: kept, a later install picks them up. It prints the lines that switch `tailscale serve` off, and the lines that delete the code and the `nova` user, which are left for you. It never touches your music folder: songs Nova set aside stay there, in `.nova-held`.

**A Pi.** As the Pi's own user, without `sudo`, in the `nova` folder: `bash uninstall.sh`. It stops and removes the satellite's service, then asks before each of the rest: the Python packages, the models (your own wake-word model is among them), the settings and saved data, raspotify, and putting `/etc/asound.conf` back as it was before Nova. The code is left, with the line that deletes it.

**A PC.** Open Windows' Settings, Apps, Installed apps, and choose Uninstall beside Nova, or run `powershell -ExecutionPolicy Bypass -File scripts\windows\uninstall.ps1` in the folder Nova's code is in. It asks before it removes anything, and asks again before the settings, the password and the logs go: kept, they are used if Nova is installed again. Python is left as it is.

**A Mac.** Run `bash scripts/mac/uninstall.sh` in the folder Nova's code is in (every install keeps a copy at `~/Library/Application Support/Nova/app/scripts/mac/uninstall.sh`). It asks before it removes anything, and asks again before the settings, the password, Nova's signing certificate and its logs go. It has macOS forget the permissions it kept for Nova. Python 3.13 and Apple's Command Line Tools are left.

**An Android phone.** Uninstall Nova as you would any other app. Everything it kept goes with it.

**Last, for a satellite:** on the settings page, under Satellites, press Remove beside it. Until you do, the brain goes on letting that satellite's password in. Its timers and alarms go to the default satellite.

## Good to know

- A clone made under the repository's old name keeps its folder, `Home-Assistant`: nothing needs doing, and the paths on this page have that name in place of `nova`.
- `bash uninstall.sh --yes` asks nothing: it removes the services and the Python packages, and keeps everything else.
- A satellite removed on the page while it was not connected still has a copy of its alarms for a week, and rings them if it is switched on in that time.
- Nova's devices in Home Assistant stay after Nova has gone: [Home Assistant](home-assistant.md#tidying-up) says how to tidy them.
- The reasons behind the updater are in [decision 0040](decisions/0040-update-once-everything-updates.md).
