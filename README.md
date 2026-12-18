# Nova

A self-hosted voice assistant, with a Raspberry Pi in each room to talk to. Say "Hey Nova", ask for something, and it answers out loud - timers, reminders, alarms, music from your own Navidrome server or Spotify, the lights through Home Assistant, your calendar from Google, the weather, and general questions through Claude. Everything stays on your own network except what goes to Claude - your words, what Nova remembers about you, your timers and lights, and what it reads from Home Assistant for you - and Spotify, your calendar, which is read from Google, and the notifications and rings sent to the Mac, tablet and phone through the Home Assistant app, which go by its push service.

It's built in two halves - see [docs/decisions/0006](docs/decisions/0006-the-pi-as-a-satellite.md). The **brain** runs on a home server (a container on PVE2) and does everything which thinks: speech-to-text, Claude, the voice, music, Home Assistant, timers, memory and the settings page. A **satellite** is a Raspberry Pi in a room, which only hears and speaks: its microphone, speaker and wake word. One brain looks after any number of satellites.

The guides are in [docs/](docs/):

- [What it can do](docs/what-it-can-do.md)
- [How it works](docs/how-it-works.md)
- [The brain](docs/install/brain.md)
- [A satellite](docs/install/pi.md)
- [The PC](docs/install/pc.md)
- [The Mac](docs/install/mac.md)
- [The wake word model](docs/wake-word.md)
- [Music](docs/music.md)
- [Home Assistant](docs/home-assistant.md)
- [The calendar and journeys](docs/calendar-and-journeys.md)
- [ntfy, for alerts and your phone](docs/notifications-and-approvals.md)
- [Football](docs/football.md)
- [The settings page](docs/settings-page.md)
- [Configuring](docs/configuration.md)
- [Updating and removing](docs/updating-and-removing.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Setting up the clock display](docs/clock-display.md)
- [Development](docs/development.md)

## Licence

Nova's own code is under the [MIT licence](LICENSE).

Piper, the voice and the speech models aren't part of Nova and aren't covered by that licence. `setup.sh` and openWakeWord download them to your own machine, and each keeps its own terms:

| What | Used for | Its licence |
|---|---|---|
| The voice `en_US-hfc_female-medium` | Nova's speech | Its [model card](https://huggingface.co/rhasspy/piper-voices/blob/v1.0.0/en/en_US/hfc_female/medium/MODEL_CARD) names a CC BY-NC-SA 4.0 dataset, so treat it as non-commercial use only |
| openWakeWord's own models: "Hey Jarvis" and the rest, and the two every wake word runs on | The wake word: "Hey Jarvis" until you add your own, the two others always | CC BY-NC-SA 4.0: non-commercial use only |
| Nemotron Speech Streaming | Speech to text | [NVIDIA Open Model License](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/) |
| Parakeet TDT 110M | Speech to text, for a lone word Nemotron misses | CC BY 4.0, by NVIDIA |
| Silero VAD | Telling speech from silence | MIT |
| Piper | The program which speaks | MIT; the espeak-ng inside it is GPL-3.0-or-later |

A wake word model you train with openWakeWord's notebooks carries CC BY-NC-SA 4.0 too.
