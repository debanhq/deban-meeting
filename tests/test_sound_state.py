"""What a meeting says about its own sound: the one sentence that helps most, the
two levels, the lid, and the numbers in the log. Made-up sound, a made-up clock
and a made-up lid: no device is opened and nothing is heard."""
import pathlib
import tempfile
import unittest

from test_data_layer import run
from test_erase import PRELUDE as APP

from app import mac_lid, sound_watch

# A meeting whose time and sound the check gives: `feed` moves the clock and hands
# both channels over, as the desktop capture does.
MEETING = APP + r"""
import datetime, io, logging
logged = io.StringIO()
handler = logging.StreamHandler(logged)
logging.getLogger().addHandler(handler)
logging.getLogger().setLevel(logging.INFO)

clock = [1000.0]
pipeline.sound.clock = lambda: clock[0]

def chunk(level, seconds):
    n = int(16000 * seconds)
    return np.where(np.arange(n) % 16 < 8, level, -level).astype(np.float32)

def feed(seconds, computer=0.0, mic=0.002, step=0.5):
    for _ in range(int(round(seconds / step))):
        clock[0] += step
        for channel, level in (("sys", computer), ("mic", mic)):
            pipeline.receive_native_audio(pipeline.meeting_id, channel, chunk(level, step))
    return notice()

def notice():
    return pipeline.snapshot()["sound_notice"]

def begin(**extra):
    assert client.post("/api/meeting/start", json={"consent": True, **extra}).status_code == 200
    return pipeline.meeting_id

def says(text, channel="sys", seconds=3.0, level=0.1, drop=None):
    def transcribe(audio, language=None):
        pipeline.asr.last_drop = drop
        pipeline.asr.last_conf = {"no_speech": 0.0, "logprob": 0.0}
        return (text, "ja") if text else (None, None)
    pipeline.asr.transcribe = transcribe
    pipeline._process_segment(pipeline.meeting_id, channel, datetime.datetime.now(), chunk(level, seconds))

def missing():
    return db.query_one("SELECT missing_audio FROM meetings WHERE id=?", (pipeline.meeting_id,))["missing_audio"] or ""
"""


class Case(unittest.TestCase):
    def run_app(self, code, env=None):
        with tempfile.TemporaryDirectory() as data_dir:
            data_dir = pathlib.Path(data_dir)
            return run(MEETING + code, data_dir, env(data_dir) if env else None)


class WhichSentence(unittest.TestCase):
    def choose(self, **given):
        base = dict(lid=False, computer="", mic_missing=False, mic_on=True, recorded=0.0, computer_heard=False,
                    mic_heard=True, captions=0, voice=False)
        return sound_watch.choose(**{**base, **given})

    def test_nothing_is_said_before_its_time(self):
        self.assertIsNone(self.choose(recorded=14.9))
        self.assertEqual(self.choose(recorded=15), "no_voice")
        self.assertEqual(self.choose(recorded=15, voice=True), "not_recognised")
        self.assertIsNone(self.choose(recorded=19.9, captions=1))
        self.assertEqual(self.choose(recorded=20, captions=1), "computer_not_heard")
        self.assertIsNone(self.choose(recorded=600, captions=1, computer_heard=True))
        self.assertIsNone(self.choose(recorded=600, captions=3, computer_heard=True))

    def test_a_meeting_across_a_table_is_not_told_about_the_computer_all_along(self):
        # Captions are coming and no program is playing: there is nothing of the computer's to hear.
        self.assertIsNone(self.choose(recorded=600, captions=1, others=False))
        self.assertEqual(self.choose(recorded=600, captions=1, others=True), "computer_not_heard")
        self.assertEqual(self.choose(recorded=600, captions=0, others=False), "computer_not_heard")
        # Where the capture cannot say whether anything is playing, it is said as before.
        self.assertEqual(self.choose(recorded=600, captions=1, others=None), "computer_not_heard")

    def test_of_several_the_most_useful_one(self):
        everything = dict(recorded=60, mic_heard=False, voice=True)
        self.assertEqual(self.choose(**everything), "mic_silent")
        self.assertEqual(self.choose(**{**everything, "mic_heard": True}), "computer_not_heard")
        self.assertEqual(self.choose(**{**everything, "mic_heard": True, "computer_heard": True}), "not_recognised")
        self.assertEqual(self.choose(**everything, lid=True), "lid_closed")
        self.assertEqual(self.choose(**everything, computer="denied"), "computer_denied")
        self.assertEqual(self.choose(**everything, computer="denied", lid=True), "lid_closed")
        self.assertEqual(self.choose(**everything, mic_missing=True), "mic_missing")
        self.assertEqual(self.choose(recorded=5, computer="silent", mic_missing=True), "mic_missing")

    def test_every_thing_the_capture_says_has_its_word(self):
        for said, word in (("waiting", "computer_waiting"), ("denied", "computer_denied"),
                           ("still_silent", "computer_still_silent"), ("reconnecting", "computer_silent"),
                           ("stuck", "computer_stuck"), ("lost", "computer_lost"),
                           ("silent", "computer_maybe_silent"), ("unsure", "computer_unsure")):
            self.assertEqual(self.choose(computer=said), word, said)

    def test_a_microphone_that_is_off_is_not_complained_about(self):
        self.assertEqual(self.choose(recorded=30, mic_on=False, mic_heard=False, captions=1), "computer_not_heard")
        self.assertIsNone(self.choose(mic_on=False, lid=True, mic_missing=True))


