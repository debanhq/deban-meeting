"""While a meeting is paused nothing of the sound is kept or sent anywhere: not the
recording or its copy, not a line, a row, a level in the log, a voice or a request to
the AI. Made-up sound in two loudnesses: what was said during the pause is told apart
from the rest wherever it might turn up."""
import unittest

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


class Paused(Case):
    def run_app(self, code, env=None):
        return super().run_app(PRELUDE + code, env)

    def test_nothing_of_the_sound_is_kept_or_sent(self):
        out = self.run_app("""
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
                  "asked": [a for a in asked if "予算" in a][:1] != [], "log": logged.getvalue()}))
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

    def test_what_arrives_at_the_moment_of_going_on_is_silence(self):
        # A block that the capture was still gathering when the person pressed to go on holds
        # sound from the pause, and reaches the service just after.
        out = self.run_app("""
start()
give(SAID, 0.5)
client.post("/api/meeting/pause")
client.post("/api/meeting/resume")
give(PAUSED, 0.2)                                          # gathered while paused
native = copy_loudest()
give(SAID, 0.5)
after = copy_loudest()
client.post("/api/meeting/pause"); client.post("/api/meeting/resume")
pipeline.receive_audio(pipeline.meeting_id, np.stack([chunk(PAUSED, 0.2), chunk(PAUSED, 0.2)], axis=1))
settle()
print(json.dumps([native, after, copy_loudest(), max(heard or [0])]))
""")
        native, after, browser, transcribed = out
        self.assertLess(native, 0.5)
        self.assertGreater(after, 0.1)                     # and what comes next is kept
        self.assertLess(browser, 0.5)
        self.assertLess(transcribed, 0.5)


if __name__ == "__main__":
    unittest.main()
