"""
Works out what openWakeWord makes of a fixed sound, for WakeWordTest.kt to hold the phone's own
copy of it to. It needs openWakeWord 0.6.0 and its models, which the Python of a Nova satellite
which listens for a wake word has. From the top of the repository:

    venv/bin/python -I android/make_wake_expected.py > android/app/src/test/resources/wake_expected.json
"""

import json
import math
import os

import numpy as np
import openwakeword
from openwakeword.model import Model

RATE = 16000
CHUNK = 1280
MODELS = os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models")


def signal() -> np.ndarray:
    """
    Returns:
        Four seconds of a rising tone in noise, the same to the sample in WakeWordTest.kt.
    """
    samples, s = [], 1
    for i in range(4 * RATE):
        t = i / RATE
        s = (1103515245 * s + 12345) % 2 ** 31
        noise = (s >> 16) % 2001 - 1000
        samples.append(math.floor(6000 * math.sin(2 * math.pi * (200 + 300 * t) * t) + 0.5) + noise)
    return np.array(samples, dtype=np.int16)


model = Model(wakeword_models=[os.path.join(MODELS, "hey_jarvis_v0.1.onnx")], inference_framework="onnx")
name = next(iter(model.models))
audio = signal()
scores = [float(model.predict(audio[i:i + CHUNK])[name]) for i in range(0, len(audio), CHUNK)]
features = model.preprocessor.get_features(16)[0]
print(json.dumps({"scores": scores, "features": [[round(float(x), 5) for x in row] for row in features]}))
