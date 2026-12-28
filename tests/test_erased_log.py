"""What was erased for good does not stay in the write-ahead log because somebody
was reading (app/db.py): another program can hold the log up, as the one agents
look up meetings with does while it answers."""
import pathlib
import tempfile
import unittest

from test_data_layer import run

PRELUDE = r'''
import json, os, sqlite3, sys, threading, time
from app import agent_mcp, config, db, trash
db.TRY_AGAIN_SECONDS = 0.2
WORDS = "SECRET-WORDS-qzxv"
db.conn()  # the data folder is there
MARK = config.DATA_DIR / db.ERASED_IN_LOG

def old_meeting():
    mid = db.insert("meetings", {"title": "gone", "started_at": 1.0, "created_at": 1.0, "status": "done"})
    db.insert("utterances", {"meeting_id": mid, "speaker_id": -1, "start_time": 1.0, "ts": 1.0, "text": WORDS})
    trash.trash_meeting(mid)
    return db.query("SELECT id FROM trash")[-1]["id"]

def holding():
    """Somebody in the middle of reading."""
    reader = sqlite3.connect((config.DATA_DIR / "database.sqlite").as_uri() + "?mode=ro", uri=True,
                             isolation_level=None, check_same_thread=False)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM meetings").fetchone()
    return reader

def files_with_the_words():
    # Windows lets nobody read the -shm file while it is in use. It is the log's index and holds no text.
    return sorted(p.name for p in config.DATA_DIR.glob("database.sqlite*")
                  if not (sys.platform == "win32" and p.name.endswith("-shm")) and WORDS.encode() in p.read_bytes())

def until_gone(seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if not files_with_the_words() and not MARK.exists():
            return True
        time.sleep(0.1)
    return False

def ask():
    return agent_mcp.call(config.DATA_DIR, agent_mcp.list_meetings, {})
'''


class ErasedLogTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.data = pathlib.Path(self.folder.name) / "data"

    def check(self, code):
        return run(PRELUDE + code, self.data)

    def test_erased_while_somebody_reads_it_goes_once_they_are_done(self):
        out = self.check('''
(config.DATA_DIR / "config.json").write_text('{"agent_access": true}')
tid = old_meeting()
reader = holding()
started = time.time()
done = trash.purge_one(tid)
took = time.time() - started
held, mark, size = files_with_the_words(), MARK.exists(), MARK.stat().st_size
said = ask()
first = MARK.stat().st_mtime_ns
time.sleep(1)  # several tries in vain
again = MARK.stat().st_mtime_ns
reader.close()
gone = until_gone()
print(json.dumps({"done": done, "took": took, "held": held, "mark": mark, "size": size, "said": said,
                  "not_renewed": first == again, "gone": gone, "after": ask()[1], "erasing": agent_mcp.ERASING}))
''')
        self.assertTrue(out["done"])
        self.assertLess(out["took"], 3)
        self.assertEqual((out["held"], out["mark"], out["size"]), (["database.sqlite-wal"], True, 0))
        self.assertEqual(out["said"], [out["erasing"], True])
        self.assertTrue(out["not_renewed"], "each try renewed the mark: an agent could be kept out for ever")
        self.assertTrue(out["gone"])
        self.assertFalse(out["after"])

    def test_ended_before_the_log_was_emptied_it_is_finished_at_the_next_start(self):
        for erase in ("trash.purge_one(tid)",   # while somebody was reading
                      "trash._purge(tid)"):     # or between the erasing and the emptying
            with self.subTest(erase=erase):
                self.setUp()
                before = self.check(f'''
tid = old_meeting()
reader = holding()
{erase}
print(json.dumps({{"held": files_with_the_words(), "mark": MARK.exists()}}), flush=True)
os._exit(0)  # no close, no clean-up
''')
                self.assertTrue(before["held"] and before["mark"], before)
                after = self.check('''
db.conn()  # opening is enough: nothing else of the start has to work
print(json.dumps({"gone": until_gone()}))
''')
                self.assertTrue(after["gone"])

    def test_an_old_meeting_is_erased_while_one_is_being_recorded(self):
        out = self.check('''
tid = old_meeting()
live = db.insert("meetings", {"title": "", "started_at": time.time(), "created_at": time.time(), "status": "live"})
slowest, written, stop = [0.0], [0], threading.Event()
def record():
    while not stop.is_set():
        started = time.time()
        db.insert("utterances", {"meeting_id": live, "speaker_id": -1, "start_time": float(written[0]),
                                 "ts": started, "text": "a line being recorded"})
        slowest[0] = max(slowest[0], time.time() - started)
        written[0] += 1
        time.sleep(0.02)
recording = threading.Thread(target=record, daemon=True)  # a failure ends the run, not a wait
recording.start()
reader = holding()
done = trash.purge_one(tid)
time.sleep(1.5)
reader.close()
gone = until_gone()
stop.set(); recording.join()
kept = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (live,))["c"]
print(json.dumps({"done": done, "gone": gone, "slowest": slowest[0], "written": written[0], "kept": kept}))
''')
        self.assertTrue(out["done"] and out["gone"], out)
        self.assertEqual(out["kept"], out["written"])
        self.assertGreater(out["written"], 30)
        self.assertLess(out["slowest"], 2.5, "a line waited for the emptying")

    def test_a_failure_to_empty_is_not_a_failure_to_erase(self):
        out = self.check('''
tid = old_meeting()
real = db._checkpoint
def broken(c):
    raise sqlite3.OperationalError("database is locked")
db._checkpoint = broken
done = trash.purge_one(tid)
left = db.query("SELECT id FROM trash")
db._checkpoint = real
print(json.dumps({"done": done, "left": len(left), "gone": until_gone()}))
''')
        self.assertEqual(out, {"done": True, "left": 0, "gone": True})

    def test_an_agent_is_never_kept_out_for_long(self):
        out = self.check('''
(config.DATA_DIR / "config.json").write_text('{"agent_access": true}')
answered = {}
MARK.touch()
answered["new"] = ask()[1]
for name, age in (("old", 16), ("from_the_future", -3600)):
    os.utime(MARK, (time.time() - age,) * 2)
    answered[name] = ask()[1]
MARK.unlink(); MARK.mkdir(); os.utime(MARK, (1, 1))
answered["not_a_file"] = ask()[1]
print(json.dumps({"failed": answered, "same_name": agent_mcp.ERASED_IN_LOG == db.ERASED_IN_LOG}))
''')
        self.assertEqual(out, {"failed": {"new": True, "old": False, "from_the_future": False, "not_a_file": False},
                               "same_name": True})


if __name__ == "__main__":
    unittest.main()
