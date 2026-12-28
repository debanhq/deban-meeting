"""Between the running copy's line and the stop line the sound is only in memory. What
is made from the copy later holds less than was recorded, and is said to; and while a
recording is still only in memory, the window says not to quit.

The room left is stood in for. No disk is filled.
"""
import pathlib
import tempfile
import unittest

from test_disk_full import ROOM
from test_partial_audio import Case
from test_recording_result import RecordingCase

GAP = ROOM + r"""
partial_audio.SYNC_SEC = 0.05
T0 = 1_800_000_000.0  # when the last sound reached the copy, set by hand so it is not "now"

def copy_stops():  # less than 2 GB free: what the copy's own thread does then
    partial_audio.low_on_space = lambda: True
    for _ in range(100):
        if pipeline.recorder.unprotected:
            return
        time.sleep(0.02)
    raise AssertionError("the copy did not stop")

def date_copy():
    for path in unfinished.glob("*/*.s16"):
        os.utime(path, (T0, T0))

def begun(stops=True):
    mid = begin()
    hear(mid, 3.0)
    if stops:
        copy_stops()
    hear(mid, 5.0)
    say(mid, "一つ目")
    date_copy()
    return mid

def refuse_writes():
    import errno, wave
    def refuse(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")
    wave.Wave_write.writeframes = refuse
"""

NEXT = GAP + r"""
boot()
d = client.get("/api/meeting/1").json()
r = pipeline.recording_result(1)
stopped = d["recording_stopped_at"]
print(json.dumps({"saved": d["recording_saved"], "from_copy": d.get("recording_from_copy", False),
                  "time": "copy" if stopped == T0 else None if stopped is None else "other",
                  "connector_same": r["stopped_at"] == stopped and r["saved"] == d["recording_saved"],
                  "seconds": [round(x["duration"], 1) for x in segments(1)],
                  "banner": client.get("/api/status").json()["not_saved"]}))
assert client.get("/api/status").json().get("saved_up_to") in (None, T0)
"""


class FromTheCopyTests(Case):
    def next_start(self, before, crash):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            if crash:
                self.crash(data, GAP + before + "\nprint('ready-to-die')")
            else:
                self.run_app(GAP + before, data)
            return self.run_app(NEXT, data)

    FROM_COPY = {"saved": "part", "from_copy": True, "time": "copy", "connector_same": True, "seconds": [3.0],
                 "banner": ""}
    TOLD_AT_THE_END = {**FROM_COPY, "banner": "saved_up_to"}  # where "not saved" had been said

    def test_killed_after_the_stop_with_the_part_still_held(self):
        self.assertEqual(self.next_start("""
mid = begun()
left[0] = NONE; look()
""", True), self.FROM_COPY)

    def test_killed_between_the_two_lines_before_any_stop(self):
        self.assertEqual(self.next_start("begun()\n", True), self.FROM_COPY)

    def test_quit_with_the_part_not_fitting(self):
        # The end said the recording was not saved; its first part has come back since.
        self.assertEqual(self.next_start("""
mid = begun()
left[0] = NONE; look(); refuse_writes()
end()
pipeline.shutdown()
print(json.dumps(None))
""", False), self.TOLD_AT_THE_END)

    def test_a_warning_about_the_text_stays(self):
        out = self.next_start("""
mid = begun()
left[0] = NONE; look(); refuse_writes()
pipeline.lines_dropped.add(mid)  # not all of the text is there either
end()
pipeline.shutdown()
print(json.dumps(None))
""", False)
        self.assertEqual(out, {**self.FROM_COPY, "banner": "not_recorded_no_text"})

    def test_what_was_written_from_memory_is_not_called_recovered(self):
        out = self.next_start("""
mid = begun()
left[0] = LOW; look()
end()
print(json.dumps(None))
""", False)
        self.assertEqual(out, {"saved": "part", "from_copy": False, "time": "other", "connector_same": True,
                               "seconds": [8.0], "banner": ""})

    def test_a_copy_that_was_still_running_gives_the_whole_of_it(self):
        out = self.next_start("begun(stops=False)\n", True)
        self.assertEqual(out, {"saved": "full", "from_copy": False, "time": None, "connector_same": True,
                               "seconds": [8.0], "banner": ""})


