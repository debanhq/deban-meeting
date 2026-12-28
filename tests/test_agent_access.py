"""The switch for agents (app/agent_access.py): off until turned on in Settings,
and the small file an agent starts the looking up through."""
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

from test_data_layer import run

ROOT = pathlib.Path(__file__).resolve().parents[1]

PRELUDE = r'''
import json, os, pathlib, stat, subprocess, sys
from app import agent_access, agent_mcp, config, db
db.conn()

def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)

def through_launcher(name="list_meetings"):
    sent = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name}}) + "\n"
    done = subprocess.run([str(agent_access.launcher())], input=sent, capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin"})
    if done.returncode:
        return {"code": done.returncode, "said": done.stderr}
    result = json.loads(done.stdout)["result"]
    return {"code": 0, "said": result["content"][0]["text"], "failed": result["isError"]}
'''


@unittest.skipIf(sys.platform == "win32", "the starting file is for the Mac")
class SwitchTests(unittest.TestCase):
    def check(self, code, folder="data"):
        with tempfile.TemporaryDirectory() as d:
            data = pathlib.Path(d) / folder
            return run(PRELUDE + code, data)

    def test_off_until_turned_on_then_a_file_only_the_person_can_use(self):
        out = self.check('''
before = agent_access.state()
made = agent_access.launcher().exists()
after = agent_access.set_on(True)
path = agent_access.launcher()
print(json.dumps({"before": before, "made": made, "after": after, "file": mode(path), "folder": mode(path.parent),
                  "launcher": str(path), "stored": json.loads((config.DATA_DIR / "config.json").read_text())["agent_access"],
                  "used": through_launcher()}))
''')
        self.assertEqual(out["before"], {"available": True, "on": False, "problem": "", "commands": {}})
        self.assertFalse(out["made"])
        self.assertTrue(out["stored"] is True and out["after"]["on"] is True)
        self.assertEqual((out["file"], out["folder"]), (0o700, 0o700))
        self.assertEqual(out["used"]["code"], 0, out["used"])
        self.assertFalse(out["used"]["failed"], out["used"])
        launcher = out["launcher"]
        self.assertEqual(out["after"]["commands"], {
            "claude": f"claude mcp add -s user deban -- {launcher}",
            "codex": f"codex mcp add deban -- {launcher}",
            "orca": f"orca bot tools add {launcher} --name deban"})

    def test_a_data_folder_with_spaces_and_quotes(self):
        out = self.check('''
import shlex
state = agent_access.set_on(True)
print(json.dumps({"used": through_launcher(), "launcher": str(agent_access.launcher()),
                  "words": {name: shlex.split(command) for name, command in state["commands"].items()}}))
''', folder="a person's $HOME `x` data")
        self.assertEqual(out["used"]["code"], 0, out["used"])
        self.assertFalse(out["used"]["failed"], out["used"])
        self.assertEqual(out["words"]["claude"][-1], out["launcher"])
        self.assertEqual(out["words"]["codex"][-1], out["launcher"])
        # Orca takes one command: the shell hands it over still quoted.
        import shlex
        self.assertEqual(shlex.split(out["words"]["orca"][4]), [out["launcher"]])

    def test_turned_off_the_file_stays_and_says_it_is_off(self):
        out = self.check('''
agent_access.set_on(True)
written = agent_access.launcher().read_text()
off = agent_access.set_on(False)
print(json.dumps({"off": off, "kept": agent_access.launcher().read_text() == written, "used": through_launcher(),
                  "off_text": agent_mcp.OFF}))
''')
        self.assertEqual(out["off"], {"available": True, "on": False, "problem": "", "commands": {}})
        self.assertTrue(out["kept"])
        self.assertEqual(out["used"]["said"], out["off_text"])

    def test_written_again_at_each_start_only_while_on(self):
        out = self.check('''
agent_access.refresh()
off = agent_access.launcher().exists()
agent_access.set_on(True)
agent_access.launcher().write_text("old")
os.chmod(agent_access.launcher(), 0o777)
from fastapi.testclient import TestClient
from app.server import app
with TestClient(app, base_url="http://127.0.0.1:8765"):
    pass
again = agent_access.launcher().read_text()
mode_again = mode(agent_access.launcher())
agent_access.set_on(False)
agent_access.launcher().write_text("old")
agent_access.refresh()
print(json.dumps({"off": off, "again": again.startswith("#!/bin/sh"), "mode": mode_again,
                  "left": agent_access.launcher().read_text()}))
''')
        self.assertEqual(out, {"off": False, "again": True, "mode": 0o700, "left": "old"})

    def test_from_a_disk_image_or_a_passing_folder_nothing_is_written(self):
        for place in ("/Volumes/Deban/Deban.app", "/private/var/folders/x/AppTranslocation/y/d/Deban.app"):
            with self.subTest(place=place):
                out = self.check(f'''
agent_access.set_on(True)
agent_access.launcher().write_text("from before")
agent_access.program = lambda: {place!r} + "/Contents/Resources/backend/approot/app/agent_mcp.pyc"
state = agent_access.set_on(True)
agent_access.refresh()
print(json.dumps({{"state": state, "file": agent_access.launcher().read_text()}}))
''')
                self.assertEqual(out["state"], {"available": True, "on": True, "problem": "move", "commands": {}})
                self.assertEqual(out["file"], "from before")

    def test_from_an_app_the_usual_places_are_tried_too(self):
        out = self.check('''
app = "/Somewhere/Deban.app/Contents/Resources/backend/"
agent_access.python = lambda: app + "python/bin/python3"
agent_access.program = lambda: app + "approot/app/agent_mcp.pyc"
print(json.dumps({"script": agent_access.script()}))
''')
        tried = [line for line in out["script"].split("\n") if line.startswith("run ")]
        self.assertEqual(len(tried), 4)
        self.assertIn("/Somewhere/Deban.app", tried[0])
        self.assertIn("/Applications/Deban.app/Contents/Resources/backend/python/bin/python3", tried[1])
        self.assertIn("Deban-Orca/app/Deban.app", tried[3])

    def test_where_nothing_is_left_it_says_what_to_do(self):
        out = self.check('''
agent_access.python = lambda: "/nowhere/python3"
agent_access.set_on(True)
print(json.dumps(through_launcher()))
''')
        self.assertEqual(out["code"], 1)
        self.assertIn("Open Deban Meeting once", out["said"])

    def test_where_the_file_cannot_be_written_the_switch_stays_off(self):
        out = self.check('''
(config.DATA_DIR / "mcp").write_text("in the way")
try:
    agent_access.set_on(True)
    failed = False
except OSError:
    failed = True
agent_access.refresh()
print(json.dumps({"failed": failed, "on": agent_access.state()["on"]}))
''')
        self.assertEqual(out, {"failed": True, "on": False})

    def test_a_save_that_meets_a_reader_is_tried_again_and_said_where_it_cannot_be(self):
        out = self.check('''
real, left = pathlib.Path.replace, [3]
def busy(self, target):
    if str(target).endswith("config.json") and left[0]:
        left[0] -= 1
        raise PermissionError(13, "in use")
    return real(self, target)
pathlib.Path.replace = busy
tried = agent_access.set_on(True)["on"]
left[0] = 1000
try:
    agent_access.set_on(False)
    failed = False
except PermissionError:
    failed = True
pathlib.Path.replace = real
print(json.dumps({"tried": tried, "failed": failed, "tries": 1000 - left[0], "on": agent_access.state()["on"]}))
''')
        self.assertEqual(out, {"tried": True, "failed": True, "tries": 10, "on": True})

    def test_windows_shows_no_switch_yet(self):
        out = self.check('''
sys.platform = "win32"
agent_access.SHOW_ON_WINDOWS = False
hidden = agent_access.state()
agent_access.SHOW_ON_WINDOWS = True
shown = agent_access.set_on(True)
print(json.dumps({"hidden": hidden, "shown": shown, "file": agent_access.launcher().exists()}))
''')
        self.assertEqual(out["hidden"], {"available": False, "on": False, "problem": "", "commands": {}})
        self.assertTrue(out["shown"]["on"])
        self.assertFalse(out["file"])
        commands = out["shown"]["commands"]
        self.assertEqual(out["shown"]["shell"], "PowerShell")
        self.assertTrue(commands["claude"].startswith('claude mcp add -s user deban "--" "'), commands["claude"])
        self.assertTrue(commands["codex"].startswith('codex mcp add deban "--" "'), commands["codex"])
        for command in commands.values():
            self.assertIn("-I -S -B", command)
            self.assertIn("--data", command)
        # Orca's one argument: single quotes around, every double quote escaped.
        orca = commands["orca"]
        self.assertTrue(orca.startswith("orca bot tools add '\\\"") and orca.endswith("\\\"' --name deban"), orca)
        self.assertNotIn('"', orca.replace('\\"', ""))


