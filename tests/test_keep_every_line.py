"""A line the database will not take is kept and written later, and quitting says
what it would give up."""
import os
import pathlib
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

import test_save_before_quit as quitting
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

    def test_after_an_app_vanished_the_wait_has_an_end_whatever_progress_is_like(self):
        out = self.run_app(LINES + """
import io, logging
said = io.StringIO()
logging.getLogger().addHandler(logging.StreamHandler(said))
pipeline.STALL_SEC = 999
pipeline.KEEP_FOR_SEC = 0.5
pipeline.KEEP_SECONDS = 999
mid = start()
Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
began = time.monotonic()
pipeline.app_vanished()
pipeline.shutdown()
pipeline.keep_until_written()
lost = [line for line in said.getvalue().splitlines() if "with the time up" in line]
print(json.dumps([time.monotonic() - began < 5, saved(mid), ["1 lines of text" in line for line in lost],
                  "発言番号" in said.getvalue()]))
""")
        self.assertEqual(out, [True, [], [True], False])

    def test_when_that_time_is_up_the_text_is_tried_once_more(self):
        out = self.run_app(LINES + """
mid = start()
refusing = Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
pipeline.SAVE_AGAIN_SEC = 999           # the writer's own turn does not come again
time.sleep(0.5)
db._conn = refusing.real                # room for the text, just as the time runs out
before = saved(mid)
pipeline.KEEP_FOR_SEC = 0
pipeline.app_vanished()
pipeline.keep_until_written()
print(json.dumps([before, saved(mid), status()["unsaved"]]))
""")
        self.assertEqual(out, [[], [1], 0])


# A stand-in for the AI that keeps what it was sent.
ASKED = """
class Connected:
    available = True
    label = check_error = ""
    notice_pending = can_think_less = False
    local = True
    connection = None
    sent = []
    def set_meeting_ctx(self, mid): pass
    def chat_json(self, system, content, **options):
        self.sent.append(content)
        return {"summary": [{"text": "要点", "uid": 1}], "decisions": [], "todos": []}
pipeline.llm = Connected()

class Full(Refusing):
    \"\"\"Every write is refused, as on a disk with no room.\"\"\"
    def execute(self, sql, *params):
        if self.left["execute"] and sql.lstrip().split()[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            raise sqlite3.OperationalError("database or disk is full")
        return self.real.execute(sql, *params)

def final_requests():
    return [c for c in Connected.sent if "=== Transcript ===" in c]

def row(mid):
    return db.query_one("SELECT status, summary_error FROM meetings WHERE id=?", (mid,))
"""


