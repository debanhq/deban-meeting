"""The Mac app's question before quitting, without showing one."""
import json
import pathlib
import shutil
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
        status = {}

        class Status(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps(status).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Status)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as folder:
            check = pathlib.Path(folder) / "check"
            main = pathlib.Path(folder) / "main.swift"  # top-level code has to be in a file of this name
            shutil.copyfile(ROOT / "tests/mac/quit_check.swift", main)
            build = subprocess.run(["swiftc", str(ROOT / "native/mac/Quit.swift"), str(ROOT / "native/mac/Files.swift"),
                                    str(main), "-o", str(check)], capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr)

            def quit_app(choice, unfinished=0, archiving=(), state="idle"):
                status.update(unfinished=unfinished, archiving=list(archiving), state=state, ui_lang="en")
                run = subprocess.run([str(check), str(server.server_port), str(choice)],
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 0, run.stderr)
                return json.loads(run.stdout)

            # Speech still to be written down: how much, and three ways to answer.
            for choice, replied, said in ((0, True, "quit"), (1, True, "now"), (2, False, "")):
                out = quit_app(choice, unfinished=3, archiving=[1])
                self.assertIn("not written down yet: 3.", out["asked"][0])
                self.assertEqual(out["asked"][1:], ["Finish, Then Quit", "Quit Now", "Cancel"])
                self.assertEqual([out["replied"], out["said"]], [replied, said])
            # Only the summary left: nothing is lost by quitting.
            out = quit_app(0, archiving=[1], state="recording")
            self.assertEqual(out["asked"][1:], ["Quit", "Cancel"])
            self.assertIn("The meeting now in progress will also end.", out["asked"][0])
            self.assertEqual([out["replied"], out["said"]], [True, "quit"])
            self.assertEqual(quit_app(1, archiving=[1])["replied"], False)
            # Nothing left: not asked.
            self.assertEqual(quit_app(0), {"asked": [], "replied": True, "said": "quit"})


if __name__ == "__main__":
    unittest.main()
