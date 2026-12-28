"""A whole meeting with no sound from the computer, face to face: the start check is asked
again and again, once it cannot tell, once it does not hear, then it hears again. What the
capture really says and notes, in its order, is what the service is given: the person's
lines are the person's again, and do not stay unsure to the end."""
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

from swift_check import run_check
from test_mac_sound_faults import build
from test_unsure_speaker import PRELUDE
from test_sound_state import Case

MEETING = r"""
var t = Trial { $0.systemLevel = 0 }
func mark(_ name: String) { t.lock.lock(); t.events.append("line:" + name); t.lock.unlock() }
func probe(_ answer: ProbeResult) { t.computer.lock.lock(); t.computer.probeAnswer = answer; t.computer.lock.unlock() }
_ = t.after(1.5); mark("start")
probe(.unavailable); _ = t.after(2.0); mark("cannot-tell")
probe(.heard); _ = t.after(2.0); mark("heard-again")
probe(.silent); _ = t.after(2.0); mark("not-heard")
probe(.heard); _ = t.after(2.5); mark("recovered")
_ = t.end()
t.lock.lock()
print(String(data: try! JSONSerialization.data(withJSONObject: t.events), encoding: .utf8)!)
t.lock.unlock()
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class SequenceTests(Case):
    def test_after_the_computer_is_heard_again_the_person_is_the_person_again(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            build(work, MEETING)
            code, output, errors = run_check(work / "check", timeout=120)
            self.assertEqual(code, 0, output[-2000:] + errors[-2000:])
        events = json.loads(output.strip().splitlines()[-1])
        for word in ("computer-unsure", "computer-denied"):
            self.assertIn(word, events)                              # the sequence is the one meant
        out = self.run_app(PRELUDE + "events = json.loads(%r)" % json.dumps(events) + r"""
begin()
spoken = {"start": "最初の予算の話をします", "cannot-tell": "会場の予約は私が取ります", "heard-again": "資料は金曜日に送ります",
          "not-heard": "写真は木曜日に撮ります", "recovered": "議事録は明日書きます"}
for event in events:
    if event.startswith("line:"):
        mine(spoken[event[5:]])
    else:
        capture("check: " + event[5:] if event.startswith("note:") else event)
    time.sleep(0.02)
names = {text: name for name, text in spoken.items()}
print(json.dumps([[names[text], unsure] for text, speaker, unsure in rows()]))
""")
        self.assertEqual(out, [["start", 0], ["cannot-tell", 0], ["heard-again", 0], ["not-heard", 1], ["recovered", 0]],
                         [event for event in events if "confirmed=" in event or not event.startswith("note:")])


if __name__ == "__main__":
    unittest.main()
