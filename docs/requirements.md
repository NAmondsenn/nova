# What you need

This page lists what Nova needs before you install it: two things every install must have, one machine for the brain, something to talk to, and the extras you can add later or never.

## Required

1. **Tailscale on every machine.** Nova's machines reach each other over [Tailscale](install/tailscale.md), a private network between your own devices. It goes on the brain, on every Raspberry Pi, PC, Mac and Android phone that runs Nova, and on the phone or laptop you open the settings page from. Nova has no mode without it.
2. **A Claude API key.** Nova asks Claude for whatever its built-in commands do not cover. The key comes from an Anthropic account with credit on it, made at [console.anthropic.com](https://console.anthropic.com/). It is billed per use and is separate from a Claude subscription, which does not include it. Without a key Nova starts and answers only its built-in commands. Asked anything else, it says "That needs Claude, which isn't set up. Add its key on the settings page, under Keys." On the author's own set-up, thirty days of daily use came to 760 requests to Claude and about 70p (Claude Haiku 5.5, Nova's own count).

## The brain

The brain is the one machine that hears, thinks and speaks for the whole house. It has no microphone or speaker of its own and stays switched on. This is what is promised to work:

- **Debian 13 on an x86-64 processor**, with the Python 3.13 that Debian 13 comes with. Set-up stops on any other Python.
- **systemd running**, because the brain runs as a service. A real machine, a virtual machine or an LXC container all have it. A Docker container does not, and set-up stops there.
- **About 4 GB of memory.** That is what Nova is built and used with. Less is untried.
- **Room for the speech models.** Set-up wants about 1.5 GB free for the model Nova hears with and about 400 MB for a second, smaller one. It says so if there is less.
- **No graphics card.** Hearing and speaking run on the processor.
- **Its time zone set to yours.** Every alarm and spoken time uses the brain's own clock. Set-up says which zone it found and, on a machine still on UTC, asks for yours.
- **Linux 5.7 or later, and Tailscale with a network interface of its own.** The brain listens for satellites on that interface alone. Debian 13 has both as they come. In a container the kernel is the host's. Without either, satellites come in through `tailscale serve`: [How satellites reach the brain](install/brain.md#how-satellites-reach-the-brain).
- **The internet.** Set-up downloads the models, and Nova reaches Claude over it afterwards.

The steps are in [The brain](install/brain.md).

## Something to talk to

A satellite is a machine you speak to and hear Nova from. You need at least one, of any kind:

- **A Raspberry Pi**, which sits in a room and listens for a wake word. Promised to work: a Raspberry Pi 5 with Raspberry Pi OS (64-bit). It needs a USB speaker and a USB microphone, or one USB device that is both, such as a speakerphone. The Pi's own HDMI and headphone outputs are not used. The steps are in [A Raspberry Pi](install/pi.md).
- **A PC** with Windows 11 and Python 3.13 (64-bit), running Nova's app. The steps are in [The PC](install/pc.md).
- **A Mac** with Apple silicon, Python 3.13 from python.org and Apple's Command Line Tools, running Nova's app. The steps are in [The Mac](install/mac.md).
- **An Android phone** with Android 15 or later and a 64-bit Arm processor, running Nova's app. The steps are in [An Android phone](install/phone.md). There is no app for an iPhone.

**Do you need a Pi?** No. Nova works with only a computer's app, or only a phone's, with three differences. There is no wake word: you press a key, or tap. Only a phone in [hands-free](install/phone.md#hands-free) listens for one, in the car. Timers and alarms ring on that computer, which has to be on and awake, or on the phone, which rings them with the app closed. And what Nova says without being asked, such as an alert, goes to the default satellite, which is the first one you add unless you choose another. A phone hears those only while its app is open, or in hands-free.

The brain and a satellite on the same machine is not supported.

## Optional

Nothing below has to be set up before Nova works. Each row is one thing you can add, what it needs, and what Nova says if you ask for it while it is missing.

| What you get | What it needs | Until then, Nova says |
|---|---|---|
| Lights, scenes, scripts, lists, the weather, battery levels, finding your phone | A Home Assistant server and an administrator's token for Nova. See [Home Assistant](home-assistant.md). | "That needs Home Assistant, which isn't set up. Add its address on the settings page, under Everything else, and its token under Keys." |
| Music | A Navidrome server of your own, or Spotify Premium with a Spotify app. See [Music](music.md). | "Music needs a music player, which isn't set up. Choose Navidrome or Spotify on the settings page, under Music." |
| Downloading music by voice | [SoulSync](https://github.com/Nezreka/SoulSync). See [Music](music.md). | "Downloading music needs SoulSync, which isn't set up. Add its address on the settings page, under Music, and its key under Keys." |
| Your calendar | A Google account and a Google Cloud project of your own. See [Calendar and journeys](calendar-and-journeys.md). | "The calendar needs Google, which isn't set up. Add its client ID and secret on the settings page, under Keys." |
| Journeys and when to leave | Home Assistant with Google Maps Travel Time. See [Calendar and journeys](calendar-and-journeys.md). | "Journeys need Home Assistant, which isn't set up. Add its address on the settings page, under Everything else, and its token under Keys." |
| Football scores and alerts | Home Assistant with the football sensor. See [Football](football.md). | "Football needs Home Assistant, which isn't set up. Add its address on the settings page, under Everything else, and its token under Keys." |
| Alerts read out, and things sent to your phone | An ntfy server. See [Notifications and approvals](notifications-and-approvals.md). | "Notifications need ntfy, which isn't set up. Add your ntfy server on the settings page, under Notifications." |
| Plans written into your notes | A git repository for your notes, on GitHub. See [What it can do](what-it-can-do.md). | "Plans need your notes vault, which isn't set up. Add its git address and my key for it on the settings page, under Plans." |
| A satellite's room, and Nova as devices in Home Assistant | Home Assistant, an MQTT broker and an administrator's token. See [Home Assistant](home-assistant.md). | Nothing: every satellite is treated as a room of its own. |
| "Hey Nova" on an Android phone in the car | A car the phone is paired with over Bluetooth, and a model for "Hey Nova" on the brain, which Nova doesn't come with. See [Hands-free](install/phone.md#hands-free). | Nothing: the phone's screen says "Can't listen yet", and you tap. |
| A clock on a tablet | An Android tablet or old phone that runs Fully Kiosk Browser, on your Wi-Fi. See [Setting up the clock display](clock-display.md). | Nothing. |
| The settings page at a public address | Nginx Proxy Manager in front of it, and a page password. See [The settings page](settings-page.md). | Nothing: the page stays at its Tailscale address. |
