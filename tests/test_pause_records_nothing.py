"""While a meeting is paused nothing of the sound is kept or sent anywhere: not the
recording or its copy, not a line, a row, a level in the log, a voice or a request to
the AI. Made-up sound in two loudnesses: what was said during the pause is told apart
from the rest wherever it might turn up."""
import queue
import threading
import time
import unittest
from unittest import mock

import numpy as np

from app.audio import windows
from test_sound_state import Case

PRELUDE = r"""
import threading, wave, pathlib
import app.pipeline as module
from app import config, consent, partial_audio, vad
module.ChannelVAD = vad.ChannelVAD        # the harness takes the detector out; these tests are about it
config.update({"mic_enabled": True, "src_lang": "ja", "ui_lang": "ja"})

SAID, PAUSED = 0.2, 0.9            # loudness before and after the pause, and during it
heard, embedded, asked, stretches = [], [], [], []
pipeline.speaker_recognition_ready = True
consent.voiceprint_allowed = lambda: True
def embed(audio):
    embedded.append(float(np.abs(audio).max()))
    return np.ones(8, dtype=np.float32)
pipeline.speakers.embed = embed
pipeline.speakers.similarity_to_self = lambda emb: 0.9
pipeline.speakers.similarity_to_known = lambda emb: 0.1
def transcribe(audio, language=None):
    heard.append(float(np.abs(audio).max()))
    pipeline.asr.last_drop, pipeline.asr.last_conf = None, {"no_speech": 0.0, "logprob": 0.0}
    return "予算の話をしています%d" % len(heard), "ja"
pipeline.asr.transcribe = transcribe
pipeline.llm.chat_json = lambda system, user, **kw: (asked.append(user), {})[1]
pipeline.llm.chat = lambda system, user, *a, **kw: (asked.append(user), "")[1]

threading.Thread(target=pipeline._asr_worker, daemon=True).start()

def start():
    mid = begin(record=True)
    for detector in pipeline.vads.values():
        detector.model = None                              # by loudness: a square wave is no voice
        inner = detector.on_segment
        detector.on_segment = lambda channel, at, audio, inner=inner: (
            stretches.append([channel, float(np.abs(audio).max())]), inner(channel, at, audio))
    return mid

def give(level, seconds, step=0.1):
    for _ in range(int(round(seconds / step))):
        clock[0] += step
        for channel in ("sys", "mic"):
            pipeline.receive_native_audio(pipeline.meeting_id, channel, chunk(level, step))

def settle():
    for _ in range(500):
        if not pipeline.unfinished() and pipeline.transcribe_q.empty():
            return
        time.sleep(0.02)

def tables():
    names = [r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    return {n: db.query_one('SELECT COUNT(*) n FROM "%s"' % n)["n"] for n in names}

def loudest(path):
    if path.suffix == ".wav":
        with wave.open(str(path)) as w:
            data = w.readframes(w.getnframes())
    else:
        data = path.read_bytes()
    samples = np.frombuffer(data, dtype="<i2")
    return float(np.abs(samples.astype(np.int32)).max()) / 32767 if len(samples) else 0.0

def copy_on_disk():
    folder = config.DATA_DIR / "recording-unfinished"
    return {str(p.relative_to(folder)): p.stat().st_size for p in folder.rglob("*.s16")}

def copy_loudest():
    return max(loudest(p) for p in (config.DATA_DIR / "recording-unfinished").rglob("*.s16"))
"""


# The mark that tells the Mac capture of a pause cannot be made: no room left on the disk. The
# capture here goes on sending, as one that was never told would.
NO_MARK = r"""
import os
from app import shell
os.environ["MC_AUDIO_FIFO"] = str(config.DATA_DIR / "pipe")
os.environ["MC_SHELL_WINDOW"] = "1"
shell.from_app = lambda: True
told_app = []
shell.tell_app = told_app.append
real_open = os.open
def no_room(path, *a, **k):
    if str(path).endswith(".paused"):
        raise OSError(28, "No space left on device")
    return real_open(path, *a, **k)
os.open = no_room
"""


