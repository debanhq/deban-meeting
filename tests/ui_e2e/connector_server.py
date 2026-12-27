"""The real local service with the desktop capture stood in, for connector_e2e.mjs.
A line "orca" on its input is the app saying the plugin asked for Deban."""
import os
import pathlib
import socket
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

data = pathlib.Path(os.environ["MC_DATA_DIR"])
if data.exists() and any(data.iterdir()):
    sys.exit("MC_DATA_DIR must be empty")
data.mkdir(parents=True, exist_ok=True)
os.environ["MC_DESKTOP_NATIVE_AUDIO"] = "1"  # the window then behaves as in the app
os.environ["MC_APP_NAME"] = "Deban"         # as the Mac app gives it, from its Info.plist

import numpy as np
import uvicorn

import app.pipeline as meeting_pipeline
from app import access, config, db, partial_audio, server
from app import connector_store as store
from app.connector import connector
from app import connector as door
from app.server import app, pipeline


class NoDetector:
    def __init__(self, *a, **k): pass
    def feed(self, samples): pass
    def flush(self): pass


class Capture:
    def start(self, mid): pass
    def stop(self, mid=None): pass


def recognise():
    while True:
        item = pipeline.transcribe_q.get()
        if item[0] is None:
            item[3].set()


meeting_pipeline.ChannelVAD = NoDetector
server.desktop_capture = Capture()
pipeline.native_capture_stop = server.desktop_capture.stop
pipeline.ready = True
pipeline.asr.engine = object()
threading.Thread(target=recognise, daemon=True).start()
config.ensure_dirs()
door.PAIR_DIR = os.environ["E2E_PAIR_DIR"]
connector.port = int(os.environ["E2E_CONNECTOR_PORT"])
door.QUIET_SECONDS = 1  # the pause after a "no", shortened


squatter = None
mkstemp = store.tempfile.mkstemp


def full(*a, **k):
    raise OSError(28, "No space left on device")


save_segment = pipeline.recorder.save_segment


def app_says():
    """The app's word, and a few things that happen to a computer."""
    global squatter
    for line in sys.stdin:
        word = line.strip()
        if word == "orca":
            connector.asked_for()
        elif word == "say":          # a line of speech by an unnamed speaker, in the newest meeting
            mid = db.query_one("SELECT MAX(id) i FROM meetings")["i"]
            db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 1.0, "ts": time.time(), "text": "hello"})
        elif word == "squat":
            squatter = socket.socket()
            squatter.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # just after Deban's own use of it
            squatter.bind(("127.0.0.1", connector.port))
            squatter.listen()
        elif word == "unsquat":
            squatter.close()
        elif word in ("disk-full", "disk-ok"):
            store.tempfile.mkstemp = full if word == "disk-full" else mkstemp
        elif word.startswith("sound "):  # the capture's word about sound that is missing or back
            pipeline.sound_note(pipeline.meeting_id, word.split()[1])
        elif word in ("heard", "heard-in-part"):  # two seconds of sound, kept in the running copy too
            pipeline.recorder.feed("sys", np.zeros(32000, dtype="float32"))
            if word == "heard-in-part":
                pipeline.recorder.unprotected = True
        elif word in ("wav-full", "wav-ok"):  # the finished recording cannot be written
            pipeline.recorder.save_segment = full if word == "wav-full" else save_segment
        elif word in ("low-space", "space-ok"):
            partial_audio.MIN_FREE = 10 ** 18 if word == "low-space" else 0
        elif word == "unrecovered":  # as left by a start that could not finish a copy
            folder = config.DATA_DIR / "recording-unfinished" / "meeting-1-0"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "meta.json").write_text('{"meeting_id": 1}')
            pipeline.unrecovered_ids = {1}
            pipeline._pub_state()


threading.Thread(target=app_says, daemon=True).start()

for name in ("E2E_CODE_SCRIPT", "E2E_CODE_BROWSER"):
    access.add_code(os.environ[name])

uvicorn.run(app, host="127.0.0.1", port=config.get("port"), log_level="warning", access_log=False,
            timeout_graceful_shutdown=1)
