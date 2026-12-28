"""A recording that was asked for and is not there is said to be missing, and only then."""
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile
import unittest

from test_data_layer import PY, ROOT, run
from test_erase import PRELUDE

MEETINGS = """
import errno, pathlib, sqlite3, threading, wave

# These are the cases of a recording that is gone for good. Where a running copy of the
# sound is kept, a later start makes the recording from it (test_recording_saved_first),
# and a disk too full for the recording takes no copy either.
try:
    from app import partial_audio
    partial_audio.low_on_space = lambda: True
except ImportError:  # the released 1.0.3 has none
    pass

def until(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    raise AssertionError("waited in vain")

# Only the end of the recognition queue, which nothing is put on here.
threading.Thread(target=pipeline._asr_worker, daemon=True).start()

def meeting(record=True, seconds=4.0, lines=((1.0, 3.0),)):
    mid = client.post("/api/meeting/start", json={"consent": True, "record": record}).json()["meeting_id"]
    if record and seconds:
        pipeline.recorder.feed("sys", np.full(int(16000 * seconds), 0.1, dtype="float32"))
    for start, end in lines:
        db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": start, "end_time": end,
                                 "ts": time.time(), "text": "おはようございます"})
    return mid

def end(mid):
    pipeline.end_meeting(by_user=True)
    until(lambda: mid not in pipeline.archiving_ids)

real_writeframes = wave.Wave_write.writeframes

def disk_full(on=True):
    def refuse(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")
    wave.Wave_write.writeframes = refuse if on else real_writeframes

def said(mid):
    \"\"\"What History says of the recording, and the notices on the window about it.\"\"\"
    notices = client.get("/api/status").json()["recording_lost"]
    return [client.get(f"/api/meeting/{mid}").json()["recording"], [n["text"] for n in notices if n["id"] == mid]]

def next_start():
    for name in ("prepare_models", "_recover_orphans"):
        setattr(pipeline, name, lambda *a: None)
    pipeline._boot()
"""


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = pathlib.Path(folder.name)

    def app(self, code, data=None):
        """One run of the app on the data. What it held in memory goes with it."""
        data = data or self.data
        return run(PRELUDE + MEETINGS + code, data, env={"HOME": str(data), "USERPROFILE": str(data)})


