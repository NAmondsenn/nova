# The brain

Nova is installed in two roles, from the same clone of the repository. Set the brain up first, then each satellite. Both are done with `setup.sh`, which asks a few questions as it goes and is safe to run again - anything already set up is left alone, and each step says whether it was done (✓), skipped (–) or needs you (✗). The role is kept in `~/.config/nova/role`, so `update.sh` and a later `setup.sh` know which it is.

The brain is a container (or any machine) running Debian, with Python 3.13 and about 4GB of memory, on your tailnet. It needs an [Anthropic API key](https://console.anthropic.com/) and, for Spotify, Spotify Premium and a [Spotify app](https://developer.spotify.com/dashboard) for its client ID and secret, with `http://127.0.0.1:8888/callback` as its redirect URI. It has no microphone or speaker, and nothing outside your tailnet can reach it - unless you serve the settings page through Nginx Proxy Manager, which opens a port on the brain to your whole network: anything there but NPM gets a bare 403, and through NPM the page needs its password (see [At an address of your own, through Nginx Proxy Manager](../../README.md#at-an-address-of-your-own-through-nginx-proxy-manager)).

The brain never runs as root. Make it a user of its own (here `nova`, with no sudo), clone the repository as that user, and run the setup as root, from outside or inside the container - root does only the system steps (packages, the service), and everything else, including the packages in `venv/`, the models, and the settings and keys in that user's `~/.config/nova`, is done as the user who owns the clone. It refuses a clone owned by root.

```bash
runuser -u nova -- git clone https://github.com/NAmondsenn/nova.git /home/nova/nova
cd /home/nova/nova
bash setup.sh --brain          # as root
```

In order, it:

1. Checks this is Debian with Python 3.11 or newer - though the exact versions in step 2 are for Python 3.13, which Debian 13 has.
2. Installs the system packages (ffmpeg among them), makes a Python environment in `venv/`, and installs the Python packages - the exact versions in `requirements-backend.txt`.
3. Asks for the assistant's name, wake word and Spotify speaker name, saving any you change to `~/.config/nova/config.yaml`.
4. Asks for your API keys and writes them to `~/.config/nova/.env`, readable only by you. An existing one is left as it is.
5. Downloads Piper, the voice (`en_US-hfc_female-medium`), the Nemotron speech-to-text model and Parakeet (a second, small one, asked when Nemotron hears nothing in a lone word such as "Pause.") into `models/`. They're checked against pinned SHA-256 hashes, so a tampered download stops setup rather than being run. Nemotron needs about 1.5GB free, and Parakeet about 400MB more - without room for Parakeet, or the internet to fetch it, setup carries on without it. `models/` can be a link to a folder somewhere with more room, and everything follows it. openWakeWord's own models (the brain uses one for its voice activity check) are fetched by its package, into `venv/`, with no hash check of Nova's.
6. Installs the brain as the `nova-backend` system service, which runs as that user and starts at boot, and starts it.

Then let each satellite in, by its machine's name: on the settings page (see [The settings page](../../README.md#the-settings-page)), under Satellites, type it in and Add a satellite. The page shows a password for it once, so keep it for the satellite's setup. Without the page, `add-satellite` does the same, printing the password - run it as the brain's user, not root, as the passwords are kept in that user's `~/.config/nova/satellites.json`, which is where the service reads them.

```bash
cd /home/nova/nova
runuser -u nova -- venv/bin/python backend.py add-satellite kitchen
```

`remove-satellite NAME` stops letting one in, run the same way, and lets it go straight away if it's connected - as Remove does, under Satellites on the settings page. Its timers, alarms and routines move to the default satellite (the first added, unless another is made the default on the page), and its copy of the alarms is emptied if it's connected. One that isn't keeps its copy for a week, so wipe it or connect it before switching it on.

From here on, anything this README has you run on the brain which reads or writes its settings, keys or data - a `venv/bin/...` command, or a file in `~/.config/nova` or `~/.local/share/nova` - is for the brain's user, not root, whose own folders the service never looks in. Run commands with `runuser -u nova -- `, as above, and edit its files as that user, e.g. `runuser -u nova -- nano /home/nova/.config/nova/.env`. Only `systemctl`, `journalctl`, `tailscale` and the setup and update scripts are for root. Put the brain on your tailnet, where it's reached by its name and port 10400, as `nova:10400` - as root:

```bash
tailscale serve --bg --tcp 10400 tcp://localhost:10400
```

The brain itself only listens on its own machine, so that's the one way in. The brain's own settings and keys, and everything it saves, are in `~/.config/nova` and `~/.local/share/nova` on its machine, and are where the rest of this README says "the brain".
