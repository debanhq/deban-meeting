"""The copy on disk of what is being recorded: there when it is needed, gone when
it is not, and never there for a meeting that does not save recordings."""
import os
import pathlib
import subprocess
import tempfile
import unittest

from test_data_layer import PY, ROOT, run

PRELUDE = r"""
import hashlib, json, logging, os, pathlib, sys, threading, time, io
import numpy as np
from fastapi.testclient import TestClient
import app.pipeline as meeting_pipeline
from app import access, config, db, partial_audio, trash
from app.server import app, pipeline

class NoDetector:
    def __init__(self, *a, **k): pass
    def feed(self, samples): pass
    def flush(self): pass
meeting_pipeline.ChannelVAD = NoDetector
pipeline.ready = True
pipeline.asr.engine = object()
client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer " + access.token()})
config.ensure_dirs()
unfinished = config.DATA_DIR / "recording-unfinished"
logged = io.StringIO()
logging.getLogger().addHandler(logging.StreamHandler(logged))

def recognise():
    while True:
        item = pipeline.transcribe_q.get()
        if item[0] is None:
            item[3].set()
threading.Thread(target=recognise, daemon=True).start()

def begin(record=True):
    return client.post("/api/meeting/start", json={"consent": True, "record": record}).json()["meeting_id"]

def hear(mid, seconds=2.0, at=0.2, step=1600):
    rng = np.random.default_rng(int(at * 1000))
    for _ in range(int(seconds * 16000 / step)):
        system = (at * rng.random(step)).astype("float32")
        pipeline.receive_audio(mid, np.stack([system, system * 0.5], axis=1))

def parts():
    return {p.relative_to(unfinished).as_posix(): p.stat().st_size for p in unfinished.rglob("*") if p.is_file()} if unfinished.exists() else None

def end():
    mid = pipeline.meeting_id
    pipeline.end_meeting(by_user=True)
    for _ in range(200):
        if mid not in pipeline.archiving_ids:
            return mid
        time.sleep(0.02)

def recording(mid):
    path = db.query_one("SELECT audio_path FROM meetings WHERE id=?", (mid,))["audio_path"]
    return pathlib.Path(path) if path else None

def segments(mid):
    return db.query("SELECT path, duration, start_off FROM audio_segments WHERE meeting_id=?", (mid,))

def boot():
    pipeline.prepare_models = lambda *a: None
    pipeline._recover_orphans = lambda *a: None
    pipeline._boot()
"""


class Case(unittest.TestCase):
    def run_app(self, code, data_dir=None):
        if data_dir:
            return run(PRELUDE + code, data_dir)
        with tempfile.TemporaryDirectory() as fresh:
            return run(PRELUDE + code, pathlib.Path(fresh))

    def crash(self, data_dir, code):
        """Run until the code says it is done, then end without any clean-up."""
        result = subprocess.run([PY, "-c", PRELUDE + code + "\nsys.stdout.flush(); os.kill(os.getpid(), 9)\n"],
                                cwd=ROOT, capture_output=True, text=True, timeout=120,
                                env={**__import__("os").environ, "MC_DATA_DIR": str(data_dir)})
        self.assertNotEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("ready-to-die", result.stdout, result.stderr[-2000:])


class NothingWhenNotRecordingTests(Case):
    def test_no_byte_of_sound_reaches_the_disk_with_saving_off(self):
        out = self.run_app("""
mid = begin(record=False)
hear(mid)
during = [parts(), sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())]
end()
print(json.dumps([during, parts(), recording(mid) is None]))
""")
        self.assertEqual(out, [[None, []], None, True])


