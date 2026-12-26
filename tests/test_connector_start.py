"""main.py as the desktop app starts it: when the port for connected apps is open."""
import json
import os
import pathlib
import secrets
import signal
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
from app.connector import connector
pipeline.boot = lambda: None
connector.port = int(sys.argv[1])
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


@unittest.skipUnless(hasattr(signal, "SIGUSR1"), "the Mac app signals the service")
class StartTests(unittest.TestCase):
    def start(self, data, ignore_early=False, **env):
        self.port, self.door = free_port(), free_port()
        python, environment = service_python({
            **os.environ, "MC_DATA_DIR": str(data), "MC_PORT": str(self.port), "MC_PARENT_PIPE": "1",
            "MC_OPEN_CODE_STDIN": "1", "HF_HUB_OFFLINE": "1", **env})
        environment.pop("MC_CONNECTOR_SIGNAL", None)  # this test is not the app that listens
        if "MC_ORCA" not in env:
            environment.pop("MC_ORCA", None)
        process = subprocess.Popen([python, "-c", START, str(self.door)], cwd=ROOT, env=environment,
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   # As the app does: what it starts inherits "ignore" for the signal.
                                   preexec_fn=(lambda: signal.signal(signal.SIGUSR1, signal.SIG_IGN)) if ignore_early else None)
        self.addCleanup(self.stop, process)
        for _ in range(3):
            process.stdin.write(secrets.token_hex(32).encode() + b"\n")
        process.stdin.flush()
        return process

    def stop(self, process):
        if process.poll() is None:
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

    def test_shut_on_an_ordinary_start_until_the_app_says_the_plugin_asked(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(pathlib.Path(data))
            self.assertTrue(wait_for(self.answering))
            time.sleep(0.5)
            self.assertFalse(listening(self.door))
            self.assertFalse((pathlib.Path(data) / "connector").exists())
            process.send_signal(signal.SIGUSR1)
            self.assertTrue(wait_for(lambda: listening(self.door), 10))
            self.assertIsNone(process.poll())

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
                {"connections": {"0" * 32: {"key": "1" * 64, "created_at": 1}}, "meetings": {}}), encoding="utf-8")
            self.start(pathlib.Path(data))
            self.assertTrue(wait_for(self.answering))
            self.assertTrue(wait_for(lambda: listening(self.door), 10))

    def test_a_signal_while_still_starting_does_not_end_it(self):
        with tempfile.TemporaryDirectory() as data:
            process = self.start(pathlib.Path(data), ignore_early=True)
            process.send_signal(signal.SIGUSR1)
            self.assertTrue(wait_for(self.answering))
            self.assertIsNone(process.poll())


if __name__ == "__main__":
    unittest.main()
