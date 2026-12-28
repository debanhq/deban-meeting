"""One made-up meeting, every word of it its own: title, people, what one is called,
captions, file names, what is in the files, and the account name in the data folder's
path. It is held, fails in several ways, is ended, thrown away, broken off and picked
up at the next start. None of those words may be in the log or on stderr."""
import pathlib
import tempfile
import unittest

from test_data_layer import run

USER = "ZQXUSER"
WORDS = ("ZQXTITLE", "ZQXPERSON", "ZQXCALLME", "ZQXSELF", "ZQXSPOKEN", "ZQXMINE", "ZQXBRIEF", "ZQXROLE", "ZQXPROFILE",
         "ZQXDOCNAME", "ZQXDOCBODY", "ZQXFILE", "ZQXBROKEN", "ZQXMEMO", "ZQXFAULT", USER)

SETUP = """
import datetime, errno, io, json, logging, os, sqlite3, sys, threading, time
stderr = io.StringIO()
real, sys.stderr = sys.stderr, stderr
from app.logging_setup import setup
setup()
import numpy as np
from fastapi.testclient import TestClient
from app import config, consent, db
from app.context import profile
from app.server import app, pipeline
pipeline.ready = True
pipeline.asr.engine = object()
client = TestClient(app, base_url="http://127.0.0.1:8765", raise_server_exceptions=False,
                    headers={"Authorization": "Bearer " + __import__("app.access").access.token()})

def until(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)

def said():
    path = config.DATA_DIR / "app.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""

def hear(line, channel="sys"):
    if isinstance(line, Exception):
        def transcribe(audio, language=None):
            raise line
    else:
        def transcribe(audio, language=None):
            return line, "ja"
    pipeline.asr.transcribe = transcribe
    pipeline._on_segment(channel, datetime.datetime.now(), np.full(16000 * 4, 0.1, dtype=np.float32))
    until(lambda: not pipeline.segments_left)

def ok(response):
    # The step really happened: an answer that is no error.
    body = response.json()
    assert response.status_code == 200 and not (isinstance(body, dict) and (body.get("error") or body.get("ok") is False)), body
    return body

def start():
    body = {"consent": True, "record": True, "brief": "ZQXBRIEF", "role": "ZQXROLE", "participants": [speaker],
            "context_ids": [doc]}
    mid = ok(client.post("/api/meeting/start", json=body))["meeting_id"]
    ok(client.post(f"/api/meeting/{mid}/rename", json={"title": "ZQXTITLE"}))
    pipeline.recorder.feed("sys", np.full(16000 * 3, 0.1, dtype=np.float32))
    return mid

threading.Thread(target=pipeline._asr_worker, daemon=True).start()
"""

