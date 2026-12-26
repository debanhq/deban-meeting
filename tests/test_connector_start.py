"""main.py as the desktop app starts it: when the port for connected apps is open."""
import json
import os
import pathlib
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

from test_data_layer import ROOT, service_python

# main.py itself, with the speech models left alone and the connector on a free port.
START = """
import sys
from app.pipeline import pipeline
from app import connector as door
pipeline.boot = lambda: None
door.connector.port = int(sys.argv[1])
door.PAIR_DIR = sys.argv[2]
import main
main.main()
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def listening(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def wait_for(check, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


@unittest.skipIf(sys.platform == "win32", "connected apps are for the Mac app")
class StartTests(unittest.TestCase):
    def start(self, data, **env):
        self.port, self.door = free_port(), free_port()
        self.pairs = pathlib.Path(data) / "one-time"
        self.pairs.mkdir(mode=0o700, exist_ok=True)
        python, environment = service_python({
            **os.environ, "MC_DATA_DIR": str(data), "MC_PORT": str(self.port), "MC_PARENT_PIPE": "1",
            "MC_OPEN_CODE_STDIN": "1", "HF_HUB_OFFLINE": "1", **env})
        environment.pop("MC_SHELL_WINDOW", None)  # this test is not the app that listens
        if "MC_ORCA" not in env:
            environment.pop("MC_ORCA", None)
        process = subprocess.Popen([python, "-c", START, str(self.door), str(self.pairs)], cwd=ROOT, env=environment,
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop, process)
        for _ in range(3):
            process.stdin.write(secrets.token_hex(32).encode() + b"\n")
        process.stdin.flush()
        return process

    def stop(self, process):
        if process.poll() is not None:
            process.stdin.close()
        else:
            process.stdin.close()  # the app is gone: the service saves and ends
            try:
                process.wait(30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def answering(self):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=1) as r:
                return r.status == 204
        except OSError:
            return False

    def say(self, process, word):
        process.stdin.write(word + b"\n")
        process.stdin.flush()

    def one_time_file(self):
        with os.fdopen(os.open(self.pairs / secrets.token_hex(16), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))

    def test_shut_on_an_ordinary_start_until_the_app_says_the_plugin_asked_and_left_its_file(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(pathlib.Path(data))
            self.assertTrue(wait_for(self.answering))
            self.say(process, b"orca")          # anything can make the app say this
            time.sleep(0.5)
            self.assertFalse(listening(self.door))
            self.assertIsNone(process.poll())
            self.assertFalse((pathlib.Path(data) / "connector").exists())
            self.one_time_file()
            self.say(process, b"orca")
            self.assertTrue(wait_for(lambda: listening(self.door), 10))
            self.assertIsNone(process.poll())

    def test_the_word_said_while_still_starting_is_kept(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(pathlib.Path(data))
            self.one_time_file()
            self.say(process, b"orca")
            self.assertTrue(wait_for(lambda: listening(self.door), 60))
            self.assertIsNone(process.poll())

    def test_the_word_to_quit_still_quits_after_the_other_word(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(pathlib.Path(data))
            self.assertTrue(wait_for(self.answering))
            self.say(process, b"orca\norca\nquit")
            self.assertEqual(process.wait(30), 0)

    def test_open_when_started_for_the_plugin(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(pathlib.Path(data), MC_ORCA="1")
            self.assertTrue(wait_for(self.answering))
            self.assertTrue(wait_for(lambda: listening(self.door), 10))
            self.assertIsNone(process.poll())

    def test_open_for_an_app_connected_earlier(self):
        with tempfile.TemporaryDirectory() as data:
            folder = pathlib.Path(data) / "connector"
            folder.mkdir(mode=0o700)
            (folder / "connections.json").write_text(json.dumps(
                {"connection": {"id": "0" * 32, "key": "1" * 64, "created_at": 1}, "meetings": {}}), encoding="utf-8")
            self.start(pathlib.Path(data))
            self.assertTrue(wait_for(self.answering))
            self.assertTrue(wait_for(lambda: listening(self.door), 10))


if __name__ == "__main__":
    unittest.main()
