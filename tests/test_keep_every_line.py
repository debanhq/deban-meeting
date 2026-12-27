"""A line the database will not take is kept and written later, and quitting says
what it would give up."""
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

from test_data_layer import service_python
from test_erase import Case

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The real recognition thread and database; only the speech model is replaced.
# Stretch of speech number n is recognised as the line "発言番号はnです".
LINES = """
import datetime, threading
from app.events import bus

heard = {"delay": 0.0}
def transcribe(audio, language=None):
    time.sleep(heard["delay"])
    return f"発言番号は{int(round(float(audio[0]) * 32768))}です", "ja"
pipeline.asr.transcribe = transcribe
pipeline.SAVE_AGAIN_SEC = 0.1
pipeline.SAVE_BEFORE_SUMMARY_SEC = 0.5
db.conn().execute("PRAGMA busy_timeout=100")
threading.Thread(target=pipeline._asr_worker, daemon=True).start()
events, _ = bus.subscribe()
seen = []

def start():
    return client.post("/api/meeting/start", json={"consent": True, "record": False}).json()["meeting_id"]

def say(*numbers):
    for n in numbers:
        audio = np.full(16000, 0.1, dtype="float32")
        audio[0] = n / 32768
        pipeline._on_segment("sys", datetime.datetime.now(), audio)

def until(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False

def told(kind):
    while not events.empty():
        seen.append(events.get())
    return [e for e in seen if e["type"] == kind]

def number(text):
    return int(text.split("は")[1].split("で")[0])

def saved(mid):
    return [number(r["text"]) for r in db.query("SELECT text FROM utterances WHERE meeting_id=? ORDER BY id", (mid,))]

def status():
    return client.get("/api/status").json()

class Refusing:
    \"\"\"Stands in front of the database and refuses to write lines.\"\"\"
    def __init__(self, execute=0, commit=0, message="disk I/O error"):
        self.real = db.conn()
        self.left = {"execute": execute, "commit": commit}
        self.message, self.writing = message, False
        db._conn = self
    def __getattr__(self, name):
        return getattr(self.real, name)
    def refuse(self, step):
        if self.left[step]:
            self.left[step] -= 1
            raise sqlite3.OperationalError(self.message)
    def execute(self, sql, *params):
        self.writing = sql.startswith("INSERT INTO utterances ")
        if self.writing:
            self.refuse("execute")
        return self.real.execute(sql, *params)
    def commit(self):
        if self.writing:
            self.writing = False
            self.refuse("commit")
        return self.real.commit()
"""


