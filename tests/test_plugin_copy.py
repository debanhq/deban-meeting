"""The copy of Deban the plugin downloaded and started: connected with no card, once,
and only while nothing was ever connected. Every other way still takes a click in
Deban's window.

The plugin's side of a request is written out in test_connector."""
import os
import sys
import unittest

from test_connector import Case

SETUP = r"""
from app import upgrade_backup
told = []
it._tell = told.append                              # what the Mac app would be told
life = it.lifecycle
kept = pairs.parent / (pairs.name + "-support") / "Deban-Orca"
door.PAIR_DIR = pairs = kept / "pair"
pairs.mkdir(parents=True, mode=0o700)
os.chmod(pairs, 0o700)
real_file = door.__file__
def from_plugins_copy():                            # where the service of that copy runs from
    door.__file__ = str(kept / "app" / "Deban.app" / "Contents/Resources/backend/approot/app/connector.pyc")
def from_elsewhere():                               # an app put in Applications by hand
    door.__file__ = str(pathlib.Path("/Applications/Deban.app/Contents/Resources/backend/approot/app/connector.pyc"))

def launched(for_plugin=True):
    # One start of Deban with the plugin's one-time file named to it.
    secret = secrets.token_bytes(32)
    name = pair_file(secret, folder=pairs)
    life.for_plugin, it.launch_pair, it.launch_until = for_plugin, name, None
    it.open()
    return secret, name

def send(secret, name):
    status, body, nonce = hello(secret, name)
    return status, body, (body["pair_id"], key_from(secret, body, nonce)) if status == 200 else None

def alive(who):
    return ask(who, "GET", "/v1/status")[0]

def card():
    return state()["pair"]

def shows():
    return told.count("show")
"""


