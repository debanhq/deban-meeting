"""When the user's own voice is not being recorded, the meeting says so.

Windows' settings, its audio library and the devices are stand-ins: these tests
open no microphone.
"""
import pathlib
import tempfile
import unittest

from test_erase import PRELUDE as APP
from test_data_layer import run

# Windows' registry and audio library, as far as the capture uses them.
WINDOWS = """
import sys, threading, time, types
import numpy as np

registry = {}

class _Key:
    def __init__(self, value): self.value = value
    def __enter__(self): return self
    def __exit__(self, *a): return False

winreg = types.ModuleType("winreg")
winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER = "HKLM", "HKCU"

def open_key(root, path):
    name = (root, path.split("ConsentStore\\\\", 1)[1])
    if name not in registry:
        raise OSError("no such key")
    return _Key(registry[name])

winreg.OpenKey = open_key
winreg.QueryValueEx = lambda key, name: (key.value, 1)
sys.modules["winreg"] = winreg

mic_error = [None]

class Recorder:
    def __init__(self, channel): self.channel = channel
    def __enter__(self):
        if self.channel == "mic" and mic_error[0]:
            raise RuntimeError(mic_error[0])
        return self
    def __exit__(self, *a): return False
    def record(self, numframes):
        time.sleep(0.02)
        return np.zeros((numframes, 1), dtype=np.float32)

class Device:
    def __init__(self, channel): self.id, self.channel = channel, channel
    def recorder(self, **kwargs): return Recorder(self.channel)

soundcard = types.ModuleType("soundcard")
soundcard.default_speaker = lambda: Device("sys")
soundcard.default_microphone = lambda: Device("mic")
soundcard.get_microphone = lambda device_id, include_loopback=False: Device("sys")
sys.modules["soundcard"] = soundcard

from app.audio import windows
windows._ensure_com = lambda: None
windows._package_family_name = lambda: None
"""


class Case(unittest.TestCase):
    def run_app(self, code, env=None, prelude=APP):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(prelude + code, pathlib.Path(data_dir), env=env)


class WindowsSettingTests(Case):
    def test_each_of_the_three_switches_is_read(self):
        out = self.run_app("""
import json
def denied(**values):
    names = {"computer": ("HKLM", "microphone"), "user": ("HKCU", "microphone"),
             "apps": ("HKCU", "microphone\\\\NonPackaged"), "package": ("HKCU", "microphone\\\\Some.Package_1")}
    registry.clear()
    registry.update({names[name]: value for name, value in values.items()})
    return windows.mic_access_denied()
out = [denied(), denied(computer="Allow", user="Allow", apps="Allow"), denied(computer="Deny"),
       denied(computer="Allow", user="Deny", apps="Allow"), denied(apps="Deny")]
windows._package_family_name = lambda: "Some.Package_1"
out += [denied(user="Deny"), denied(package="Deny"), denied(apps="Deny")]
print(json.dumps(out))
""", prelude="import os\n" + WINDOWS)
        self.assertEqual(out, [False, False, True, True, True, True, True, False])


class WindowsCaptureTests(Case):
    def test_a_refused_microphone_is_told_apart_from_one_in_use(self):
        out = self.run_app("""
import json
def capture(error, wanted=True):
    mic_error[0] = error
    source = windows.WindowsAudioSource(mic_wanted=lambda: wanted)
    source.start()
    channels = set()
    # Until both devices have been heard from, or it is clear one will not be.
    for n in range(400):
        channels.add(source.read()[0])
        settled = source.mic_problem() if error and wanted else "mic" in channels or not wanted
        if n >= 6 and settled:
            break
    problem = source.mic_problem()
    source.stop()
    return [problem, sorted(channels - {"mic"}) if error else sorted(channels)]
print(json.dumps([capture("Error 0x80070005"), capture("Error 0x88890004"), capture(None),
                  capture("Error 0x80070005", wanted=False)]))
""", prelude="import os\n" + WINDOWS)
        self.assertEqual(out, [["denied", ["sys"]], ["unavailable", ["sys"]], [None, ["mic", "sys"]], [None, ["sys"]]])

    def test_first_run_setup_reports_a_refusal_the_settings_do_not_show(self):
        out = self.run_app("""
import os
from unittest.mock import patch
opened = []
mic_error[0] = "Error 0x80070005"
with patch.object(sys, "platform", "win32"), patch.object(os, "startfile", opened.append, create=True):
    asked = client.post("/api/desktop/permissions", json={"kind": "mic"}).json()
    after = client.get("/api/desktop/permissions").json()
    mic_error[0] = None
    granted = client.post("/api/desktop/permissions", json={"kind": "mic"}).json()
    finally_ = client.get("/api/desktop/permissions").json()
print(json.dumps([asked["micDenied"], after["micDenied"], granted["micDenied"], finally_["micDenied"], opened]))
""", env={"MC_DESKTOP_NATIVE_AUDIO": "1"}, prelude=APP + WINDOWS)
        self.assertEqual(out, [True, True, False, False, ["ms-settings:privacy-microphone"]])


