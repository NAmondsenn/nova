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
- [Setting up the clock display](docs/clock-display.md)

## Installing

### Exact package versions

`requirements.txt` says what a satellite needs; `requirements.lock` says what's known to work on the Pi; and `requirements-backend.txt` is the brain's, all of them exact. To install exactly those (Python 3.13 only):

```bash
venv/bin/pip install --no-deps -r requirements.lock           # a satellite
runuser -u nova -- venv/bin/pip install --no-deps -r requirements-backend.txt    # the brain, from root
```

## Running it

As a service (the usual way, once `setup.sh` has installed it). On a satellite:

```bash
systemctl --user restart voice-assistant
```
```bash
journalctl --user-unit voice-assistant -f
```

and on the brain, as root:

```bash
systemctl restart nova-backend
```
```bash
journalctl -u nova-backend -f
```

Or by hand, to watch what it's doing - `satellite.py` on a satellite, and `backend.py` on the brain (as its user, from root, with the service stopped):

```bash
venv/bin/python satellite.py                         # a satellite
runuser -u nova -- venv/bin/python backend.py        # the brain
```

Logs are in `~/.local/share/nova/logs/` - `smart_assistant.log` on a satellite and `backend.log` on the brain - trimmed at 5 MB, each with a `latency.jsonl` beside it. The brain's has how long each stage of every interaction takes, summarised by (on the brain, as its user, with `runuser -u nova -- ` in front):

```bash
venv/bin/python scripts/latency_report.py
```

A satellite's has, for each wake word, how long until the first of the reply reached it - the whole wait, as the user hears it - a line of JSON each, which the report doesn't summarise.

If something isn't working, [docs/troubleshooting.md](docs/troubleshooting.md) goes through it by symptom.

## Developing

The tests run anywhere - on a PC without a microphone, speaker or any of the heavy packages - since `tests/conftest.py` stands in for the hardware and network ones. The few packages they do need are listed in `requirements-dev.txt`:

```bash
pip install -r requirements-dev.txt
```
```bash
python -m pytest
```
```bash
ruff check .
```

The web pages' scripts have tests of their own, run with Node 22 and nothing to install: `node --test tests/web/*.test.mjs`.

All three also run on GitHub for every push (`.github/workflows/checks.yml`), along with a check of every pinned list of packages - `requirements.lock`, the satellite's, `requirements-backend.txt`, the brain's, `requirements-pc.txt` and `requirements-mac.txt`, the computers', and `requirements-dev.txt` - for packages with known security problems, which is also run once a week, as those turn up without the code changing. The scripts in `scripts/manual/` need real hardware or accounts, so they're run by hand, and `scripts/soak_monitor.py` keeps an eye on a long-running assistant - [docs/release-checklist.md](docs/release-checklist.md) names each and says when to use it. Before changing the speech-to-text model, record yourself with `scripts/record_samples.py`, to measure the models on. `scripts/record_wake_samples.py` records "Hey Nova", a film and you talking, to train a voice check on - a check that it's your voice saying "Hey Nova", to tell it from a film's - and `scripts/train_voice_check.py` trains it on those and on the wake clips you've labelled, saving it in the satellite's data folder, never in the repository.

When picking work back up after a break, start with [docs/roadmap.md](docs/roadmap.md).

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