class WhoMayTurnItTests(unittest.TestCase):
    def test_settings_alone(self):
        with tempfile.TemporaryDirectory() as d:
            out = run(r'''
import json, pathlib, zipfile, tempfile
from fastapi.testclient import TestClient
from app import access, agent_mcp, config, connector, db, exporter
from app.server import app
db.conn()
window = TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer " + access.token()})
stranger = TestClient(app, base_url="http://127.0.0.1:8765")
on = lambda: agent_mcp.switched_on(config.DATA_DIR)
out = {}
out["refused"] = [stranger.post("/api/agent-access", json={"on": True}).status_code,
                  stranger.get("/api/agent-access").status_code, on()]
window.post("/api/settings", json={"agent_access": True, "record_audio": True})
out["by_settings_post"] = [on(), config.get("record_audio")]
# The connected app's interface, with the field wherever it could be put.
for path, body in [("/v1/settings", {"agent_access": True}), ("/v1/setup/agent_access", {"agent_access": True}),
                   ("/v1/setup/saves_audio", {"saves_audio": True, "agent_access": True}),
                   ("/v1/setup/names", {"names": ["x"], "agent_access": True}),
                   ("/v1/locale", {"locale": "en", "agent_access": True}),
                   ("/v1/meeting/start", {"agent_access": True}), ("/v1/models/download", {"agent_access": True})]:
    try:
        connector.connector.dispatch("POST", path, {}, body, "someone")
    except Exception:
        pass
out["by_connector"] = on()
# An archive brought from another computer where it was on.
there = pathlib.Path(tempfile.mkdtemp()) / "config.json"
archive = there.with_name("a.zip")
with zipfile.ZipFile(archive, "w") as z:
    z.writestr("settings/config.json", json.dumps({"agent_access": True}))
with zipfile.ZipFile(archive) as z:
    exporter._restore_config(z, z.namelist())
out["by_archive"] = on()
for value in ("yes", "true", 1, None):
    window.post("/api/agent-access", json={"on": value})
out["by_other_values"] = on()
turned = window.post("/api/agent-access", json={"on": True})
out["by_settings_page"] = [turned.status_code, turned.json().get("on"), on()]
out["shown"] = window.get("/api/agent-access").json()
out["during_settings_save"] = [window.post("/api/settings", json={"record_audio": False}).status_code, on()]
turned = window.post("/api/agent-access", json={"on": False})
out["off"] = [turned.status_code, turned.json().get("on"), on()]
out["starting_file"] = (config.DATA_DIR / "mcp").exists()
print(json.dumps(out))
''', pathlib.Path(d))
        self.assertEqual(out["refused"], [401, 401, False])
        self.assertEqual(out["by_settings_post"], [False, True])
        self.assertFalse(out["by_connector"])
        self.assertFalse(out["by_archive"])
        self.assertFalse(out["by_other_values"])
        if sys.platform == "win32":  # no switch there yet: nothing turns it on, the settings page included
            self.assertEqual(out["by_settings_page"], [404, None, False])
            self.assertEqual(out["shown"], {"available": False, "on": False, "problem": "", "commands": {}})
            self.assertEqual(out["during_settings_save"], [200, False])
            self.assertEqual(out["off"], [404, None, False])
            self.assertFalse(out["starting_file"])
        else:
            self.assertEqual(out["by_settings_page"], [200, True, True])
            self.assertTrue(out["shown"]["on"])
            self.assertEqual(out["during_settings_save"], [200, True])
            self.assertEqual(out["off"], [200, False, False])
            self.assertTrue(out["starting_file"])


if __name__ == "__main__":
    unittest.main()
