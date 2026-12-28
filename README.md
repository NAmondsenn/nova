# Nova

Self-hosted voice assistant: a brain on your home server, with Raspberry Pi, Windows, Mac and Android satellites. Home Assistant, your own music, and Claude for the thinking.

<p>
  <img src="docs/pictures/front-page.png" width="860" alt="Nova's settings page on a phone, with a row each for status, music, timers, devices and more, beside its clock display: the time, the weather, what is next in the calendar, and two lights.">
</p>

## What you need

- **A brain**: a small always-on machine with Debian 13 (x86-64) and about 4 GB of memory. No graphics card.
- **Something to talk to**: a Raspberry Pi 5 with a USB microphone and speaker in each room you want a wake word in, or Nova's app on a Windows 11 PC, an Apple silicon Mac or an Android phone. At a computer or a phone there is no wake word: you press a key, or tap. In the car, a phone can listen for one.
- **Tailscale** on each of them, and on the phone or laptop you open the settings page from.
- **A Claude API key.**

That is what is promised to work. Home Assistant, a music server, Google Calendar and the rest are optional: [What you need](docs/requirements.md).

## What it costs

The hardware is yours. Claude is paid per use, from an Anthropic account with credit on it, not a Claude subscription. On the author's own set-up, thirty days of daily use (17 November to 16 December 2026) came to 760 requests to Claude and about 70p (Claude Haiku 5.5, Nova's own count). Chat and questions were the largest part. That is one install's month, not a promise. It was before Nova chose to search the web by itself: a search costs about a penny, against a tenth of a penny for an ordinary request, so a month of many searches would cost more. Nova counts what it spends: the settings page has "Daily spending alert, in pounds" under Claude, and Home Assistant can show the figures, on the device Nova usage.

Most of a first set-up is waiting for downloads: Debian's and Python's packages, then about 0.7 GB of voice and speech models.

## Quick start

First put [Tailscale](docs/install/tailscale.md) on the brain and your phone. Then, as root on a new Debian 13 machine:

```bash
apt-get update
apt-get install -y --no-install-recommends git ca-certificates python3
useradd --create-home --shell /bin/bash nova
cd /
runuser -u nova -- git clone --branch v1.0.0 https://github.com/NAmondsenn/nova.git /home/nova/nova
cd /home/nova/nova
bash setup.sh --brain
```

`v1.0.0` is a release: use the newest whose tag starts with `v` from [the releases list](https://github.com/NAmondsenn/nova/releases). Set-up asks a few questions, then prints a `tailscale serve` line to run and the settings page's address. Open the page: its Set-up section has the lines for [a Raspberry Pi](docs/install/pi.md), [a PC](docs/install/pc.md) or [a Mac](docs/install/mac.md), and Nova's app for [an Android phone](docs/install/phone.md). [The brain](docs/install/brain.md) has every step.

## What it can do

- **Timers, alarms, reminders and questions**, which need nothing else set up.
- **Music** from your own Navidrome server, or from Spotify Premium.
- **Lights, lists and the weather**, through Home Assistant.
- **Your calendar** from Google, and journeys: how long, and when to leave.
- **Your phone**: find it, or have an answer sent to it.
- **Football**: scores, and a word when a team you follow plays.
- **Routines, conversations and plans**: several things from a few words, and a talk with no wake word between turns.
- **At a computer**: open and close apps, and put a PC to sleep or wake it.
- **On an Android phone**: tap and talk, at home or away, with timers that ring on it even with no signal. Hands-free in the car: one fingerprint as you set off, then "Hey Nova" with nothing to touch.

The examples say "Hey Nova". Yours is the wake word you choose at set-up, and [The wake word](docs/wake-word.md) says how to make "Hey Nova" itself. The rest is in [What it can do](docs/what-it-can-do.md).

## Privacy

Your voice is turned into words on the brain, and speech is made there: no recording of your voice is sent to any outside service. Claude is sent your request as text with what it needs to answer, and each optional service you switch on is sent what its feature needs. What leaves your network, and what Nova trusts, is on one page: [Privacy](docs/privacy.md).

## The pages

**Installing**

- [What you need](docs/requirements.md)
- [Tailscale, before you start](docs/install/tailscale.md)
- [The brain](docs/install/brain.md)
- [A Raspberry Pi](docs/install/pi.md) and [The wake word](docs/wake-word.md)
- [The PC](docs/install/pc.md) and [The Mac](docs/install/mac.md)
- [An Android phone](docs/install/phone.md)
- [Setting up the clock display](docs/clock-display.md)

**Using it**

- [What it can do](docs/what-it-can-do.md)
- [Music](docs/music.md)
- [Home Assistant](docs/home-assistant.md)
- [The calendar and journeys](docs/calendar-and-journeys.md)
- [Notifications and approvals](docs/notifications-and-approvals.md)
- [Football](docs/football.md)
- [The helper](docs/helper.md)

**The settings page**

- [The settings page](docs/settings-page.md)
- [Settings reference](docs/configuration.md)

**Keeping it running**

- [Updating and removing](docs/updating-and-removing.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Privacy](docs/privacy.md) and [Security](SECURITY.md)
- [What has changed](CHANGELOG.md)

**How it is built**

- [How it works](docs/how-it-works.md)
- [Decision records](docs/decisions/README.md)
- [Development](docs/development.md) and the [Release checklist](docs/release-checklist.md)
- [Licences](docs/licences.md)

## What's next

Parked, with no date and no promise:

- Your voice cutting in on a reply at a Pi: it needs a microphone whose clock keeps time with the speaker's.
- A local model and a more expressive voice: both wait for a brain with a graphics card.
- Jellyfin through Home Assistant's media players, so Nova can play to the TV.
- A mode without Tailscale, and one machine as both brain and satellite.
- A name of your own for the assistant, and units and money other than British ones.

## How it was built

Nova is one person's project. I designed it, decided what it does and checked it by hand, and an AI coding assistant wrote the code with me. Every change is tested, and the reason for each decision is kept in the [decision records](docs/decisions/README.md).

## Licence

Nova's own code is under the [MIT licence](LICENSE). The voice and openWakeWord's wake words are for non-commercial use only: see [Licences](docs/licences.md).