class NormalEndTests(Case):
    def test_the_finished_recording_is_byte_for_byte_what_it_was_without_the_copy(self):
        code = """
if PLAIN:
    partial_audio.Mirror = None
    real = pipeline.recorder.start
    pipeline.recorder.start = lambda *a, **k: real()
mid = begin()
hear(mid, 1.5)
client.post("/api/meeting/pause"); hear(mid, 1.0, 0.9); client.post("/api/meeting/resume")
hear(mid, 1.5, 0.4)
during = sorted(parts() or {})
sizes = parts() or {}
end()
print(json.dumps([hashlib.sha256(recording(mid).read_bytes()).hexdigest(), during,
                  sizes.get(f"meeting-{mid}-0/sys.s16"), parts(), len(segments(mid))]))
"""
        plain = self.run_app("PLAIN = True\n" + code)
        copied = self.run_app("PLAIN = False\n" + code)
        self.assertEqual(plain[0], copied[0])
        self.assertEqual(copied[1], ["meeting-1-0/meta.json", "meeting-1-0/mic.s16", "meeting-1-0/sys.s16"])
        self.assertEqual(copied[2], 3 * 16000 * 2)  # 16-bit, and nothing from the pause
        self.assertEqual(copied[3:], [{}, 1])

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_only_this_account_can_read_the_copy(self):
        out = self.run_app("""
mid = begin()
hear(mid, 0.5)
folder = unfinished / f"meeting-{mid}-0"
print(json.dumps([oct(p.stat().st_mode & 0o777) for p in (unfinished, folder, folder / "meta.json", folder / "sys.s16", folder / "mic.s16")]))
""")
        self.assertEqual(out, ["0o700", "0o700", "0o600", "0o600", "0o600"])

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_only_this_account_can_read_the_finished_recording(self):
        out = self.run_app("""
os.umask(0o022)
mid = begin()
hear(mid, 1.5)
end()
print(json.dumps([oct(recording(mid).stat().st_mode & 0o777), [p.name for p in (config.DATA_DIR / "audio").glob("*.tmp")]]))
""")
        self.assertEqual(out, ["0o600", []])

    def test_under_a_second_leaves_nothing(self):
        out = self.run_app("""
mid = begin()
hear(mid, 0.5)
end()
print(json.dumps([parts(), recording(mid) is None, segments(mid)]))
""")
        self.assertEqual(out, [{}, True, []])


class CrashTests(Case):
    def test_killed_in_the_middle_of_a_meeting_with_no_line_yet(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 3.0)
with open(unfinished / f"meeting-{mid}-0" / "sys.s16", "ab") as f:
    f.write(b"\\x01")        # a write cut in the middle of a sample
print("ready-to-die")
""")
            out = self.run_app("""
boot()
m = db.query_one("SELECT status, duration FROM meetings WHERE id=1")
audio = client.get("/api/audio/1")
print(json.dumps([m["status"], round(m["duration"], 2), [s["duration"] for s in segments(1)],
                  audio.status_code, len(audio.content), parts()]))
boot()   # a second start finds nothing more to do
""", data)
            self.assertEqual(out, ["done", 3.0, [3.0], 200, 44 + 3 * 16000 * 2, {}])
            self.assertEqual(self.run_app("print(json.dumps(len(segments(1))))", data), 1)

    def test_a_meeting_taken_up_again_is_as_long_as_what_was_heard_and_said(self):
        for record, expected in ((True, 12.0), (False, 7.0)):
            with tempfile.TemporaryDirectory() as folder:
                data = pathlib.Path(folder)
                self.crash(data, """
mid = begin(record=%s)
hear(mid, 12.0)
began = db.query_one("SELECT started_at FROM meetings WHERE id=?", (mid,))["started_at"]
db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 0.1, "end_time": 7.1,   # one long first line
                         "ts": began, "lang": "ja", "text": "a line"})
print("ready-to-die")
""" % record)
                out = self.run_app("""
boot()
m = db.query_one("SELECT duration, started_at, ended_at FROM meetings WHERE id=1")
print(json.dumps([round(m["duration"], 1), round(m["ended_at"] - m["started_at"], 1)]))
""", data)
                self.assertEqual(out, [expected, expected], record)

    def test_said_kept_when_it_could_not_be_written_and_saved_once_the_copy_has_given_it_back(self):
        # 1.0.4's notice and the running copy together.
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            now = self.run_app("""
mid = begin()
hear(mid, 2.0)
def full(*a, **k):
    raise OSError(28, "No space left on device")
