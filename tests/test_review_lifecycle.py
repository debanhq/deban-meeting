"""What the review of 4798ef3..0027e91 found (L1-L5), and its check (C1), kept
as tests; with what was added in answering it."""
import pathlib
import plistlib
import unittest

from test_lifecycle import FAKE_MODELS, LeaveCase

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Findings(LeaveCase):
    def test_L1_a_build_of_this_branch_is_new_enough_for_the_plugin(self):
        info = plistlib.loads((ROOT / "native/mac/Info.plist").read_bytes())
        version = tuple(int(x) for x in info["CFBundleShortVersionString"].split("."))
        self.assertGreaterEqual(version, (1, 0, 5), "the plugin answers 'too old' and connects to nothing")

    def test_L2_speaker_recognition_agreed_to_in_the_window_is_fetched(self):
        out = self.run_life(FAKE_MODELS + """
got = []
pipeline.speakers.load_model = lambda: got.append("speaker")
models.needs_fetch = lambda repo: repo == models.ECAPA      # the recognition model is there already
pipeline.asr.engine = object()
pipeline.downloads_held = True                              # started for the plugin, never opened
window.post("/api/consent", json={"voiceprint": True})      # yes, on the card before the meeting
time.sleep(.3); quiet()
print(json.dumps([consent.voiceprint_allowed(), got]))
""")
        self.assertEqual(out, [True, ["speaker"]])

    def test_L3_quit_waits_for_the_summary_to_be_translated(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); told.clear()
gate = threading.Event()
meeting_pipeline.explain.native_language = lambda: "zh"
type(pipeline.llm).available = property(lambda self: True)
pipeline._translate_summary = lambda mid: gate.wait(30)
pipeline._translate_summary_later(1)                        # as _archive does last of all
ask(who, "POST", "/v1/quit", {})
later(20, heard=True)
alive = any(t.name == "summary-translate" for t in threading.enumerate())
print(json.dumps([alive, leaving()]))
gate.set()
""")
        self.assertEqual(out, [True, []])

    def test_L4_quit_waits_for_a_summary_still_to_be_made_up(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); told.clear()
gate = threading.Event()
pipeline._ai_check = threading.Thread(target=gate.wait, args=(30,), daemon=True); pipeline._ai_check.start()
threading.Thread(target=pipeline._recover_orphans, args=([1],), daemon=True).start()   # as _boot does
ask(who, "POST", "/v1/quit", {})
later(20, heard=True)
print(json.dumps(leaving()))
gate.set()
""")
        self.assertEqual(out, [])

    def test_L5_a_clock_set_back_is_not_the_plugin_gone(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); life.tick(); told.clear()
it.opened_at = time.time() + 3600          # what an hour's step back after the port opened amounts to
codes = []
for _ in range(10):
    later(30); codes.append(ask(who, "GET", "/v1/status")[0])     # the plugin is there and asking
print(json.dumps([sorted(set(codes)), sorted(set(leaving()))]))
""")
        self.assertEqual(out, [[200], []])


class Checks(LeaveCase):
    def test_C1_an_unattended_end_leaves_the_recording_on_disk(self):
        out = self.run_life("""
config.load()["record_audio"] = True
who, uuid = plugin_meeting()
T.idle = 100000
mid = pipeline.meeting_id
for channel in ("sys", "mic"):
    for _ in range(20):
        pipeline.receive_native_audio(mid, channel, np.full(1600, 0.1, dtype=np.float32))
later(3 * 3600 + 2, step=30); later(610)
view = settled(who, uuid)
rows = db.query("SELECT path, duration FROM audio_segments WHERE meeting_id=?", (mid,))
print(json.dumps([view["state"], view["recording_failed"], len(rows), [pathlib.Path(r["path"]).is_file() for r in rows]]))
""")
        self.assertEqual(out, ["final", False, 1, [True]])


class Answers(LeaveCase):
    def test_every_place_says_the_same_version(self):
        import json as _json
        import app
        info = plistlib.loads((ROOT / "native/mac/Info.plist").read_bytes())
        windows = _json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())
        self.assertEqual({info["CFBundleShortVersionString"], app.APP_VERSION, windows["version"]}, {"1.0.7"})

    def test_without_an_ai_service_nothing_is_left_marked_as_being_summed_up(self):
        out = self.run_life("""
type(pipeline.llm).available = property(lambda self: False)
pipeline._recover_orphans([1, 2])
print(json.dumps(sorted(pipeline.archiving_ids)))
""")
        self.assertEqual(out, [])

    def test_a_clock_set_back_with_a_full_table_of_seen_requests_does_not_shut_the_plugin_out(self):
        out = self.run_life("""
who = pair()
for n in range(door.MAX_NONCES):
    it.nonces["%032x" % n] = time.time() + 3600      # seen before an hour's step back
print(json.dumps(ask(who, "GET", "/v1/status")[0]))
""")
        self.assertEqual(out, 200)


if __name__ == "__main__":
    unittest.main()
