"""A recording, or lines, only in memory: ending the program loses them. It says so
to whoever would end it, and where the app is gone with no word said, the service
stays until they are written.

The room left is stood in for. No disk is filled.
"""
import unittest

from test_copy_gap import GAP
from test_partial_audio import Case


class HeldQuitTests(Case):
    def test_what_is_only_in_memory_is_told_from_what_is_on_disk(self):
        out = self.run_app(GAP + r"""
seen = []
mid = begin(); hear(mid, 3.0)
seen.append(pipeline.only_in_memory())                      # recording, with its running copy
copy_stops()
seen.append(pipeline.only_in_memory())                      # no copy any more: the sound is here alone
left[0] = NONE; look(); refuse_writes()
seen.append(pipeline.only_in_memory())                      # held, the meeting still going
end()
seen.append([pipeline.only_in_memory(), pipeline.recording_held(mid)])
print(json.dumps(seen))
""")
        self.assertEqual(out, [False, True, True, [True, True]])

    def test_the_service_stays_while_a_recording_cannot_be_written_and_writes_it_when_it_can(self):
        out = self.run_app(GAP + r"""
import threading, wave
partial_audio.low_on_space = lambda: True
mid = begin(); hear(mid, 8.0); say(mid, "一つ目")
left[0] = NONE; look()
whole = wave.Wave_write.writeframes
refuse_writes(); end()
pipeline.unattended = True                                  # the pipe closed with no word said
pipeline.shutdown()
pipeline.KEEP_SECONDS = 0.05
kept = threading.Thread(target=pipeline.keep_until_written, daemon=True)
kept.start(); kept.join(1.0)
while_full = [kept.is_alive(), pipeline.recording_held(mid)]
wave.Wave_write.writeframes = whole
left[0] = 10 ** 12; partial_audio.low_on_space = lambda: False
kept.join(30)
rows = db.query_one("SELECT COUNT(*) c FROM audio_segments WHERE meeting_id=?", (mid,))["c"]
print(json.dumps([while_full, kept.is_alive(), pipeline.only_in_memory(), rows]))
""")
        self.assertEqual(out, [[True, True], False, False, 1])

    def test_a_recording_still_held_when_the_time_is_up_is_let_go_and_only_its_length_noted(self):
        out = self.run_app(GAP + r"""
import io, logging
said = io.StringIO()
logging.getLogger().addHandler(logging.StreamHandler(said))
partial_audio.low_on_space = lambda: True
mid = begin(); hear(mid, 8.0); say(mid, "一つ目")
left[0] = NONE; look()
refuse_writes(); end()
pipeline.app_vanished()
pipeline.shutdown()
pipeline.KEEP_FOR_SEC = 1.0
pipeline.keep_until_written()                               # returns, though nothing changed
lost = [line for line in said.getvalue().splitlines() if "with the time up" in line]
print(json.dumps([pipeline.only_in_memory(), lost, "一つ目" in said.getvalue()]))
""")
        held, lost, words = out
        self.assertTrue(held)
        self.assertEqual(len(lost), 1, lost)
        self.assertRegex(lost[0], r"recording of [1-9]\d* s, 0 lines of text")
        self.assertFalse(words)

    def test_with_nothing_only_in_memory_it_does_not_stay(self):
        out = self.run_app(GAP + r"""
mid = begin(); hear(mid, 3.0); say(mid, "一つ目"); end()
pipeline.unattended = True
pipeline.shutdown()
pipeline.keep_until_written()                               # returns at once
print(json.dumps(pipeline.only_in_memory()))
""")
        self.assertEqual(out, False)


if __name__ == "__main__":
    unittest.main()