class KeptLineTests(Case):
    def test_a_locked_database_loses_nothing_and_the_order_holds(self):
        out = self.run_app(LINES + """
mid = start()
say(1)
until(lambda: saved(mid) == [1])
other = sqlite3.connect(data / "database.sqlite", isolation_level=None)
other.execute("BEGIN IMMEDIATE")  # another writer: a real "database is locked"
say(2, 3, 4)
until(lambda: status()["unsaved"] == 3)
shown = [(number(e["text"]), e["uid"] < 0) for e in told("utterance")]
during = [status()["unsaved"], saved(mid)]
time.sleep(0.5)  # several more attempts, all refused
other.execute("ROLLBACK")
until(lambda: status()["unsaved"] == 0)
say(5)
until(lambda: len(saved(mid)) == 5)
temps = {e["uid"]: number(e["text"]) for e in told("utterance") if e["uid"] < 0}
renamed = [temps[e["temp"]] for e in told("utterance_saved")]
times = [r["start_time"] for r in db.query("SELECT start_time FROM utterances ORDER BY id")]
print(json.dumps([shown, during, saved(mid), renamed, times == sorted(times),
                  [number(e["text"]) for e in told("utterance")]]))
""")
        self.assertEqual(out, [[[1, False], [2, True], [3, True], [4, True]], [3, [1]],
                               [1, 2, 3, 4, 5], [2, 3, 4], True, [1, 2, 3, 4, 5]])

    def test_a_database_that_cannot_be_read_either_does_not_stop_recognition(self):
        out = self.run_app(LINES + """
mid = start()
broken = {"on": True}
query = db.query_one
def unreadable(sql, params=()):
    if broken["on"] and sql.startswith("SELECT title"):
        raise sqlite3.OperationalError("disk I/O error")
    return query(sql, params)
db.query_one = unreadable
refusing = Refusing(execute=10**9)
say(1, 2)
until(lambda: pipeline.unfinished() == 2 and len(pipeline.unsaved) == 2)
during = len(pipeline.unsaved)
time.sleep(0.4)  # tried again, with the state still unreadable
refusing.left["execute"] = 0
say(3)
until(lambda: len(saved(mid)) == 3)
print(json.dumps([during, saved(mid), [number(e["text"]) for e in told("utterance")],
                  client.get("/api/status").status_code]))
""")
        self.assertEqual(out, [2, [1, 2, 3], [1, 2, 3], 200])

    def test_one_failed_write_or_commit_saves_the_line_once(self):
        out = self.run_app(LINES + """
rows = []
for step in ("execute", "commit"):
    mid = start()
    Refusing(**{step: 1})
    say(1, 2, 3)
    until(lambda: status()["unsaved"] == 0 and len(saved(mid)) >= 3)
    db.execute("UPDATE meetings SET memo='x' WHERE id=?", (mid,))  # takes nothing with it
    time.sleep(0.3)
    rows.append(saved(mid))
    db._conn = db._conn.real
    finish()
print(json.dumps(rows))
""")
        self.assertEqual(out, [[1, 2, 3], [1, 2, 3]])

    def test_ending_on_a_full_disk_without_recording_does_not_say_saved(self):
        out = self.run_app(LINES + """
mid = start()
full = Refusing(execute=10**9, message="database or disk is full")
say(1, 2)
until(lambda: status()["unsaved"] == 2)
shown = [number(e["text"]) for e in told("utterance")]
pipeline.end_meeting(by_user=True)
until(lambda: told("meeting_done"))
done = told("meeting_done")[0]
kept = [status()["unsaved"], saved(mid)]
full.left["execute"] = 0  # room again
until(lambda: status()["unsaved"] == 0)
print(json.dumps([shown, done["unsaved"], done["warning"], kept, saved(mid),
                  any(e["meeting_id"] == mid for e in told("meeting_updated"))]))
""")
        self.assertEqual(out, [[1, 2], 2, None, [2, []], [1, 2], True])

    def test_lines_of_an_erased_meeting_do_not_hold_up_the_next(self):
        out = self.run_app(LINES + """
gone = start()
refusing = Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
finish()
db.execute("DELETE FROM meetings WHERE id=?", (gone,))
refusing.left["execute"] = 0
mid = start()
say(2)
until(lambda: saved(mid) == [2])
print(json.dumps([status()["unsaved"], saved(mid)]))
""")
        self.assertEqual(out, [0, [2]])

    def test_a_voiceprint_that_cannot_be_saved_does_not_cost_the_line(self):
        out = self.run_app(LINES + """
consent.voiceprint_allowed = lambda: True
pipeline.speaker_recognition_ready = True
pipeline.speakers.embed = lambda audio: np.ones(192, dtype="float32")
pipeline.speakers.match = lambda *a, **k: (0, True, True)
def refuse(*a, **k):
    raise sqlite3.OperationalError("database is locked")
pipeline.speakers.learn = refuse
mid = start()
say(1)
until(lambda: saved(mid) == [1])
print(json.dumps([saved(mid), db.query("SELECT speaker_id s FROM utterances")[0]["s"], status()["unsaved"]]))
""")
        self.assertEqual(out, [[1], 0, 0])