class RecordingLostTests(Case):
    def test_a_recording_that_cannot_be_written_is_said_at_the_end_and_in_history(self):
        out = self.app("""
disk_full()
from app.events import bus
events, _ = bus.subscribe()
mid = meeting()
end(mid)
told = []
while not events.empty():
    told.append(events.get())
print(json.dumps([said(mid), [e["recording_lost"][0]["id"] == mid for e in told if e.get("recording_lost")][-1:],
                  sorted(p.name for p in (data / "audio").iterdir())]))
""")
        self.assertEqual(out, [["lost", [True]], [True], []])

    def test_a_saved_recording_and_a_meeting_that_asked_for_none_say_nothing(self):
        out = self.app("""
saved = meeting()
end(saved)
off = meeting(record=False)
end(off)
disk_full()
off_on_a_full_disk = meeting(record=False)
end(off_on_a_full_disk)
print(json.dumps([said(saved), said(off), said(off_on_a_full_disk)]))
""")
        self.assertEqual(out, [["saved", []], ["", []], ["", []]])
        again = self.app("""
next_start()
print(json.dumps([said(1), said(2), said(3)]))
""")
        self.assertEqual(again, [["saved", []], ["", []], ["", []]])

    def test_a_meeting_cut_off_is_told_at_the_next_start(self):
        # The process goes with the meeting live: nothing of the recording was ever written.
        self.app("""
meeting()
print(json.dumps(None))
""")
        out = self.app("""
next_start()
notice = client.get("/api/status").json()["recording_lost"][0]
print(json.dumps([said(1), notice["title"] == db.query_one("SELECT title FROM meetings WHERE id=1")["title"] != ""]))
""")
        self.assertEqual(out, [["lost", [False]], True])

    def test_a_full_disk_the_database_cannot_be_written_to_either(self):
        out = self.app("""
pipeline.SAVE_BEFORE_SUMMARY_SEC = 0.3

class Full:
    \"\"\"In front of the database: it can be read, and nothing can be written.\"\"\"
    def __init__(self):
        self.real = db.conn()
    def __getattr__(self, name):
        return getattr(self.real, name)
    def execute(self, sql, *params):
        if sql.lstrip().split()[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            raise sqlite3.OperationalError("database or disk is full")
        return self.real.execute(sql, *params)

mid = meeting()
db.insert("meeting_anon_labels", {"meeting_id": mid, "speaker_id": 0, "n": 1})  # as recognition does
db._conn = Full()
disk_full()
pipeline._keep_line({"row": {"meeting_id": mid, "speaker_id": 0, "start_time": 3.0, "end_time": 4.0,
                             "ts": time.time(), "lang": "ja", "text": "まだ書けていない"},
                     "emb": None, "dur": 1.0, "newcomer": False, "temp": None, "since": time.monotonic()})
end(mid)
status = db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))["status"]
print(json.dumps([said(mid), status]))
""")
        # Not "the text is still there" while a line is waiting.
        self.assertEqual(out, [["lost", [False]], "live"])
        again = self.app("""
next_start()
print(json.dumps(said(1)))
""")
        # The waiting line went with the process, and nothing on disk says there was one.
        self.assertEqual(again, ["lost", [False]])

    def test_after_quitting_it_is_said_at_the_next_start(self):
        self.app("""
disk_full()
mid = meeting()
pipeline.shutdown()
until(lambda: mid not in pipeline.archiving_ids)  # marked done: not a meeting that was cut off
print(json.dumps(None))
""")
        out = self.app("""
next_start()
print(json.dumps([db.query_one("SELECT status FROM meetings WHERE id=1")["status"], said(1)]))
""")
        self.assertEqual(out, ["done", ["lost", [False]]])
        # Once a later meeting has its recording, the earlier one is only said in History.
        later = self.app("""
end(meeting())
print(json.dumps(None))
""")
        self.assertIsNone(later)
        self.assertEqual(self.app("""
next_start()
print(json.dumps(said(1)))
"""), ["lost", []])

    def test_a_closed_notice_stays_closed_at_later_starts(self):
        # Closed during the next meeting, when other settings cannot be changed.
        out = self.app("""
disk_full()
lost = meeting()
end(lost)
disk_full(False)
meeting()
status = client.post(f"/api/meeting/{lost}/recording-notice/seen").status_code
print(json.dumps([status, said(lost)]))
""")
        self.assertEqual(out, [200, ["lost", []]])
        # The meeting left live has its recording lost too: that one was not closed.
        self.assertEqual(self.app("""
next_start()
print(json.dumps([said(1), said(2)]))
"""), [["lost", []], ["lost", [False]]])

    def test_closing_a_notice_on_a_full_disk_keeps_the_settings(self):
        out = self.app("""
disk_full()
lost = meeting()
end(lost)
config.update({"self_name": "デバン"})
settings = (data / "config.json").read_bytes()
def refuse(path, text, **kwargs):
    with open(path, "w"):  # as a full disk does: the file is there and nothing is in it
        pass
    raise OSError(errno.ENOSPC, "No space left on device")
write_text, pathlib.Path.write_text = pathlib.Path.write_text, refuse
status = client.post(f"/api/meeting/{lost}/recording-notice/seen").status_code
pathlib.Path.write_text = write_text
print(json.dumps([status, said(lost), (data / "config.json").read_bytes() == settings,
                  [p.name for p in data.glob("*.tmp")]]))
""")
        self.assertEqual(out, [200, ["lost", []], True, []])
        self.assertEqual(self.app("""
next_start()
print(json.dumps(said(1)))
"""), ["lost", [False]])

    def test_it_is_said_before_the_summary_is_made(self):
        out = self.app("""
asked = threading.Event()
class Hanging:
    available = local = True
    label = check_error = ""
    notice_pending = can_think_less = False
    def set_meeting_ctx(self, mid): pass
    def chat_json(self, *a, **k):
        asked.set()
        threading.Event().wait()

pipeline.llm = Hanging()
disk_full()
mid = meeting(lines=((1.0, 3.0), (4.0, 6.0), (7.0, 9.0)))
pipeline.end_meeting(by_user=True)
until(asked.is_set)
print(json.dumps([said(mid), mid in pipeline.archiving_ids]))
""")
        self.assertEqual(out, [["lost", [True]], True])

    def test_the_text_is_not_promised_when_a_line_failed_or_quitting_gave_up(self):
        out = self.app("""
def fail(audio, language=None):
    raise RuntimeError("recognition failed")
pipeline.asr.transcribe = fail
disk_full()
mid = meeting()
pipeline._on_segment("sys", __import__("datetime").datetime.now(), np.full(16000, 0.1, dtype="float32"))
end(mid)
dropped = said(mid)
later = meeting()
pipeline.hurry()
end(later)
print(json.dumps([dropped, said(later)]))
""")
        self.assertEqual(out, [["lost", [False]], ["lost", [False]]])

    def test_a_meeting_too_short_for_a_recording_is_not_called_lost(self):
        out = self.app("""
disk_full()
short = meeting(seconds=0.5, lines=((0.0, 0.7),))
end(short)
# Paused at once and ended much later, say: the times are long and the sound is not.
brief_sound = meeting(seconds=0.5, lines=((0.0, 30.0),))
end(brief_sound)
silent = meeting(seconds=0, lines=())
end(silent)
print(json.dumps([said(short), said(brief_sound), said(silent)]))
""")
        self.assertEqual(out, [["", []], ["", []], ["", []]])
        self.assertEqual(self.app("""
next_start()
print(json.dumps([said(1), said(3)]))
"""), [["", []], ["", []]])

    def test_cut_off_before_there_is_anything_to_show_for_it(self):
        # Two left live: one with a line 0.7 seconds in, one with nothing but a memo.
        self.app("""
for memo, ends in (("", 0.7), ("メモ", None)):
    mid = db.insert("meetings", {"title": "", "started_at": time.time(), "created_at": time.time(), "status": "live",
                                 "record_on": 1, "memo": memo})
    if ends:
        db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 0.0, "end_time": ends,
                                 "ts": time.time(), "text": "はい"})
print(json.dumps(None))
""")
        self.assertEqual(self.app("""
next_start()
print(json.dumps([client.get("/api/status").json()["recording_lost"],
                  [client.get(f"/api/meeting/{r['id']}").json()["recording"] for r in db.query("SELECT id FROM meetings")]]))
"""), [[], ["", ""]])

    def test_a_recording_the_user_removed_is_not_called_lost(self):
        self.app("""
mid = meeting()
end(mid)
(data / "audio" / f"meeting-{mid}.wav").unlink()
print(json.dumps(None))
""")
        self.assertEqual(self.app("""
next_start()
print(json.dumps(said(1)))
"""), ["", []])

    def test_a_file_the_database_would_not_list_is_neither_saved_nor_lost(self):
        out = self.app("""
mid = meeting()
end(mid)
db.execute("DELETE FROM audio_segments")
db.execute("UPDATE meetings SET audio_path=NULL")
print(json.dumps(said(mid)))
""")
        self.assertEqual(out, ["", []])

    def test_importing_and_restoring_do_not_report_what_was_not_lost(self):
        out = self.app("""
from app import exporter
saved = meeting()
end(saved)
disk_full()
lost = meeting()
end(lost)
disk_full(False)
removed = meeting()
end(removed)
for mid in (saved, lost, removed):
    client.delete(f"/api/meeting/{mid}")
banner = client.get("/api/status").json()["recording_lost"]
for item in db.query("SELECT id FROM trash"):
    client.post(f"/api/trash/{item['id']}/restore")
restored = [said(saved), said(lost)]
# An archive made after one recording had gone from the disk: it holds no file for it.
(data / "audio" / f"meeting-{removed}.wav").unlink()
exporter.export_archive(data / "all.deban")
print(json.dumps([banner, restored]))
""")
        self.assertEqual(out, [[], [["saved", []], ["lost", []]]])
        other = self.data / "other"
        other.mkdir()
        archive = str(self.data / "all.deban")
        imported = self.app(f"""
from app import exporter
summary = exporter.import_archive(pathlib.Path({archive!r}))
next_start()
rows = db.query("SELECT id FROM meetings ORDER BY started_at")
print(json.dumps([summary["meetings"], [said(r["id"]) for r in rows]]))
""", other)
        self.assertEqual(imported, [3, [["saved", []], ["", []], ["", []]]])