class PluginCopyTests(Case):
    def run_copy(self, code):
        return self.run_app(SETUP + code)

    def test_the_card_knows_which_copy_it_speaks_for(self):
        # What a connection may read differs between the two, and so does what the card says.
        out = self.run_copy("""
said = []
for where in (from_plugins_copy, from_elsewhere):
    where()
    secret, name = launched(for_plugin=False)
    send(secret, name)
    said.append(card()["own"])
    window.post("/api/connector/pair/%s/deny" % card()["id"])
    window.post("/api/connector/ask-again")
    it.quiet_until = 0
print(json.dumps(said))
""")
        self.assertEqual(out, [True, False])

    def test_the_plugins_own_copy_is_connected_at_once_with_no_card(self):
        out = self.run_copy("""
from_plugins_copy()
config.update({"ui_lang": "en"})
secret, name = launched()
nonce = secrets.token_hex(16)                        # as send(), and saying the panel's language
status, body = raw("POST", "/v1/pair", {"nonce": nonce, "file": name, "locale": "ja",
                   "proof": hm(secret, "deban-pair-client", name, nonce)})[:2]
who = (body["pair_id"], key_from(secret, body, nonce))
told_status = pair_status(secret, body["pair_id"])[1]["status"]
print(json.dumps([status, body.get("approved"), told_status, alive(who), card(), shows(), (pairs / name).exists(),
                  config.get("plugin_lang")]))                 # no card to answer: taken at once
""")
        self.assertEqual(out, [200, True, "approved", 200, None, 0, False, "ja"])

    def test_an_app_installed_by_hand_asks_in_its_window_however_it_is_started(self):
        out = self.run_copy("""
from_elsewhere()
secret, name = launched()
status, body, who = send(secret, name)
print(json.dumps([status, body.get("approved"), card() is not None, alive(who), shows()]))
""")
        self.assertEqual(out, [200, None, True, 401, 1])

    def test_only_the_file_named_at_the_start_and_only_when_started_for_the_plugin(self):
        out = self.run_copy("""
from_plugins_copy()
launched()
other = secrets.token_bytes(32)
status, body, _ = send(other, pair_file(other, folder=pairs))        # another program's own file
first = [body.get("approved"), card() is not None, store.connected()]
window.post(f"/api/connector/pair/{body['pair_id']}/deny")
window.post("/api/connector/ask-again"); it.quiet_until = 0
secret, name = launched(for_plugin=False)                            # opened by a person
status, body, _ = send(secret, name)
print(json.dumps([first, [body.get("approved"), card() is not None, store.connected()]]))
""")
        self.assertEqual(out, [[None, True, False], [None, True, False]])

    def test_the_files_name_is_good_once(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
wrong = hello(secret, name, proof="0" * 64)[0]                        # proves nothing, uses nothing up
status, body, who = send(secret, name)
store.forget_connection()                                            # as if the list had lost it
again = secrets.token_bytes(32)
it.launch_pair_before = it.launch_pair
pair_file(again, name=name, folder=pairs)
status2, body2, _ = send(again, name)
print(json.dumps([wrong, body.get("approved"), it.launch_pair, body2.get("approved"), card() is not None]))
""")
        self.assertEqual(out, [403, True, None, None, True])

    def test_never_again_once_something_has_been_connected(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
send(secret, name)
it.disconnect(); window.post("/api/connector/ask-again"); it.quiet_until = 0
it.close(); store.reload()                                           # Deban is restarted
secret, name = launched()
status, body, who = send(secret, name)
print(json.dumps([status, body.get("approved"), card() is not None, alive(who), store.ever_connected()]))
""")
        self.assertEqual(out, [200, None, True, 401, True])

    def test_a_no_counts_as_having_been_asked(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched(for_plugin=False)                           # asked with a card
send(secret, name)
assert window.post(f"/api/connector/pair/{card()['id']}/deny").status_code == 200
assert window.post("/api/connector/ask-again").status_code == 200
it.quiet_until = 0
it.close(); store.reload()                                           # Deban is restarted
secret, name = launched()                                            # by the plugin, its file named
status, body, who = send(secret, name)
print(json.dumps([status, body.get("approved"), card() is not None, alive(who)]))
""")
        self.assertEqual(out, [200, None, True, 401])

    def test_a_list_that_cannot_be_read_counts_as_connected_before(self):
        out = self.run_copy("""
from_plugins_copy()
store._ensure_folder(); store._path().write_text("{ not json")
store.reload()
secret, name = launched()
status, body, _ = send(secret, name)
print(json.dumps([store.ever_connected(), body.get("approved"), card() is not None]))
""")
        self.assertEqual(out, [True, None, True])

    def test_a_second_program_with_the_same_file_takes_the_connection_away(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
status, body, thief = send(secret, name)                              # read the file and was first
pair_file(secret, name=name, folder=pairs)
status2, body2, _ = send(secret, name)                                # the plugin's own request
print(json.dumps([status, status2, body2.get("error"), alive(thief), store.connected(), state()["notice"], shows()]))
""")
        self.assertEqual(out, [200, 409, "taken", 401, False, "taken", 1])

    def test_a_lost_connection_takes_one_click_and_ends_the_old_one(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
_, _, old = send(secret, name)
secret, name = launched()                                             # the plugin has no key any more
status, body, new = send(secret, name)
asked = [status, body.get("approved"), card()["replaces"], alive(old), alive(new), shows()]
window.post(f"/api/connector/pair/{body['pair_id']}/approve")
print(json.dumps([asked, pair_status(secret, body["pair_id"])[1]["status"], alive(old), alive(new)]))
""")
        self.assertEqual(out, [[200, None, True, 200, 401, 1], "approved", 401, 200])

    def test_refusing_or_ignoring_a_replacement_leaves_the_connection_as_it_was(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
_, _, old = send(secret, name)
def another():
    s = secrets.token_bytes(32)
    status, body, _ = send(s, pair_file(s, folder=pairs))
    return status, body
status, body = another()
window.post(f"/api/connector/pair/{body['pair_id']}/deny"); it.quiet_until = 0
first = [status, alive(old), state()["stopped"]]
status, body = another()
it.waiting["expires"] = 0; state(); it.quiet_until = 0                # nobody answered
second = [status, alive(old), state()["stopped"], card()]
status, body = another()                                              # refused once and ignored once
print(json.dumps([first, second, [status, body.get("error"), card(), alive(old)]]))
""")
        self.assertEqual(out, [[200, 200, False], [200, 200, False, None], [409, "already_connected", None, 200]])

    def test_the_key_is_in_no_log_copy_made_before_an_upgrade_backup_or_export(self):
        out = self.run_copy("""
from app import exporter
from_plugins_copy()
secret, name = launched()
_, _, who = send(secret, name)
alive(who)
db.insert("meetings", {"title": "t", "started_at": time.time(), "created_at": time.time(), "status": "done"})
secrets_ = [secret.hex().encode(), who[1].hex().encode(), who[1]]
logged_ = [s for s in secrets_ if s in logged.getvalue().encode()]
db.backup()
archive = config.DATA_DIR / "exports" / "all.deban"
exporter.export_archive(archive)
with zipfile.ZipFile(archive) as z:
    packed = b"".join(z.read(n) for n in z.namelist())
upgrade_backup._nothing_to_keep = lambda database: False     # as for an earlier version's data
upgrade_backup._changed_by_this_version = lambda database: False
upgrade_backup.keep()
holding = sorted(p.relative_to(config.DATA_DIR).as_posix() for p in config.DATA_DIR.rglob("*")
                 if p.is_file() and any(s in p.read_bytes() for s in secrets_))
modes = [oct(store._path().stat().st_mode & 0o777), oct(store._path().parent.stat().st_mode & 0o777)]
print(json.dumps([len(logged_), sum(s in packed for s in secrets_), holding, modes,
                  any((config.DATA_DIR / "backups").glob(upgrade_backup.PREFIX + "*"))]))
""")
        if os.name != "posix":                             # no permission bits to look at; all else holds
            out[3] = ["0o600", "0o700"]
        self.assertEqual(out, [0, 0, ["connector/connections.json"], ["0o600", "0o700"], True])


    def test_the_named_file_is_good_only_just_after_the_start(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
it.launch_until = 0                                   # the plugin did not come in time
status, body, _ = send(secret, name)
print(json.dumps([body.get("approved"), card() is not None, store.connected(), it.launch_pair]))
""")
        self.assertEqual(out, [None, True, False, None])

    def test_an_unanswered_replacement_card_counts_like_a_refusal(self):
        out = self.run_copy("""
from_plugins_copy()
secret, name = launched()
send(secret, name)
def another():
    s = secrets.token_bytes(32)
    status, body, _ = send(s, pair_file(s, folder=pairs))
    return [status, body.get("error")]
seen = []
for _ in range(3):
    seen.append(another())
    if it.waiting:
        it.waiting["expires"] = 0; state()
    it.quiet_until = 0
print(json.dumps(seen))
""")
        self.assertEqual(out, [[200, None], [200, None], [409, "already_connected"]])

    def test_a_linked_app_folder_is_not_the_plugins(self):
        out = self.run_copy("""
made = tempfile.TemporaryDirectory()
elsewhere = pathlib.Path(made.name)
(elsewhere / "TestFake/Contents/Resources/backend/approot/app").mkdir(parents=True)
os.symlink(elsewhere, kept / "app")
door.__file__ = str(kept / "app/TestFake/Contents/Resources/backend/approot/app/connector.pyc")
linked = door.own_copy()
door.__file__ = str(elsewhere / "TestFake/Contents/Resources/backend/approot/app/connector.pyc")
answer = [linked, door.own_copy()]
made.cleanup()
print(json.dumps(answer))
""")
        self.assertEqual(out, [False, False])

    @unittest.skipUnless(sys.platform == "darwin", "Time Machine is macOS's")
    def test_the_key_file_is_left_out_of_time_machine(self):
        out = self.run_copy("""
import subprocess
from_plugins_copy()
secret, name = launched()
_, _, who = send(secret, name)
def excluded():
    return subprocess.run(["/usr/bin/tmutil", "isexcluded", str(store._path())],
                          capture_output=True, text=True).stdout.strip().startswith("[Excluded]")
first = excluded()
store.used(); store.agreed(); store.own("u" * 32, who[0])   # written again, a new file each time
print(json.dumps([first, excluded()]))
""")
        self.assertEqual(out, [True, True])


if __name__ == "__main__":
    unittest.main()
