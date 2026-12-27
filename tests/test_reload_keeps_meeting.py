"""The desktop app's meeting outlives its page, but is not recorded out of sight.

The service records there, so a window that reloads ends nothing. One that no
page is connected to any more is ended. In a browser the page is what records,
and nothing here changes that (tests/ui_e2e/reload_e2e.mjs drives both pages).
"""
import unittest

from test_erase import PRELUDE
from test_mic_not_recorded import Case

MEETING = """
import threading
from app.events import bus
threading.Thread(target=pipeline._asr_worker, daemon=True).start()

def start():
    mid = client.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
    db.insert("utterances", {"meeting_id": mid, "speaker_id": -2, "start_time": 1.0, "ts": time.time(), "text": "次回は金曜日です"})
    return mid

def checks(n):
    return [pipeline._end_if_unseen(pipeline.meeting_id) for _ in range(n)]

def archived():
    for _ in range(500):
        if not pipeline.archiving_ids:
            return
        time.sleep(0.02)
    raise AssertionError("still archiving")

def done_events():
    q, history = bus.subscribe()
    bus.unsubscribe(q)
    return [e for e in history if e["type"] == "meeting_done"]
"""

# A real server, so that a page going away is a connection that closes.
SERVER = """
import socket, threading, time, uvicorn
from app import access, server as service
from app.events import bus

service.EVENTS_KEEPALIVE_SEC = 0.2
server = uvicorn.Server(uvicorn.Config(service.app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.02)
port = server.servers[0].sockets[0].getsockname()[1]

def open_page():
    s = socket.create_connection(("127.0.0.1", port))
    s.sendall(("GET /events HTTP/1.1\\r\\nHost: 127.0.0.1:8765\\r\\n"
               f"Authorization: Bearer {access.token()}\\r\\n\\r\\n").encode())
    return s

def wait_for(listening):
    for _ in range(500):
        if bus.listening() == listening:
            return True
        time.sleep(0.02)
    return False
"""


class ReloadTests(Case):
    def run_meeting(self, code):
        return self.run_app(MEETING + code, prelude=PRELUDE)

    def test_a_meeting_no_page_shows_is_ended_and_says_so(self):
        out = self.run_meeting("""
pipeline.native_capture_stop = lambda mid: None  # the desktop app records in the service
mid = start()
q, _ = bus.subscribe()
watched = checks(20)
bus.unsubscribe(q)
away = checks(5)
q, _ = bus.subscribe()      # reloaded in time: the count starts again
back = checks(3)
bus.unsubscribe(q)
away_again = checks(5)
still = pipeline.meeting_id == mid and pipeline.state == "recording"
ended = checks(1)
archived()
print(json.dumps({"ended_early": any(watched + away + back + away_again), "still": still, "ended": ended,
                  "state": pipeline.state, "status": db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))["status"],
                  "warnings": [e["warning"] for e in done_events()]}))
""")
        self.assertEqual(out, {"ended_early": False, "still": True, "ended": [True], "state": "idle",
                               "status": "done", "warnings": ["page_gone"]})

    def test_in_a_browser_the_page_records_and_no_check_ends_the_meeting(self):
        out = self.run_meeting("""
mid = start()
ended = checks(20)
kept = pipeline.meeting_id == mid
client.post(f"/api/meeting/{mid}/capture-ended")   # what closing the page sends there
archived()
print(json.dumps({"ended": any(ended), "kept": kept, "state": pipeline.state, "replayed": done_events()}))
""")
        self.assertEqual(out, {"ended": False, "kept": True, "state": "idle", "replayed": []})

    def test_a_page_that_has_gone_is_no_longer_counted(self):
        out = self.run_app(SERVER + """
import json
seen = []
for read in (True, False, True):
    page = open_page()
    if read:
        page.recv(100)
    seen.append(wait_for(True) if read else True)
    page.close()
    seen.append(wait_for(False))
first, second = open_page(), open_page()   # a reload: the new page before the old one is noticed
first.recv(100); second.recv(100)
first.close()
time.sleep(1)
reloaded = bus.listening()
second.close()
print(json.dumps({"seen": all(seen), "reloaded": reloaded, "none_left": wait_for(False)}))
""", prelude="")
        self.assertEqual(out, {"seen": True, "reloaded": True, "none_left": True})

    def test_a_name_guess_turned_down_is_not_asked_again_after_a_reload(self):
        out = self.run_meeting("""
start()
bus.publish({"type": "spk_suggest", "spk": 7, "member": 1, "name": "デバン"})
client.post("/api/meeting/spk_suggest", json={"spk": 7, "member": 1, "accept": False})
q, history = bus.subscribe()
print(json.dumps([e["type"] for e in history if e["type"].startswith("spk_suggest")]))
""")
        self.assertEqual(out, ["spk_suggest", "spk_suggest_clear"])


if __name__ == "__main__":
    unittest.main()