# A recording written while the database would not take its entry: on disk, listed nowhere.
UNLISTED = """
import os
from app import trash

def unlisted():
    mid = meeting()
    end(mid)
    db.execute("DELETE FROM audio_segments WHERE meeting_id=?", (mid,))
    db.execute("UPDATE meetings SET audio_path=NULL WHERE id=?", (mid,))
    return mid

def files():
    return sorted(p.name for p in (data / "audio").iterdir())
"""


class ErasingAnUnlistedRecordingTests(Case):
    def test_listed_at_the_next_start_when_quitting_could_not_list_it(self):
        self.app("""
import os
meeting()
db.conn().execute("PRAGMA busy_timeout=100")
holder = sqlite3.connect(data / "database.sqlite", isolation_level=None)
holder.execute("BEGIN IMMEDIATE")  # something else holds the database
pipeline.hurry()  # "quit now"
pipeline.shutdown()
print(json.dumps(None), flush=True)
os._exit(0)  # the app has left, whatever was still being written
""")
        self.assertEqual(self.app("""
next_start()
print(json.dumps([said(1), sorted(p.name for p in (data / "audio").iterdir())]))
"""), [["saved", []], ["meeting-1.wav"]])  # the note of its name was left for this

    def test_what_quitting_left_on_disk_is_still_erased(self):
        # Held until the app was quit: two minutes of sound, and the only line saved is from the start.
        self.app("""
import os
meeting(seconds=120)
db.conn().execute("PRAGMA busy_timeout=100")
holder = sqlite3.connect(data / "database.sqlite", isolation_level=None)
holder.execute("BEGIN IMMEDIATE")
started = db.query_one("SELECT started_at FROM meetings")["started_at"]
pipeline.hurry()
pipeline.shutdown()
until(lambda: (data / "audio" / "meeting-1.wav").exists())
os.utime(data / "audio" / "meeting-1.wav", (started + 120,) * 2)  # written when it was quit
print(json.dumps(None), flush=True)
os._exit(0)
""")
        out = self.app("""
next_start()
client.delete("/api/meeting/1")
client.delete("/api/trash?kind=meeting")
print(json.dumps(sorted(p.name for p in (data / "audio").iterdir())))
""")
        self.assertEqual(out, [])

    def test_a_meeting_with_no_end_noted_takes_only_sound_from_its_start(self):
        out = self.app(UNLISTED + """
mid = unlisted()
db.execute("UPDATE meetings SET status='live', ended_at=NULL WHERE id=?", (mid,))
later = data / "audio" / f"meeting-{mid}-p1.wav"
later.write_bytes((data / "audio" / f"meeting-{mid}.wav").read_bytes())
os.utime(later, (time.time() + 3600,) * 2)  # begun an hour after this one started
client.delete(f"/api/meeting/{mid}")
client.delete("/api/trash?kind=meeting")
print(json.dumps(files()))
""")
        self.assertEqual(out, ["meeting-1-p1.wav"])

    def test_it_is_erased_with_its_meeting_however_that_is_done(self):
        out = self.app(UNLISTED + """
left = []
for erase_it in (lambda t: client.delete(f"/api/trash/{t}"), lambda t: client.delete("/api/trash?kind=meeting"),
                 lambda t: db.execute("UPDATE trash SET deleted_at=0") and trash.purge_expired()):
    mid = unlisted()
    audio = data / "audio"
    (audio / f"meeting-{mid}-p1.wav").write_bytes(b"a later part")
    (audio / f"meeting-{mid}.wav.tmp").write_bytes(b"cut off while written")
    client.delete(f"/api/meeting/{mid}")
    kept_while_it_can_be_restored = len(files())
    erase_it(db.query_one("SELECT id FROM trash")["id"])
    left.append([kept_while_it_can_be_restored, files()])
print(json.dumps(left))
""")
        self.assertEqual(out, [[3, []]] * 3)

    def test_restoring_brings_the_meeting_back_with_the_file_still_there(self):
        out = self.app(UNLISTED + """
mid = unlisted()
client.delete(f"/api/meeting/{mid}")
client.post(f"/api/trash/{db.query_one('SELECT id FROM trash')['id']}/restore")
print(json.dumps([files(), said(mid)]))
""")
        self.assertEqual(out, [["meeting-1.wav"], ["", []]])

    def test_only_what_is_surely_this_meeting_s_is_erased(self):
        out = self.app(UNLISTED + """
mid = unlisted()                       # meeting 1
for _ in range(9):
    other = meeting()
    end(other)                         # up to meeting 10, listed
audio = data / "audio"
for name in ("meeting-1.mp3", "meeting-1-notes.wav", "meeting-1-p1.wav", "meeting-1-p2.wav"):
    (audio / name).write_bytes(b"x")
db.execute("INSERT INTO audio_segments (meeting_id, path) VALUES (?,?)", (other, str(audio / "meeting-1-p1.wav")))
os.utime(audio / "meeting-1-p2.wav", (time.time() + 3 * 86400,) * 2)  # written days after the meeting
client.delete(f"/api/meeting/{mid}")
client.delete("/api/trash?kind=meeting")
print(json.dumps(files()))
""")
        self.assertEqual(out, sorted(["meeting-1.mp3", "meeting-1-notes.wav", "meeting-1-p1.wav", "meeting-1-p2.wav",
                                      *(f"meeting-{n}.wav" for n in range(2, 11))]))

    def test_an_earlier_recording_under_a_number_used_again_stays(self):
        # A copy of the database from before meeting 1 is put back: the next meeting is 1 again.
        out = self.app(UNLISTED + """
copy = sqlite3.connect(":memory:")
db.conn().backup(copy)
theirs = unlisted()
os.utime(data / "audio" / "meeting-1.wav", (time.time() - 3600,) * 2)  # an hour ago
copy.backup(db.conn())
mine = meeting(record=False)
end(mine)
client.delete(f"/api/meeting/{mine}")
client.delete("/api/trash?kind=meeting")
print(json.dumps([theirs, mine, files()]))
""")
        self.assertEqual(out, [1, 1, ["meeting-1.wav"]])


