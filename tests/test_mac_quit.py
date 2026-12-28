"""The Mac app's question before quitting, without showing one."""
import json
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacQuitTests(unittest.TestCase):
    def test_what_is_asked_and_what_the_service_is_told(self):
        status, answer = {}, {"code": 200}

        class Status(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps(status).encode()
                self.send_response(answer["code"])
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Status)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with socket.socket() as unused:  # nothing listens here once it is closed
            unused.bind(("127.0.0.1", 0))
            silent = unused.getsockname()[1]
        with tempfile.TemporaryDirectory() as folder:
            check = pathlib.Path(folder) / "check"
            main = pathlib.Path(folder) / "main.swift"  # top-level code has to be in a file of this name
            shutil.copyfile(ROOT / "tests/mac/quit_check.swift", main)
            build = subprocess.run(["swiftc", str(ROOT / "native/mac/Quit.swift"), str(ROOT / "native/mac/Files.swift"),
                                    str(main), "-o", str(check)], capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr)

            def quit_app(*choices, unfinished=0, archiving=(), state="idle", code=200, stays=False, port=None, held=0):
                status.clear()
                status.update(archiving=list(archiving), state=state, ui_lang="en", held=held)
                if unfinished is not None:
                    status["unfinished"] = unfinished
                answer["code"] = code
                run = subprocess.run([str(check), str(port or server.server_port), ",".join(map(str, choices)),
                                      "stays" if stays else "exits"], capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
                return json.loads(run.stdout)

            # Told to end from outside: whether that would lose something. Not known is "no".
            def holds(said, code=200, port=None):
                status.clear()
                status.update(said)
                answer["code"] = code
                run = subprocess.run([str(check), str(port or server.server_port), "", "memory"],
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
                return run.stdout.split()[-1]

            self.assertEqual([holds({"only_in_memory": True}), holds({"only_in_memory": False}), holds({}),
                              holds({"only_in_memory": True}, code=500), holds({}, port=silent)],
                             ["true", "false", "false", "false", "false"])

            three = ["Finish, Then Quit", "Quit Now", "Cancel"]
            # Speech still to be written down: how much, and three ways to answer.
            for choice, replied, said in ((0, True, ["quit"]), (1, True, ["now"]), (2, False, [])):
                out = quit_app(choice, unfinished=3, archiving=[1])
                self.assertIn("not written down yet: 3.", out["asked"][0][0])
                self.assertEqual(out["asked"][0][1:], three)
                self.assertEqual([out["replied"], out["said"]], [replied, said])
            # No proper answer is "not known", and it is asked: never taken for "nothing".
            out = quit_app(2, unfinished=None)
            self.assertIn("did not answer", out["asked"][0][0])
            self.assertEqual(out["asked"][0][1:], three)
            self.assertEqual([out["replied"], out["said"]], [False, []])
            # With no answer at all the language is the system's, whatever that is here.
            out = quit_app(2, code=500)
            self.assertEqual([len(out["asked"][0]), out["replied"], out["said"]], [4, False, []])
            # Only the summary left: nothing is lost by quitting.
            out = quit_app(0, archiving=[1], state="recording")
            self.assertEqual(out["asked"][0][1:], ["Quit", "Cancel"])
            self.assertIn("The meeting now in progress will also end.", out["asked"][0][0])
            self.assertNotIn("recording", out["asked"][0][0])
            self.assertEqual([out["replied"], out["said"]], [True, ["quit"]])
            self.assertEqual(quit_app(1, archiving=[1])["replied"], False)
            # A recording still only in memory: said before leaving, alone or with the rest.
            out = quit_app(1, held=1)
            self.assertIn("hasn\u2019t been written yet", out["asked"][0][0])
            self.assertEqual(out["asked"][0][1:], ["Quit", "Cancel"])
            self.assertEqual([out["replied"], out["said"]], [False, []])
            self.assertEqual(quit_app(0, held=1)["said"], ["quit"])
            for more in ({"unfinished": 3}, {"archiving": [1]}):
                self.assertIn("hasn\u2019t been written yet", quit_app(2, held=1, **more)["asked"][0][0])
            # Nothing left, or a service that has not started listening: not asked.
            for quiet in (quit_app(), quit_app(port=silent)):
                self.assertEqual(quiet, {"asked": [], "replied": True, "said": ["quit"]})

            # Waiting was chosen and nothing moves: asked again, and again, never left.
            out = quit_app(0, 0, 1, unfinished=2, stays=True)
            self.assertEqual([len(out["asked"]), out["said"], out["replied"]], [3, ["quit", "now"], True])
            self.assertIn("Nothing has been written", out["asked"][1][0])
            self.assertEqual(out["asked"][1][1:], ["Keep Waiting", "Quit Now"])
            out = quit_app(0, unfinished=2, stays=True)  # nobody there to answer
            self.assertEqual([len(out["asked"]), out["said"], out["replied"]], [2, ["quit"], None])
            # With nothing unwritten there is nothing to ask about.
            out = quit_app(unfinished=0, stays=True)
            self.assertEqual([out["asked"], out["replied"]], [[], True])


if __name__ == "__main__":
    unittest.main()
