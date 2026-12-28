"""Text comes before sound: below the stop line the recording of a meeting stops,
what was recorded is kept with it, and every caption can still be had.

The room left is stood in for here. A disk that is really full is a manual test.
"""
import pathlib
import tempfile
import unittest

from test_connector_start import free_port
from test_data_layer import run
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


class MenuBarTests(DiskCase):
    def test_the_menu_bar_is_told_that_the_sound_has_stopped_and_the_text_goes_on(self):
        out = self.run_disk("""
from app import localization, shell
words = []
os.environ["MC_SHELL_WINDOW"] = "1"
shell.from_app = lambda: True
shell.tell_app = words.append
localization.language = lambda: "ja"
def told():
    said = [w for w in words if w.startswith(("recording", "textonly", "paused", "idle", "began", "speak"))]
    del words[:]
    return said
seen = []
config.update({"record_audio": True})
mid = begin(); seen.append(told())
left[0] = LOW; look(); seen.append(told())                     # stopped during the meeting
client.post("/api/meeting/pause"); seen.append(told())
client.post("/api/meeting/resume"); seen.append(told())
client.post("/api/meeting/end"); seen.append(told())
begin(); seen.append(told())                                   # never recorded: not said to have started
client.post("/api/meeting/end"); told()
begin(record=False); seen.append(told())                       # not asked to be recorded: as ever
print(json.dumps(seen))
""")
        self.assertEqual(out, [["recording", "began-ja"], ["textonly"], ["paused"], ["textonly"], ["idle"],
                               ["textonly", "speak-ja"], ["recording", "began-ja"]])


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
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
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
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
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


# A recording held because it did not fit: three seconds, and the writes of it counted.
HELD = """
import errno, wave
partial_audio.low_on_space = lambda: True  # no running copy: the sound is only in memory
SOUND = 3 * 16000 * 2  # the file's size
tries, failing = [], []
real = wave.Wave_write.writeframes
def writeframes(self, data):
    tries.append(1)
    if failing:
        raise OSError(errno.EIO, "Input/output error")
    return real(self, data)
wave.Wave_write.writeframes = writeframes

def held(end_it=True):
    mid = begin()
    hear(mid, 3.0)
    say(mid, "一つ目")
    left[0] = NONE
    look()
    if end_it:
        end()
    return mid

def written():
    return sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())
"""


class RetryTests(DiskCase):
    def test_a_write_that_keeps_failing_is_not_tried_over_and_over(self):
        out = self.run_disk(HELD + """
seen = []
for end_it in (False, True):
    held(end_it)
    tries.clear(); failing.append(1)
    pipeline.look_at_room.clear()
    left[0] = 10 ** 11
    for _ in range(20):
        look()
    once = [len(tries), pipeline.look_at_room.is_set()]
    left[0] += 10 ** 8  # more room than at the failure: worth another try
    look(); look()
    grown = len(tries)
    pipeline.RETRY_SEC = 0  # as after the wait
    look()
    later = len(tries)
    del pipeline.RETRY_SEC
    failing.clear()
    pipeline.RETRY_SEC = 0
    look()
    del pipeline.RETRY_SEC
    seen.append([once, grown, later, len(written())])
    if not end_it:
        end()
    left[0] = 10 ** 11
print(json.dumps(seen))
""")
        self.assertEqual(out, [[[1, False], 2, 3, 1], [[1, False], 2, 3, 2]])

    def test_a_recording_written_during_the_summary_stays_on_the_meeting(self):
        out = self.run_disk(HELD + """
def summary(mid, brief, named=None):  # room is freed while the summary is being made
    left[0] = 10 ** 11
    look()
    return [], [], [], ""
pipeline._summary_or_reason = summary
mid = held()
m = db.query_one("SELECT audio_path, status FROM meetings WHERE id=?", (mid,))
listed = [x for x in client.get("/api/history").json() if x["id"] == mid][0]
print(json.dumps([m["audio_path"] and pathlib.Path(m["audio_path"]).name, m["status"], bool(listed["has_audio"])]))
""")
        self.assertEqual(out, ["meeting-1.wav", "done", True])

    def test_at_the_end_the_text_keeps_its_room(self):
        out = self.run_disk(HELD + """
seen = []
for stopped in (True, False):  # stopped by the watcher, or ended before it looked
    mid = begin()
    hear(mid, 3.0)
    say(mid, "一つ目")
    left[0] = pipeline.PART_LEAVES + SOUND - 1  # it could be written, and would eat into the text's
    if stopped:
        look()
    tries.clear()
    end()
    at_the_end = [len(tries), seconds(mid), pipeline.recording_of(mid),
                  [n["id"] for n in pipeline.recording_notices.values()].count(mid),
                  client.get("/api/status").json()["not_saved"] != ""]
    left[0] = 10 ** 11
    look()
    seen.append([at_the_end, seconds(mid), pipeline.recording_of(mid), pipeline.recording_notices])
    pipeline.forget_unsaved()
print(json.dumps(seen))
""")
        self.assertEqual(out, [[[0, [], "lost", 1, False], [3.0], "saved", {}]] * 2)

    def test_quitting_tries_to_write_what_is_held(self):
        out = self.run_disk(HELD + """
mid = held()
left[0] = 10 ** 11  # freed, and quit before anything looked
pipeline.shutdown()
print(json.dumps([written(), seconds(mid)]))
""")
        self.assertEqual(out, [["meeting-1.wav"], [3.0]])

    def test_a_meeting_erased_for_good_takes_its_held_sound_with_it(self):
        out = self.run_disk(HELD + """
mid = held()
client.delete(f"/api/meeting/{mid}")
look()
in_trash = [len(pipeline.halted), written()]
client.delete("/api/trash?kind=meeting")
look()
print(json.dumps([in_trash, len(pipeline.halted), written()]))
""")
        self.assertEqual(out, [[1, []], 0, []])

    def test_a_held_recording_is_written_for_a_meeting_restored(self):
        out = self.run_disk(HELD + """
mid = held()
client.delete(f"/api/meeting/{mid}")
left[0] = 10 ** 11
look()
while_deleted = written()
item = client.get("/api/trash").json()
tid = (item["items"] if isinstance(item, dict) else item)[0]["id"]
client.post(f"/api/trash/{tid}/restore")
look()
print(json.dumps([while_deleted, written(), seconds(mid)]))
""")
        self.assertEqual(out, [[], ["meeting-1.wav"], [3.0]])