class DatabaseSwappedByHandTests(Case):
    """The numbers in the file names then stand for other meetings."""

    def test_an_old_copy_put_back_and_then_the_newer_one_again(self):
        out = self.app(UNLISTED + """
def copy_of_the_database():
    copy = sqlite3.connect(":memory:")
    db.conn().backup(copy)
    return copy

end(meeting())                            # meeting 1
first = copy_of_the_database()
end(meeting())                            # meeting 2
second = copy_of_the_database()
first.backup(db.conn())
end(meeting())                            # number 2 again: written beside the other
os.utime(data / "audio" / "meeting-2-p1.wav", (time.time() + 3600,) * 2)  # held an hour later
second.backup(db.conn())
client.delete("/api/meeting/2")
client.delete("/api/trash?kind=meeting")
print(json.dumps(files()))
""")
        self.assertEqual(out, ["meeting-1.wav", "meeting-2-p1.wav"])

    def test_the_database_removed_and_another_computer_s_meetings_imported(self):
        theirs = self.data / "other"
        theirs.mkdir()
        self.app("""
from app import exporter
for _ in range(3):
    end(meeting(record=False))
exporter.export_archive(data / "theirs.deban")
print(json.dumps(None))
""", theirs)
        self.app("""
for _ in range(3):
    end(meeting())
print(json.dumps(None))
""")
        for path in self.data.glob("database.sqlite*"):
            path.unlink()
        archive = str(theirs / "theirs.deban")
        out = self.app(UNLISTED + f"""
from app import exporter
os.utime(data / "audio" / "meeting-3.wav", (time.time() + 3600,) * 2)  # held after theirs had ended
exporter.import_archive(pathlib.Path({archive!r}))
numbers = [r["id"] for r in db.query("SELECT id FROM meetings ORDER BY id")]
client.delete("/api/meeting/3")
client.delete("/api/trash?kind=meeting")
print(json.dumps([numbers, files()]))
""")
        self.assertEqual(out, [[1, 2, 3], ["meeting-1.wav", "meeting-2.wav", "meeting-3.wav"]])