class Numbers(unittest.TestCase):
    def watch(self):
        clock = [0.0]
        watch = sound_watch.SoundWatch(lambda: clock[0])
        watch.start()
        return watch, clock

    def test_recorded_time_leaves_pauses_out(self):
        watch, clock = self.watch()
        clock[0] = 10
        watch.pause()
        clock[0] = 100
        self.assertEqual(watch.recorded(), 10)
        watch.resume()
        clock[0] = 105
        self.assertEqual(watch.recorded(), 15)

    def test_levels_are_the_last_moment_between_0_and_1(self):
        import numpy as np
        watch, clock = self.watch()
        self.assertIsNone(watch.level("sys"))                       # nothing has arrived
        watch.feed("sys", np.full(1600, 0.5, np.float32))
        watch.feed("mic", np.zeros(1600, np.float32))
        self.assertAlmostEqual(watch.level("sys"), 0.9, places=1)   # -6 dBFS
        self.assertEqual(watch.level("mic"), 0.0)
        clock[0] = 0.4
        watch.feed("sys", np.full(1600, 0.001, np.float32))
        self.assertAlmostEqual(watch.level("sys"), 0.0, places=2)   # -60 dBFS, and the loud piece is past
        clock[0] = 2.0
        self.assertIsNone(watch.level("sys"))                       # a second without any: not being measured
        watch.pause()
        watch.feed("sys", np.full(1600, 0.5, np.float32))
        self.assertIsNone(watch.level("sys"))

    def test_a_line_every_five_seconds_of_numbers_alone(self):
        import numpy as np
        watch, clock = self.watch()
        watch.feed("sys", np.zeros(80000, np.float32))
        watch.feed("mic", np.full(8000, 0.012, np.float32))
        clock[0] = 4.9
        self.assertIsNone(watch.line(mic_on=True))
        clock[0] = 5.0
        line = watch.line(mic_on=True)
        self.assertEqual(line, "sound t=5 computer frames=80000 peak=0.0000 rms=0.0000 zero=yes | "
                               "microphone frames=8000 peak=0.0120 rms=0.0120 zero=no")
        clock[0] = 10.0
        self.assertEqual(watch.line(mic_on=False), "sound t=10 computer frames=0 | microphone off")


class Lid(unittest.TestCase):
    built_in = {"transport": mac_lid.BUILT_IN, "uid": "BuiltInMicrophoneDevice", "source": mac_lid.INTERNAL}

    def test_only_a_shut_lid_with_the_built_in_microphone(self):
        self.assertTrue(mac_lid.blocked(True, self.built_in))
        self.assertTrue(mac_lid.blocked(True, {**self.built_in, "source": None}))
        self.assertTrue(mac_lid.blocked(True, {"transport": mac_lid.BUILT_IN, "uid": "x", "source": mac_lid.INTERNAL}))
        self.assertTrue(mac_lid.blocked(True, None))                       # shut, and no microphone at all

    def test_no_lid_an_open_one_or_another_microphone_change_nothing(self):
        self.assertFalse(mac_lid.blocked(False, self.built_in))
        self.assertFalse(mac_lid.blocked(None, self.built_in))             # a Mac without a lid
        self.assertFalse(mac_lid.blocked(None, None))
        usb = {"transport": mac_lid.fourcc("usb "), "uid": "AppleUSBAudioEngine", "source": None}
        self.assertFalse(mac_lid.blocked(True, usb))
        jack = {"transport": mac_lid.BUILT_IN, "uid": "BuiltInHeadphoneInputDevice", "source": None}
        self.assertFalse(mac_lid.blocked(True, jack))                      # a headset in the jack
        self.assertFalse(mac_lid.blocked(True, {**self.built_in, "source": mac_lid.fourcc("emic")}))


