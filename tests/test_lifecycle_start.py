"""main.py as the Mac app starts it for the plugin: the speech model is held, the
word "person" is taken (not read as the word to quit), and with no plugin the app
is told it may leave."""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

from test_connector_start import free_port, wait_for
from test_data_layer import ROOT, service_python

# main.py itself; the boot only notes what it was given, and the waits are short.
START = """
import pathlib, sys
note = pathlib.Path(sys.argv[3])
def say(line):
    with note.open("a") as f:
        f.write(line + "\\n")
from app.pipeline import pipeline
from app import connector as door, lifecycle
def boot():
    say("held=%s" % pipeline.downloads_held)
    pipeline.ready = True
pipeline.boot = boot
release = pipeline.release_downloads
def released():
    say("released")
    release()
pipeline.release_downloads = released
pipeline.prepare_models = lambda: None
lifecycle.TICK_SECONDS = 0.1
lifecycle.Lifecycle.quit_after = 1
door.connector.port = int(sys.argv[1])
door.PAIR_DIR = sys.argv[2]
import main
main.main()
"""


@unittest.skipIf(sys.platform == "win32", "connected apps are for the Mac app")
class LifecycleStartTests(unittest.TestCase):
    def start(self, data, **env):
        data = pathlib.Path(data)
        self.note, self.out = data / "note.txt", data / "out.txt"
        python, environment = service_python({
            **os.environ, "MC_DATA_DIR": str(data), "MC_PORT": str(free_port()), "MC_PARENT_PIPE": "1",
            "MC_OPEN_CODE_STDIN": "1", "MC_SHELL_WINDOW": "1", "HF_HUB_OFFLINE": "1", **env})
        if "MC_ORCA" not in env:
            environment.pop("MC_ORCA", None)
        handle = self.out.open("wb")
        self.addCleanup(handle.close)
        process = subprocess.Popen([python, "-c", START, str(free_port()), str(data / "one-time"), str(self.note)],
                                   cwd=ROOT, env=environment, stdin=subprocess.PIPE, stdout=handle,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop, process)
        process.stdin.write(("0" * 64 + "\n").encode() * 3)
        process.stdin.flush()
        return process

    def stop(self, process):
        process.stdin.close()
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def noted(self):
        return self.note.read_text().split() if self.note.exists() else []

    def told(self):
        return self.out.read_bytes().count(b"@deban gone")

    def test_started_for_the_plugin_the_model_waits_and_it_says_when_it_may_leave(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(data, MC_ORCA="1")
            self.assertTrue(wait_for(lambda: self.told()))
            self.assertEqual(self.noted(), ["held=True"])
            self.assertIsNone(process.poll())     # it asks the app; the app decides

    def test_an_ordinary_start_is_as_it_was(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(data)
            self.assertTrue(wait_for(self.noted))
            time.sleep(2)
            self.assertEqual(self.noted(), ["held=False"])
            self.assertEqual(self.told(), 0)
            self.assertFalse((pathlib.Path(data) / "connector").exists())

    def test_the_word_that_the_person_opened_it(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(data, MC_ORCA="1")
            self.assertTrue(wait_for(self.noted))
            process.stdin.write(b"person\n")
            process.stdin.flush()
            self.assertTrue(wait_for(lambda: "released" in self.noted(), 20))
            time.sleep(0.5)
            said = self.told()
            time.sleep(2)
            self.assertEqual(self.told(), said)   # nothing about leaving from then on
            self.assertIsNone(process.poll())     # and the word did not end the service

    def test_the_word_said_while_still_starting_is_kept(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(data, MC_ORCA="1")
            process.stdin.write(b"person\n")
            process.stdin.flush()
            self.assertTrue(wait_for(lambda: "released" in self.noted() or "held=False" in self.noted()))
            time.sleep(1.5)
            self.assertEqual(self.told(), 0)
            self.assertIsNone(process.poll())


if __name__ == "__main__":
    unittest.main()
