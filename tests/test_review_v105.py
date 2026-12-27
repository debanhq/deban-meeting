"""Review of v105 @ 18171e0. Each V* states what should happen; a failure is a finding.
Run from the repository root:
    python -m unittest discover -s tests -p test_review_v105.py
native/mac/Orca.swift is compiled with a few lines that ask it. The window is a stand-in
that is never put on the screen; nothing is posted or sent to a running Deban."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

CHECK = r"""
import AppKit
import WebKit

final class Probe: NSWindow {
    var up = false, putAway = 0
    override var isVisible: Bool { up }
    override var isMiniaturized: Bool { false }
    override func makeKeyAndOrderFront(_ sender: Any?) { up = true }
    override func orderFrontRegardless() { up = true }
    override func orderOut(_ sender: Any?) { if up { putAway += 1 }; up = false }
}
_ = NSApplication.shared
NSApp.setActivationPolicy(.prohibited)

// First use is behind the person, who pressed "Later" on the optional microphone step:
// macOS was never asked, and the page shows the app, not the guide. Whether the page then
// says that first use is done is read from App.jsx and handed in.
let orca = Orca(arguments: ["Deban", "--orca"])
let showing = orca.showsWindow(screenAllowed: true, micAsked: false)
var appHidden = true, launched = false, left = 0
orca.policy = { _ in }
orca.leave = { left += 1 }
orca.tell = { _ in }
orca.hidden = { appHidden }
orca.unhide = { if launched { appHidden = false } }
let window = Probe(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: [.titled, .closable],
                   backing: .buffered, defer: true)
orca.attach(window, WKWebView(), showing: showing)
window.up = showing
launched = true
if CommandLine.arguments.contains("page-says-done") { orca.setupDone() }
RunLoop.main.run(until: Date().addingTimeInterval(Orca.looks.last! + 0.7))
let atStart = window.up && !appHidden
orca.obey(.show); orca.obey(.hide)       // the plugin's meeting card, answered
orca.obey(.recording); orca.obey(.idle)  // the meeting, and its end
RunLoop.main.run(until: Date().addingTimeInterval(0.7))
orca.obey(.gone)                         // the plugin has gone quiet, nothing is going on
let out: [String: Any] = ["showsAtStart": atStart, "onScreenAfter": window.up && !appHidden, "leaves": left > 0]
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and swiftc")
class FirstUseWindowTests(unittest.TestCase):
    def test_V1_a_finished_first_use_does_not_leave_the_window_up_for_good(self):
        with tempfile.TemporaryDirectory() as work:
            work = pathlib.Path(work)
            (work / "main.swift").write_text(CHECK)
            built = subprocess.run(["swiftc", str(ROOT / "native/mac/Orca.swift"), str(work / "main.swift"),
                                    "-o", str(work / "check")], capture_output=True, text=True, timeout=300)
            self.assertEqual(built.returncode, 0, built.stderr[-2000:])
            # As the page is: does it say so when it finds the guide already completed?
            said = ["page-says-done"] if "onboardingDone" in (ROOT / "ui/src/App.jsx").read_text() else []
            run = subprocess.run([str(work / "check"), *said], capture_output=True, text=True, timeout=60,
                                 env={**os.environ, "CFFIXED_USER_HOME": str(work), "HOME": str(work)})
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            out = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertEqual((out["onScreenAfter"], out["leaves"]), (False, True), out)


if __name__ == "__main__":
    unittest.main()