pipeline.recorder.save_segment = full
end()
time.sleep(.3)
print(json.dumps([[n["id"] for n in client.get("/api/status").json()["recording_lost"]],
                  client.get(f"/api/meeting/{mid}").json()["recording"], client.get("/api/status").json()["not_saved"]]))
""", data)
            self.assertEqual(now, [[], "copy", "in_copy"])    # not called lost: the copy is there
            later = self.run_app("""
boot()
status = client.get("/api/status").json()
print(json.dumps([status["recording_lost"], client.get("/api/meeting/1").json()["recording"], status["not_saved"], len(segments(1))]))
""", data)
            self.assertEqual(later, [[], "saved", "", 1])

    def test_killed_after_the_recording_was_written_but_before_it_was_listed(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 2.0)
real = db.insert
def die(table, row):
    if table == "audio_segments":
        print("ready-to-die"); sys.stdout.flush(); os.kill(os.getpid(), 9)
    return real(table, row)
db.insert = die
pipeline.end_meeting(by_user=True)
time.sleep(10)
""")
            out = self.run_app("""
boot()
files = sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())
print(json.dumps([files, [(pathlib.Path(s["path"]).name, s["duration"]) for s in segments(1)], recording(1).name, parts()]))
""", data)
            self.assertEqual(out, [["meeting-1.wav"], [["meeting-1.wav", 2.0]], "meeting-1.wav", {}])

    def test_a_deleted_or_replaced_meeting_is_not_brought_back(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 2.0)
db.execute("UPDATE meetings SET uuid='another' WHERE id=?", (mid,))  # the number now means another meeting
print("ready-to-die")
""")
            out = self.run_app("""
boot()
print(json.dumps([segments(1), parts(), sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())]))
""", data)
            self.assertEqual(out, [[], {}, []])


    def test_killed_again_while_recovering_still_makes_one_recording(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 2.0)
print("ready-to-die")
""")
            self.crash(data, """
real = db.insert
def die(table, row):
    if table == "audio_segments":
        print("ready-to-die"); sys.stdout.flush(); os.kill(os.getpid(), 9)
    return real(table, row)
db.insert = die
boot()
""")
            out = self.run_app("""
boot()
print(json.dumps([sorted(p.name for p in (config.DATA_DIR / "audio").iterdir()), len(segments(1)), parts()]))
""", data)
            self.assertEqual(out, [["meeting-1.wav"], 1, {}])


