"""Only in the blind-test build (scripts/flavor.py): made-up sound fed straight
in, permissions that can be made to be missing, and shorter waits for a meeting
left running. No system permission is asked for and nothing is captured.

Set with blind-test.json in this build's data folder (~/.local/share/deban-blind):

    {"computer_audio": "/path/others.wav", "microphone_audio": "/path/me.wav",
     "loop": false,
     "denied": ["computer", "microphone"],
     "seconds": {"gone": 20, "quit": 30, "long": 120, "idle": 0, "answer": 60, "again": 120, "remind": 90}}

Every part may be left out. The sound files are 16 kHz, mono, 16-bit WAV (for
example `say -o me.wav --data-format=LEI16@16000 "..."`). Sound and "denied" are
read at each meeting's start, "seconds" when Deban starts. Without a file, or
past its end, a channel is silent. "idle": 0 asks without waiting for the
computer to be left alone.
"""
import json
import threading
import time
import wave

import numpy as np

from app import config
from app.audio.base import SAMPLE_RATE, AudioSource

SETTINGS = "blind-test.json"
BLOCK = SAMPLE_RATE // 10
WAITS = {"gone": "gone_after", "quit": "quit_after", "long": "long_after", "idle": "idle_after",
         "answer": "answer_within", "again": "ask_again_after", "remind": "remind_after"}


def settings() -> dict:
    path = config.DATA_DIR / SETTINGS
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))  # a mistake in it is an error, not silence


def read_sound(path) -> np.ndarray:
    with wave.open(str(path), "rb") as handle:
        if (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise ValueError("the sound file must be 16 kHz, mono, 16-bit")
        return np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype(np.float32) / 32768


class FedSound(AudioSource):
    """Stands where the Mac app's capture does, and behaves as it does when a
    permission is missing: the computer's channel is silence, the microphone's
    nothing at all, and each is said once."""

    def __init__(self, chosen: dict):
        self.note = None
        self.denied = set(chosen.get("denied") or [])
        self.loop = bool(chosen.get("loop"))
        silent = np.zeros(0, dtype=np.float32)
        self.sound = {channel: read_sound(chosen[name]) if chosen.get(name) else silent
                      for channel, name in (("sys", "computer_audio"), ("mic", "microphone_audio"))}
        if "computer" in self.denied:
            self.sound["sys"] = silent
        self.channels = ["sys"] if "microphone" in self.denied else ["sys", "mic"]
        self.stopped = threading.Event()
        self.blocks = 0
        self.said = False

    def start(self):
        self.began = time.monotonic()

    def read(self):
        if not self.said and self.note:
            self.said = True
            if "computer" in self.denied:
                self.note("computer-denied")
            if "microphone" in self.denied:
                self.note("mic-missing")
        channel = self.channels[self.blocks % len(self.channels)]
        number = self.blocks // len(self.channels)
        self.blocks += 1
        if self.stopped.wait(max(0.0, self.began + number * BLOCK / SAMPLE_RATE - time.monotonic())):
            return None
        sound, block = self.sound[channel], np.zeros(BLOCK, dtype=np.float32)
        if len(sound):
            start = number * BLOCK
            part = sound[np.arange(start, start + BLOCK) % len(sound)] if self.loop else sound[start:start + BLOCK]
            block[:len(part)] = part
        return channel, block

    def stop(self):
        self.stopped.set()


def install():
    from app.audio import desktop
    from app.lifecycle import Lifecycle

    desktop.create_source = lambda mic_wanted=None: FedSound(settings())
    for name, seconds in (settings().get("seconds") or {}).items():
        setattr(Lifecycle, WAITS[name], float(seconds))