class ReviewedTests(Case):
    def test_speech_that_cannot_be_written_still_counts_as_activity(self):
        out = self.run_app(LINES + """
mid = start()
Refusing(execute=10**9)
pipeline.last_activity = 0
say(1)
until(lambda: status()["unsaved"] == 1)
print(json.dumps(pipeline.last_activity > time.time() - 5))
""")
        self.assertTrue(out)

    def test_the_question_before_quitting_does_not_wait_for_the_database(self):
        out = self.run_app(LINES + """
from app import access
access.set_shell_key("k" * 40)
mid = start()
Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
# The state is told after the line is held. Make that slow, as a locked database does.
telling = pipeline._pub_state
def slowly():
    time.sleep(2)
    telling()
pipeline._pub_state = slowly
say(2)
until(lambda: len(pipeline.unsaved) == 2)
held, done = threading.Event(), threading.Event()
def hold():
    with db._lock:  # a write that is being waited for
        held.set()
        done.wait(20)
threading.Thread(target=hold, daemon=True).start()
held.wait(5)
answer = []
def ask():
    began = time.monotonic()
    got = client.get("/api/shell/status", headers={"Authorization": "Deban-Shell " + "k" * 40}).json()
    answer.append([got["unfinished"], got["state"], time.monotonic() - began < 1])
asking = threading.Thread(target=ask, daemon=True)
asking.start()
asking.join(3)
done.set()
print(json.dumps(answer))
""")
        self.assertEqual(out, [[2, "recording", True]])  # each line once

    def test_an_echo_of_a_waiting_line_is_recognised(self):
        out = self.run_app(LINES + """
NoDetector.speech_ratio = lambda self, *a: 0.0
def hear(channel, n):
    audio = np.full(16000 * 2, 0.1, dtype="float32")
    audio[0] = n / 32768
    pipeline._on_segment(channel, datetime.datetime.now(), audio)
rows = []
for order in (("sys", "mic"), ("mic", "sys")):
    mid = client.post("/api/meeting/start", json={"consent": True, "record": False, "mic": True}).json()["meeting_id"]
    refusing = Refusing(execute=10**9)
    for channel in order:
        hear(channel, 7)
    until(lambda: pipeline.segments_left == 0)
    refusing.left["execute"] = 0
    until(lambda: not pipeline.unsaved)
    rows.append([r["speaker_id"] for r in db.query("SELECT speaker_id FROM utterances WHERE meeting_id=?", (mid,))])
    db._conn = refusing.real
    finish()
print(json.dumps(rows))
""")
        self.assertEqual([len(speakers) for speakers in out], [1, 1])
        self.assertEqual(out[0], out[1])  # the other side's line is the one kept

    def test_a_meeting_that_cannot_be_written_is_not_reported_as_saved(self):
        out = self.run_app(LINES + ASKED + """
mid = start()
say(1, 2)
until(lambda: saved(mid) == [1, 2])
Full(execute=1)
pipeline.end_meeting(by_user=True)
until(lambda: told("meeting_done"))
done = told("meeting_done")[0]
print(json.dumps([done.get("failed"), done["unsaved"], row(mid)["status"]]))
""")
        self.assertEqual(out, [True, 0, "live"])

    def test_the_summary_waits_for_the_last_lines(self):
        out = self.run_app(LINES + ASKED + """
pipeline.SAVE_BEFORE_SUMMARY_SEC = 5.0
mid = start()
refusing = Refusing(execute=10**9)
say(1, 2, 3)
until(lambda: status()["unsaved"] == 3)
pipeline.end_meeting(by_user=True)
time.sleep(0.8)
early = len(final_requests())
refusing.left["execute"] = 0
until(lambda: told("meeting_done"))
print(json.dumps([early, [f"発言番号は{n}です" in final_requests()[0] for n in (1, 2, 3)], row(mid)["summary_error"]]))
""")
        self.assertEqual(out, [0, [True, True, True], ""])

    def test_a_summary_without_every_line_is_marked_and_can_be_made_again(self):
        out = self.run_app(LINES + ASKED + """
mid = start()
say(1, 2, 3)
until(lambda: len(saved(mid)) == 3)
refusing = Refusing(execute=10**9)
say(4)
until(lambda: status()["unsaved"] == 1)
pipeline.end_meeting(by_user=True)
until(lambda: told("meeting_done"))
first = [row(mid)["status"], row(mid)["summary_error"], told("meeting_done")[0]["summary_failed"]]
too_soon = client.post(f"/api/meeting/{mid}/summary").json()
refusing.left["execute"] = 0
until(lambda: status()["unsaved"] == 0)
again = client.post(f"/api/meeting/{mid}/summary").json()
until(lambda: row(mid)["summary_error"] == "")
print(json.dumps([first, too_soon, again, "発言番号は4です" in final_requests()[-1]]))
""")
        self.assertEqual(out, [["done", "lines_unsaved", True], {"error": "lines_unsaved"}, {"ok": True}, True])

    def test_quitting_does_not_finish_a_meeting_without_its_lines(self):
        out = self.run_app(LINES + ASKED + """
rows = []
for choice in ("wait", "now"):
    mid = start()
    say(1, 2, 3)
    until(lambda: len(saved(mid)) == 3)
    refusing = Refusing(execute=10**9)
    say(4)
    until(lambda: status()["unsaved"] == 1)
    quitting = threading.Thread(target=pipeline.shutdown)
    quitting.start()
    time.sleep(1.5)  # longer than a summary waits when nobody is quitting
    held = [quitting.is_alive(), row(mid)["status"]]
    if choice == "wait":
        refusing.left["execute"] = 0
    else:
        pipeline.hurry()
    quitting.join(10)
    until(lambda: mid not in pipeline.archiving_ids)
    rows.append([held, row(mid)["status"], row(mid)["summary_error"], len(saved(mid))])
    refusing.left["execute"] = 0
    until(lambda: not pipeline.unsaved)
    db._conn = refusing.real
    pipeline.quitting = False
    pipeline.hurried.clear()
print(json.dumps(rows))
""")
        (waited, gave_up) = out
        self.assertEqual(waited[0], [True, "live"])
        self.assertEqual(waited[2:], ["", 4])  # never marked as made without the line
        self.assertEqual(gave_up, [[True, "live"], "live", "", 3])  # the next start finishes it

    def test_lines_follow_their_meeting_into_recently_deleted(self):
        out = self.run_app(LINES + """
def held_then_deleted():
    mid = start()
    say(1)
    until(lambda: saved(mid) == [1])
    refusing = Refusing(execute=10**9)
    say(2, 3)
    until(lambda: status()["unsaved"] == 2)
    finish()
    db._conn = refusing.real  # room for the deletion itself
    client.delete(f"/api/meeting/{mid}")
    db._conn = refusing
    return mid, refusing
def room(refusing):
    refusing.left["execute"] = 0
    until(lambda: status()["unsaved"] == 0)

mid, refusing = held_then_deleted()
room(refusing)
item = client.get("/api/trash").json()[0]["id"]
client.post(f"/api/trash/{item}/restore")
restored = saved(mid)

mid, refusing = held_then_deleted()
client.delete("/api/trash?kind=meeting")  # erased for good while they wait
room(refusing)
print(json.dumps([restored, saved(mid), status()["unsaved"]]))
""")
        self.assertEqual(out, [[1, 2, 3], [], 0])

    def test_notes_are_not_thrown_away_with_a_meeting_that_has_no_line_yet(self):
        out = self.run_app(LINES + """
noted = start()
client.post(f"/api/meeting/{noted}/memo", json={"memo": "金曜に確認する"})
Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
pipeline.hurry()
pipeline.shutdown()  # quit now: the only line is given up
until(lambda: noted not in pipeline.archiving_ids)
db._conn = db._conn.real
empty = db.insert("meetings", {"title": "", "started_at": time.time(), "created_at": time.time(), "status": "live"})
pipeline._close_left_open([])  # the next start
rows = {r["id"]: (r["status"], r["memo"]) for r in db.query("SELECT id, status, memo FROM meetings")}
print(json.dumps([rows.get(noted), empty in rows]))
""")
        self.assertEqual(out, [["done", "金曜に確認する"], False])

    def test_the_waiting_page_says_what_can_be_done(self):
        out = self.run_app("""
from app import localization
print(json.dumps({code: [localization.MESSAGES[code]["waiting_for_save"], localization.MESSAGES[code]["data_in_use"]]
                  for code in ("zh", "zh-Hant", "ja", "en")}))
""")
        for code, room in (("zh", "磁盘空间"), ("zh-Hant", "磁碟空間"), ("ja", "ディスクの空き容量"), ("en", "disk space")):
            waiting, in_use = out[code]
            self.assertIn(room, in_use)
            for claim in ("录音", "錄音", "録音", "recording"):
                self.assertNotIn(claim, waiting + in_use)

    def test_an_unnamed_speaker_of_a_waiting_line_is_not_cleared(self):
        out = self.run_app(LINES + """
consent.voiceprint_allowed = lambda: True
pipeline.speaker_recognition_ready = True
pipeline.speakers.embed = lambda audio: np.ones(192, dtype="float32")
nameless = db.insert("speakers", {"name": "", "count": 1, "created_at": db.now(), "embedding": VOICE})
pipeline.speakers.match = lambda *a, **k: (nameless, False, False)
mid = start()
refusing = Refusing(execute=10**9)
say(1)
until(lambda: status()["unsaved"] == 1)
pipeline.end_meeting(by_user=True)
until(lambda: told("meeting_done"))
kept = [r["id"] for r in db.query("SELECT id FROM speakers")]
refusing.left["execute"] = 0
until(lambda: status()["unsaved"] == 0)
print(json.dumps(kept == [nameless]))
""")
        self.assertTrue(out)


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
shell.when_told_to_quit(then, lambda: say("hurry"), lambda: say("vanished"))
time.sleep(30)
"""
        for words, expected in ((["quit", "now"], ["save", "hurry"]), (["quit"], ["save"]),
                                (["now"], ["hurry", "save"]), ([], ["vanished", "save"])):
            with tempfile.TemporaryDirectory() as folder:
                python, env = service_python({**os.environ, "MC_DATA_DIR": folder})
                process = subprocess.Popen([python, "-c", code], cwd=ROOT, env=env, text=True,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                try:
                    for word in words:
                        process.stdin.write(word + "\n")
                        process.stdin.flush()
                        time.sleep(1.0)
                    process.stdin.close()
                    time.sleep(3.0)
                finally:
                    process.kill()
                    process.wait()
                said = process.stdout.read().split()
                process.stdout.close()
                self.assertEqual(sorted(said), sorted(expected), words)
                if words[:1] == ["now"]:
                    self.assertLess(said.index("hurry"), said.index("save"))


# The real main.py. Speech detection gives one line when the meeting ends, recognition
# is replaced, and the database refuses lines while there is a file named "refuse".
REFUSABLE = """
import datetime, os, sqlite3, sys
import numpy as np
sys.path.insert(0, sys.argv[1])
from app import db
import app.pipeline as module
from app.pipeline import pipeline

