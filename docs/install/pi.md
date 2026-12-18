# A satellite

You'll need a Raspberry Pi with Raspberry Pi OS (64-bit), a USB microphone and a speaker, on the same tailnet as the brain, and the password the settings page (or `add-satellite`) gave for it. There's no standalone mode: without its brain a satellite can only ring its timers and alarms, and say it can't reach it. The speaker and the microphone have to be two separate sound cards, and not the Pi's own HDMI or headphone output, which setup's shared audio step leaves out. For "Hey Nova" itself you'll need a wake word model of your own - see [The wake word model](../../README.md#the-wake-word-model) - or the satellite answers to "Hey Jarvis" instead.

```bash
git clone https://github.com/NAmondsenn/nova.git
cd nova
bash setup.sh
```

In order, it:

1. Checks this is Raspberry Pi OS or Debian, with Python 3.11 or newer, a speaker and a microphone.
2. Installs the system packages, makes a Python environment in `venv/`, and installs the Python packages - on Python 3.13 the exact versions in `requirements.lock`, on 3.11 the newest ones `requirements.txt` allows. Either is only what the microphone, speaker and wake word need.
3. Asks for the assistant's name, wake word, Spotify speaker name and the brain's address (`nova:10400`), saving them to `~/.config/nova/config.yaml`.
4. Says the name the brain knows this satellite by - its machine's name - and asks for the password the settings page gave for it (not shown as it's typed), writing it to `~/.config/nova/.env` as `NOVA_BACKEND_TOKEN`, readable only by you. It's the only secret a satellite holds. Left blank, the satellite won't start until it has one, which setup says - give it one later with `bash setup.sh --new-password`.
5. Looks for your wake word model (see [The wake word model](../../README.md#the-wake-word-model)) and copies it into `models/` - without one, the satellite listens for "Hey Jarvis" - and has openWakeWord download its own models, which its package keeps in `venv/`. A satellite downloads no speech or voice models - the brain does the hearing and the speaking.
6. Offers to write `/etc/asound.conf`, so the assistant and Spotify can share the speaker and microphone - in short bursts, so a sound stops quickly and the wake word reacts sooner - backing up the old one. It looks for a speaker and a microphone on two different sound cards, leaving out the Pi's own HDMI and headphone outputs, and writes nothing if it can't find both.
7. Offers to install raspotify, so the Pi shows up as a Spotify Connect speaker (see "Spotify on a satellite", under Music).
8. Sets the satellite to start at boot, as the `voice-assistant` user service, and starts it.

Each satellite is named by its own machine's name, which the brain knows its password by - the same name given to `add-satellite`. Set `backend.satellite` in `config.yaml` to use another. Either way, it must fit the rule `add-satellite` and the settings page keep to: lower-case letters, digits and hyphens, not starting or ending with a hyphen.

`bash setup.sh --yes` asks nothing, taking what it finds and the defaults; `--no-spotify` leaves Spotify out, and `--no-service` doesn't start Nova at boot. `--brain` and `--satellite` choose the role; without one, an existing install keeps its own.

To give a satellite a new password - one turned away, or a password that may have got out - press New password beside it on the settings page, under Satellites. The brain lets it go straight away, and turns it away until it has the new one, which the page shows once. Then, on the Pi, as its user:

```bash
cd nova
bash setup.sh --new-password
```

It asks for the new password (not shown as it's typed), puts it in `~/.config/nova/.env` in place of the old one, leaving the rest of the file as it was, and restarts the satellite. A Pi with a new machine, or a new SD card, is set up as above with the same name, after New password - adding it again isn't needed, and removing it would move its timers, alarms and routines to the default satellite.
