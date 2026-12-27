"""Review of v105 @ 701d442 (the window put away by itself). Each W* states what should happen;
a failure is a finding. Run from the repository root:
    python -m unittest discover -s tests -p test_review_v105_window.py
Nothing is shown: the words to the Mac app are noted instead of sent (see test_lifecycle.py)."""
import unittest

from test_lifecycle import LeaveCase

WORDS = '[w for w in told if w in ("show", "putaway")]'


class PutAwayTests(LeaveCase):
    def test_W1_a_recording_that_could_not_be_written_is_not_put_out_of_sight(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-lost")      # the window comes
told.clear()
def full(*a, **k): raise OSError(28, "No space left on device")
pipeline.recorder.save_segment = full
window.post("/api/meeting/end"); settled(who, uuid); later(10)
print(json.dumps([bool(pipeline.unsaved_recording), """ + WORDS + """]))
""")
        self.assertEqual(out[0], True)                 # there is a warning on the page
        self.assertNotEqual(out[1][-1:], ["putaway"], out)

    def test_W2_a_meeting_cut_off_by_itself_keeps_the_window_that_came_for_it(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-lost")
told.clear()
pipeline.end_meeting(expected_mid=pipeline.meeting_id, cut_off="interrupted")   # as _auto_end_loop does
settled(who, uuid); later(10)
print(json.dumps(""" + WORDS + """))
""")
        self.assertNotIn("putaway", out)

    def test_not_before_everything_about_the_meeting_has_been_seen_to(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-lost"); told.clear()
gate = threading.Event()
write = pipeline.recorder.save_segment
def slowly(*a, **k):
    gate.wait(30); return write(*a, **k)
pipeline.recorder.save_segment = slowly
window.post("/api/meeting/end"); later(20); writing = """ + WORDS + """
gate.set(); settled(who, uuid); later(4)
print(json.dumps([writing, """ + WORDS + """]))
""")
        self.assertEqual(out, [[], ["putaway"]])

    def test_something_to_tell_after_it_had_gone_brings_it_back(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-lost"); pipeline.sound_note(pipeline.meeting_id, "computer-ok")
gone = """ + WORDS + """; told.clear()
pipeline.end_meeting(expected_mid=pipeline.meeting_id, cut_off="interrupted")     # stopped by itself, later
settled(who, uuid); later(10); cut = """ + WORDS + """; told.clear()
uuid = start(who); told.clear()                                                    # a quiet meeting, no window
def full(*a, **k): raise OSError(28, "No space left on device")
pipeline.recorder.save_segment = full
window.post("/api/meeting/end"); settled(who, uuid); later(10); unsaved = """ + WORDS + """; told.clear()
uuid = start(who); told.clear()
pipeline.end_meeting(expected_mid=pipeline.meeting_id, cut_off="interrupted")      # never called for: left alone
settled(who, uuid); later(10)
print(json.dumps([gone, cut, unsaved, """ + WORDS + """]))
""")
        self.assertEqual(out[:2], [["show", "putaway"], ["show"]], out)
        self.assertEqual(out[2], ["show"], out)


if __name__ == "__main__":
    unittest.main()
