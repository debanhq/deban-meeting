"""Text comes before sound: below the stop line the recording of a meeting stops,
what was recorded is kept with it, and every caption can still be had.

The room left is stood in for here. A disk that is really full is a manual test.
"""
import unittest

from test_partial_audio import Case

ROOM = r"""
import sqlite3
from app import disk_room, meetings
left = [10 ** 11]
disk_room.free = lambda: left[0]
LOW, NONE = disk_room.STOP_LINE - 10 ** 6, 10 ** 6

def state():
    s = client.get("/api/status").json()
    return [s["disk_low"], s["room_stop"] and ("stopped" if s["room_stop"]["at"] else "never"), s["copy_stopped"]]

def look():
    pipeline.check_room()
    for part in list(pipeline.halted.values()):
        part["done"].wait(10)

def say(mid, text, ts=None):
    pipeline._keep_line({"row": {"meeting_id": mid, "speaker_id": 0, "start_time": 1.0, "end_time": 3.0,
                                 "ts": ts or time.time(), "lang": "ja", "text": text},
                         "emb": None, "dur": 2.0, "newcomer": False, "temp": None, "since": time.monotonic()})

def seconds(mid):
    return [round(r["duration"], 1) for r in segments(mid)]

def folders():
    return sorted({k.split("/")[0] for k in parts() or {}})

refusing = set()
real_insert = db.insert
def insert(table, data):
    if table in refusing:
        raise sqlite3.OperationalError("database or disk is full")
    return real_insert(table, data)
db.insert = insert
"""


class DiskCase(Case):
    def run_disk(self, code, data_dir=None):
        return self.run_app(ROOM + code, data_dir)


class StartedBelowTheLineTests(DiskCase):
    def test_the_meeting_is_not_recorded_the_setting_stays_and_the_text_is_kept(self):
        out = self.run_disk("""
config.update({"record_audio": True})
left[0] = LOW
pipeline.check_room()
before = state()
mid = client.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
hear(mid, 2.0)
say(mid, "一つ目")
during = [state(), parts(), pipeline.recorder.active]
left[0] = 10 ** 11
look()
hear(mid, 2.0)
freed = [state(), pipeline.recorder.active, parts()]
end()
m = client.get(f"/api/meeting/{mid}").json()
print(json.dumps([before, during, freed, config.get("record_audio"), segments(mid), m["recording"], m["text_kept"],
                  [n["id"] == mid for n in client.get("/api/status").json()["recording_lost"]]]))
""")
        self.assertEqual(out, [[True, None, False], [[True, "never", False], None, False],
                               [[False, "never", False], False, None], True, [], "lost", True, [True]])

    def test_the_line_is_the_one_in_disk_room(self):
        out = self.run_disk("""
left[0] = disk_room.STOP_LINE
on_it = disk_room.low()
left[0] -= 1
print(json.dumps([disk_room.STOP_LINE, on_it, disk_room.low()]))
""")
        self.assertEqual(out, [500_000_000, False, True])