FIRST_RUN = SETUP + """
config.update({"my_names": ["ZQXCALLME"], "self_name": "ZQXSELF", "src_lang": "ja", "out_lang": "en"})
consent.set_voiceprint(False)
profile.save({"name": "ZQXPROFILE", "expertise": ["ZQXPROFILE"], "keywords_ext": {}})
speaker = pipeline.speakers.create_placeholder("ZQXPERSON")
doc = ok(client.post("/api/context/text", json={"name": "ZQXDOCNAME", "text": "ZQXDOCBODY"}))["id"]
ok(client.post("/api/context", files={"file": ("ZQXFILE.txt", b"ZQXDOCBODY in a file", "text/plain")}))
# Files that cannot be read, their names and insides their own.
for name in ("ZQXFILE.pdf", "ZQXFILE.docx"):
    client.post("/api/context", files={"file": (name, b"ZQXBROKEN not a document", "application/octet-stream")})

# A meeting that goes well, then one whose writing and recognition fail.
mid = start()
hear("ZQXSPOKEN ZQXCALLME さん、ZQXPERSON の件はどうですか")
hear("ZQXMINE 私から ZQXPERSON に送ります", "mic")
ok(client.post(f"/api/meeting/{mid}/memo", json={"memo": "ZQXMEMO"}))
held = " ".join(row["text"] for row in db.query("SELECT text FROM utterances"))
assert "ZQXSPOKEN" in held and "ZQXMINE" in held, held
ok(client.post("/api/meeting/end"))
until(lambda: not pipeline.archiving_ids, 30)

mid2 = start()
hear(ValueError("ZQXFAULT ZQXSPOKEN"))                       # recognition fails, quoting what was said
class Refuses:
    def __init__(self):
        self.real = db.conn()
        db._conn = self
    def __getattr__(self, name):
        return getattr(self.real, name)
    def execute(self, sql, *params):
        if sql.startswith("INSERT INTO utterances "):
            raise sqlite3.OperationalError("disk I/O error near ZQXFAULT ZQXSPOKEN")
        return self.real.execute(sql, *params)
refusing = Refuses()
hear("ZQXSPOKEN 保存できない一行です")                        # the database will not take it
until(lambda: len(pipeline.unsaved) == 1)
db._conn = refusing.real
pipeline._save_again()
save = pipeline.recorder.save_segment
def full(*args, **kwargs):
    raise OSError(errno.ENOSPC, "No space left ZQXFAULT", str(config.DATA_DIR / "ZQXFILE.wav"))
pipeline.recorder.save_segment = full                         # the recording cannot be written
ok(client.post("/api/meeting/end"))
until(lambda: not pipeline.archiving_ids, 30)
pipeline.recorder.save_segment = save

# Thrown away, then erased for good.
ok(client.delete(f"/api/meeting/{mid}"))
assert ok(client.delete("/api/trash?kind=meeting"))["purged"] == 1
# A fault nobody caught, in a thread of the program.
def crash():
    raise RuntimeError("ZQXFAULT ZQXSPOKEN " + str(config.DATA_DIR))
thread = threading.Thread(target=crash); thread.start(); thread.join()

# The third is going on when the program is killed.
mid3 = start()
hear("ZQXSPOKEN 終わらないままの会議です")
sys.stderr = real
print(json.dumps({"log": said(), "stderr": stderr.getvalue(), "meetings": [mid, mid2, mid3]}), flush=True)
os._exit(0)
"""

NEXT_RUN = SETUP + """
from app import partial_audio
orphans = []
partial_audio.recover(db, pipeline.recorder)
pipeline._bring_back_unsaved()
pipeline._close_left_open(orphans)
pipeline._recover_orphans(list(orphans))
for row in db.query("SELECT id FROM contexts"):
    ok(client.delete(f"/api/context/{row['id']}"))
for row in db.query("SELECT id FROM speakers"):
    ok(client.delete(f"/api/speaker/{row['id']}"))
for row in db.query("SELECT id FROM meetings"):
    ok(client.delete(f"/api/meeting/{row['id']}"))
for kind in ("meeting", "context", "speaker"):
    assert ok(client.delete(f"/api/trash?kind={kind}"))["purged"] >= 1, kind
db.backup()
pipeline.shutdown()
sys.stderr = real
left = db.query_one("SELECT COUNT(*) c FROM meetings WHERE status='live'")["c"]
print(json.dumps({"log": said(), "stderr": stderr.getvalue(), "left": left}), flush=True)
os._exit(0)
"""


class LogWordTests(unittest.TestCase):
    def test_no_word_of_a_meeting_or_of_the_account_is_in_the_log(self):
        with tempfile.TemporaryDirectory() as temporary:
            data = pathlib.Path(temporary) / "Users" / USER / "data"
            data.mkdir(parents=True)
            first = run(FIRST_RUN, data)
            after = run(NEXT_RUN, data)
            logs = "".join(path.read_text(encoding="utf-8") for path in sorted(data.glob("app.log*")))
        texts = {"log": logs, "stderr of the first run": first["stderr"], "stderr of the next": after["stderr"]}
        for where, text in texts.items():
            for word in WORDS:
                line = next((each for each in text.splitlines() if word in each), "")
                self.assertNotIn(word, text, f"{where}: {line}")
        # The ways that were meant to be gone through were.
        for kept in ("meeting 1 started", "meeting 2 started", "ValueError", "OperationalError", "errno=28",
                     "uncaught exception in a background thread", "recovered orphan meeting 3"):
            self.assertIn(kept, logs)
        self.assertEqual(after["left"], 0)


if __name__ == "__main__":
    unittest.main()
