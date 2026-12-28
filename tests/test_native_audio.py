import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
# One test imports app.pipeline in this process, which opens a database. Never the real one.
os.environ.setdefault('MC_DATA_DIR', tempfile.mkdtemp(prefix='deban-test-'))


class NativeAudioTests(unittest.TestCase):
    def test_native_recording_pads_late_microphone(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch
        import numpy as np
        from app.pipeline import Pipeline

        frames = {"sys": [], "mic": []}
        recorder = SimpleNamespace(feed=lambda channel, samples: frames[channel].append(samples))
        vad = SimpleNamespace(feed=lambda samples: None)
        pipeline = SimpleNamespace(lock=threading.Lock(), meeting_id=1, state="recording",
                                   cur_record=True, cur_mic=True, recorder=recorder,
                                   vads={"sys": vad, "mic": vad}, _native_record_anchor=10,
                                   _native_record_offset=0, _native_record_samples={"sys": 0, "mic": 0},
                                   _not_from_the_pause=lambda channel, samples: samples,
                                   _hear=lambda samples: None, _after_sound=lambda: None,
                                   sound=SimpleNamespace(feed=lambda channel, samples: None))
        with patch('app.pipeline.time.monotonic', return_value=12):
            Pipeline.receive_native_audio(pipeline, 1, 'mic', np.ones(1600, dtype=np.float32))
        self.assertEqual(len(frames['mic'][0]), 30400)
        self.assertFalse(frames['mic'][0].any())
        self.assertTrue(frames['mic'][1].all())

    def test_mac_frames_and_heartbeat(self):
        code = '''
import io, json
from types import SimpleNamespace
import numpy as np
from app.audio.mac import MacAudioSource

def frame(tag, payload=b'', rate=16000):
    return tag.encode() + rate.to_bytes(4, 'little') + len(payload).to_bytes(4, 'little') + payload
source = MacAudioSource()
source.proc = SimpleNamespace(stdout=io.BytesIO(frame('H') + frame('S', np.array([0.25, -0.5], dtype=np.float32).tobytes())))
channel, samples = source.read()
print(json.dumps({'channel': channel, 'samples': samples.tolist(), 'eof': source.read() is None}))
'''
        with tempfile.TemporaryDirectory() as data_dir:
            result = subprocess.run([sys.executable, '-c', code], cwd=ROOT,
                                    env={**os.environ, 'MC_DATA_DIR': data_dir},
                                    capture_output=True, text=True, check=True)
        import json
        self.assertEqual(json.loads(result.stdout), {'channel': 'sys', 'samples': [0.25, -0.5], 'eof': True})

    def test_mac_words_about_missing_sound_are_passed_on_and_are_not_sound(self):
        code = '''
import io, json
from types import SimpleNamespace
import numpy as np
from app.audio.mac import MacAudioSource

def frame(tag, payload=b'', rate=16000):
    return tag.encode() + rate.to_bytes(4, 'little') + len(payload).to_bytes(4, 'little') + payload
source, said = MacAudioSource(), []
source.proc = SimpleNamespace(stdout=io.BytesIO(frame('N', b'computer-denied', 0) + frame('M', np.array([0.5], dtype=np.float32).tobytes())
                                               + frame('N', b'computer-ok', 0)))
source.note = said.append
channel, samples = source.read()
print(json.dumps([channel, samples.tolist(), source.read(), said]))
'''
        with tempfile.TemporaryDirectory() as data_dir:
            result = subprocess.run([sys.executable, '-c', code], cwd=ROOT,
                                    env={**os.environ, 'MC_DATA_DIR': data_dir},
                                    capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), ['mic', [0.5], None, ['computer-denied', 'computer-ok']])

    def test_the_two_channels_stay_together_over_hours_on_a_clock_that_drifts(self):
        """Both arrive from one device on one clock; the recording's own timeline is the
        computer's. Two made-up hours with that clock 200 parts in a million off either way."""
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch
        import numpy as np
        from app.pipeline import Pipeline

        block = np.zeros(1600, dtype=np.float32)
        for drift in (-200e-6, 200e-6):
            count = {"sys": 0, "mic": 0}
            recorder = SimpleNamespace(feed=lambda channel, samples: count.__setitem__(channel, count[channel] + len(samples)))
            vad = SimpleNamespace(feed=lambda samples: None)
            pipeline = SimpleNamespace(lock=threading.Lock(), meeting_id=1, state="recording", cur_record=True, cur_mic=True,
                                       recorder=recorder, vads={"sys": vad, "mic": vad}, _native_record_anchor=0.0,
                                       _native_record_offset=0, _native_record_samples={"sys": 0, "mic": 0},
                                       _not_from_the_pause=lambda channel, samples: samples,
                                       _hear=lambda samples: None, _after_sound=lambda: None,
                                   sound=SimpleNamespace(feed=lambda channel, samples: None))
            now = 0.0
            for _ in range(72_000):  # two hours in blocks of a tenth of a second of the device's time
                now += 0.1 * (1 + drift)
                with patch('app.pipeline.time.monotonic', return_value=now):
                    for channel in ("sys", "mic"):
                        Pipeline.receive_native_audio(pipeline, 1, channel, block)
            apart = abs(count["sys"] - count["mic"]) / 16000
            behind = now - count["sys"] / 16000
            self.assertLess(apart, 0.3, drift)
            if drift > 0:   # a slow device is padded, never more than a quarter of a second behind
                self.assertLess(abs(behind), 0.36)
            else:           # a fast one is not cut: it runs ahead by its own drift, as it always has
                self.assertAlmostEqual(behind, -2 * 3600 * 200e-6, delta=0.1)

    def test_the_systems_questions_name_the_app_as_the_system_lists_it(self):
        import plistlib
        import re
        plist = plistlib.loads((ROOT / "native/mac/Info.plist").read_bytes())
        name = plist["CFBundleDisplayName"]
        self.assertEqual(name, "{app}")   # the build puts the name in (test_flavors reads the finished ones)
        for key in ("NSMicrophoneUsageDescription", "NSAudioCaptureUsageDescription"):
            self.assertRegex(plist[key], rf"^{name} (uses|records) ", key)
        build = (ROOT / "scripts/build-macos.sh").read_text()
        for language in ("en", "zh-Hans", "zh-Hant", "ja"):
            text = (ROOT / f"native/mac/lproj/{language}.lproj/InfoPlist.strings").read_text(encoding="utf-8")
            for key in ("NSMicrophoneUsageDescription", "NSAudioCaptureUsageDescription"):
                self.assertRegex(text, rf'(?m)^{key} = "\{{app\}} [^"]+";$', language)
            self.assertIn(language, re.search(r"for language in ([^;]+); do", build)[1])
        self.assertIn("CFBundleDisplayName", build)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX FIFO required')
    def test_mac_waits_for_fifo_writer(self):
        code = """
import json, os, pathlib, tempfile, threading, time
from app.audio.mac import MacAudioSource
fifo = pathlib.Path(os.environ['MC_DATA_DIR']) / 'audio.fifo'
os.mkfifo(fifo)
os.environ['MC_AUDIO_FIFO'] = str(fifo)
def writer():
    time.sleep(.15)
    with open(fifo, 'wb', buffering=0) as f:
        f.write(b'R' + (0).to_bytes(4, 'little') + (0).to_bytes(4, 'little'))
threading.Thread(target=writer, daemon=True).start()
source = MacAudioSource()
source.start()
source.stop()
print(json.dumps({'ok': True}))
"""
        with tempfile.TemporaryDirectory() as data_dir:
            result = subprocess.run([sys.executable, '-c', code], cwd=ROOT,
                                    env={**os.environ, 'MC_DATA_DIR': data_dir},
                                    capture_output=True, text=True, check=True, timeout=5)
        import json
        self.assertTrue(json.loads(result.stdout)['ok'])

    def test_desktop_capture_forwards_channels_and_stops(self):
        code = """
import json, queue, threading, time
from unittest.mock import patch
from app.audio.desktop import DesktopCapture
class Source:
    def __init__(self):
        self.blocks = queue.Queue()
        self.closed = threading.Event()
    def start(self): pass
    def read(self): return self.blocks.get(timeout=2)
    def stop(self):
        self.closed.set()
        self.blocks.put(None)
class Pipeline:
    cur_mic = True
    def __init__(self): self.frames = []
    def receive_native_audio(self, mid, channel, samples):
        self.frames.append([mid, channel, samples]); return True
    def end_meeting(self, expected_mid): raise AssertionError('Unexpected capture failure')
source, pipeline = Source(), Pipeline()
with patch('app.audio.desktop.create_source', return_value=source):
    capture = DesktopCapture(pipeline)
    capture.start(42)
    source.blocks.put(('sys', [1, 2]))
    source.blocks.put(('mic', [3, 4]))
    for _ in range(100):
        if len(pipeline.frames) == 2: break
        time.sleep(.01)
    capture.stop(42)
    print(json.dumps({'frames': pipeline.frames, 'closed': source.closed.wait(1)}))
"""
        with tempfile.TemporaryDirectory() as data_dir:
            result = subprocess.run([sys.executable, '-c', code], cwd=ROOT,
                                    env={**os.environ, 'MC_DATA_DIR': data_dir},
                                    capture_output=True, text=True, check=True)
        import json
        self.assertEqual(json.loads(result.stdout), {'frames': [[42, 'sys', [1, 2]], [42, 'mic', [3, 4]]], 'closed': True})

    def test_data_directory_cannot_be_opened_by_two_processes(self):
        from app.instance import InstanceLock
        with tempfile.TemporaryDirectory() as data_dir:
            lock = InstanceLock(pathlib.Path(data_dir))
            self.assertTrue(lock.acquire())
            code = "from app.instance import InstanceLock; import pathlib,sys; print(InstanceLock(pathlib.Path(sys.argv[1])).acquire())"
            result = subprocess.run([sys.executable, '-c', code, data_dir], cwd=ROOT,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), 'False')
            lock.release()
            result = subprocess.run([sys.executable, '-c', code, data_dir], cwd=ROOT,
                                    capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), 'True')

    def test_two_stops_at_once_close_the_pipe_once(self):
        code = """
import json, os, threading, time
from types import SimpleNamespace
from app.audio.mac import MacAudioSource
source = MacAudioSource()
read, write = os.pipe()
source._fd = read
ended = []
source.proc = SimpleNamespace(terminate=lambda: ended.append('terminate'), wait=lambda timeout: time.sleep(.2))
closed, errors, close = [], [], os.close
def slow(fd):  # the other stop arrives while this one is still closing
    closed.append(fd == read)
    time.sleep(.2)
    close(fd)
os.close = slow
def stop():
    try:
        source.stop()
    except Exception as error:
        errors.append(type(error).__name__)
threads = [threading.Thread(target=stop) for _ in range(2)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
print(json.dumps([closed, ended, errors]))
"""
        with tempfile.TemporaryDirectory() as data_dir:
            result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env={**os.environ, 'MC_DATA_DIR': data_dir},
                                    capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(json.loads(result.stdout), [[True], ['terminate'], []])

    def test_unsupported_platform_is_rejected(self):
        from unittest.mock import patch
        from app.audio import create_source
        with patch('app.audio.sys.platform', 'unsupported'):
            with self.assertRaises(RuntimeError):
                create_source()