class StopsDuringTheMeetingTests(DiskCase):
    def test_what_was_recorded_is_written_and_listed_at_once_and_nothing_resumes(self):
        out = self.run_disk("""
mid = begin()
hear(mid, 3.0)
say(mid, "一つ目")
left[0] = LOW
look()
at_the_stop = [state(), seconds(mid), pipeline.state, recording(mid).is_file(), folders()]
hear(mid, 2.0)
say(mid, "二つ目")
left[0] = 10 ** 11
look()
client.post("/api/meeting/pause"); client.post("/api/meeting/resume")
hear(mid, 2.0)
after = [state(), pipeline.recorder.active, folders()]
size = recording(mid).stat().st_size
end()
ended = [seconds(mid), recording(mid).stat().st_size == size, pipeline.recording_of(mid),
         db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (mid,))["c"]]
second = begin()
hear(second, 2.0)
again = [state(), pipeline.recorder.active]
end()
print(json.dumps([at_the_stop, after, ended, again, seconds(second),
                  sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())]))
""")
        self.assertEqual(out, [[[True, "stopped", False], [3.0], "recording", True, []],
                               [[False, "stopped", False], False, []],
                               [[3.0], True, "saved", 2],
                               [[False, None, False], True], [2.0],
                               ["meeting-1.wav", "meeting-2.wav"]])

    def test_a_paused_meeting_stops_too_and_native_sound_is_taken_for_captions(self):
        out = self.run_disk("""
mid = begin()
hear(mid, 2.0)
client.post("/api/meeting/pause")
left[0] = LOW
look()
client.post("/api/meeting/resume")
took = pipeline.receive_native_audio(mid, "sys", np.zeros(1600, dtype="float32"))
end()
print(json.dumps([took, seconds(mid)]))
""")
        self.assertEqual(out, [True, [2.0]])

    def test_a_part_that_does_not_fit_is_held_with_its_copy_and_written_at_the_end(self):
        out = self.run_disk("""
mid = begin()
hear(mid, 3.0)
left[0] = NONE
look()
held = [seconds(mid), folders(), pipeline.recorder.active]
left[0] = 10 ** 11
end()
print(json.dumps([held, seconds(mid), folders(), pipeline.recording_of(mid)]))
""")
        self.assertEqual(out, [[[], ["meeting-1-0"], False], [3.0], [], "saved"])

    def test_a_held_part_is_written_as_soon_as_room_is_freed_in_the_meeting(self):
        out = self.run_disk("""
partial_audio.low_on_space = lambda: True  # no running copy: the sound is only in memory
mid = begin()
hear(mid, 3.0)
left[0] = NONE
look(); look()
held = seconds(mid)
left[0] = 10 ** 11
look()
freed = [seconds(mid), pipeline.state, pipeline.recorder.active, state()]
end()
print(json.dumps([held, freed, seconds(mid), pipeline.recording_of(mid)]))
""")
        self.assertEqual(out, [[], [[3.0], "recording", False, [False, "stopped", False]], [3.0], "saved"])

    def test_a_part_that_cannot_be_written_keeps_its_copy_and_a_later_start_makes_it(self):
        with __import__("tempfile").TemporaryDirectory() as folder:
            data = __import__("pathlib").Path(folder)
            first = self.run_disk("""
import errno, wave
real = wave.Wave_write.writeframes
def refuse(self, data):
    raise OSError(errno.ENOSPC, "No space left on device")
wave.Wave_write.writeframes = refuse
mid = begin()
hear(mid, 3.0)
say(mid, "一つ目")
left[0] = LOW
look()
end()
print(json.dumps([seconds(mid), folders(), pipeline.recording_of(mid), pipeline.recordings_lost.get(mid),
                  sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())]))
""", data)
            later = self.run_disk("""
boot()
print(json.dumps([seconds(1), folders()]))
""", data)
        self.assertEqual(first, [[], ["meeting-1-0"], "copy_part", True, []])
        self.assertEqual(later, [[3.0], []])

    def test_a_failed_write_of_sound_has_the_room_looked_at_now(self):
        out = self.run_disk("""
import errno
mid = begin()
hear(mid, 0.5)
pipeline.look_at_room.clear()
class Full:
    def write(self, data): raise OSError(errno.ENOSPC, "No space left on device")
    def fileno(self): raise OSError
    def close(self): pass
pipeline.recorder.mirror._files = {"sys": Full(), "mic": Full()}
hear(mid, 0.2)
print(json.dumps(pipeline.look_at_room.is_set()))
""")
        self.assertTrue(out)


