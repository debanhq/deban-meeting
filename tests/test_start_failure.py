"""Deban could not start, in the copy that shows no window: the real service, started
as the app starts it for the plugin, over data it cannot open. The plugin's page must
still be told why, the menu bar must be told, and no window may be asked for.

The data and the folder for the pairing file are temporary ones, and the port is a
free one: nothing of an installed Deban is opened."""
import hashlib
import hmac
import http.client
import json
import os
import pathlib
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from test_connector_start import free_port, listening, wait_for
from test_data_layer import ROOT, service_python

sys.path.insert(0, str(ROOT))
from app.instance import InstanceLock  # noqa: E402

START = """
import sys
from app import connector as door, shell
if len(sys.argv) > 3:
    shell.PATIENCE_SEC = float(sys.argv[3])
door.connector.port = int(sys.argv[1])
door.PAIR_DIR = sys.argv[2]
door.own_copy = lambda: True            # the copy the plugin downloaded
import main
main.main()
"""


def mac(secret, *parts):
    return hmac.new(secret, "\n".join(parts).encode(), hashlib.sha256).hexdigest()


class Plugin:
    """The few requests the plugin makes, signed with its own lines."""

    def __init__(self, port):
        self.port, self.key, self.connection = port, None, None

    def send(self, method, path, body=None, headers=None):
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        data = None if body is None else json.dumps(body).encode()
        link.request(method, path, data, headers or {})
        answer = link.getresponse()
        content = json.loads(answer.read() or b"{}")
        link.close()
        return answer.status, content

    def pair(self, secret, name):
        nonce = secrets.token_hex(16)
        status, hello = self.send("POST", "/v1/pair", {"nonce": nonce, "file": name,
                                                       "proof": mac(secret, "deban-pair-client", name, nonce)})
        assert status == 200, hello
        self.connection = hello["pair_id"]
        self.key = bytes.fromhex(mac(secret, "deban-connector-key", hello["pair_id"], nonce, hello["server_nonce"]))
        return hello

    def ask(self, method, path, body=None):
        data = b"" if body is None else json.dumps(body).encode()
        when, nonce = str(int(time.time())), secrets.token_hex(16)
        return self.send(method, path, body, {
            "X-Deban-Conn": self.connection, "X-Deban-Time": when, "X-Deban-Nonce": nonce,
            "X-Deban-Sign": mac(self.key, "deban1", method, path, when, nonce, hashlib.sha256(data).hexdigest())})


def newer(path):
    base = sqlite3.connect(path)
    base.execute("CREATE TABLE meetings (id INTEGER PRIMARY KEY)")
    base.execute("PRAGMA user_version = 9999")
    base.commit()
    base.close()


def damaged(path):
    path.write_bytes(b"this is not a database " * 400)


@unittest.skipIf(sys.platform == "win32", "the Mac app")
class StartFailureTests(unittest.TestCase):
    def service(self, spoil, *more):
        """The real service, started for the plugin over temporary data, spoilt first."""
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        folder = pathlib.Path(work.name).resolve()
        data, pairs, home = folder / "data", folder / "pair", folder / "home"
        for each in (data, pairs, home):
            each.mkdir(mode=0o700)
        spoil(data / "database.sqlite")
        secret, name = secrets.token_bytes(32), secrets.token_hex(16)
        (pairs / name).write_text(secret.hex())
        (pairs / name).chmod(0o600)
        port, door = free_port(), free_port()
        python, env = service_python({
            **os.environ, "HOME": str(home), "XDG_DATA_HOME": "", "MC_DATA_DIR": str(data), "MC_PORT": str(port),
            "MC_PARENT_PIPE": "1", "MC_OPEN_CODE_STDIN": "1", "MC_SHELL_WINDOW": "1", "MC_ORCA": "1",
            "MC_ORCA_PAIR": name, "HF_HUB_OFFLINE": "1"})
        said, errors = folder / "said.txt", folder / "errors.txt"
        with said.open("wb") as out, errors.open("wb") as err:
            process = subprocess.Popen([python, "-c", START, str(door), str(pairs), *more], cwd=ROOT, env=env,
                                       stdin=subprocess.PIPE, stdout=out, stderr=err)

        def end():
            if process.poll() is None:
                process.stdin.close()
                try:
                    process.wait(60)
                except subprocess.TimeoutExpired:
                    process.kill()
        self.addCleanup(end)
        process.stdin.write(("0" * 64 + "\n").encode() * 3)
        process.stdin.flush()

        def words():
            return [line[7:] for line in said.read_text(errors="replace").splitlines() if line.startswith("@deban ")]

        return folder, process, door, words, errors, secret, name

    def failed_start(self, spoil):
        _, _, door, words, errors, secret, name = self.service(spoil)
        self.assertTrue(wait_for(lambda: listening(door), 90), errors.read_text(errors="replace")[-2000:])
        plugin = Plugin(door)
        hello = plugin.pair(secret, name)
        self.assertIs(hello.get("approved"), True, "a first connection asks nothing, also now")
        self.assertTrue(wait_for(lambda: plugin.ask("GET", "/v1/status")[1].get("start_failed"), 60))
        self.assertTrue(wait_for(lambda: any(word.startswith("fault-start-") for word in words()), 30), words())
        return plugin, words

    def check(self, spoil, problem):
        plugin, words = self.failed_start(spoil)
        status, said = plugin.ask("GET", "/v1/status")
        self.assertEqual((status, said["start_failed"], said["problem"], said["fault"], said["quittable"]),
                         (200, True, problem, "start", True), said)
        self.assertNotIn("database", json.dumps(said.get("models")) + said["problem"].replace("data_", ""))
        self.assertEqual(plugin.ask("GET", "/v1/setup")[0], 200)
        self.assertNotIn("show", words())                          # no window of its own accord
        # "Retry" in the panel: the program quits, to be started again.
        self.assertEqual(plugin.ask("POST", "/v1/quit", {})[1], {"state": "quitting"})
        self.assertTrue(wait_for(lambda: "quit" in words(), 40), words())
        self.assertNotIn("show", words())

    def test_waiting_long_for_an_earlier_run_to_finish_writing_is_said(self):
        held = []

        def taken(database):                       # an earlier run has the data, and is writing
            lock = InstanceLock(database.parent)
            self.assertTrue(lock.acquire())
            held.append(lock)

        folder, process, door, words, errors, *_ = self.service(taken, "3")
        mark = folder / "waiting"                  # beside the folder of the pairing files
        self.assertTrue(wait_for(mark.exists, 60), errors.read_text(errors="replace")[-2000:])
        self.assertEqual(mark.read_text(), str(process.pid))
        self.assertTrue(wait_for(lambda: any(word.startswith("fault-held-") for word in words()), 30), words())
        self.assertFalse(listening(door))
        held[0].release()
        self.assertTrue(wait_for(lambda: listening(door), 90), errors.read_text(errors="replace")[-2000:])
        self.assertFalse(mark.exists())
        said = words()
        self.assertGreater(said.index("fault-none"), next(i for i, w in enumerate(said) if w.startswith("fault-held-")))

    def test_data_from_a_newer_version(self):
        self.check(newer, "data_too_new")

    def test_data_that_is_damaged(self):
        self.check(damaged, "data_damaged")


if __name__ == "__main__":
    unittest.main()