# The database takes neither the recording's entry nor its path: written, and listed at a later start.
UNLISTED = r"""
taken_insert, taken_execute, taken_update = db.insert, db.execute, db.update
def not_insert(table, row):
    if table == "audio_segments":
        raise sqlite3.OperationalError("database is locked")
    return taken_insert(table, row)
def not_execute(sql, *a):
    if "audio_path" in sql:
        raise sqlite3.OperationalError("database is locked")
    return taken_execute(sql, *a)
def not_update(table, row_id, data):
    if "recording_stopped_at" in data:
        raise sqlite3.OperationalError("database is locked")
    return taken_update(table, row_id, data)
db.insert, db.execute, db.update = not_insert, not_execute, not_update
"""


class ListedAtTheNextStartTests(Case):
    def next_start(self, before):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.run_app(GAP + UNLISTED + before + "\npipeline.shutdown()\nprint(json.dumps(None))", data)
            return self.run_app(NEXT, data)

    def test_a_whole_recording_is_not_called_a_part(self):
        # The copy stopped at 3 s; all 8 s were in memory and were written when the meeting ended.
        out = self.next_start("mid = begun()\nend()")
        self.assertEqual((out["saved"], out["from_copy"], out["time"], out["seconds"]), ("full", False, None, [8.0]))

    def test_one_stopped_for_room_is_still_called_a_part(self):
        # Written from memory at the stop, and neither the stop nor the file got into the database.
        out = self.next_start("mid = begun()\nleft[0] = LOW; look()\nend()")
        self.assertEqual((out["saved"], out["from_copy"], out["time"], out["seconds"]), ("part", False, "other", [8.0]))


class AConnectedAppTests(RecordingCase):
    def test_it_is_told_that_the_part_was_made_from_the_copy(self):
        out = self.run_room("""
who = pair(); uuid = begin(who)
def told():
    v = after(who, uuid)
    v = ask(who, "GET", "/v1/meeting/" + uuid)[1]
    return [v["recording_saved"], v.get("recording_from_copy")]
pipeline.recorder.mirror.failed = True
pipeline.recorder.unprotected = True
save = pipeline.recorder.save_segment
def full(*a, **k): raise OSError(28, "No space left on device")
pipeline.recorder.save_segment = full
end()
held = told()
pipeline.recorder.save_segment = save
pipeline.halted.clear(); pipeline.recording_lost.clear(); pipeline.recordings_lost.clear()   # as after a quit
partial_audio.recover(db, pipeline.recorder)
recovered = told()
time.sleep(0.3)
uuid = begin(who); end()
print(json.dumps([held, recovered, told()]))
""")
        self.assertEqual(out, [["none", False], ["part", True], ["full", False]])


class HeldInMemoryTests(Case):
    def run_gap(self, code):
        return self.run_app(GAP + r"""
def said(mid):
    s = client.get("/api/status").json()
    d = client.get(f"/api/meeting/{mid}").json()
    return [s["not_saved"], [n.get("held", False) for n in s["recording_lost"] if n["id"] == mid], d.get("recording_held", False)]
""" + code)

    def test_never_a_copy(self):
        out = self.run_gap("""
partial_audio.low_on_space = lambda: True
mid = begin()
hear(mid, 8.0)
say(mid, "一つ目")
left[0] = NONE; look(); refuse_writes()
end()
held = said(mid)
client.post(f"/api/meeting/{mid}/recording-notice/seen")
print(json.dumps([held, said(mid)[2]]))
""")
        self.assertEqual(out, [["", [True], True], True])

    def test_never_a_copy_and_not_a_line(self):
        out = self.run_gap("""
partial_audio.low_on_space = lambda: True
mid = begin()
hear(mid, 8.0)
left[0] = NONE; look(); refuse_writes()
end()
print(json.dumps(said(mid)))
""")
        self.assertEqual(out, ["", [True], True])

    def test_only_the_first_part_has_a_copy(self):
        out = self.run_gap("""
import wave
real = wave.Wave_write.writeframes
mid = begun()
left[0] = NONE; look(); refuse_writes()
end()
held = said(mid)
wave.Wave_write.writeframes = real
left[0] = 10 ** 11; look()
print(json.dumps([held, said(mid), seconds(mid)]))
""")
        self.assertEqual(out, [["held", [], True], ["", [], False], [8.0]])

    def test_where_the_copy_holds_all_of_it_the_window_goes_on_saying_so(self):
        out = self.run_gap("""
mid = begun(stops=False)
left[0] = LOW; refuse_writes()  # ended before the room was looked at
end()
print(json.dumps(said(mid)))
""")
        self.assertEqual(out, ["in_copy", [], True])


if __name__ == "__main__":
    unittest.main()