class SaidOnlyWhenTrueTests(DiskCase):
    def test_what_was_recorded_is_called_saved_only_once_it_is_written_and_listed(self):
        out = self.run_disk("""
def saved():
    return client.get("/api/status").json()["room_stop"]["saved"]

partial_audio.low_on_space = lambda: True
seen = []
mid = begin()
hear(mid, 3.0)
left[0] = NONE  # no room to write it
look()
seen.append(saved())
refusing.add("audio_segments")  # written, and not listed
left[0] = 10 ** 11
look()
seen.append(saved())
refusing.clear()
look()
seen.append(saved())
end()
mid = begin()  # less than a second: there is nothing to call saved
hear(mid, 0.5)
left[0] = LOW
look()
seen.append(saved())
print(json.dumps(seen))
""")
        self.assertEqual(out, [False, False, True, False])

    def test_history_is_told_when_the_recording_stopped(self):
        with __import__("tempfile").TemporaryDirectory() as folder:
            data = __import__("pathlib").Path(folder)
            first = self.run_disk("""
def told(mid):
    d = client.get(f"/api/meeting/{mid}").json()
    return [d["recording"], d["meeting"]["recording_stopped_at"] is not None]

stopped = begin()
hear(stopped, 3.0)
say(stopped, "一つ目")
refused = [True]
real_update = db.update
def update(table, row_id, data):
    if refused and "recording_stopped_at" in data:
        raise sqlite3.OperationalError("database or disk is full")
    return real_update(table, row_id, data)
db.update = update
left[0] = LOW
look()
before = told(stopped)
refused.clear()
look()
end()
never = begin()  # started below the line: nothing stopped
hear(never, 2.0)
end()
left[0] = 10 ** 11
whole = begin()
hear(whole, 2.0)
end()
print(json.dumps([before[1], told(stopped), told(never)[1], told(whole)]))
""", data)
            later = self.run_disk("""
boot()
d = client.get("/api/meeting/1").json()
print(json.dumps([d["recording"], d["meeting"]["recording_stopped_at"] is not None]))
""", data)
        self.assertEqual(first, [False, ["saved", True], False, ["saved", False]])
        self.assertEqual(later, ["saved", True])


class HeldAfterTheMeetingTests(DiskCase):
    def test_a_recording_there_was_no_room_for_is_written_once_room_is_freed(self):
        out = self.run_disk("""
import errno, wave
partial_audio.low_on_space = lambda: True  # no running copy: the sound is only in memory
real = wave.Wave_write.writeframes
def refuse(self, data):
    raise OSError(errno.ENOSPC, "No space left on device")
wave.Wave_write.writeframes = refuse
seen = []
for halted in (True, False):  # stopped by the watcher, or ended before it looked
    mid = begin()
    hear(mid, 3.0)
    say(mid, "一つ目")
    left[0] = NONE
    if halted:
        look()
    end()
    said = [seconds(mid), pipeline.recording_of(mid), [n["id"] for n in pipeline.recording_notices.values()] == [mid]]
    look()
    still = seconds(mid)
    wave.Wave_write.writeframes = real
    left[0] = 10 ** 11
    look()
    seen.append([said, still, seconds(mid), pipeline.recording_of(mid), list(pipeline.recording_notices),
                 state()[0], client.get("/api/status").json()["not_saved"], len(pipeline.halted)])
    wave.Wave_write.writeframes = refuse
print(json.dumps(seen))
""")
        self.assertEqual(out, [[[[], "lost", True], [], [3.0], "saved", [], False, "", 0]] * 2)


    def test_nothing_is_written_for_a_meeting_deleted_meanwhile(self):
        out = self.run_disk("""
partial_audio.low_on_space = lambda: True
mid = begin()
hear(mid, 3.0)
say(mid, "一つ目")
left[0] = NONE
look()
import errno, wave
real = wave.Wave_write.writeframes
def refuse(self, data):
    raise OSError(errno.ENOSPC, "No space left on device")
wave.Wave_write.writeframes = refuse
end()
wave.Wave_write.writeframes = real
client.delete(f"/api/meeting/{mid}")
left[0] = 10 ** 11
look()
print(json.dumps(sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())))
""")
        self.assertEqual(out, [])


