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
Orca(arguments: ["Deban"]).prepare(environment: &plain)
var plugin: [String: String] = [:]
Orca(arguments: ["Deban", "--orca"]).prepare(environment: &plugin)
let out: [String: Any] = ["rows": rows, "activated": activated, "plain": plain, "plugin": plugin,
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
        self.assertEqual(out["plain"], {"MC_CONNECTOR_SIGNAL": "1", "KEPT": "x"})
        self.assertEqual(out["plugin"], {"MC_CONNECTOR_SIGNAL": "1", "MC_ORCA": "1"})
        self.assertEqual(out["relaunch"], [[], ["--args", "--orca", "--show"]])


if __name__ == "__main__":
    unittest.main()
