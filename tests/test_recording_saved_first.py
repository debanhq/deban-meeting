"""The recording is written before anything that can be slow, fail or be cut short."""
import unittest

from test_erase import Case

# A meeting with four seconds of recorded sound, ended while its summary request never returns.
ENDED = """
import pathlib
import threading
import numpy as np

asked = threading.Event()

def hang(*a, **k):
    asked.set()
    threading.Event().wait()

class Connected:
    available = True
    label = check_error = ""
    notice_pending = can_think_less = False
    local = True
    def set_meeting_ctx(self, mid): pass
    chat_json = hang

def recorded_meeting(say=True):
    mid = client.post("/api/meeting/start", json={"consent": True, "record": True}).json()["meeting_id"]
    pipeline.recorder.feed("sys", np.full(16000 * 4, 0.1, dtype="float32"))
    if say:
        db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 1.0, "ts": time.time(), "text": "おはようございます"})
    return mid

def saved(mid):
    path = db.query_one("SELECT audio_path FROM meetings WHERE id=?", (mid,))["audio_path"]
    seg = db.query_one("SELECT path, duration FROM audio_segments WHERE meeting_id=?", (mid,)) or {}
    return [bool(path) and pathlib.Path(path).exists(), seg.get("duration"), client.get(f"/api/audio/{mid}").status_code]
"""


class RecordingSavedFirstTests(Case):
    def test_saved_while_the_last_line_is_unrecognised_and_the_summary_never_returns(self):
        out = self.run_app(ENDED + """
pipeline.llm = Connected()
mid = recorded_meeting()
pipeline.topic_buffer = [{"uid": 1, "ts": time.time(), "spk": 0, "text": "a", "zh": ""}]
pipeline.end_meeting(by_user=True)  # nothing drains the recognition queue yet
def written():
    for _ in range(100):
        if saved(mid)[1]:
            return saved(mid)
        time.sleep(0.05)
    return saved(mid)
before_recognition = written()
while True:
    item = pipeline.transcribe_q.get()
    if item[0] is None:
        item[3].set()
        break
asked.wait(10)
status = db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))["status"]
print(json.dumps([before_recognition, asked.is_set(), status]))
""")
        self.assertEqual(out, [[True, 4.0, 200], True, "live"])

    def test_a_recording_without_a_line_is_kept_at_the_next_start(self):
        out = self.run_app(ENDED + """
mid = recorded_meeting(say=False)
pipeline.end_meeting(by_user=True)
for _ in range(100):
    if saved(mid)[1]:
        break
    time.sleep(0.05)
# The app is closed here, before the meeting is marked done, and opened again.
empty = db.insert("meetings", {"title": "", "started_at": time.time(), "created_at": time.time(), "status": "live", "language": "ja"})
for name in ("prepare_models", "_recover_orphans"):
    setattr(pipeline, name, lambda *a: None)
pipeline.state = "idle"
pipeline._boot()
rows = {r["id"]: r["status"] for r in db.query("SELECT id, status FROM meetings")}
print(json.dumps([rows.get(mid), saved(mid), empty in rows]))
""")
        self.assertEqual(out, ["done", [True, 4.0, 200], False])


# The recording cannot be written; what the window is told for it.
FULL = ENDED + """
from app.events import bus

def disk_full(*a, **k):
    raise OSError(28, "No space left on device")

def told(mid):
    pipeline.end_meeting(by_user=True)
    while True:                              # the recognition worker: nothing but the marker is queued
        item = pipeline.transcribe_q.get()
        if item[0] is None:
            item[3].set()
            break
    for _ in range(200):
        for event in events:
            if event.get("meeting_id") == mid and event["type"] == "meeting_done":
                return event.get("warning")
        time.sleep(0.05)
    return "never"

events = []
publish = bus.publish
bus.publish = lambda event, store=True: (events.append(event), publish(event, store=store))
"""