def without_the_new_columns():
    """1.0.3's tables are today's without the columns added since."""
    return """
import sqlite3
for column in ("record_on", "summary_error", "missing_audio", "recording_stopped_at", "recording_saved_to"):
    db.conn().execute(f"ALTER TABLE meetings DROP COLUMN {column}")
db.conn().commit()
"""


class UpgradeFrom103Tests(Case):
    def test_a_database_of_1_0_3_opens_and_the_copies_kept_before_it_stay(self):
        self.app("""
mid = meeting()
end(mid)
disk_full()
end(meeting())
""" + without_the_new_columns() + """
kept = data / "backups" / "before-1.0.3-20260101-000000"
kept.mkdir(parents=True)
(kept / "database.sqlite").write_bytes(b"the copy made then")
print(json.dumps(None))
""")
        out = self.app("""
next_start()
kept = data / "backups" / "before-1.0.3-20260101-000000" / "database.sqlite"
print(json.dumps([[said(1), said(2)], [r["record_on"] for r in db.query("SELECT record_on FROM meetings")],
                  db.user_version(), kept.read_bytes().decode(),
                  len(db.query("SELECT 1 FROM utterances"))]))
""")
        self.assertEqual(out, [[["saved", []], ["", []]], [None, None], 2, "the copy made then", 2])