class Paused(Case):
    def run_app(self, code, env=None):
        return super().run_app(PRELUDE + code, env)

    def test_nothing_of_the_sound_is_kept_or_sent(self):
        self.nothing_is_kept_or_sent("told_app = []\n")

    def test_nor_when_the_capture_cannot_be_told_by_its_mark(self):
        out = self.nothing_is_kept_or_sent(NO_MARK)
        self.assertIn("could not mark the pause", out["log"])
        # The app is told on the other way, which needs no room: by the service's own word.
        said = [word for word in out["app"] if word in ("recording", "paused", "idle")]
        self.assertEqual(said[:3], ["recording", "paused", "recording"])

    def nothing_is_kept_or_sent(self, how):
        out = self.run_app(how + """
mid = start()
give(SAID, 2.0)                                            # still going on when the pause is pressed
client.post("/api/meeting/pause")
settle()
before = [copy_on_disk(), tables(), len(embedded), len(asked), len(heard), len(stretches)]
mark = len(logged.getvalue())
give(PAUSED, 30.0)
pipeline._sound_tick()
settle()
during = [copy_on_disk(), tables(), len(embedded), len(asked), len(heard), len(stretches)]
told = logged.getvalue()[mark:]
levels = pipeline.sound_channels()
client.post("/api/meeting/resume")
give(SAID, 2.0); give(0.0, 1.5)
settle()
copy_max = copy_loudest()
client.post("/api/meeting/end")
for _ in range(500):
    if mid not in pipeline.archiving_ids:
        break
    time.sleep(0.02)
path = db.query_one("SELECT audio_path FROM meetings WHERE id=?", (mid,))["audio_path"]
print(json.dumps({"before": before, "during": during, "told": told, "levels": levels,
                  "heard": heard, "embedded": embedded, "stretches": stretches,
                  "copy": copy_max, "recording": loudest(pathlib.Path(path)),
                  "asked": [a for a in asked if "予算" in a][:1] != [], "log": logged.getvalue(), "app": told_app}))
""")
        self.assertEqual(out["before"], out["during"])
        self.assertNotRegex(out["told"], r"sound t=|peak=|rms=")
        self.assertEqual([v.get("level") for v in out["levels"].values()], [None, None])
        for what in ("heard", "embedded"):
            self.assertTrue(out[what])
            self.assertLess(max(out[what]), 0.5, what)
        self.assertTrue(out["stretches"])
        self.assertLess(max(level for _, level in out["stretches"]), 0.5)
        self.assertLess(out["copy"], 0.5)
        self.assertLess(out["recording"], 0.5)
        lines = [l for l in out["log"].splitlines() if l.startswith("meeting ") and l.endswith((" paused", " resumed"))]
        self.assertEqual(lines, ["meeting 1 paused", "meeting 1 resumed"])
        return out

    def test_what_was_said_before_the_pause_is_written_and_nothing_more(self):
        out = self.run_app("""
start()
give(SAID, 2.0)
client.post("/api/meeting/pause")
give(PAUSED, 3.0)
settle()
print(json.dumps([sorted(c for c, _ in stretches), db.query_one("SELECT COUNT(*) n FROM utterances")["n"] > 0]))
""")
        self.assertEqual(out, [["mic", "sys"], True])

    def test_a_line_written_after_going_on_keeps_its_place_before_the_pause(self):
        out = self.run_app("""
start()
pipeline.meeting_started -= 100                            # as if the meeting had gone on for a while
began = pipeline.meeting_started
go_on = threading.Event()
pipeline.asr.transcribe = lambda audio, language=None: (go_on.wait(10), transcribe(audio))[1]
give(SAID, 2.0)
client.post("/api/meeting/pause")
time.sleep(1.5)
client.post("/api/meeting/resume")
go_on.set()
settle()
print(json.dumps([r["start_time"] - (r["ts"] - began) for r in db.query("SELECT start_time, ts FROM utterances")]))
""")
        self.assertTrue(out)                               # the microphone's is taken for an echo
        for moved in out:                                  # from where it was spoken, not by the pause
            self.assertAlmostEqual(moved, 0, delta=0.01)

    def test_the_exported_record_shows_its_pauses_in_the_windows_words(self):
        out = self.run_app("""
import datetime as dt
from app import meetings
def clock(hour, minute):
    return dt.datetime(2026, 12, 28, hour, minute).timestamp()
mid = db.insert("meetings", {"started_at": clock(18, 30), "created_at": 1, "title": "t", "status": "done",
    "pauses": json.dumps([{"at": 5.0, "from": clock(18, 40), "to": clock(18, 41)},
                          {"at": 90.0, "from": clock(18, 50), "to": None}])})
for start, text in ((1.0, "one"), (5.0, "two"), (6.0, "three")):
    db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": start, "ts": 1, "text": text})
out = {}
for language in ("zh", "zh-Hant", "ja", "en"):
    config.update({"ui_lang": language})
    said = meetings.export_md(mid, lambda sid: "A").split("## Transcript")[1]
    out[language] = [line.split(": ")[-1] for line in said.splitlines() if line.strip()]
    out["srt " + language] = len(meetings.export_srt(mid).split("-->")) - 1
print(json.dumps(out))
""")
        for language, (span, from_) in {"zh": ("暂停 18:40–18:41", "从 18:50 起暂停"),
                                        "zh-Hant": ("暫停 18:40–18:41", "從 18:50 起暫停"),
                                        "ja": ("一時停止 18:40–18:41", "18:50 から一時停止"),
                                        "en": ("Paused 18:40–18:41", "Paused from 18:50")}.items():
            self.assertEqual(out[language], ["one", "two", f"_{span}_", "three", f"_{from_}_"], language)
            self.assertEqual(out["srt " + language], 3)

    def test_from_the_page_what_was_gathered_while_paused_is_not_kept_however_late_it_comes(self):
        out = self.run_app("""
start()
def post(level, gathered, seconds=0.2):
    one = (chunk(level, seconds) * 32767).astype("<i2")
    r = client.post("/api/meeting/%d/capture" % pipeline.meeting_id, content=np.stack([one, one], axis=1).tobytes(),
                    headers={"X-Captured-At": repr(gathered)})
    assert r.status_code == 200, r.text
time.sleep(0.3)
client.post("/api/meeting/pause")
time.sleep(0.5)
client.post("/api/meeting/resume")
span = pipeline.pause_spans[-1]
time.sleep(2.0)                                            # two seconds late
post(PAUSED, span["from"] + 0.3)
post(PAUSED, span["to"])                                   # gathered right up to the press to go on
kept = dict(copy_on_disk())
post(SAID, span["to"] + 1.0)
whole = sum(copy_on_disk().values()) - sum(kept.values())
# One that was being gathered at the press: only what came after it is kept.
half = sum(copy_on_disk().values())
post(SAID, span["to"] + 0.15)
half = sum(copy_on_disk().values()) - half
print(json.dumps([kept, whole, half, copy_loudest()]))
""")
        kept, whole, half, loudness = out
        self.assertEqual(sum(kept.values()), 0)
        self.assertEqual(whole, 2 * 3200 * 2)              # two channels, 0.2 s, two bytes a sample
        self.assertTrue(0 < half < whole, half)
        self.assertLess(loudness, 0.5)

    def test_the_capture_is_held_for_the_pause_and_a_long_one_does_not_end_the_meeting(self):
        out = self.run_app("""
mid = start()
held = []
pipeline.native_capture_hold = lambda meeting, on: held.append([meeting == mid, on])
give(SAID, 0.5)
client.post("/api/meeting/pause")
pipeline.capture_seen -= 300                               # nothing is sent for five minutes
pipeline._auto_end_check()
states = [pipeline.state]
client.post("/api/meeting/resume")
pipeline.capture_seen -= 30                                # the capture has the usual time to be heard from
pipeline._auto_end_check()
states.append(pipeline.state)
pipeline.capture_seen -= 30
pipeline._auto_end_check()
states.append(pipeline.state)
print(json.dumps([held, states]))
""")
        held, states = out
        self.assertEqual(held, [[True, True], [True, False]])
        self.assertEqual(states, ["paused", "recording", "idle"])


