"""What the plugin's page is told when something is wrong with a Deban that shows no
window: why it could not start, and what quitting it now would cost."""
import unittest

from test_connector import Case

SETUP = r"""
from app import upgrade_backup
def status(who):
    return ask(who, "GET", "/v1/status")[1]
"""


class PanelFaultTests(Case):
    def run_fault(self, code):
        return self.run_app(SETUP + code)

    def test_why_it_could_not_start_is_one_of_a_few_words(self):
        out = self.run_fault("""
who = pair(); seen = []
for boot in ({"code": "db_too_new"}, {"code": "db_error"}, {"code": "db_error", "damaged": True}, {"code": "generic"},
             {"code": "backup_failed", "reason": "space", "need": 12345}, {"code": "backup_failed", "reason": "copy", "need": 0}):
    pipeline.boot_error = {**boot, "detail": "Traceback: /Users/someone/secret"}
    said = status(who)
    seen.append([said["start_failed"], said["problem"], said.get("need_bytes")])
    assert "secret" not in json.dumps(said)
pipeline.boot_error = None
print(json.dumps([seen, "problem" in status(who)]))
""")
        self.assertEqual(out, [[[True, "data_too_new", None], [True, "data_error", None], [True, "data_damaged", None],
                                [True, "unknown", None], [True, "backup_space", 12345], [True, "backup_failed", None]], False])

    def test_what_quitting_would_cost_is_said_only_of_a_deban_the_plugin_may_quit(self):
        out = self.run_fault("""
who = pair()
def holding():
    return status(who).get("holding", "absent")
opened = holding()                                  # not started for the plugin
it.lifecycle.for_plugin = True
idle = holding()
start(who)
recording = holding()
pipeline.end_meeting(); time.sleep(0.5)
pipeline.archiving_ids.add(999); finishing = holding(); pipeline.archiving_ids.discard(999)
pipeline.halted[999] = {"ended": True, "snap": [1], "ctx": {}, "path": None}
waiting = holding()
it.lifecycle.person_opened()
print(json.dumps([opened, idle, recording, finishing, waiting, holding()]))
""")
        self.assertEqual(out, ["absent", None, "recording", "finishing", "unsaved", "absent"])


if __name__ == "__main__":
    unittest.main()