class RecordingNotWrittenTests(Case):
    def test_the_window_is_told_instead_of_saved_and_promised_no_text_that_is_not_there(self):
        out = self.run_app(FULL + """
results = [told(recorded_meeting())]                  # written as always: nothing to say
real = pipeline.recorder.save_segment
pipeline.recorder.save_segment = disk_full
results.append(told(recorded_meeting()))              # the text is there
results.append(told(recorded_meeting(say=False)))     # there is none
mid = recorded_meeting()
pipeline.lines_dropped.add(mid)                          # some of it could not be written down
results.append(told(mid))
print(json.dumps(results))
""")
        self.assertEqual(out, [None, "not_recorded", "not_recorded_no_text", "not_recorded_no_text"])

    def test_it_is_told_even_when_the_database_cannot_be_written_either(self):
        out = self.run_app(FULL + """
pipeline.recorder.save_segment = disk_full
mid = recorded_meeting()
real = db.execute
def execute(sql, *a):
    if sql.lstrip().startswith("UPDATE meetings"):
        disk_full()
    return real(sql, *a)
db.execute = execute
print(json.dumps(told(mid)))
""")
        self.assertEqual(out, "not_recorded")

    def test_the_warning_is_held_until_it_is_closed_also_across_a_start(self):
        out = self.run_app(FULL + """
import shutil
from app import partial_audio
pipeline._note_lost_recording = lambda mid: False   # where 1.0.4's notice cannot tell, ours says it
real = pipeline.recorder.save_segment
pipeline.recorder.save_segment = disk_full
mid = recorded_meeting()
told(mid)
shutil.rmtree(partial_audio.root())                    # no copy to fall back on (test_partial_audio has that)
def held():
    return pipeline.snapshot()["not_saved"]
def next_start():
    pipeline.unsaved_recording = None
    pipeline._bring_back_unsaved()
    return held()
results = [held(), next_start()]                       # no recording yet: kept
db.insert("audio_segments", {"meeting_id": mid, "path": "x.wav", "start_off": 0, "duration": 4})
results += [next_start(), next_start()]                # the copy gave all of it back: done with
pipeline.unsaved_recording = {"meeting_id": mid, "warning": "not_recorded", "partial": True}
partial_audio.note_unsaved(pipeline.unsaved_recording)
results.append(next_start())                           # the copy had stopped: part is missing, kept
results.append([client.post("/api/recording-warning/seen").status_code, held(), next_start()])
pipeline.unsaved_recording = {"meeting_id": 999, "warning": "not_recorded", "partial": True}
partial_audio.note_unsaved(pipeline.unsaved_recording)
results.append(next_start())                           # the meeting is gone
def cannot(*a, **k):
    raise OSError(28, "No space left on device")
real_open, partial_audio.os.open = partial_audio.os.open, cannot
mid = recorded_meeting()
told(mid)
shutil.rmtree(partial_audio.root(), ignore_errors=True)
partial_audio.os.open = real_open
results.append([held(), partial_audio.unsaved_note()])  # not even the note can be written: held in this run
print(json.dumps(results))
""")
        self.assertEqual(out, ["not_recorded", "not_recorded", "", "", "not_recorded", [200, "", ""], "",
                               ["not_recorded", None]])

    def test_a_lost_recording_is_told_once_by_the_one_that_can_tell(self):
        out = self.run_app(FULL + """
from app import partial_audio
partial_audio.low_on_space = lambda: True              # no copy to fall back on (test_partial_audio has that)
pipeline.recorder.save_segment = disk_full
mid = recorded_meeting()
told(mid)
def said():
    snapshot = pipeline.snapshot()
    return [snapshot["not_saved"], [n["id"] == mid for n in snapshot["recording_lost"]]]
results = [said()]
def next_start():
    pipeline.unsaved_recording, pipeline.recording_notices = None, {}
    pipeline.recording_lost.clear()
    pipeline._bring_back_unsaved()
    pipeline._note_recordings_lost_before([])
    return said()
results.append(next_start())                           # no line shows there was enough sound: only ours can say
db.execute("UPDATE utterances SET end_time=2.0 WHERE meeting_id=?", (mid,))
results.append(next_start())                           # now 1.0.4 can tell, and ours waits behind it
results.append(client.post(f"/api/meeting/{mid}/recording-notice/seen").status_code)
results += [said(), next_start()]                      # closed once, closed for both
print(json.dumps(results))
""")
        self.assertEqual(out, [["", [True]], ["not_recorded", []], ["", [True]], 200, ["", []], ["", []]])

    def test_a_line_that_could_not_be_written_is_remembered(self):
        out = self.run_app(ENDED + """
mid = recorded_meeting()
def process(*a):
    raise OSError(28, "No space left on device")
pipeline._process_segment = process
done = threading.Event()
pipeline.transcribe_q.put((mid, "sys", None, np.zeros(16000, dtype="float32")))
pipeline.transcribe_q.put((None, None, None, done))
threading.Thread(target=pipeline._asr_worker, daemon=True).start()
done.wait(5)
print(json.dumps(sorted(pipeline.lines_dropped) == [mid]))
""")
        self.assertTrue(out)


if __name__ == "__main__":
    unittest.main()
