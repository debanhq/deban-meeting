"""A meeting that ends by itself without a word, or is cut off, says why instead of "saved"."""
import unittest

from test_erase import Case

# meeting_done is what the interface turns into "saved" or into the warning.
LISTEN = """
from app.events import bus
events, _ = bus.subscribe()

def done():
    while True:
        ev = events.get(timeout=10)
        if ev["type"] == "meeting_done":
            return ev["warning"]

def archiver():
    # Stands in for the recognition worker, which is not running here.
    while True:
        item = pipeline.transcribe_q.get()
        if item[0] is None:
            item[3].set()

import threading

def start():
    return client.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]

def say(mid):
    db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 1.0, "ts": time.time(), "text": "おはようございます"})
"""


class NoSpeechTests(Case):
    def test_what_is_said_when_a_meeting_ends(self):
        out = self.run_app(LISTEN + """
threading.Thread(target=archiver, daemon=True).start()
result = {}
def lost(mid, query=""):
    client.post(f"/api/meeting/{mid}/capture-ended{query}")
    return done()
result["silent_sharing_ended"] = lost(start())
pipeline.end_meeting(expected_mid=start())
result["silent_auto_end"] = done()
result["silent_stalled"] = lost(start(), "?stalled=true")
start()
client.post("/api/meeting/end")
result["silent_ended_by_user"] = done()
mid = start(); say(mid)
result["sharing_ended"] = lost(mid)
mid = start(); say(mid)
result["stalled"] = lost(mid, "?stalled=true")
mid = start(); say(mid)
pipeline.end_meeting(expected_mid=mid, cut_off="interrupted")
result["interrupted"] = done()
print(json.dumps(result))
""")
        self.assertEqual(out, {"silent_sharing_ended": "no_speech", "silent_auto_end": "no_speech",
                               "silent_stalled": "stalled", "silent_ended_by_user": "no_speech",
                               "sharing_ended": None, "stalled": "stalled", "interrupted": "interrupted"})

    def test_the_wait_for_audio_starts_once_the_meeting_has_started(self):
        out = self.run_app("""
seen = []
class SlowDetector:
    def __init__(self, *a, **k): seen.append(pipeline.capture_seen)
meeting_pipeline.ChannelVAD = SlowDetector
pipeline.capture_seen = 1.0  # left from an earlier meeting
client.post("/api/meeting/start", json={"consent": True})
print(json.dumps([seen, pipeline.capture_seen > 1.0]))
""")
        self.assertEqual(out, [[None, None], True])

    def test_a_recording_without_a_word_is_kept(self):
        out = self.run_app(LISTEN + """
import numpy as np
threading.Thread(target=archiver, daemon=True).start()
mid = client.post("/api/meeting/start", json={"consent": True, "record": True}).json()["meeting_id"]
pipeline.receive_audio(mid, np.zeros((16000, 2), dtype=np.float32))
client.post("/api/meeting/end")
warning = done()
path = db.query_one("SELECT audio_path FROM meetings WHERE id=?", (mid,))["audio_path"]
print(json.dumps([warning, bool(path) and (config.DATA_DIR / path).is_file(),
                  db.query_one("SELECT COUNT(*) c FROM audio_segments WHERE meeting_id=?", (mid,))["c"]]))
""")
        self.assertEqual(out, ["no_speech", True, 1])

    def test_a_line_still_being_recognised_counts_as_speech(self):
        out = self.run_app(LISTEN + """
mid = start()
client.post(f"/api/meeting/{mid}/capture-ended")
say(mid)  # recognised after the meeting ended, before the queue is drained
threading.Thread(target=archiver, daemon=True).start()
print(json.dumps(done()))
""")
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