# What makes adding the columns fail, from before the database is first opened until
# free() is called.
HELD = """
import os, sqlite3
connect = sqlite3.connect
sqlite3.connect = lambda *a, **k: connect(*a, **{**k, "timeout": 0.2})
holder = connect(os.path.join(os.environ["MC_DATA_DIR"], "database.sqlite"), isolation_level=None)
holder.execute("BEGIN IMMEDIATE")  # another program in the middle of writing
free = holder.rollback
"""
FULL = """
import sqlite3
connect, full = sqlite3.connect, [True]

class FullDisk:
    def __init__(self, real):
        self.__dict__["real"] = real
    def __getattr__(self, name):
        return getattr(self.real, name)
    def __setattr__(self, name, value):
        setattr(self.real, name, value)
    def execute(self, sql, *params):
        if full and sql.split()[0].upper() in ("ALTER", "INSERT", "UPDATE", "DELETE"):
            raise sqlite3.OperationalError("database or disk is full")
        return self.real.execute(sql, *params)

sqlite3.connect = lambda *a, **k: FullDisk(connect(*a, **k))
free = full.clear
"""


class ColumnCouldNotBeAddedTests(Case):
    def test_while_something_else_holds_the_database(self):
        self.without_the_column(HELD)

    def test_on_a_full_disk(self):
        self.without_the_column(FULL)

    def without_the_column(self, trouble):
        # As 1.0.3 left it, with what a start would write about if it could: a meeting
        # still live and a voiceprint without a name.
        self.app("""
end(meeting())
meeting()
db.insert("speakers", {"name": "", "created_at": time.time()})
""" + without_the_new_columns() + """
print(json.dumps(None))
""")
        out = run(trouble + PRELUDE + MEETINGS + """
def columns():
    return sorted({"record_on", "summary_error", "missing_audio", "recording_stopped_at", "recording_saved_to"}
                  & {r["name"] for r in db.query("PRAGMA table_info(meetings)")})

for name in ("prepare_models", "_recover_orphans"):
    setattr(pipeline, name, lambda *a: None)
pipeline._boot_guarded()
opened = [pipeline.boot_error, pipeline.ready, columns()]
old = [client.get("/api/history").status_code, len(client.get("/api/history").json()),
       [said(1), said(2)],
       [client.get(f"/api/meeting/{m}{page}").status_code for m in (1, 2)
        for page in ("", "/roster", "/audio_segments", "/near_misses", "/memo")]]
free()
# Still without the columns: they are added at a start.
done = meeting()
end(done)
new = [columns(), db.query_one("SELECT status FROM meetings WHERE id=?", (done,))["status"], said(done),
       client.get("/api/history").status_code]
disk_full()
failed = meeting()
end(failed)
# Seen to fail in this run, which needs no column.
new += [db.query_one("SELECT status FROM meetings WHERE id=?", (failed,))["status"], said(failed)]
print(json.dumps([opened, old, new]))
""", self.data, env={"HOME": str(self.data), "USERPROFILE": str(self.data)})
        self.assertEqual(out, [[None, True, []],
                               [200, 2, [["saved", []], ["", []]], [200] * 10],
                               [[], "done", ["saved", []], 200, "done", ["lost", [True]]]])
        # The next start adds them. Of the meetings held meanwhile it is not known
        # whether they were to be recorded, so nothing is said.
        after = self.app("""
next_start()
later = meeting()
print(json.dumps([[r["record_on"] for r in db.query("SELECT record_on FROM meetings ORDER BY id")],
                  [client.get(f"/api/meeting/{m}").json()["recording"] for m in (1, 2, 3, 4)],
                  client.get("/api/status").json()["recording_lost"]]))
""")
        self.assertEqual(after, [[None, None, None, None, 1], ["saved", "", "saved", ""], []])