class DiskTroubleTests(Case):
    def test_a_disk_that_fills_while_recording_leaves_the_recording_as_before(self):
        out = self.run_app("""
mid = begin()
hear(mid, 1.0)
class Full:
    def write(self, data): raise OSError(28, "No space left on device")
    def fileno(self): return 1
    def close(self): pass
pipeline.recorder.mirror._files["sys"] = Full()
hear(mid, 1.0, 0.7)
still = [pipeline.state, pipeline.recorder.mirror.failed]
end()
print(json.dumps([still, segments(mid)[0]["duration"], parts(), "could not be written" in logged.getvalue()]))
""")
        self.assertEqual(out, [["recording", True], 2.0, {}, True])

    def test_a_recording_that_cannot_be_written_is_made_at_the_next_start(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            out = self.run_app("""
mid = begin()
hear(mid, 2.0)
import wave
real = wave.open
def full(*a, **k): raise OSError(28, "No space left on device")
wave.open = full
end()
kept = sorted(parts())
failed_again = partial_audio.recover(db, pipeline.recorder)   # still full: kept
kept_still = sorted(parts())
wave.open = real
print(json.dumps([recording(mid) is None, kept, failed_again, kept_still == kept,
                  sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())]))
""", data)
            self.assertEqual(out[0], True)
            self.assertIn("meeting-1-0/sys.s16", out[1])
            self.assertEqual(out[2:], [0, True, []])
            out = self.run_app("""
boot()
print(json.dumps([segments(1)[0]["duration"], parts()]))
""", data)
            self.assertEqual(out, [2.0, {}])


    def test_a_meeting_whose_only_sound_could_not_be_recovered_is_kept_with_it(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 2.0)
print("ready-to-die")
""")
            out = self.run_app("""
import wave
def full(*a, **k): raise OSError(28, "No space left on device")
wave.open = full
boot()
m = db.query_one("SELECT status FROM meetings WHERE id=1")
print(json.dumps([m and m["status"], sorted(parts() or {}), client.get("/api/status").json()["unrecovered"]]))
""", data)
            self.assertEqual(out, ["done", ["meeting-1-0/meta.json", "meeting-1-0/mic.s16", "meeting-1-0/sys.s16"], 1])
            out = self.run_app("""
boot()
m = db.query_one("SELECT duration, ended_at - started_at AS long FROM meetings WHERE id=1")
print(json.dumps([segments(1)[0]["duration"], round(m["duration"], 2), round(m["long"], 2), parts(),
                  client.get("/api/status").json()["unrecovered"]]))
""", data)
            self.assertEqual(out, [2.0, 2.0, 2.0, {}, 0])

    def test_the_copy_stops_when_little_space_is_left_and_the_window_is_told(self):
        out = self.run_app("""
partial_audio.SYNC_SEC = 0.05
states = []
publish = pipeline._pub_state
pipeline._pub_state = lambda: (states.append(pipeline._sound_at_risk()["copy_stopped"]), publish())
mid = begin()
hear(mid, 1.0)
free = partial_audio.MIN_FREE
partial_audio.MIN_FREE = 10 ** 18               # the disk fills
time.sleep(0.4)
size = parts()[f"meeting-{mid}-0/sys.s16"]
hear(mid, 1.0, 0.7)
running = [parts()[f"meeting-{mid}-0/sys.s16"] == size, client.get("/api/status").json()["copy_stopped"], states[-1], pipeline.state]
end()
after = [segments(mid)[0]["duration"], parts()]
second = begin()                                 # already short of space at the start
hear(second, 1.0)
none = [parts(), client.get("/api/status").json()["copy_stopped"]]
end()
partial_audio.MIN_FREE = free
third = begin()
hear(third, 1.0)
print(json.dumps([running, after, none, segments(second)[0]["duration"], client.get("/api/status").json()["copy_stopped"]]))
""")
        self.assertEqual(out, [[True, True, True, "recording"], [2.0, {}], [{}, True], 1.0, False])


# A meeting whose recording could not be written: its sound is only in the running copy.
ONLY_A_COPY = """
import wave
real = wave.open
def full(*a, **k):
    if len(a) > 1 and a[1] == "wb":
        raise OSError(28, "No space left on device")
    return real(*a, **k)
wave.open = full
mid = begin()
hear(mid, 2.0)
db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 0.1, "end_time": 1.9,
                         "ts": time.time(), "lang": "ja", "text": "a line"})
end()
time.sleep(.3)
wave.open = real

def told():
    status = client.get("/api/status").json()
    return [[n["id"] for n in status["recording_lost"]], status["not_saved"], status["unrecovered"]]
"""


# What is said of the recording: the window's own warning, 1.0.4's notices, the
# count of copies that could not be recovered, and History.
SAID = """
def said():
    status = client.get("/api/status").json()
    return [status["not_saved"], status["recording_lost"], status["unrecovered"],
            client.get("/api/meeting/1").json()["recording"]]
"""


class CopyIsThereTests(Case):
    """While the copy is there, the recording is not called unsaved."""

    def test_at_the_end_at_a_start_that_cannot_recover_it_and_once_it_is_recovered(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            now = self.run_app(ONLY_A_COPY + SAID + """
print(json.dumps(said()))
""", data)
            self.assertEqual(now, ["in_copy", [], 0, "copy"])
            still_full = self.run_app(SAID + """
import wave
real = wave.open
def full(*a, **k):
    if len(a) > 1 and a[1] == "wb":
        raise OSError(28, "No space left on device")
    return real(*a, **k)
wave.open = full
boot()
print(json.dumps([said(), bool(parts()), partial_audio.unsaved_note()]))
""", data)
            self.assertEqual(still_full, [["", [], 1, "copy"], True, None])   # said once, by the count
            later = self.run_app(SAID + """