class ListedLaterTests(DiskCase):
    def test_a_recording_the_database_would_not_list_is_listed_when_it_will(self):
        out = self.run_disk("""
mid = begin()
hear(mid, 3.0)
refusing.add("audio_segments")
left[0] = LOW
look()
pipeline._list_unlisted()
refused = [seconds(mid), len(pipeline.unlisted), folders()]
refusing.clear()
look()
print(json.dumps([refused, seconds(mid), len(pipeline.unlisted), folders(), recording(mid).name]))
""")
        self.assertEqual(out, [[[], 1, ["meeting-1-0"]], [3.0], 0, [], "meeting-1.wav"])

    def test_without_a_copy_a_note_has_a_later_start_list_it(self):
        with __import__("tempfile").TemporaryDirectory() as folder:
            data = __import__("pathlib").Path(folder)
            first = self.run_disk("""
partial_audio.low_on_space = lambda: True  # no running copy, as below 2 GB
mid = begin()
hear(mid, 3.0)
say(mid, "一つ目")
refusing.add("audio_segments")
db.execute("CREATE TRIGGER no_path BEFORE UPDATE OF audio_path ON meetings BEGIN SELECT RAISE(ABORT, 'full'); END")
left[0] = LOW
look()
print(json.dumps([seconds(mid), folders(), sorted(parts())]))
""", data)
            later = self.run_disk("""
db.execute("DROP TRIGGER no_path")
boot()
print(json.dumps([seconds(1), recording(1).name, folders()]))
""", data)
        self.assertEqual(first, [[], ["meeting-1-0"], ["meeting-1-0/meta.json"]])
        self.assertEqual(later, [[3.0], "meeting-1.wav", []])

    def test_only_what_the_failed_write_made_is_removed(self):
        out = self.run_disk("""
import errno, wave
partial_audio.low_on_space = lambda: True
other = config.DATA_DIR / "audio" / "meeting-1.wav.tmp"
other.write_bytes(b"not made by this write")
def refuse(self, data):
    raise OSError(errno.ENOSPC, "No space left on device")
wave.Wave_write.writeframes = refuse
mid = begin()
hear(mid, 3.0)
end()
print(json.dumps([sorted(p.name for p in (config.DATA_DIR / "audio").iterdir()), other.read_bytes().decode(), folders()]))
""")
        self.assertEqual(out, [["meeting-1.wav.tmp"], "not made by this write", []])

    def test_a_copy_that_could_not_be_set_up_leaves_no_folder(self):
        out = self.run_disk("""
import errno
real = os.open
def refuse(path, *a, **k):
    if str(path).endswith("mic.s16"):
        raise OSError(errno.ENOSPC, "No space left on device")
    return real(path, *a, **k)
partial_audio.os.open = refuse
mid = begin()
partial_audio.os.open = real
print(json.dumps([pipeline.recorder.mirror is None, pipeline.recorder.unprotected, folders()]))
""")
        self.assertEqual(out, [True, True, []])


class NothingCanBeWrittenTests(DiskCase):
    def test_all_the_text_can_be_copied_in_order_with_the_lines_still_waiting(self):
        out = self.run_disk("""
config.update({"self_name": "わたし"})
mid = begin(record=False)
t = time.time()
say(mid, "一つ目", t)
refusing.add("utterances")
say(mid, "二つ目", t + 1)
say(mid, "三つ目", t + 2)
during = client.get("/api/unsaved-text").json()
end()
after = client.get("/api/unsaved-text").json()
refusing.clear()
pipeline._save_unsaved()
saved = client.get("/api/unsaved-text").json()
print(json.dumps([during["lines"], [l.split("] ", 1)[1] for l in during["text"].split("\\n")], after == during, saved["lines"]]))
""")
        self.assertEqual(out[0], 3)
        self.assertEqual([line.split(": ", 1)[1] for line in out[1]], ["一つ目", "二つ目", "三つ目"])
        self.assertEqual(len({line.split(": ", 1)[0] for line in out[1]}), 1)
        self.assertEqual(out[2:], [True, 0])

    def test_a_meeting_that_cannot_be_started_leaves_nothing_half_made(self):
        out = self.run_disk("""
refusing.add("meeting_participants")
left[0] = NONE
answer = client.post("/api/meeting/start", json={"consent": True, "participants": [1]}).json()
print(json.dumps([answer, pipeline.state, pipeline.meeting_id, db.query("SELECT id FROM meetings")]))
""")
        self.assertEqual(out, [{"error": "disk_full"}, "idle", None, []])


class ConnectedAppTests(DiskCase):
    def test_the_window_comes_for_a_recording_stopped_for_room_and_stays(self):
        out = self.run_disk("""
from app.connector import connector
shown = []
connector._attention = lambda wanted: shown.append(wanted)
pipeline.sound_trouble = connector.sound_trouble
mid = begin()
connector.plugin_meeting = connector.called = mid
hear(mid, 2.0)
left[0] = LOW
look()
print(json.dumps([shown, bool(connector._wanted(pipeline))]))
""")
        self.assertEqual(out, [[True], True])


if __name__ == "__main__":
    unittest.main()
