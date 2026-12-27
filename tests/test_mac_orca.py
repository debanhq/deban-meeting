"""When the Mac app keeps its window out of the way, and that a start without the
plugin's flag is as it always was. Compiles native/mac/Orca.swift with a few
lines that ask it; nothing is shown and nothing is sent to a running Deban."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

CHECK = """
import Foundation

var rows: [[Bool]] = []
for arguments in [["Deban"], ["Deban", "--orca"], ["Deban", "--orca", "--show"], ["Deban", "--show"]] {
    let orca = Orca(arguments: arguments)
    for screen in [true, false] {
        for mic in [true, false] {
            rows.append([orca.background, orca.showsWindow(screenAllowed: screen, micAsked: mic)])
        }
    }
}
var activated = 0
Orca.handOver(arguments: ["Deban"]) { activated += 1 }
var plain: [String: String] = ["MC_ORCA": "1", "KEPT": "x"]
let service = Process()
Orca(arguments: ["Deban"]).prepare(service: service, environment: &plain)
var plugin: [String: String] = [:]
Orca(arguments: ["Deban", "--orca"]).prepare(service: Process(), environment: &plugin)

// The service's output: the two words, among whatever else it writes.
let reader = Orca(arguments: ["Deban"])
var wanted: [[String]] = []
for chunk in ["log line\\n\\n@deban sh", "ow\\npartial", "\\n@deban hide\\n", "x @deban show\\n@deban shown\\n",
              "@deban recording\\n@deban idle\\n@deban keep\\n"] {
    wanted.append(reader.words(in: Data(chunk.utf8)).map { $0.rawValue })
}

// Said by anything, as often as it likes: the service hears it once, then once more.
let other = Orca(arguments: ["Deban"])
var heard = 0
other.openForPlugin()                  // before the service runs: kept
other.tell = { word in if word == "orca" { heard += 1 } }
for _ in 0..<200 { other.openForPlugin() }
let atOnce = heard
RunLoop.main.run(until: Date().addingTimeInterval(Orca.every + 1))
let later = heard
RunLoop.main.run(until: Date().addingTimeInterval(Orca.every + 1))

// The Dock icon, and whether there is anything to stay for once the service is gone.
var dock: [Any] = []
func look(_ arguments: [String], _ steps: (Orca) -> Void) {
    let orca = Orca(arguments: arguments)
    var said: [String] = []
    orca.policy = { said.append($0 == .regular ? "in" : "out") }
    steps(orca)
    dock.append([said, orca.nothingToStayFor] as [Any])
}
look(["Deban"]) { _ in }                                                          // started by the person
look(["Deban", "--orca"]) { _ in }                                                // quietly, nothing yet
look(["Deban", "--orca"]) { $0.indicate(true) }                                   // a meeting records
look(["Deban", "--orca"]) { $0.indicate(true); $0.indicate(true); $0.indicate(false) }
look(["Deban", "--orca"]) { $0.indicate(true); $0.opened(); $0.indicate(false) }  // icon clicked to see it
look(["Deban", "--orca"]) { $0.opened(); $0.indicate(true); $0.indicate(false) }  // opened by the person
look(["Deban"]) { $0.indicate(true); $0.indicate(false) }
look(["Deban", "--orca"]) { $0.hasWindow = { true }; $0.indicate(true); $0.indicate(false) }  // a window up or minimized
look(["Deban", "--orca"]) { $0.broughtForward = true; $0.indicate(true) }                    // a card has it in front
look(["Deban", "--orca"]) { $0.broughtForward = true; $0.indicate(true); $0.obey(.keep) }    // answered, window left
let out: [String: Any] = ["dock": dock, "rows": rows, "activated": activated, "plain": plain, "plugin": plugin,
                          "output": service.standardOutput is Pipe, "wanted": wanted, "heard": [atOnce, later, heard],
                          "relaunch": [Orca(arguments: ["Deban"]).relaunchArguments, Orca(arguments: ["Deban", "--orca"]).relaunchArguments]]
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacOrcaTests(unittest.TestCase):
    def test_window_environment_and_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            (work / "main.swift").write_text(CHECK, encoding="utf-8")
            build = subprocess.run(["swiftc", str(ROOT / "native/mac/Orca.swift"), str(work / "main.swift"), "-o",
                                    str(work / "check")], capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr[-3000:])
            run = subprocess.run([str(work / "check")], capture_output=True, text=True, timeout=120,
                                 env={**os.environ, "CFFIXED_USER_HOME": str(work), "HOME": str(work)})
            self.assertEqual(run.returncode, 0, run.stdout[-2000:] + run.stderr[-2000:])
            out = json.loads(run.stdout.strip().splitlines()[-1])
        ordinary = [[False, True]] * 4
        self.assertEqual(out["rows"][:4], ordinary)                      # no flag: the window, always
        self.assertEqual(out["rows"][12:], ordinary)                     # --show alone changes nothing
        self.assertEqual(out["rows"][4:8], [[True, False], [True, True], [True, True], [True, True]])
        self.assertEqual(out["rows"][8:12], [[True, True]] * 4)          # restarted while setting up
        self.assertEqual(out["activated"], 1)
        self.assertEqual(out["plain"], {"MC_SHELL_WINDOW": "1", "KEPT": "x"})
        self.assertEqual(out["plugin"], {"MC_SHELL_WINDOW": "1", "MC_ORCA": "1"})
        self.assertTrue(out["output"])
        self.assertEqual(out["wanted"], [[], ["show"], ["hide"], [], ["recording", "idle", "keep"]])
        self.assertEqual(out["heard"], [1, 2, 2])
        self.assertEqual(out["dock"], [
            [[], False], [[], True], [["in"], True], [["in", "out"], True],
            [["in", "in"], False],                # clicked to see a meeting: the person's from then on, and not left
            [["in", "in"], False],                # opening it does, and then it stays in the Dock
            [[], False],
            [["in"], False],                      # the meeting over, the window still there: stays in the Dock
            [[], True],                           # no change of kind while a card has the app in front
            [["in"], True],
        ])
        self.assertNotIn("SIGUSR", (ROOT / "native/mac/Orca.swift").read_text(encoding="utf-8"))
        self.assertEqual(out["relaunch"], [[], ["--args", "--orca", "--show"]])


if __name__ == "__main__":
    unittest.main()