boot()
print(json.dumps([said(), parts()]))
""", data)
            self.assertEqual(later, [["", [], 0, "saved"], {}])

    def test_closed_it_stays_closed_and_keeps_nothing_waiting(self):
        out = self.run_app(ONLY_A_COPY + SAID + """
client.post("/api/recording-warning/seen")
print(json.dumps([said(), pipeline.unsaved_recording, partial_audio.unsaved_note()]))
""")
        self.assertEqual(out, [["", [], 0, "copy"], None, None])

    def test_a_copy_that_had_stopped_says_what_is_missing_once_it_is_used_up(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            now = self.run_app(ONLY_A_COPY.replace("end()\n", "pipeline.recorder.unprotected = pipeline.recorder.mirror.failed = True\nend()\n") + SAID + """
print(json.dumps(said()))
""", data)
            self.assertEqual(now, ["in_copy_part", [], 0, "copy_part"])
            still_full = self.run_app(SAID + """
import wave
real = wave.open
def full(*a, **k):
    if len(a) > 1 and a[1] == "wb":
        raise OSError(28, "No space left on device")
    return real(*a, **k)
wave.open = full
boot()
print(json.dumps(said()))
""", data)
            self.assertEqual(still_full, ["in_copy_part", [], 0, "copy_part"])   # said on its own, not counted too
            later = self.run_app(SAID + """
boot()
print(json.dumps(said()))
""", data)
            self.assertEqual(later, ["saved_up_to", [], 0, "saved"])   # not "unsaved": how far it goes

    def test_a_copy_that_stopped_says_so_after_a_crash_too(self):
        # Stopped, and ended before anything but the copy itself could note it.
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 2.0)
pipeline.recorder.mirror.failed = True
pipeline.recorder.mirror.close()
print("ready-to-die")
""")
            out = self.run_app("""
import wave
real = wave.open
def full(*a, **k):
    if len(a) > 1 and a[1] == "wb":
        raise OSError(28, "No space left on device")
    return real(*a, **k)
wave.open = full
boot()
print(json.dumps([pipeline.copy_of(1), partial_audio.with_sound()]))
""", data)
            self.assertEqual(out, ["part", {"1": True}])

    def test_without_a_second_of_sound_in_the_copy_it_is_lost(self):
        out = self.run_app(ONLY_A_COPY + SAID + """
for channel in ("sys", "mic"):
    os.truncate(unfinished / f"meeting-{mid}-0" / f"{channel}.s16", 100)
print(json.dumps([said()[0], client.get("/api/meeting/1").json()["recording"]]))
""")
        self.assertEqual(out, ["not_recorded", "lost"])


