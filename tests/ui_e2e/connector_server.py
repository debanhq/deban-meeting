"""The real local service with the desktop capture stood in, for connector_e2e.mjs.
A line "orca" on its input is the app saying the plugin asked for Deban."""
import os
import pathlib
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

data = pathlib.Path(os.environ["MC_DATA_DIR"])
if data.exists() and any(data.iterdir()):
    sys.exit("MC_DATA_DIR must be empty")
data.mkdir(parents=True, exist_ok=True)
os.environ["MC_DESKTOP_NATIVE_AUDIO"] = "1"  # the window then behaves as in the app

import uvicorn

import app.pipeline as meeting_pipeline
from app import access, config, server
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


def app_says():
    for line in sys.stdin:
        if line.strip() == "orca":
            connector.asked_for()


threading.Thread(target=app_says, daemon=True).start()

for name in ("E2E_CODE_SCRIPT", "E2E_CODE_BROWSER"):
    access.add_code(os.environ[name])

uvicorn.run(app, host="127.0.0.1", port=config.get("port"), log_level="warning", access_log=False,
            timeout_graceful_shutdown=1)