class InAMeeting(Case):
    def test_not_heard_after_twenty_seconds_and_gone_once_heard(self):
        out = self.run_app("""
begin()
seen = [feed(14.5), feed(0.5), feed(4.5), feed(0.5), feed(0.5, computer=0.1)]
says("それでは始めましょう")
seen.append(notice())
seen.append(feed(60))                    # quiet again: heard once is enough
print(json.dumps(seen))
""")
        self.assertEqual(out, [None, "no_voice", "no_voice", "computer_not_heard", "no_voice", None, None])

    def test_the_banner_goes_with_captions_and_nothing_playing_and_comes_back_when_something_does(self):
        out = self.run_app("""
def said(word): pipeline.sound_note(pipeline.meeting_id, word)
def across_the_table():
    detector = pipeline.vads.pop("sys", None)        # this stand-in cannot say how much of a time was sound
    says("それでは始めましょう", channel="mic")
    pipeline.vads["sys"] = detector
begin()
said("check: others=0")
seen = [feed(21)]                                   # nothing said yet: the computer is worth naming
across_the_table()
seen.append(feed(1))
said("check: others=1")                             # something plays now, and none of it arrives
seen.append(feed(1))
said("check: others=0")
seen.append(feed(1))
heard = pipeline.sys_heard                           # hidden is not heard
client.post("/api/meeting/end")
finish()
begin()                                             # what was playing last meeting says nothing about this one
across_the_table()
seen.append(feed(21))
print(json.dumps([seen, bool(heard)]))
""")
        self.assertEqual(out, [["computer_not_heard", None, "computer_not_heard", None, "computer_not_heard"], False])

    def test_a_meeting_is_never_ended_while_macos_is_asking(self):
        # Nothing at all arrives while neither question is answered: that is not the capture gone.
        out = self.run_app("""
import time
mid = begin()
def after_a_long_silence(*words):
    for word in words:
        pipeline.sound_note(mid, word)
    pipeline.capture_seen = time.monotonic() - 100
    pipeline._auto_end_check()
    return pipeline.state
seen = [after_a_long_silence("mic-missing", "computer-waiting")]
pipeline.capture_seen = time.monotonic() - 100                # answered just now: the sound has yet to come
pipeline.sound_note(mid, "computer-ok")
pipeline._auto_end_check()
seen.append(pipeline.state)
seen.append(after_a_long_silence("computer-waiting", "computer-denied"))     # nothing to be had, and said so
seen.append(after_a_long_silence("mic-ok"))                   # a microphone that then stops is the capture gone
print(json.dumps(seen))
""")
        self.assertEqual(out, ["recording", "recording", "recording", "idle"])

    def test_the_time_of_a_pause_does_not_count(self):
        out = self.run_app("""
begin()
feed(10)
client.post("/api/meeting/pause")
clock[0] += 300
client.post("/api/meeting/resume")
print(json.dumps([feed(4.5), feed(1), feed(4), feed(1)]))
""")
        self.assertEqual(out, [None, "no_voice", "no_voice", "computer_not_heard"])

    def test_voice_heard_but_no_words_and_a_microphone_that_is_silent(self):
        out = self.run_app("""
begin()
feed(16, computer=0.1)
a = notice()
pipeline._on_segment("sys", datetime.datetime.now(), chunk(0.1, 2))
b = feed(0.5, computer=0.1)
client.post("/api/meeting/end")
finish()
begin()
c = feed(16, computer=0.1, mic=0.0)
client.post("/api/meeting/mic", json={"on": False})
d = feed(0.5, computer=0.1, mic=0.0)
print(json.dumps([a, b, c, d]))
""")
        self.assertEqual(out, ["no_voice", "not_recognised", "mic_silent", "no_voice"])

    def test_what_the_capture_says_becomes_the_one_sentence_and_the_record(self):
        out = self.run_app("""
from app.events import bus
events, _ = bus.subscribe()
begin()
feed(30)
out = []
for word in ("computer-denied", "computer-ok", "computer-reconnecting", "check: check=tone probe=heard broken=1",
             "computer-still-silent", "computer-ok"):
    pipeline.sound_note(pipeline.meeting_id, word)
    out.append([word.split(":")[0], notice(), pipeline.sound_now["computer"], missing()])
told = []
while not events.empty():
    e = events.get()
    if e["type"] == "state" and "sound_notice" in e:
        told.append(e["sound_notice"])
print(json.dumps({"steps": out, "told": told, "log": [l for l in logged.getvalue().splitlines() if "check=" in l]}))
""")
        self.assertEqual(out["steps"], [
            ["computer-denied", "computer_denied", "denied", "computer"],
            ["computer-ok", "computer_not_heard", "", "computer"],
            ["computer-reconnecting", "computer_silent", "reconnecting", "computer"],
            ["check", "computer_silent", "reconnecting", "computer"],
            ["computer-still-silent", "computer_still_silent", "still_silent", "computer"],
            ["computer-ok", "computer_not_heard", "", "computer"]])
        self.assertIn("computer_still_silent", out["told"])
        self.assertEqual(len(out["log"]), 1)

    def test_reconnecting_alone_marks_nothing_as_missing(self):
        out = self.run_app("""
begin()
pipeline.sound_note(pipeline.meeting_id, "computer-reconnecting")
a = missing()
pipeline.sound_note(pipeline.meeting_id, "computer-ok")
pipeline.sound_note(pipeline.meeting_id, "computer-still-silent")
print(json.dumps([a, missing()]))
""")
        self.assertEqual(out, ["", "computer"])

    def test_the_lid_is_said_before_a_meeting_and_follows_in_it(self):
        out = self.run_app("""
shut = [True]
pipeline.lid_reader = lambda: shut[0]
def tick():
    clock[0] += 2
    pipeline._sound_tick()
    return notice()
out = [tick()]
config.update({"mic_enabled": False})
out.append(tick())
config.update({"mic_enabled": True})
begin()
out.append(notice())                                   # at once, not at the next look
pipeline.sound_note(pipeline.meeting_id, "mic-missing")
out.append(notice())                                   # not the permission: the lid
shut[0] = False
out.append(tick())
shut[0] = True
out.append(tick())
print(json.dumps(out))
""")
        self.assertEqual(out, ["lid_closed", None, "lid_closed", "lid_closed", "mic_missing", "lid_closed"])

    def test_a_pause_is_marked_beside_the_capture_pipe(self):
        out = self.run_app("""
import os
mark = os.environ["MC_AUDIO_FIFO"] + ".paused"
open(mark, "w").close()                                 # left by a run before this one
begin()
out = [os.path.exists(mark)]
for step in ("pause", "resume", "pause", "end"):
    client.post("/api/meeting/" + step)
    out.append(os.path.exists(mark))
print(json.dumps(out))
""", env=lambda data: {"MC_AUDIO_FIFO": str(data / "capture.fifo")})
        self.assertEqual(out, [False, True, False, True, False])

    def test_each_sentence_shown_is_noted_in_the_log(self):
        out = self.run_app("""
begin()
feed(16)
feed(5)
feed(0.5, computer=0.1)
print(json.dumps([line.split(" sound ")[1] for line in logged.getvalue().splitlines() if " sound notice=" in line]))
""")
        self.assertEqual([entry.split(" t=")[0] for entry in out],
                         ["notice=no_voice", "notice=computer_not_heard", "notice=no_voice"])
        self.assertEqual(out[0].split(" t=")[1], "15")

    def test_the_log_has_numbers_and_reasons_and_no_words(self):
        out = self.run_app("""
begin()
feed(11)
says("", drop="no_speech")
says("はい", seconds=1.5)
says("短い話", channel="mic", seconds=0.8)
says("長い話です本当に", seconds=3)
client.post("/api/meeting/mic", json={"on": False})
says("長い話です本当に", channel="mic")
client.post("/api/meeting/end")
print(json.dumps(logged.getvalue().splitlines()))
""")
        lines = [line for line in out if line.startswith("sound t=")]
        self.assertGreaterEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^sound t=5 computer frames=80000 peak=0\.0000 rms=0\.0000 zero=yes \| "
                                   r"microphone frames=\d+ peak=0\.0020 rms=0\.0020 zero=no$")
        dropped = [line for line in out if line.startswith("segment dropped")]
        self.assertEqual([line.split("reason=")[1].split()[0] for line in dropped], ["no_speech", "filler", "too_short", "microphone_off"])
        self.assertIn("segment dropped channel=computer dur=3.0 peak=0.100 reason=no_speech", dropped[0])
        for text in ("はい", "短い話", "長い話"):
            self.assertFalse([line for line in out if text in line], text)


if __name__ == "__main__":
    unittest.main()