class QuitTests(Case):
    def test_quitting_waits_for_every_line_still_to_be_recognised(self):
        out = self.run_app(LINES + """
heard["delay"] = 0.3
pipeline.STALL_SEC = 1.0  # less than the whole backlog takes, more than one line does
pipeline.unattended = True
mid = start()
say(1, 2, 3, 4, 5, 6)
pipeline.shutdown()
print(json.dumps([saved(mid), status()["unfinished"]]))
""")
        self.assertEqual(out, [[1, 2, 3, 4, 5, 6], 0])

    def test_quit_now_gives_up_what_is_left_and_says_how_much_it_was(self):
        out = self.run_app(LINES + """
heard["delay"] = 1.0
mid = start()
refused = client.post("/api/quit-now").status_code
say(1, 2, 3, 4, 5, 6)
quitting = threading.Thread(target=pipeline.shutdown)
quitting.start()
until(lambda: status()["quitting"])
during = status()
waiting = quitting.is_alive()
began = time.monotonic()
client.post("/api/quit-now")
quitting.join(5)
print(json.dumps([refused, during["quitting"], during["unfinished"] >= 4, waiting, quitting.is_alive(),
                  time.monotonic() - began < 2, len(saved(mid)) < 6]))
""")
        self.assertEqual(out, [409, True, True, True, False, True, True])

    def test_a_database_that_stays_refused_waits_for_a_person_or_gives_up_alone(self):
        out = self.run_app(LINES + """
pipeline.STALL_SEC = 0.5
mid = start()
Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
quitting = threading.Thread(target=pipeline.shutdown)
quitting.start()
time.sleep(1.5)
asked = quitting.is_alive()  # someone is there: it is for them to say
pipeline.unattended = True
quitting.join(5)
print(json.dumps([asked, quitting.is_alive()]))
""")
        self.assertEqual(out, [True, False])


class PipeTests(unittest.TestCase):
    def test_the_words_from_the_app(self):
        code = """
import sys, threading, time
from app import shell
def say(word):
    print(word, flush=True)
def then():
    say("save")
    threading.Event().wait()
shell.when_told_to_quit(then, lambda: say("hurry"), lambda: say("gone"))
time.sleep(30)
"""
        for words, expected in ((["quit", "now"], ["save", "hurry", "gone"]),
                                (["now"], ["hurry", "save", "gone"]),
                                ([], ["gone", "save"])):
            with tempfile.TemporaryDirectory() as folder:
                python, env = service_python({**os.environ, "MC_DATA_DIR": folder})
                process = subprocess.Popen([python, "-c", code], cwd=ROOT, env=env, text=True,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                try:
                    said = []
                    for word in words:
                        process.stdin.write(word + "\n")
                        process.stdin.flush()
                        time.sleep(1.0)
                    process.stdin.close()
                    while len(said) < len(expected):
                        said.append(process.stdout.readline().strip())
                    self.assertEqual(sorted(said), sorted(expected), words)
                    if "hurry" in expected and words[0] == "now":
                        self.assertLess(said.index("hurry"), said.index("save"))
                finally:
                    process.kill()
                    process.wait()
                    process.stdout.close()


class RecordingFileTests(Case):
    def test_a_recording_that_cannot_be_written_leaves_nothing_and_touches_nothing(self):
        out = self.run_app("""
import wave
from app.recorder import Recorder
audio = data / "audio"
(audio / "meeting-7.wav").write_bytes(b"EARLIER")
(audio / "meeting-7-p1.wav.tmp").write_bytes(b"NOT OURS")
real = wave.Wave_write.writeframes
def full(self, frames):
    real(self, frames[:1000])
    raise OSError(28, "No space left on device")
wave.Wave_write.writeframes = full
snap = (np.full(16000 * 2, 0.1, dtype="float32"), np.zeros(0, dtype="float32"))
try:
    Recorder().save_segment(7, snap, part=1)
    failed = False
except OSError:
    failed = True
left = sorted(p.name for p in audio.iterdir())
wave.Wave_write.writeframes = real
path, seconds = Recorder().save_segment(7, snap, part=1)
print(json.dumps([failed, left, [(audio / n).read_bytes().decode() for n in left], path.rsplit("meeting-", 1)[1], seconds]))
""")
        self.assertEqual(out, [True, ["meeting-7-p1.wav.tmp", "meeting-7.wav"], ["NOT OURS", "EARLIER"], "7-p2.wav", 2.0])


if __name__ == "__main__":
    unittest.main()
