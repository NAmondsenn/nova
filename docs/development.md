# Development

## Exact package versions

`requirements.txt` says what a satellite needs; `requirements.lock` says what's known to work on the Pi; and `requirements-backend.txt` is the brain's, all of them exact. To install exactly those (Python 3.13 only):

```bash
venv/bin/pip install --no-deps -r requirements.lock           # a satellite
runuser -u nova -- venv/bin/pip install --no-deps -r requirements-backend.txt    # the brain, from root
```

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

All three also run on GitHub for every push (`.github/workflows/checks.yml`), along with a check of every pinned list of packages - `requirements.lock`, the satellite's, `requirements-backend.txt`, the brain's, `requirements-pc.txt` and `requirements-mac.txt`, the computers', and `requirements-dev.txt` - for packages with known security problems, which is also run once a week, as those turn up without the code changing. The scripts in `scripts/manual/` need real hardware or accounts, so they're run by hand, and `scripts/soak_monitor.py` keeps an eye on a long-running assistant - [docs/release-checklist.md](release-checklist.md) names each and says when to use it. Before changing the speech-to-text model, record yourself with `scripts/record_samples.py`, to measure the models on. `scripts/record_wake_samples.py` records "Hey Nova", a film and you talking, to train a voice check on - a check that it's your voice saying "Hey Nova", to tell it from a film's - and `scripts/train_voice_check.py` trains it on those and on the wake clips you've labelled, saving it in the satellite's data folder, never in the repository.