class DeletionTests(Case):
    def test_in_recently_deleted_the_copy_is_kept_and_nothing_is_said_of_it(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            now = self.run_app(ONLY_A_COPY + """
before = [bool(parts()), told()[0] or told()[1]]
client.delete(f"/api/meeting/{mid}")
print(json.dumps([before, bool(parts()), told()]))
""", data)
            self.assertTrue(now[0][0] and now[0][1], now)
            self.assertEqual(now[1:], [True, [[], "", 0]])
            later = self.run_app("""
def told():
    status = client.get("/api/status").json()
    return [status["recording_lost"], status["not_saved"], status["unrecovered"]]
boot()
kept = [bool(parts()), told()]
client.post("/api/trash/%d/restore" % db.query_one("SELECT id FROM trash")["id"])
boot()
print(json.dumps([kept, len(segments(1)), parts(), recording(1).is_file(), told()]))
""", data)
            self.assertEqual(later, [[True, [[], "", 0]], 1, {}, True, [[], "", 0]])

    def test_erasing_takes_the_copy_and_restoring_is_not_needed_for_that(self):
        out = self.run_app(ONLY_A_COPY + """
client.delete(f"/api/meeting/{mid}")
kept = bool(parts())
client.delete("/api/trash/%d" % db.query_one("SELECT id FROM trash")["id"])
print(json.dumps([kept, parts(), sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())]))
""")
        self.assertEqual(out, [True, {}, []])

    def test_a_recording_made_from_the_copy_and_never_listed_is_erased_too(self):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder)
            self.crash(data, """
mid = begin()
hear(mid, 2.0)
print("ready-to-die")
""")
            out = self.run_app("""
# Days later: by its time the file cannot be told to be this meeting's, only the copy names it.
db.execute("UPDATE meetings SET started_at = started_at - 864000")
real = db.insert
def refuse(table, row):
    if table == "audio_segments":
        raise __import__("sqlite3").OperationalError("database or disk is full")
    return real(table, row)
db.insert = refuse
boot()
made = [sorted(p.name for p in (config.DATA_DIR / "audio").iterdir()), bool(parts())]
client.delete("/api/meeting/1")
kept = sorted(p.name for p in (config.DATA_DIR / "audio").iterdir())
for item in trash.list_items():
    trash.purge_one(item["id"])
print(json.dumps([made, kept, sorted(p.name for p in (config.DATA_DIR / "audio").iterdir()), parts()]))
""", data)
            self.assertEqual(out, [[["meeting-1.wav"], True], ["meeting-1.wav"], [], {}])

    def test_half_written_recordings_of_that_meeting_go_and_nothing_else(self):
        out = self.run_app("""
audio = config.DATA_DIR / "audio"
mid = begin(); hear(mid, 1.5); end()
planted = [f"meeting-{mid}.wav.tmp", f"meeting-{mid}-p1.wav.tmp", f"meeting-{mid}0.wav.tmp", f"meeting-{mid}.wav.tmp.keep",
           f"my-meeting-{mid}.wav.tmp", "notes.tmp"]
for name in planted:
    (audio / name).write_bytes(b"x")
os.symlink(audio / "notes.tmp", audio / f"meeting-{mid}-p2.wav.tmp")   # a link is not ours
client.delete(f"/api/meeting/{mid}")
deleted = sorted(p.name for p in audio.glob("*tmp*"))
(audio / f"meeting-{mid}.wav.tmp").write_bytes(b"x")
for item in trash.list_items():
    trash.purge_one(item["id"])
purged = sorted(p.name for p in audio.glob("*tmp*"))
(audio / "meeting-77.wav.tmp").write_bytes(b"x")
partial_audio.recover(db, pipeline.recorder)     # at a start
print(json.dumps([deleted, purged, sorted(p.name for p in audio.glob("*tmp*"))]))
""")
        kept = ["meeting-1-p2.wav.tmp", "meeting-1.wav.tmp.keep", "meeting-10.wav.tmp", "my-meeting-1.wav.tmp", "notes.tmp"]
        # In Recently deleted everything stays, to be restored with; erasing takes this meeting's.
        everything = sorted([*kept, "meeting-1-p1.wav.tmp", "meeting-1.wav.tmp"])
        self.assertEqual(out, [everything, kept,
                               ["meeting-1-p2.wav.tmp", "meeting-1.wav.tmp.keep", "my-meeting-1.wav.tmp", "notes.tmp"]])

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_a_recordings_folder_that_cannot_be_read_never_stops_a_start(self):
        out = self.run_app("""
audio = config.DATA_DIR / "audio"
os.chmod(audio, 0)
try:
    boot()
    partial_audio.discard_temps(1)
    result = "started"
except OSError as error:
    result = type(error).__name__
finally:
    os.chmod(audio, 0o700)
print(json.dumps(result))
""")
        self.assertEqual(out, "started")

    def test_a_warning_nobody_closed_comes_back_at_the_next_start(self):
        with tempfile.TemporaryDirectory() as fresh:
            data = pathlib.Path(fresh)
            self.crash(data, """
mid = begin(); hear(mid, 1.5)
partial_audio.note_unsaved({"meeting_id": mid, "warning": "not_recorded", "partial": True})
print("ready-to-die")
""")
            out = self.run_app("""
boot()
print(json.dumps(pipeline.snapshot()["not_saved"]))
""", data)
        self.assertEqual(out, "not_recorded")


if __name__ == "__main__":
    unittest.main()