class Detector:
    def __init__(self, channel, on_segment, *a, **k):
        self.channel, self.on_segment, self.fed = channel, on_segment, False
    def feed(self, samples):
        self.fed = True
    def flush(self):
        if self.fed and self.channel == "sys":
            self.fed = False
            self.on_segment(self.channel, datetime.datetime.now(), np.full(16000, 0.1, dtype="float32"))
    def speech_ratio(self, *a):
        return 0.0

def ready():
    pipeline.asr.engine = object()
    pipeline.ready, pipeline.asr_loading = True, False

insert = db.insert
def refusable(table, row):
    if table == "utterances" and os.path.exists(os.path.join(os.environ["MC_DATA_DIR"], "refuse")):
        raise sqlite3.OperationalError("database or disk is full")
    return insert(table, row)

module.ChannelVAD = Detector
db.insert = refusable
pipeline.prepare_models = ready
pipeline.asr.transcribe = lambda audio, language=None: ("検証用の発言です", "ja")
pipeline.SAVE_AGAIN_SEC = 0.2
pipeline.STALL_SEC = 1.0
pipeline.KEEP_FOR_SEC = 8.0
import main
main.main()
"""


class RefusedServiceTests(unittest.TestCase):
    setUp = quitting.ServiceTests.setUp
    start = quitting.ServiceTests.start
    open_link = quitting.ServiceTests.open_link
    sign_in = quitting.ServiceTests.sign_in
    call = quitting.ServiceTests.call
    wait_status = quitting.ServiceTests.wait_status

    def meeting(self, **options):
        (self.data / "refuse").touch()
        process = self.start(script=REFUSABLE, **options)
        self.wait_status(lambda s: s.get("ready"))
        mid = self.call("/api/meeting/start", {"consent": True, "record": False})["meeting_id"]
        self.call(f"/api/meeting/{mid}/capture", raw=(b"\x00\x10" * 2) * 8000)
        return process

    def say(self, process, word):
        process.stdin.write(word + b"\n")
        process.stdin.flush()

    def still_running(self, process, seconds=3.0):
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(seconds)

    def lines(self):
        connection = sqlite3.connect(self.data / "database.sqlite")
        try:
            return connection.execute("SELECT COUNT(*) FROM utterances").fetchone()[0]
        finally:
            connection.close()

    def test_having_chosen_to_wait_it_is_not_given_up_and_now_ends_it(self):
        process = self.meeting()
        self.say(process, b"quit")
        self.still_running(process)  # well past the time given when nobody chose
        self.say(process, b"now")
        self.assertEqual(process.wait(30), 0)
        self.assertEqual(self.lines(), 0)

    def test_having_chosen_to_wait_the_app_leaving_changes_nothing(self):
        process = self.meeting()
        self.say(process, b"quit")
        process.stdin.close()
        self.still_running(process)
        (self.data / "refuse").unlink()
        self.assertEqual(process.wait(30), 0)
        self.assertEqual(self.lines(), 1)

    def test_an_app_that_vanished_is_not_waited_for_for_ever(self):
        process = self.meeting()
        process.stdin.close()
        self.assertEqual(process.wait(30), 0)
        self.assertEqual(self.lines(), 0)
        said = (self.data / "app.log").read_text(encoding="utf-8")
        self.assertIn("with the time up; not written: recording of 0 s, 1 lines of text", said)

    def test_room_made_within_that_time_leaves_everything_written(self):
        process = self.meeting()
        process.stdin.close()
        self.still_running(process)  # past giving up for lack of progress: it stays for the line
        (self.data / "refuse").unlink()
        self.assertEqual(process.wait(30), 0)
        self.assertEqual(self.lines(), 1)

    @unittest.skipIf(sys.platform == "win32", "signals as a terminal sends them")
    def test_from_a_terminal_the_first_ctrl_c_waits_and_the_second_quits(self):
        process = self.meeting(pipe=False, stdout=subprocess.PIPE)
        process.send_signal(signal.SIGINT)
        self.still_running(process)
        process.send_signal(signal.SIGINT)
        out = process.communicate(timeout=30)[0].decode()
        self.assertIn("还有 1 段话没写下来", out)
        self.assertIn("丢掉了 1 段", out)

    @unittest.skipIf(sys.platform == "win32", "signals as a terminal sends them")
    def test_two_quick_ctrl_c_with_a_page_open_still_wait(self):
        process = self.meeting(pipe=False, stdout=subprocess.PIPE)
        page = urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.port}/events", headers={"Authorization": f"Bearer {self.tokens[self.port]}"}))
        self.addCleanup(page.close)
        process.send_signal(signal.SIGINT)
        time.sleep(0.3)  # uvicorn is waiting for the page's connection to end
        process.send_signal(signal.SIGINT)
        self.still_running(process)
        process.send_signal(signal.SIGINT)
        self.assertIn("丢掉了 1 段", process.communicate(timeout=30)[0].decode())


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
