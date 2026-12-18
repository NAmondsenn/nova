# The wake word model

"Hey Nova" is a custom [openWakeWord](https://github.com/dscripka/openWakeWord) model, `models/hey_nova.onnx`. It isn't in this repository, and none comes with Nova, so you train one or supply your own. Only satellites listen for it.

**Without it**, Nova still starts, but the satellite listens for openWakeWord's own stock "Hey Jarvis" instead - saying "Hey Nova" does nothing - until `models/hey_nova.onnx` is there. Its log says `No wake word model at ...` as it starts, and setup says the same.

**To train one**, openWakeWord has an automated training utility: a Google Colab notebook which makes a model in under an hour, though its README warns that the model may do poorly in some settings, and a fuller notebook, `notebooks/automatic_model_training.ipynb` in openWakeWord's repository, which can make a better one but needs more development experience. Its README, under "Training new models", has both. Nova needs the `.onnx` file.

**To supply your own**, copy the file into `models/` on each satellite, before running `setup.sh` or after (then restart the satellite). Name it after the wake word, in lower case with each space an underscore, so "Hey Nova" is `hey_nova.onnx`. For another phrase, give `assistant.wake_word` that phrase on the satellite - setup asks for it - and name the model to match, as `hey_computer.onnx` for "Hey Computer". The brain takes the wake word off the front of what it hears using its own `assistant.wake_word`, so give it the same phrase.

Keep a copy of the file somewhere safe, as nothing else has it.
