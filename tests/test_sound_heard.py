"""Whether a meeting has had any sound from the computer, for the hint shown while there are no captions."""
import pathlib
import tempfile
import unittest

from test_erase import PRELUDE as APP
from test_data_layer import run


class SoundTests(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(APP + code, pathlib.Path(data_dir))

    def test_only_sound_from_the_computer_while_recording_counts(self):
        out = self.run_app("""
from app.events import bus
import numpy as np
events, _ = bus.subscribe()
quiet, loud = np.zeros(1600, dtype=np.float32), np.full(1600, 0.1, dtype=np.float32)

def feed(channel, samples):
    pipeline.receive_native_audio(pipeline.meeting_id, channel, samples)
    return pipeline.snapshot()["sys_heard"]

client.post("/api/meeting/start", json={"consent": True})
out = {"all silent": [feed("sys", quiet), feed("mic", quiet)], "only the microphone": feed("mic", loud)}
client.post("/api/meeting/pause")
out["while paused"] = feed("sys", loud)
client.post("/api/meeting/resume")
feed("sys", loud); feed("sys", loud)              # 0.2 s after going on count as silence
out["the other side"] = feed("sys", loud)
out["told"] = 0
while not events.empty():
    e = events.get()
    out["told"] += e["type"] == "state" and e.get("sys_heard") is True and "mode" not in e
client.post("/api/meeting/end")
client.post("/api/meeting/start", json={"consent": True})
out["next meeting"] = pipeline.snapshot()["sys_heard"]
# The browser sends both channels side by side: the first is the computer.
pipeline.receive_audio(pipeline.meeting_id, np.stack([quiet, loud], axis=1))
out["browser microphone"] = pipeline.snapshot()["sys_heard"]
pipeline.receive_audio(pipeline.meeting_id, np.stack([loud, quiet], axis=1))
out["browser computer"] = pipeline.snapshot()["sys_heard"]
print(json.dumps(out))
""")
        self.assertEqual(out, {"all silent": [False, False], "only the microphone": False, "while paused": False,
                               "the other side": True, "told": 1, "next meeting": False,
                               "browser microphone": False, "browser computer": True})


if __name__ == "__main__":
    unittest.main()
