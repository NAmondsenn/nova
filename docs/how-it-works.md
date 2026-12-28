# How it works

This page says what Nova is made of, what runs where, and the names you will meet in commands and logs.

## Two kinds of machine

- **The brain** is one always-on machine, usually a small home server. It does all the work: it turns what you said into words, works out the answer, does it, and makes the speech that comes back. It also serves [the settings page](settings-page.md).
- **A satellite** is where you talk to Nova: a Raspberry Pi with a microphone and speaker, a Windows PC, a Mac or an Android phone. It listens, sends what it hears to the brain as you speak, and plays what comes back. A house has one brain and as many satellites as you like.

They talk over [Tailscale](install/tailscale.md), a private network between your own devices. Each satellite has a password of its own, which the brain made when you added it, and each end proves it holds that password before anything else is sent.

## What happens when you speak

1. **The satellite hears you start.** A Pi listens for its wake word all the time, on the Pi itself, so nothing leaves it until the wake word is heard. So does a phone in hands-free, in the car. Otherwise a phone has no wake word, nor has a PC or a Mac: you tap, or press a shortcut.
2. **Your voice goes to the brain as you speak**, so most of the words are worked out by the time you stop. The brain decides when you have stopped.
3. **The brain looks for an everyday command first.** Timers, snooze, pause, skip, the volume, the time, the weather, the lights, the calendar and the lists are recognised by Nova's own rules, with no request to Claude, so they are quick and most of them work with the internet down.
4. **Anything else goes to Claude**, Anthropic's model, with the list of things Nova can do. Claude either answers in words or picks one of those things, and the brain does it. One of those things is looking something up: if an answer needs the web, Claude asks for that, Nova says "Let me check.", and the request is sent to Claude again with Anthropic's web search attached, which Anthropic runs. For "what's the news?" Nova reads the news feeds instead of searching: see [What it can do](what-it-can-do.md#the-news).
5. **The brain makes the speech** and sends it to the satellite, which plays it.

Speech to text, and text to speech, both run on the brain and nowhere else. The only part of a request that leaves your network is what goes to Claude, and what a feature you set up sends to its own service: see [Privacy](privacy.md).

Music, lights and the rest are other programs' jobs. Nova asks [Home Assistant](home-assistant.md) for anything in the house, and [Navidrome or Spotify](music.md) for music.

## Names you will meet

The pages say "the brain". Commands, files and settings made before that word was chosen say "backend". They are the same thing.

- `nova-backend` is the brain's service: `systemctl status nova-backend` says how it is, and `journalctl -u nova-backend` shows its log.
- `nova-satellite` is a Pi's service. It runs as your own user, so its commands take `--user`: `journalctl --user-unit nova-satellite`.
- `backend.py` and `satellite.py` are the two programs those services run. On a PC or a Mac the satellite runs inside Nova's app. A phone's app is a program of its own, in `android/`, which speaks to the brain as they do.
- `voice_assistant` is the Python package that holds everything else. Every log line names the part of it that wrote the line, such as `voice_assistant.brain`.
- `backend.address` and `NOVA_BACKEND_TOKEN`, in a satellite's own files, are the brain's address and that satellite's password.

## Why it is built this way

Each bigger choice has a short record of what was decided and what else was considered: see [the decisions](decisions/README.md).
