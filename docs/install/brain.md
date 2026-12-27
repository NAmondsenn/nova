# The brain

This page takes a new Debian 13 machine to a running brain with its settings page open on your phone or laptop.

## Before you start

- A machine that fits [What you need](../requirements.md): Debian 13 on x86-64, with systemd, and a way to be root on it.
- [Tailscale](tailscale.md) installed and signed in on it, with HTTPS certificates switched on for your tailnet.
- Your Claude API key ([What you need](../requirements.md) says where it comes from), and the login you signed in to Tailscale with.

Everything here is typed on the brain, as root.

## Steps

1. Become root: log in as root, or run `su -` or `sudo -i`.
2. Install what the next steps need:

   ```bash
   apt-get update
   apt-get install -y --no-install-recommends git ca-certificates python3
   ```
3. Make a user for Nova to run as. The brain never runs as root.

   ```bash
   useradd --create-home --shell /bin/bash nova
   ```
4. Fetch Nova as that user, from a folder that user can enter (root's own is closed to it):

   ```bash
   cd /
   runuser -u nova -- git clone --branch v1.0.0 https://github.com/NAmondsenn/nova.git /home/nova/nova
   ```

   `v1.0.0` is a release. Put the newest one whose tag starts with `v`, from [the releases list](https://github.com/NAmondsenn/nova/releases), in its place: the others there are of the phone's app. git then says "You are in 'detached HEAD' state", which is how fetching a release looks: nothing is wrong. Without `--branch` and the release, the clone gets Nova's newest code, work in progress included.
5. Run set-up:

   ```bash
   cd /home/nova/nova
   bash setup.sh --brain
   ```
6. Answer its questions, which are listed below. Each step it finishes is marked ✓, one it skipped –, and one that needs you ✗.
7. Run the line it prints at the end, which lets your tailnet reach the settings page:

   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:8765
   ```

   It puts the page at the brain's https address. If Tailscale answers it with a link in place of doing it, it is asking you to switch something on for your tailnet: open the link, allow it, and run the line again. Satellites need no line: the brain listens for them at its Tailscale address itself.
8. Open the settings page: on a phone or laptop that is on your tailnet, go to the address set-up printed after "The settings page:". It is `https://` and the brain's full name on your tailnet, such as `https://nova.example.ts.net`. Use the full name: the page's certificate is for that, not for the short one. `tailscale serve status` shows it too.

## What set-up asks

Set-up first checks the machine and installs nothing until it passes. Then it asks these, in this order. Pressing Enter takes the answer in square brackets.

| It asks | What to answer |
|---|---|
| `Your time zone, e.g. Europe/London or America/New_York` | Asked only on a machine still on UTC. Type your zone, as `timedatectl list-timezones` spells it, and set-up sets it. Enter keeps UTC. On any other zone set-up asks nothing and says which it found: check that it is yours. |
| `Spotify Connect speaker name` | Enter. It matters only if a Pi is going to be a Spotify speaker, which [Music](../music.md) covers. |
| `Your Tailscale login` | The login you signed in to Tailscale with: an email address, or `name@github` if you sign in with GitHub. This is who the settings page lets in. Left blank, it lets in nobody yet. |
| `Anthropic API key` | Paste your Claude API key. Nothing shows as you type or paste. |
| `Spotify client ID` and `Spotify client secret` | Enter for both, unless you already have a Spotify app. [Music](../music.md) covers it. |

After the time zone it installs the system packages and the Python packages. After the last question it downloads the voice and the speech models, installs the brain as the `nova-backend` service, which starts at boot, and starts it.

It ends with "Done.", where your settings and keys are kept, the line of step 7, the settings page's address, how to let a satellite in, and how to watch Nova working. If you left the key or the login blank, a ✗ line there says so and how to add it.

## How to tell it worked

- `systemctl is-active nova-backend` prints `active`.
- The settings page opens, and above its list is the line "No satellite yet: set one up".

Then add something to talk to: [a Raspberry Pi](pi.md), [a PC](pc.md), [a Mac](mac.md) or [an Android phone](phone.md).

## How satellites reach the brain

The brain listens for satellites on port 10400 at its Tailscale address, and hears there only what comes in over Tailscale: nothing on your home network can reach that port. It looks for the address once a minute, so Tailscale may start after Nova, restart, or be given a new address.

**On a brain set up before this**, `tailscale serve` still passes that port on, and everything works as it did. Switch that off, and a phone that goes from Wi-Fi to mobile data in the middle of an answer is heard clearly again within seconds, not after a long patchy spell. Once Nova is updated, on the brain, as root:

```bash
tailscale serve --tcp=10400 off
```

Every satellite loses its connection and comes back by itself, within a minute or two. One that was given the brain's IPv6 address does not: give it the brain's name. To check it:

- On the brain, `tailscale serve status` no longer lists port 10400, and `ss -ltn 'sport = :10400'` shows two lines: one at `127.0.0.1`, and one at the brain's Tailscale address followed by `%tailscale0`.
- On the settings page, each satellite's row under Satellites says it is connected.
- From another machine on your tailnet, `nc -vz nova 10400` (with your brain's name) connects. From one on your home network, `nc -vz 192.168.1.20 10400` (with the brain's own address there) does not.

**The way back**, if satellites cannot reach the brain without it, is one line on the brain, as root. It takes effect at once, and Nova needs no restart:

```bash
tailscale serve --bg --tcp 10400 tcp://localhost:10400
```

It is also the way in where the brain cannot listen at its Tailscale address itself: on a Linux kernel older than 5.7, or with Tailscale running without a network interface of its own. `journalctl -u nova-backend | grep "Tailscale address"` says which it is doing.

## If something stops you

- **Set-up stops at "Checking this machine", or before it.** Its ✗ line says why: it was not run as root, the clone belongs to root (step 4 makes it `nova`'s), python3 is missing (step 2), the Python is not 3.13 or the processor is not x86-64 (the machine is not what Nova needs), or systemd is not running (a Docker container: use a virtual machine or an LXC container). Nothing has been installed yet. Put it right and run step 5 again. A ✗ line that ends in "carrying on" is a warning, not a stop: the machine is not the kind Nova is promised on, and a later step may fail.
- **Set-up stops at "Models".** It says whether there was too little room or a download failed. Free some room, or check the internet, and run step 5 again: it carries on from what it already has.
- **The end says Tailscale isn't set up on this machine.** Do [Tailscale](tailscale.md) on the brain, then run step 5 again. The second time it asks nothing and prints the closing lines.
- **The page says "Tailscale says you are" and a login that "isn't let in".** The page saw you, and that login is not on its list. Add the login it names to the brain's settings, as the `nova` user, then restart Nova:

  ```bash
  runuser -u nova -- nano /home/nova/.config/nova/config.yaml
  ```
  ```yaml
  settings_page:
    allow: ["you@example.com"]
  ```
  ```bash
  systemctl restart nova-backend
  ```
- **The page does not open at all.** See [Troubleshooting](../troubleshooting.md).

## Good to know

- Set-up is safe to run again. It leaves the settings and keys it already wrote and does not ask for them again.
- Nova's settings, keys and data belong to the `nova` user, in `/home/nova/.config/nova` and `/home/nova/.local/share/nova`. Edit those files, and run anything under `venv/`, as that user, with `runuser -u nova -- ` in front. Only `systemctl`, `journalctl`, `tailscale` and the set-up and update scripts are root's.
- `journalctl -u nova-backend -f` shows the brain working.
- A Claude key left blank at set-up goes in on the settings page, under Keys.
- A new install follows releases: Update Nova, on the settings page under Updates, brings the newest release and nothing in between. [Updating and removing](../updating-and-removing.md) has the rest.
- Set-up also runs for an ordinary user with sudo, in a clone that user owns, and Nova then runs as that user. `bash setup.sh --brain --yes` asks nothing and takes every default, which leaves the time zone, the login and the key to you.
