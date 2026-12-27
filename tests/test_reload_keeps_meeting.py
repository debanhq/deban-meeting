"""The desktop app's meeting does not depend on its page.

The service records there, so a window that reloads, is hidden or loses its
connection ends nothing. tests/ui_e2e/reload_e2e.mjs drives the page itself, and
a browser's, where the page records and reloading it still ends the meeting.
"""
import unittest

from test_erase import PRELUDE
from test_mic_not_recorded import Case

# Two minutes of the service's ten-second checks, at once, with the sound from the
# desktop capture going on. Only the pipeline's clock is moved.
TWO_MINUTES = """
import threading
import numpy as np
import app.pipeline as module
from app.events import bus

mid = client.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
pipeline.native_capture_stop = lambda mid: None   # as in the desktop app
real, ahead, checks, done = time, [0.0], [], threading.Event()

class Clock:
    def __getattr__(self, name): return getattr(real, name)
    def monotonic(self): return real.monotonic() + ahead[0]
    def sleep(self, seconds):
        if seconds != 10:
            return real.sleep(seconds)
        if len(checks) == 12:
            done.set()
            threading.Event().wait()   # no more checks
        ahead[0] += seconds
        pipeline.receive_native_audio(mid, "sys", np.zeros(1600, dtype=np.float32))
        checks.append(seconds)

module.time = Clock()
threading.Thread(target=pipeline._auto_end_loop, daemon=True).start()
assert done.wait(30), "the checks did not run"
print(json.dumps({"listening": len(bus._clients), "seconds": sum(checks), "state": pipeline.state,
                  "same": pipeline.meeting_id == mid,
                  "status": db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))["status"]}))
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
        if bool(bus._clients) == listening:
            return True
        time.sleep(0.02)
    return False
"""


class ReloadTests(Case):
    def test_a_meeting_goes_on_with_no_page_connected_for_over_a_minute(self):
        out = self.run_app(TWO_MINUTES, prelude=PRELUDE)
        self.assertEqual(out, {"listening": 0, "seconds": 120, "state": "recording", "same": True, "status": "live"})

    def test_a_page_that_has_gone_is_unsubscribed_at_once(self):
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
reloaded = len(bus._clients) == 1
second.close()
print(json.dumps({"seen": all(seen), "reloaded": reloaded, "none_left": wait_for(False)}))
""", prelude="")
        self.assertEqual(out, {"seen": True, "reloaded": True, "none_left": True})

    def test_a_name_guess_turned_down_is_not_asked_again_after_a_reload(self):
        out = self.run_app("""
from app.events import bus
client.post("/api/meeting/start", json={"consent": True})
bus.publish({"type": "spk_suggest", "spk": 7, "member": 1, "name": "デバン"})
client.post("/api/meeting/spk_suggest", json={"spk": 7, "member": 1, "accept": False})
q, history = bus.subscribe()
print(json.dumps([e["type"] for e in history if e["type"].startswith("spk_suggest")]))
""", prelude=PRELUDE)
        self.assertEqual(out, ["spk_suggest", "spk_suggest_clear"])


if __name__ == "__main__":
    unittest.main()
