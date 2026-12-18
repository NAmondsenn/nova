# How it works

```
 on the satellite                                           over the tailnet                on the brain
microphone ─► wake word ─► sends what you say ────────────────────────────────► Nemotron ─► local command, or Claude ─► action ─► Piper ─► speaker
               (openWakeWord)                              <───── the voice ──────  (hears as you speak)                (timers, music, ...)
                                                                                    (Silero says when you've stopped)
```

- `satellite.py` runs the satellite: it listens, sends the recording to the brain as it's made, and plays what comes back.
- `backend.py` runs the brain: it hears each satellite's recording, works out the answer, and sends the speech back. Each satellite connects with a password of its own.
- `voice_assistant/` holds everything else, one module per job. On the brain, `brain.py` holds what every satellite shares, and gives each one connected a session of its own (`session.py`), which answers it through `remote.py`, the satellite as the brain sees it. `conversation.py` works out each reply: `intents.py` the commands handled locally, `llm.py` Claude, and `actions.py` everything Nova can do - each tool Claude is offered, declared beside the code which carries it out. `vad.py`, `speech_to_text.py` and `text_to_speech.py` handle speech, and `clock.py`, `music.py` with `navidrome.py` and `spotify_controller.py`, `home_assistant.py`, `volume.py` and `weather.py` are the features themselves. On a satellite, `microphone.py` and `speaker.py` own the audio devices, `wake_word.py` hears "Hey Nova", and `fallback.py` rings the timers and alarms from its copy while the brain can't be reached. Between the two, `satellite_link.py` keeps the connection, and `protocol.py` says what goes over it and how each end proves the password.
- The microphone is opened once and never closed, keeping the last few seconds of audio, so nothing said straight after "Hey Nova" is lost. Nemotron on the brain hears the recording as it's made, so it's mostly worked out the words by the time you stop talking. The speaker is opened once too, and everything that plays goes through it, so a timer or alarm can be stopped the moment you speak.

The reasons behind the bigger choices are in [docs/decisions/](decisions/).