# Room for the recording's file, and not for the text's 50 MB on top of it.
TIGHT = """
left[0] = 10 ** 7

def reserve_left():
    return sorted(p.name for p in config.DATA_DIR.glob("*.tmp"))
"""


class QuittingWithLittleRoomTests(DiskCase):
    def test_with_every_line_written_the_recording_is_written_at_quit(self):
        out = self.run_disk(HELD + """
mid = held()
""" + TIGHT + """
held_back = []
def writeframes_seeing(self, data):
    held_back.append([(p.name, p.stat().st_size) for p in config.DATA_DIR.glob("*.tmp")])
    return real(self, data)
wave.Wave_write.writeframes = writeframes_seeing
pipeline.shutdown()
print(json.dumps([written(), seconds(mid), pipeline.recording_of(mid), held_back, reserve_left()]))
""")
        self.assertEqual(out, [["meeting-1.wav"], [3.0], "saved", [[["room-for-database.tmp", 5_000_000]]], []])

    def test_with_a_line_still_waiting_nothing_is_written(self):
        out = self.run_disk(HELD + """
mid = begin()
hear(mid, 3.0)
refusing.add("utterances")
say(mid, "一つ目")
left[0] = NONE
look()
""" + TIGHT + """
pipeline.hurry()  # "quit now"
pipeline.shutdown()
print(json.dumps([written(), len(pipeline.unsaved), reserve_left()]))
""")
        self.assertEqual(out, [[], 1, []])

    def test_where_the_database_s_room_cannot_be_held_back_nothing_is_written(self):
        out = self.run_disk(HELD + """
import os
from app import disk_room
mid = held()
""" + TIGHT + """
real_open = os.open
def refuse(path, *a, **k):
    if str(path).endswith("room-for-database.tmp"):
        raise OSError(errno.ENOSPC, "No space left on device")
    return real_open(path, *a, **k)
disk_room.os.open = refuse
tries.clear()
pipeline.shutdown()
disk_room.os.open = real_open
print(json.dumps([written(), len(tries), reserve_left()]))
""")
        self.assertEqual(out, [[], 0, []])

    def test_a_recording_that_does_not_fit_leaves_nothing_behind(self):
        out = self.run_disk(HELD + """
mid = held()
""" + TIGHT + """
failing.append(1)
tries.clear()
pipeline.shutdown()
print(json.dumps([written(), len(tries), reserve_left(), folders()]))
""")
        self.assertEqual(out, [[], 1, [], []])


# main.py itself. Only the speech models and serving are stood in for, and every
# opening of the database notes whether the room is still held back.
START = """
import json, os, pathlib, sqlite3, sys
data = pathlib.Path(os.environ["MC_DATA_DIR"])
held = data / "room-for-database.tmp"
opened = []
connect = sqlite3.connect
def noting(*a, **k):
    opened.append(held.exists())
    return connect(*a, **k)
sqlite3.connect = noting
import uvicorn
uvicorn.Server.run = lambda self, *a, **k: None
from app import models
def none(*a, **k):
    raise OSError("no model in this test")
models.ensure = none
from app.instance import InstanceLock
if ELSEWHERE:  # another Deban is running on this data, and may be writing right now
    other = InstanceLock(data)
    assert other.acquire()
data.mkdir(exist_ok=True)
held.write_bytes(b"x" * 1000)
import main
try:
    main.main()
except SystemExit:
    pass
print()
print(json.dumps([opened[:1], held.exists()]))
"""


class RoomHeldByAKilledRunTests(unittest.TestCase):
    def start(self, elsewhere):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            return run(f"ELSEWHERE = {elsewhere}\n" + START, data, env={"MC_PORT": str(free_port()), "HOME": folder})

    def test_it_is_given_back_before_the_database_is_opened(self):
        # On a disk the last write filled, the database cannot be opened while it is held.
        self.assertEqual(self.start(False), [[False], False])

    def test_it_is_not_touched_while_another_deban_has_the_data(self):
        self.assertEqual(self.start(True), [[], True])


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
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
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
connector._attention = lambda wanted, card=False: shown.append(wanted)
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
