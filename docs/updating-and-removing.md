# Updating and removing

## The brain

The brain's log is `journalctl -u nova-backend -f`, and `systemctl restart nova-backend` (as root) restarts it. To update it, run `bash update.sh` there, as root, from its clone - or `bash update.sh --no-pull` to use the code as it is, after switching branch, say, instead of fetching first.

## A satellite

Once the updater is installed (by the next `update.sh` on each machine), the easiest way is the settings page's Update Nova button, or "Hey Nova, update yourself" (which asks for your OK): it brings GitHub's `main` to the brain, the Pi, the PC and the Mac in one go (the Mac once it has had one deploy with its update agent, see [The Mac](../README.md#the-mac)), waits until Nova is free, and takes any machine back to its old code if the new one won't start. See [docs/decisions/0040](decisions/0040-update-once-everything-updates.md). The by-hand way below is still for a branch other than `main`, or when a machine says it needs you. The page shows each machine's Nova version (the `VERSION` file) beside its commit.

To update to the latest code later - it never touches your settings, keys or saved data - run this on the brain (as root) and on each satellite (as its user), adding `--no-pull` to use the code as it is rather than fetching first - after switching branch by hand, say, or to go back to a tag, which can't be pulled:

```bash
bash update.sh
```

and to take a satellite off the Pi, asking before removing anything which can't be got back:

```bash
bash uninstall.sh
```

## The PC

To remove it, in an administrator's PowerShell, as the tasks were registered from an administrator's session: `Unregister-ScheduledTask 'Nova satellite' -Confirm:$false` and the same for `'Nova start'` and `'Nova update'`, delete the Start-menu shortcut `Nova`, then delete the folder. Never leave `'Nova update'` behind: an earlier version's install registered it with highest privileges, and `scripts/windows/check_app.ps1` says so while it is still there.

## The Mac

To remove it: `launchctl bootout gui/$(id -u)/uk.amondsen.nova` and the same for `uk.amondsen.nova.start` and `uk.amondsen.nova.update`, delete their three files in `~/Library/LaunchAgents`, `~/Applications/Nova.app` and the folder, which takes the signing keychain (`data/signing`) and its password (`config/signing-password`) with it; the keychain was never added to the Mac's list, so nothing else holds it.