class Device:
    """A Windows recording device: frames made at the clock's pace, half a second of them
    held at most, loud while the meeting is paused."""

    def __init__(self):
        self.pauses, self.stall, self.next = [], 0.0, None

    def recorder(self, **kwargs):
        return self

    def __enter__(self):
        self.next = time.monotonic()
        return self

    def __exit__(self, *a):
        return False

    def record(self, numframes):
        if self.stall:                                     # the thread that reads is not run for a while
            late, self.stall = self.stall, 0.0
            time.sleep(late)
        now = time.monotonic()
        self.next = max(self.next, now - 0.5)
        at = self.next + np.arange(numframes) / 16000
        self.next += numframes / 16000
        time.sleep(max(0.0, self.next - now))
        level = np.full(numframes, 0.5, dtype=np.float32)
        for began, ended in list(self.pauses):
            level[(at >= began) & (at <= (ended or float("inf")))] = 0.9
        return level[:, None]


class WindowsHeld(unittest.TestCase):
    """app/audio/windows.py itself with a made-up device: nothing is opened or heard."""

    def run_capture(self, script):
        source = windows.WindowsAudioSource(mic_wanted=lambda: True)
        source.running, device = True, Device()
        got = []

        def drain():
            while source.running:
                try:
                    channel, samples = source.q.get(timeout=0.05)
                except queue.Empty:
                    continue
                got.append((time.monotonic(), samples.copy()))

        def pause(seconds, stall=0.0, after=0.0):
            source.hold(True)
            device.pauses.append([time.monotonic(), None])
            time.sleep(after)
            device.stall = stall
            time.sleep(seconds - after)
            device.pauses[-1][1] = time.monotonic()
            source.hold(False)

        with mock.patch.object(windows, "_ensure_com", lambda: None):
            threads = [threading.Thread(target=source._pump, args=(windows._Stream(channel, "d"), device), daemon=True)
                       for channel in ("sys",)]
            for thread in [*threads, threading.Thread(target=drain, daemon=True)]:
                thread.start()
            time.sleep(0.5)
            script(pause, device)
            source.running = False
            threads[0].join(3)
        samples = np.concatenate([s for _, s in got])
        return int((samples > 0.8).sum()), got, device

    def after(self, got, device, seconds=1.0):
        """How much is kept of the last `seconds`, all of them after the last pause."""
        since = time.monotonic() - seconds
        return sum(int(((s > 0.4) & (s < 0.6)).sum()) for at, s in got if at >= since) / 16000

    def test_short_and_long_pauses_keep_nothing_of_theirs_and_lose_little(self):
        def script(pause, device):
            for held, going in ((0.6, 0.6), (0.05, 0.4), (0.03, 0.03), (0.03, 0.5), (0.3, 1.2)):
                pause(held)
                time.sleep(going)
        loud, got, device = self.run_capture(script)
        self.assertEqual(loud, 0)
        kept = sum(int((s > 0.4).sum()) for _, s in got) / 16000
        self.assertGreater(kept, 0.5 + 2.73 - 5 * 0.25 - 0.2, kept)

    def test_a_reader_two_seconds_late_keeps_nothing_of_the_pause(self):
        for held, after in ((0.4, 0.0), (1.9, 0.0), (2.1, 0.2)):     # wakes long after, just after, and just before going on
            def script(pause, device):
                pause(held, stall=2.0, after=after)
                time.sleep(max(0.0, 2.0 - held) + 1.5)
            loud, got, device = self.run_capture(script)
            self.assertEqual(loud, 0, held)
            self.assertGreater(sum(int((s > 0.4).sum()) for at, s in got if at > device.pauses[-1][1]) / 16000, 0.8, held)


if __name__ == "__main__":
    unittest.main()
