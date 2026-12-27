# Licences

This page says which licence Nova's own code is under, and the terms of what is not Nova's: the models and programs its set-up downloads, and the few things in the repository that came from elsewhere. It is not legal advice.

Nova's own code is under the [MIT licence](../LICENSE). That does not cover anything below. **Two of the downloads are for non-commercial use only: the voice, and openWakeWord's models.**

## What set-up downloads

Set-up and the installers fetch these to your own machine, and each keeps its own terms. None of them is in this repository.

| What | Used for | Its licence |
|---|---|---|
| The voice `en_US-hfc_female-medium` | Nova's speech | Its [model card](https://huggingface.co/rhasspy/piper-voices/blob/v1.0.0/en/en_US/hfc_female/medium/MODEL_CARD) names a CC BY-NC-SA 4.0 dataset, so treat it as non-commercial use only |
| openWakeWord's own models: the stock wake words, and the two every wake word runs on | The wake word, if you chose a stock one (Hey Jarvis, Alexa, Hey Mycroft or Hey Rhasspy); the two others always | CC BY-NC-SA 4.0: non-commercial use only |
| Nemotron Speech Streaming | Speech to text | [NVIDIA Open Model License](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/) |
| Parakeet TDT 110M | Speech to text, for a lone word Nemotron misses | CC BY 4.0, by NVIDIA |
| Silero VAD | Telling speech from silence | MIT |
| Piper | The program which speaks | MIT; the espeak-ng inside it is GPL-3.0-or-later |
| speexdsp | Taking Nova's own sound out of what a microphone hears | BSD-3-Clause |
| raspotify, if you chose it on a Pi | A Spotify speaker | MIT |

Whether a wake word model you train yourself with openWakeWord's code and data carries the same terms as its own models is not settled by its maintainers: treat it as non-commercial too unless you know better. A model from a hosted trainer keeps that trainer's own terms.

Python packages come from PyPI, each under its own licence, which pip keeps beside it in Nova's Python environment. Most are under MIT, BSD or Apache-2.0. The ones that ask more are `soxr` (LGPL-2.1-or-later), the sound library inside `soundfile` on a PC and a Mac (LGPL), and `certifi` and `tqdm` (MPL-2.0). What a brain or a Pi takes from Debian or Raspberry Pi OS, `ffmpeg` among it, is under the licences those give it, in `/usr/share/doc`.

## What is in this repository and is not Nova's

- **Two fonts**, both under the SIL Open Font License 1.1, each with its licence beside it in `voice_assistant/web/`: Outfit (`Outfit-OFL.txt`) and Bricolage Grotesque (`BricolageGrotesque-OFL.txt`). The phone's app has Outfit in it too, with the same licence, in `android/app/src/main/`.
- **One recording of the voice above**, `sounds/cant_reach_server.wav`, which a satellite plays until its brain has sent one. Treat it as non-commercial, as the voice is.

## What is in the phone's app

Nova's app for Android, `nova-phone.apk`, has these in it besides Nova's own code:

| What | Used for | Its licence |
|---|---|---|
| AndroidX WebKit 1.18.0, and the small libraries it needs | Showing the settings page inside the app | Apache-2.0 |
| ONNX Runtime 1.28.0, by Microsoft, and the libraries built into it | Listening for the wake word on a drive | MIT; what is built into it keeps its own terms, which its [notices](https://github.com/microsoft/onnxruntime/blob/v1.28.0/ThirdPartyNotices.txt) list |
| Kotlin's standard library | What the app's code is written with | Apache-2.0 |
| Outfit | Its letters | SIL Open Font License 1.1, as above |
| Everything in `sounds/` | The alarm, the timer and the other sounds | Nova's own, but for the one recording above: treat that as non-commercial |

The models it listens for its wake word with aren't in it. It gets them from your own brain, and they keep the terms above.

## Sounds

Everything in `sounds/` but the recording above was made for Nova. `scripts/make_sounds.py` makes the alarm, the timer, the announcement, the chime and the volume beep, in three kinds each, from sums alone: no recording goes into them.
