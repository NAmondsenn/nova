# The wake word model

This page says which wake word a satellite listens for, how to make a model for "Hey Nova" or a phrase of your own, how to put it on a satellite or change your mind later, and how to have Nova wake only for your voice.

## Before you start

- A Raspberry Pi listens for a wake word all the time, and an Android phone does [in the car](#on-a-phone-in-the-car), in hands-free. The PC's and the Mac's apps listen when you press a key.
- Each Pi has a wake word of its own, chosen when it is set up. Two Pis may have different ones.
- Nova comes with no model for "Hey Nova". These pages say "Hey Nova" in their examples; yours is the wake word you chose.

Where to go:

- To choose or check a wake word: [Which wake word you have](#which-wake-word-you-have).
- To make a model: [Making "Hey Nova", or any phrase](#making-hey-nova-or-any-phrase).
- Set-up's choice 5, "A model of your own": [Putting your model on a new Pi](#putting-your-model-on-a-new-pi).
- The settings page says a wake word "is standing in": [Changing the wake word later](#changing-the-wake-word-later).
- To have a phone hear "Hey Nova" in the car: [On a phone, in the car](#on-a-phone-in-the-car).

## Which wake word you have

Set-up on a Pi asks `Wake word, by its number` and offers:

1. Hey Jarvis
2. Alexa
3. Hey Mycroft
4. Hey Rhasspy
5. A model of your own

The first four are the stock wake words of [openWakeWord](https://github.com/dscripka/openWakeWord), the program Nova listens with. Set-up fetches their models, so they work at once and need nothing from you. They are the normal choice, and you can move to a model of your own later.

To see what a Pi listens for, open the settings page, under Satellites. While it is connected and waiting, its row says, for example, `Listening for “Hey Jarvis”`.

## Making "Hey Nova", or any phrase

What you need at the end is one `.onnx` file: an openWakeWord model for your phrase. A model made for another wake-word program does not load.

The author of Nova has used only the first of the routes below, in the summer of 2026. The model they trained there, for "Hey Atlas", caught about six in ten; the "Hey Nova" they use every day is one from its library, picked for its good figures. Nobody working on Nova has run the others.

What else is said of each comes from the projects' own pages and issue threads, as read on 1 and 2 December 2026, and may have changed since. None is promised to work. They are in the order of how well each seemed to work then.

1. **A hosted trainer, and its library.** The site openwakeword.com trains a model for a phrase you type, and has a library of models its users have shared, with several for "Hey Nova". You need an account there. A download from the library was free once signed in; training needed a card, and a standard job was 6 Swiss francs and up to about four hours. The recall the site shows for its models varies widely. Its [licence page](https://openwakeword.com/license) and [terms](https://openwakeword.com/terms) say every model from it, trained or downloaded, is for personal and non-commercial use only, and nothing in them lets you pass a file on to anyone else. A model from there is yours to use and not to share, which is why none comes with Nova.
2. **A community notebook on Google Colab.** Two people have published patched copies of openWakeWord's training notebook: [openwakeword-colab-2026](https://github.com/alfiedennen/openwakeword-colab-2026) and [openwakeword-colab-toolkit](https://github.com/saintpete/openwakeword-colab-toolkit). You need a Google account. Their authors report 75 to 90 minutes on a paid session (Colab Pro, about 10 US dollars a month) and one and a half to two and a half hours on a free one, which can end part way through. The second gives an `.onnx` file with an `.onnx.data` file beside it, which have to be folded into one. Each author reports a model that worked for them. The newest report found from anyone else was a failure: [a fork of the first](https://community.home-assistant.io/t/colab-notebooks-to-train-your-custom-openwakeword-or-microwakeword/1026635) stopped at its first step for two people, in September and November 2026, once Colab's Python was newer than a package it needs allows. Colab moving on is what breaks these, so allow a spare day.
3. **A computer of your own.** [hawake-wakeword](https://github.com/IT-BAER/hawake-wakeword) is a copy of openWakeWord's training code with a web page in front. Its README asks for Python 3.11 and about 25 GB of disk. A graphics card is optional, but the one run reported took two and a quarter hours on a desktop that had one, so a small machine without one, a Pi among them, is out.
4. **openWakeWord's own notebook.** Its README links a Colab notebook, and [Home Assistant's page on wake words](https://www.home-assistant.io/voice_control/create_wake_word/) links the same one. As published it did not run on Colab: issues [296](https://github.com/dscripka/openWakeWord/issues/296) and [331](https://github.com/dscripka/openWakeWord/issues/331) were open with no reply from its maintainer, and the fix offered in [pull request 359](https://github.com/dscripka/openWakeWord/pull/359) was not merged.

### Try it before you trust it

`scripts/manual/check_wake_word.py` listens through the Pi's microphone and counts each time the model hears its phrase, with how sure it was. It plays nothing and keeps no recording.

1. On a Pi that is already set up, do steps 1 and 2 of [Changing the wake word later](#changing-the-wake-word-later).
2. In the `nova` folder, stop the satellite, so that Nova does not answer as well, and run the check:

   ```bash
   systemctl --user stop nova-satellite
   venv/bin/python scripts/manual/check_wake_word.py
   ```
3. It prints `Say 'Hey Nova' as many times as you like.` If it names "Hey Jarvis" there, it did not find your file.
4. Say the phrase from where you will stand, near and far. Each one it hears prints a line starting `Detected:`. Count the ones it missed.
5. Leave it listening while people talk or a television plays, with nobody saying the phrase, and count the lines it should not have printed.
6. Press Ctrl+C for the summary, then start the satellite: `systemctl --user start nova-satellite`.

The check judges at the setting in the Pi's own files, 0.5 as installed, or at `--sensitivity` if you give one. The running satellite uses "How sure Nova must be it heard its wake word" from the settings page, under Sound and voice.

## Putting your model on a new Pi

Name the file after the words it listens for, in lower case, with an underscore for each space: "Hey Nova" is `hey_nova.onnx`, and "Hey Computer" is `hey_computer.onnx`. Keep a copy somewhere safe: nothing else has it.

1. Before you run set-up, copy the file into the Pi's home folder, for example from the computer that has it with `scp hey_nova.onnx you@kitchen:`. Set-up looks in the home folder, `/tmp`, `/mnt` and `/media`, and up to two folders down in each, for a file whose name starts with `hey_nova` and ends with `.onnx`.
2. Follow [A Raspberry Pi](install/pi.md). At `Wake word, by its number` answer `5`.
3. At `The words your model listens for`, type the phrase, or press Enter for "Hey Nova".
4. Under "Wake word model", set-up asks `Use /home/you/hey_nova.onnx? (y/n)`. Press Enter. It prints `✓ Copied /home/you/hey_nova.onnx to models/hey_nova.onnx`.

If set-up finds no file, it prints a line starting `✗ No hey_nova.onnx found for "Hey Nova".` and the Pi listens for "Hey Jarvis" until the file is there: put it in by step 1 of the next part and restart the satellite.

## Changing the wake word later

This is for a Pi that is already set up, whether you are moving to a model of your own, to a stock word, or putting in a file set-up did not find. Everything is on that Pi, as its own user. Nothing is changed on the brain: each satellite tells the brain what it listens for.

1. For a model of your own, copy the file to `models/` in the `nova` folder, under its name: `models/hey_nova.onnx`. A stock word needs no file.
2. Open the Pi's own settings, `~/.config/nova/config.yaml`, and give `wake_word` the phrase, adding the two lines if they are not there. With no such line the Pi is set to "Hey Nova".

   ```yaml
   assistant:
     wake_word: "Hey Nova"
   ```
3. Restart the satellite: `systemctl --user restart nova-satellite`.
4. Check its log, `journalctl --user-unit nova-satellite -n 30`, for a line ending `Listening for 'Hey Nova'...`, and its row on the settings page, under Satellites, for `Listening for “Hey Nova”`.

If the file is missing or misnamed, the log has a line starting `No wake word model for 'Hey Nova'`, the Pi listens for "Hey Jarvis" in its place, and its row on the settings page says `“Hey Jarvis” is standing in, as this satellite has no model for the wake word it was set up with.`

## On a phone, in the car

In [hands-free](install/phone.md#hands-free) Nova's app on an Android phone listens for "Hey Nova", on the phone itself. It is always "Hey Nova" there: the stock wake words are for a Pi alone.

- **Its model is on the brain**, and each phone fetches it from there: `phone-wake/hey_nova.onnx` in Nova's data folder. [Putting the model on the brain](install/phone.md#putting-the-model-on-the-brain) has the lines to type. It can be the same file as your Pi's or another one. The two are kept apart, and an update touches neither.
- **How sure it must be** is a setting of its own, "How sure the phone must be it heard Hey Nova", on the settings page, under Hands-free. The Pi's two settings do nothing there, and what plays in a room at home doesn't count.
- **Nova takes its own voice out** of what the phone hears, so "Hey Nova" can stop an answer. It can't do that with music, which another app plays, so loud music in the car makes "Hey Nova" harder to hear.
- **A model taught in a car helps.** One which was only ever taught in quiet rooms misses you more often over the road and your music. If you train one, give it recordings of yourself saying "Hey Nova" in your own car, driving and with music on, made with the phone where it usually is. Nothing in Nova does that for you, and such a model is for the phone: leave the Pi its own.
- **There is no voice check on a phone.** Anyone in the car can wake Nova.

## Licences

openWakeWord's code is under Apache-2.0. Its stock models, the four wake words among them, are under CC BY-NC-SA 4.0: non-commercial use only. Whether a model you train yourself with its code and data carries the same terms is a question its maintainers have been asked and have not answered, so treat your own as non-commercial too unless you know better. This is not legal advice; [Licences](licences.md) lists everything Nova downloads.

## What a wake word can and cannot do at a Pi

"Hey Nova" is heard over music Nova plays. Over Nova's own voice it is heard only with a microphone whose clock keeps time with the speaker's: one device that is both, or a microphone with its own echo cancelling. `scripts/manual/measure_cut_in.py` tells you which you have. It plays sound in the room and records the room, so run it only when you mean to: [the release checklist](release-checklist.md#the-manual-scripts) says how.

While something else plays in the Pi's room, the wake word has to be surer. The setting is "How sure Nova must be it heard its wake word while something's playing in the room", on the settings page, under Sound and voice. While Home Assistant shows a media player playing in the room the Pi is in, the higher of this and "How sure Nova must be it heard its wake word" is used, because speech in a film can sound like the wake word. Nova's own music does not count. The cost is that a wake word said quietly or from far off, which would wake Nova in a silent room, may not wake it then: the Pi's log has a line for each, starting `Heard 'Hey Nova'` and saying `but something's playing in the room`. Without Home Assistant, or before Nova knows which room the Pi is in, the bar is never raised. [Decision 0010](decisions/0010-media-aware-wake-word.md) has the reasoning.

## Waking only for your voice

A voice check is a small model, trained on the Pi from recordings of you, which scores each wake word for how sure it is that the voice is yours. With one, a wake word from a film, or in someone else's voice, is ignored. [Decision 0011](decisions/0011-the-voice-check.md) has the design.

A new install has none, so any voice wakes Nova. Until a check has been trained on a Pi, the setting "How sure Nova must be it's your voice", on the settings page under Sound and voice, does nothing, and the page says so beneath it.

Everything below is on the Pi, as its own user, in the `nova` folder. The recordings and clips are of your voice: they stay on the Pi, in `~/.local/share/nova/voice-samples`, readable by you only, and are never sent anywhere.

1. Record yourself. This listens through the microphone, and plays Nova's short blip before each take.

   ```bash
   systemctl --user stop nova-satellite
   venv/bin/python scripts/record_wake_samples.py hey-nova --count 30 --label close
   venv/bin/python scripts/record_wake_samples.py film --seconds 300
   venv/bin/python scripts/record_wake_samples.py talk --seconds 60
   systemctl --user start nova-satellite
   ```

   The first is called `hey-nova` whatever your wake word: say yours after each blip. For `film`, have a film or a video playing with nobody talking. For `talk`, talk as you usually do without saying the wake word. The numbers are the script's own example and those of the trial in decision 0011, not a rule.
2. Have the Pi keep a clip of each wake. Add these lines to `~/.config/nova/config.yaml` and restart the satellite (`systemctl --user restart nova-satellite`):

   ```yaml
   wake_clips:
     keep: true
   ```
3. Use Nova as usual for some days. Each wake leaves three seconds of sound in `~/.local/share/nova/voice-samples/wake/clips`, named for its time and score, such as `20261101-191502-0.81.wav`.
4. Listen to the clips and write `~/.local/share/nova/voice-samples/wake/labels.txt`, one clip to a line: its file name, then `pos` (you, asking Nova something), `neg` (it woke with nobody talking to it) or `drop` (not sure). The clips and this file are needed: training stops without them.

   ```
   20261101-191502-0.81.wav pos
   20261101-203317-0.66.wav neg
   ```
5. Train the check and restart the satellite:

   ```bash
   venv/bin/python scripts/train_voice_check.py
   systemctl --user restart nova-satellite
   ```

   It holds back a quarter of the clips, 20 times over, and says how many of your requests the check kept and how many false wakes it stopped. Then it saves the check as `~/.local/share/nova/voice_check.json`. A check that kept under 90% of your held-back requests is not saved.
6. Look in the Pi's log for a line starting `Waking only for your voice saying 'Hey Nova'`. On the settings page, the note under the setting has gone.
7. Take the `wake_clips` lines out again, restart the satellite, and delete the recordings and clips once you are happy with the check.

To switch the check off, set "How sure Nova must be it's your voice" to 0 on the settings page: it is used straight away. To remove it, delete `~/.local/share/nova/voice_check.json` on the Pi and restart the satellite. If a new check stops you, the one before is beside it as `voice_check.json.previous`: copy it back over `voice_check.json` and restart.

## Good to know

- A file in `models/` named for a stock word, such as `hey_jarvis.onnx`, is used in place of the stock model.
- An update leaves `models/` alone. Removing Nova can delete it, which is one more reason to keep your own copy.
- A voice check goes with the wake word model it was trained on. Change the wake word and the Pi stops using the check, with a log line starting `Couldn't use the voice check`, until you train one for the new word.
- A voice check learns you only. Anyone else saying the wake word is likely to be ignored; setting it to 0 lets them through.
- While the Pi is making a sound of its own, such as an alarm, a reply or music, the voice check is not asked, so that the wake word can always stop it.
- Speech-to-text sometimes catches the end of the wake word at the front of what you said. Nova takes it off, whichever wake word the Pi has.