def tagged_1_0_3(dest):
    """The released 1.0.3 service, or None where the tag was not fetched (a shallow clone)."""
    archive = subprocess.run(["git", "archive", "v1.0.3", "app"], cwd=ROOT, capture_output=True)
    if archive.returncode != 0:
        return None
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(dest, filter="data") if sys.version_info >= (3, 12) else tar.extractall(dest)
    return dest


class OpenedBy103Tests(Case):
    def released(self, code):
        env = {**os.environ, "MC_DATA_DIR": str(self.data), "HOME": str(self.data), "USERPROFILE": str(self.data),
               "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run([PY, "-c", PRELUDE + MEETINGS + code], cwd=self.old, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    def test_between_1_0_3_and_this_version_and_back_nothing_is_lost(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.old = tagged_1_0_3(folder.name)
        if not self.old:
            self.skipTest("the v1.0.3 tag is not in this clone")
        counts = """
def counts():
    return [db.query_one(f"SELECT COUNT(*) c FROM {t}")["c"] for t in ("meetings", "utterances", "audio_segments")]
"""
        # 1.0.3 writes the data: one recording saved, one lost on a full disk.
        self.assertEqual(self.released(counts + """
end(meeting())
disk_full()
end(meeting())
print(json.dumps(counts()))
"""), [2, 2, 1])
        # This version opens it, says nothing of the old meetings, and adds three of its own.
        self.assertEqual(self.app(counts + """
next_start()
before = [counts(), client.get("/api/status").json()["recording_lost"],
          [client.get(f"/api/meeting/{m}").json()["recording"] for m in (1, 2)]]
end(meeting())
disk_full()
end(meeting())
disk_full(False)
meeting()  # left live
print(json.dumps([before, counts()]))
"""), [[[2, 2, 1], [], ["saved", ""]], [5, 5, 2]])
        # 1.0.3 again: it opens, closes the live meeting, and reads, restores, exports and records.
        out = self.released(counts + """
for name in ("prepare_models", "_recover_orphans"):
    setattr(pipeline, name, lambda *a: None)
pipeline._boot()
read = [client.get("/api/history").status_code, [len(client.get(f"/api/meeting/{m}").json()["utterances"]) for m in range(1, 6)]]
client.delete("/api/meeting/4")
client.post(f"/api/trash/{db.query_one('SELECT id FROM trash')['id']}/restore")
from app import exporter
exporter.export_archive(data / "from-103.deban")
end(meeting())
print(json.dumps([read, counts(), db.query_one("PRAGMA integrity_check")["integrity_check"]]))
""")
        self.assertEqual(out, [[200, [1, 1, 1, 1, 1]], [6, 6, 3], "ok"])
        back = self.app(counts + """
next_start()
print(json.dumps([counts(), [r["record_on"] for r in db.query("SELECT record_on FROM meetings ORDER BY started_at")],
                  [client.get(f"/api/meeting/{r['id']}").json()["recording"]
                   for r in db.query("SELECT id FROM meetings ORDER BY started_at")]]))
""")
        self.assertEqual(back, [[6, 6, 3], [None, None, 1, 1, 1, None], ["saved", "", "saved", "lost", "lost", "saved"]])


if __name__ == "__main__":
    unittest.main()
