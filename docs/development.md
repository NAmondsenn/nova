# Development

This page is for anyone reading or changing Nova's code: where things are, how to run the tests, and what they do and do not show.

## Before you start

- Python 3.11 or newer. The code keeps to what 3.11 can do, and the tests run on 3.11 and 3.13.
- Node 22, only for the web pages' tests.
- No microphone, speaker, account or key, and no brain. The tests run on any Linux machine with git.

## Where things are

- `backend.py` starts the brain and `satellite.py` a satellite. Everything else is in `voice_assistant/`, one module for each job.
- **On the brain**, `brain.py` holds what every satellite shares and gives each one connected a session (`session.py`), which hears and answers it through `remote.py`, the brain's side of the connection. `conversation.py` decides how each request is answered: `intents.py` recognises the everyday commands, `llm.py` asks Claude, and `actions.py` has everything Nova can do, each beside what Claude is told of it.
- **On a satellite**, `microphone.py` and `speaker.py` own the sound devices, `wake_word.py` listens for the wake word, and `fallback.py` rings the timers and alarms while the brain cannot be reached.
- **Between the two**, `satellite_link.py` keeps the satellite connected, and `protocol.py` says what crosses.
- The settings page is `settings_page.py`, with its scripts and styles in `voice_assistant/web/`.
- `config.yaml` has every setting with its default and a comment. The reasons behind the bigger choices are in [the decision records](decisions/README.md).

## Running the tests

From Nova's folder, in a Python environment of its own:

1. Install what the tests need, which is this one list:

   ```bash
   python3 -m venv ~/nova-tests
   . ~/nova-tests/bin/activate
   pip install -r requirements-dev.txt
   ```
2. Run the tests, and `ruff`, which looks for mistakes without running anything:

   ```bash
   python -m pytest
   ruff check .
   ```
3. Run the web pages' tests, which need nothing installed but Node:

   ```bash
   node --test tests/web/*.test.mjs
   ```

**On a machine that also runs Nova**, the tests leave its settings and its saved data alone: before anything of Nova's is loaded, `tests/conftest.py` puts both folders somewhere temporary for the whole run. Only if you have set `NOVA_DATA` or `NOVA_CONFIG` yourself are those folders used, so do not point them at a real install.

## What the tests show, and what they do not

The tests run on Linux, with stand-ins for the microphone, the speaker, Claude and everything else Nova talks to. They show that Nova's own logic is right. They cannot show that Windows, macOS or a sound card does what the stand-in does. Five workflows on GitHub's machines (`.github/workflows/`) go further:

| Workflow | When it runs | What it does |
|---|---|---|
| Checks (`checks.yml`) | Every push and pull request | `ruff`, the tests on Python 3.11 and 3.13, and the web pages' tests. Then it looks up the pinned packages for known security faults, and does that part again every Monday. |
| Installers (`installers.yml`) | Changes to the installers, the PC's and the Mac's code or what they need, and by hand | On Windows and on an Apple silicon Mac: checks that every installer script can be read, builds Nova's app, loads the PC's and the Mac's code, then installs Nova and removes it. |
| Bare brain (`bare-brain.yml`) | When a file it tests changes, or by hand | Sets a brain up in an empty Debian 13 container, and checks that set-up stops with one sentence where a brain cannot run. |
| Phone app (`phone-app.yml`) | When a file it is made of changes, or by hand | Runs the phone app's tests, builds the app, and signs it with a key made for that build and thrown away, to see that it can be. Only when started by hand on main, it also signs it with the real key and publishes it as a release of its own, such as `phone-2`. |
| Release (`release.yml`) | When a tag such as `v1.0.0` is pushed | Runs Checks, makes sure the tag is one Update Nova would move a brain to, and publishes the release with its notes from the changelog. |

None of them hears or speaks, answers a question from Windows or macOS, has an ordinary Windows account, or runs the brain as a service. Those are checked by hand: [the release checklist](release-checklist.md) has each check, says how a release is made, and says when to use the scripts in `scripts/manual/`.

## The lists of packages

| File | Who installs it |
|---|---|
| `requirements-backend.txt` | The brain, on Python 3.13. Exact versions. |
| `requirements.lock` | A Pi on Python 3.13. Exact versions. |
| `requirements.txt` | A Pi on another Python. What a satellite needs, as ranges, so pip takes the newest that fit. |
| `requirements-pc.txt` | A PC. Exact versions. |
| `requirements-mac.txt` | A Mac. Exact versions. |
| `requirements-dev.txt` | The tests, here and on GitHub. Exact versions. |

Set-up, the installers and Update Nova install the right one by themselves.

## Changing something

Issues are welcome. Nova is one person's project, so a pull request may wait: run the tests and `ruff` first, and say what you saw go wrong or what you want Nova to do.

## Good to know

- `scripts/record_samples.py` records you saying a list of things through Nova's own microphone, to measure a speech model on before changing it.
- `scripts/latency_report.py`, run on the brain, says how long each part of an answer usually takes.
- Nova's icons are drawn by `scripts/make_icons.py`, from the code that draws the orb on the screen.
- [The wake word](wake-word.md#waking-only-for-your-voice) covers the recordings and the training of a voice check.
