"""What the second review, of 0ae81f4, found (N1-N3), kept as tests with what was
added in answering it. N4, a model agreed to on some earlier day, is left as it is."""
import unittest

from test_lifecycle import LeaveCase


class Recheck(LeaveCase):
    def test_N1_a_question_nobody_answers_is_put_again(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
first = sum(w.startswith("ask-") for w in told)
T.idle = 30                                   # at the computer, the window closed or not noticed
later(4 * 3600, step=30)
print(json.dumps([first, sum(w.startswith("ask-") for w in told), pipeline.state]))
""")
        first, later_on, state = out
        self.assertEqual((first, state), (1, "recording"))
        self.assertGreater(later_on, 1, "four more hours of recording and never asked again")

    def test_N2_the_window_saying_why_the_start_failed_is_not_put_away_by_pairing(self):
        out = self.run_life("""
config.update({"desktop_onboarded": True})
life.for_plugin = True
pipeline.ready, pipeline.boot_error = False, {"code": "backup_failed", "detail": "disk full"}
it.open(); life.heard(); life.tick()
shown = told[:]
told.clear(); pair(); later(30, heard=True)   # the plugin's first connection, allowed in that window
print(json.dumps([shown, told]))
""")
        self.assertEqual(out[0], ["show"])
        self.assertNotIn("hide", out[1], "told: %s" % out[1])

    def test_N3_a_meeting_the_person_begins_in_deban_makes_it_theirs(self):
        out = self.run_life("""
life.for_plugin = True                        # in the window Deban put up for first use
who = pair()
own_meeting(); later(20, heard=True)
window.post("/api/meeting/end"); time.sleep(.5); later(20, heard=True)
print(json.dumps([life.quittable(), ask(who, "POST", "/v1/quit", {})[0]]))
""")
        self.assertEqual(out, [False, 409])


    def test_it_is_put_again_no_sooner_than_half_an_hour_and_not_once_answered(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
T.idle = 30
told.clear(); later(1700, step=30); early = told[:]
later(120, step=30); again = told[:]
window.post("/api/connector/still-there"); told.clear()
later(3600, step=30)
print(json.dumps([early, again, [w for w in told if w.startswith("ask-")]]))
""")
        early, again, answered = out
        self.assertEqual((early, answered), ([], []))
        self.assertEqual([w.split("-")[0] for w in again], ["show", "ask"])

    def test_the_window_saying_why_goes_once_mended_and_comes_again_when_the_plugin_asks(self):
        out = self.run_life("""
config.update({"desktop_onboarded": True})
life.for_plugin = True
pipeline.ready, pipeline.boot_error = False, {"code": "backup_failed", "detail": "disk full"}
it.open(); life.heard(); life.tick(); told.clear()
later(30, heard=True); quiet_for_now = told[:]
it.asked_for(); later(2); asked = told[:]      # "try again" in the panel
told.clear(); pipeline.boot_error, pipeline.ready = None, True; later(2)
print(json.dumps([quiet_for_now, asked, told]))
""")
        self.assertEqual(out, [[], ["show"], ["hide", "setup-done"]])

    def test_only_a_meeting_begun_in_the_window_of_a_deban_the_plugin_started_is_told_as_theirs(self):
        out = self.run_life("""
pair(); life.tick(); told.clear()
window.post("/api/meeting/start", json={"consent": True})
started_by_the_person = told[:]
window.post("/api/meeting/end"); time.sleep(.3)
life.for_plugin = True; told.clear()
window.post("/api/meeting/start", json={"consent": True})
print(json.dumps([started_by_the_person, told, life.by_person]))
""")
        self.assertEqual(out, [[], ["theirs"], True])

    def test_a_meeting_the_plugin_started_does_not_make_it_the_persons(self):
        out = self.run_life("""
life.for_plugin = True
who, uuid = plugin_meeting()
print(json.dumps([life.by_person, life.quittable()]))
""")
        self.assertEqual(out, [False, True])


if __name__ == "__main__":
    unittest.main()