# A running meeting, and what the window is told about its microphone.
MEETING = """
from app.events import bus
import numpy as np
events, _ = bus.subscribe()

def told():
    found = []
    while not events.empty():
        e = events.get()
        if e["type"] == "state" and "mic_problem" in e and "mode" not in e:
            found.append(e["mic_problem"])
    return found

def frame(channel):
    pipeline.receive_native_audio(pipeline.meeting_id, channel, np.zeros(1600, dtype=np.float32))

def silent_for(seconds):
    pipeline.mic_since -= seconds
    if pipeline.mic_seen is not None:
        pipeline.mic_seen -= seconds

def check(problem=None):
    pipeline.check_mic(pipeline.meeting_id, problem)
    return told()

def start(**options):
    client.post("/api/meeting/start", json={"consent": True, **options})
    told()
"""


class MeetingTests(Case):
    def test_a_microphone_that_never_opens_or_stops_in_the_middle(self):
        out = self.run_app(MEETING + """
start()
out = [check()]                      # just started
silent_for(11); frame("sys"); out.append(check())   # nothing from the microphone at all
frame("mic"); out.append(check())    # it came
silent_for(11); frame("sys"); out.append(check())   # and stopped in the middle of the meeting
out.append(check())                  # said once
frame("mic"); out.append(check())
out.append(check("denied"))          # the capture knows why
print(json.dumps(out))
""")
        self.assertEqual(out, [[], ["unavailable"], [None], ["unavailable"], [], [None], ["denied"]])

    def test_nothing_is_said_about_a_microphone_that_is_off_or_a_paused_meeting(self):
        out = self.run_app(MEETING + """
start(mic=False)
silent_for(30); out = [check(), check("denied")]
client.post("/api/meeting/mic", json={"on": True}); told()
out.append(check())                  # time to start before anything is said
client.post("/api/meeting/pause"); told()
silent_for(30); out.append(check())
client.post("/api/meeting/resume"); told()
out.append(check())
silent_for(11); out.append(check())
client.post("/api/meeting/mic", json={"on": False})
out.append([pipeline.snapshot()["mic_problem"]])
print(json.dumps(out))
""")
        self.assertEqual(out, [[], [], [], [], [], ["unavailable"], [None]])

    def test_the_desktop_capture_passes_on_what_the_source_says(self):
        out = self.run_app(MEETING + """
import queue, threading
from unittest.mock import patch
from app.audio.desktop import DesktopCapture

class Source:
    def __init__(self): self.blocks = queue.Queue()
    def start(self): pass
    def read(self):
        time.sleep(0.02)
        return ("sys", np.zeros(320, dtype=np.float32))
    def stop(self): pass
    def mic_problem(self): return "denied"

start()
DesktopCapture.MIC_CHECK_SEC = 0.05
with patch("app.audio.desktop.create_source", return_value=Source()):
    capture = DesktopCapture(pipeline)
    capture.start(pipeline.meeting_id)
    for _ in range(500):
        if pipeline.snapshot()["mic_problem"]:
            break
        time.sleep(0.02)
    time.sleep(0.2)  # said once, however often it is checked
    capture.stop()
print(json.dumps([told(), pipeline.snapshot()["mic_problem"]]))
""")
        self.assertEqual(out, [["denied"], "denied"])


if __name__ == "__main__":
    unittest.main()
