"""The door for a connected app: what it lets in, what it lets out, and when it
is open at all.

The client here signs its requests with its own few lines, as written in the
interface description, not with the service's functions."""
import os
import pathlib
import tempfile
import unittest

from test_data_layer import run

PRELUDE = r"""
import hashlib, hmac, http.client, io, json, logging, os, pathlib, secrets, socket, stat, sys, tempfile, threading, time, zipfile
import numpy as np
from fastapi.testclient import TestClient
import app.pipeline as meeting_pipeline
from app import access, config, consent, db, server
from app import connector as door, connector_store as store
from app.server import app, pipeline

logged = io.StringIO()
capture_log = logging.StreamHandler(logged)
logging.getLogger().addHandler(capture_log)
logging.getLogger().setLevel(logging.DEBUG)

class NoDetector:
    def __init__(self, *a, **k): pass
    def feed(self, samples): pass
    def flush(self): pass
meeting_pipeline.ChannelVAD = NoDetector
pipeline.ready = True
pipeline.asr.engine = object()

class Capture:
    started, stopped = [], []
    def start(self, mid): self.started.append(mid)
    def stop(self, mid=None): self.stopped.append(mid)
server.DESKTOP_NATIVE_AUDIO = True
server.desktop_capture = Capture()

def recognise():  # stands in for the recognition worker: nothing is queued but the markers
    while True:
        item = pipeline.transcribe_q.get()
        if item[0] is None:
            item[3].set()
threading.Thread(target=recognise, daemon=True).start()

config.ensure_dirs()
config.update({"first_lang": "kept"})  # an installation in use: nobody is left to ask for the meeting language
pairs = pathlib.Path(tempfile.mkdtemp()) / "pair"
pairs.mkdir(mode=0o700)
door.PAIR_DIR = pairs
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
it = door.connector
it.port = PORT = free_port()
window = TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer " + access.token()})
stranger = TestClient(app, base_url="http://127.0.0.1:8765")

def hm(secret, *parts):
    return hmac.new(secret, "\n".join(parts).encode(), hashlib.sha256).hexdigest()

def raw(method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{PORT}")
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if data is not None and "Content-Length" not in (headers or {}) and "Transfer-Encoding" not in (headers or {}):
        c.putheader("Content-Length", str(len(data)))
    c.endheaders(data)
    r = c.getresponse()
    content = r.read()
    out = (r.status, json.loads(content or b"{}"), dict(r.headers), content)
    c.close()
    return out

def sign(cid, key, method, target, data=b"", when=None, nonce=None):
    when = str(int(time.time()) if when is None else when)
    nonce = nonce or secrets.token_hex(16)
    return {"X-Deban-Conn": cid, "X-Deban-Time": when, "X-Deban-Nonce": nonce,
            "X-Deban-Sign": hm(key, "deban1", method, target, when, nonce, hashlib.sha256(data).hexdigest())}

def ask(who, method, target, body=None, **extra):
    cid, key = who
    data = b"" if body is None else json.dumps(body).encode()
    headers = {**sign(cid, key, method, target, data), **extra}
    status, content, answer, raw_body = raw(method, target, data if method == "POST" else None, headers)
    if status < 400:
        assert answer["X-Deban-Sign"] == hm(key, "deban1-response", headers["X-Deban-Nonce"], str(status),
                                            hashlib.sha256(raw_body).hexdigest()), "answer not signed"
    return status, content

def pair_file(secret, name=None, mode=0o600, folder=None):
    name = name or secrets.token_hex(16)
    path = (folder or pairs) / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    if os.name == "posix":                 # Windows has no such modes, and Deban looks at none there
        os.fchmod(fd, mode)
    os.write(fd, secret.hex().encode())
    os.close(fd)
    return name

def hello(secret, file, proof=None):
    # The one request that asks to pair; a wrong or made-up proof can be given.
    nonce = secrets.token_hex(16)
    proof = hm(secret, "deban-pair-client", file, nonce) if proof is None else proof
    status, body, _, _ = raw("POST", "/v1/pair", {"nonce": nonce, "file": file, "proof": proof})
    if status == 200:
        assert body["proof"] == hm(secret, "deban-pair-server", body["pair_id"], nonce, body["server_nonce"]), "Deban did not prove"
    return status, body, nonce

def pair_status(secret, pair_id):
    status, answer, _, _ = raw("POST", "/v1/pair/status", {"pair_id": pair_id, "proof": hm(secret, "deban-pair-status", pair_id)})
    if status == 200:
        assert answer["proof"] == hm(secret, "deban-pair-result", pair_id, answer["status"])
    return status, answer

def key_from(secret, body, nonce):
    return bytes.fromhex(hm(secret, "deban-connector-key", body["pair_id"], nonce, body["server_nonce"]))

def pair():
    it.open()
    it.quiet_until = 0
    secret = secrets.token_bytes(32)
    status, body, nonce = hello(secret, pair_file(secret))
    assert status == 200, body
    assert window.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code == 200
    assert pair_status(secret, body["pair_id"])[1]["status"] == "approved"
    return body["pair_id"], key_from(secret, body, nonce)

def start(who):
    status, body = ask(who, "POST", "/v1/meeting/start", {})
    assert status == 200, body
    assert window.post(f"/api/connector/start/{body['request']}/confirm").status_code == 200
    status, done = ask(who, "GET", "/v1/request/" + body["request"])
    assert done["status"] == "started", done
    return done["meeting"]

def number(uuid):
    return db.query_one("SELECT id FROM meetings WHERE uuid=?", (uuid,))["id"]

def say(uuid, text, speaker=0):
    return db.insert("utterances", {"meeting_id": number(uuid), "speaker_id": speaker, "start_time": 1.0, "ts": time.time(), "text": text})

def state():
    return window.get("/api/connector/state").json()

def begin_pairing():
    # Up to the question in the window.
    secret = secrets.token_bytes(32)
    status, body, nonce = hello(secret, pair_file(secret))
    assert status == 200, body
    return secret, body["pair_id"]

def ask_start(who):
    status, body = ask(who, "POST", "/v1/meeting/start", {})
    return body.get("request") or (status, body["error"])

def request_status(who, request):
    return ask(who, "GET", "/v1/request/" + request)[1]["status"]

def settled(who, uuid):
    for _ in range(200):
        view = ask(who, "GET", "/v1/meeting/" + uuid)[1]
        if view["state"] not in ("recording", "paused", "finishing"):
            return view
        time.sleep(0.05)
    return view

def refused_to_connect():
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=10).close()     # Windows takes seconds to refuse
        return False
    except ConnectionRefusedError:
        return True
"""


class Case(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(PRELUDE + code, pathlib.Path(data_dir))


class SoundStateTests(Case):
    def test_levels_and_the_one_sentence_of_the_apps_own_meeting_alone(self):
        out = self.run_app("""
def chunk(level):
    return np.where(np.arange(1600) % 16 < 8, level, -level).astype(np.float32)
def feed(computer, mic):
    for channel, level in (("sys", computer), ("mic", mic)):
        pipeline.receive_native_audio(pipeline.meeting_id, channel, chunk(level))
def sound(who=None):
    return ask(who or me, "GET", "/v1/sound")[1]
me = pair()
out = {"idle": sound()}
pipeline.lid_reader = lambda: True
pipeline._sound_tick()
out["lid"] = sound()
pipeline.lid_reader = lambda: False
pipeline._sound_tick()
mine = start(me)
feed(0.0, 0.002)
out["quiet"] = sound()
feed(0.5, 0.002)
out["loud"] = sound()
window.post("/api/meeting/mic", json={"on": False})
out["micOff"] = sorted(sound())
window.post("/api/meeting/mic", json={"on": True})
ask(me, "POST", f"/v1/meeting/{mine}/pause", {})
out["paused"] = sound()
ask(me, "POST", f"/v1/meeting/{mine}/resume", {})
out["silentField"] = []
for word in ("computer-reconnecting", "computer-still-silent", "computer-ok"):
    pipeline.sound_note(pipeline.meeting_id, word)
    view = ask(me, "GET", "/v1/meeting/" + mine)[1]
    out["silentField"].append([view["computer_silent"], sound()["notice"], it._sound_missing(pipeline)])
out["unsigned"] = raw("GET", "/v1/sound")[0]
out["query"] = ask(me, "GET", "/v1/sound?x=1")[0]
ask(me, "POST", f"/v1/meeting/{mine}/end", {})
settled(me, mine)
window.post("/api/meeting/start", json={"consent": True})         # the person's own meeting
feed(0.5, 0.002)
out["notMine"] = sound()
out["uuid"] = mine
print(json.dumps(out))
""")
        self.assertEqual(out["idle"], {"meeting": None, "notice": None})
        self.assertEqual(out["lid"], {"meeting": None, "notice": "lid_closed"})
        quiet = out["quiet"]
        self.assertEqual((quiet["meeting"], quiet["notice"]), (out["uuid"], None))
        self.assertEqual(quiet["computer"], {"level": 0.0, "heard": "notYet"})
        self.assertEqual(quiet["microphone"]["heard"], "yes")
        self.assertTrue(0 < quiet["microphone"]["level"] < 0.3)
        self.assertEqual(out["loud"]["computer"]["heard"], "yes")
        self.assertGreater(out["loud"]["computer"]["level"], 0.8)
        self.assertEqual(out["micOff"], ["computer", "meeting", "notice"])
        self.assertEqual(out["paused"]["computer"], {"heard": "yes"})       # no level while paused
        self.assertEqual(out["silentField"], [[True, "computer_silent", False], [True, "computer_still_silent", True],
                                              [False, None, False]])
        self.assertEqual((out["unsigned"], out["query"]), (401, 400))
        self.assertEqual(out["notMine"], {"meeting": None, "notice": None})


class WhenItIsOpenTests(Case):
    def test_shut_for_someone_who_never_connected_and_writes_nothing(self):
        out = self.run_app("""
opened = it.start_if_wanted(background=False)
it.asked_for()                                     # anyone can say "the plugin asked"
print(json.dumps([opened, it.is_open(), refused_to_connect(), (config.DATA_DIR / "connector").exists(), state()]))
""")
        self.assertEqual(out[:4], [False, False, True, False])
        self.assertEqual(out[4], {"open": False, "connection": None, "pair": None, "start": None,
                                  "stopped": False, "unsaved": False, "port_busy": False, "notice": ""})

    def test_a_running_deban_opens_only_for_a_fresh_private_one_time_file(self):
        out = self.run_app("""
def tried():
    it.asked_for()
    was = it.is_open()
    it.close()
    for entry in pairs.iterdir():
        entry.rmdir() if entry.is_dir() else entry.unlink()
    return was
results = {"nothing": tried()}
(pairs / "readme").write_text("x"); results["other_name"] = tried()
(pairs / secrets.token_hex(16)).mkdir(); results["folder"] = tried()
if os.name == "posix":                             # permission bits, which Windows has none of
    pair_file(b"x" * 32, mode=0o644); results["readable_by_others"] = tried()
name = pair_file(b"x" * 32); os.utime(pairs / name, (time.time() - 600,) * 2); results["stale"] = tried()
os.symlink("/etc/hosts", pairs / secrets.token_hex(16)); results["link"] = tried()
pair_file(b"x" * 32); results["fresh"] = tried()
print(json.dumps(results))
""")
        self.assertEqual(out, {"nothing": False, "other_name": False, "folder": False, "stale": False, "link": False,
                               "fresh": True, **({"readable_by_others": False} if os.name == "posix" else {})})

    def test_open_while_connected_then_shut_when_disconnected(self):
        out = self.run_app("""
a = it.start_if_wanted(background=True)
who = pair()
it.close(); store.reload()
b = it.start_if_wanted(background=False)          # an earlier connection: open without the plugin asking
assert window.post("/api/connector/disconnect").status_code == 200
shut = [it.is_open(), refused_to_connect()]
it.close(); store.reload()
print(json.dumps([a, b, shut, it.start_if_wanted(background=False), state()["connection"], state()["stopped"]]))
""")
        self.assertEqual(out, [True, True, [False, True], False, None, True])


class RefusedRequestTests(Case):
    def test_unsigned_wrongly_signed_replayed_stale_and_revoked(self):
        out = self.run_app("""
who = pair()
cid, key = who
other = (secrets.token_hex(16), secrets.token_bytes(32))
nowhere = "/v1/meeting/" + "0" * 32
addresses = [("GET", "/v1/status"), ("GET", nowhere), ("GET", "/v1/request/" + "0" * 32),
             ("POST", "/v1/meeting/start"), ("POST", nowhere + "/end")]
unsigned = sorted({raw(m, p, {} if m == "POST" else None)[0] for m, p in addresses})
results = {}
results["other_key"] = raw("GET", "/v1/status", headers=sign(cid, other[1], "GET", "/v1/status"))[0]
results["other_id"] = raw("GET", "/v1/status", headers=sign(other[0], key, "GET", "/v1/status"))[0]
results["other_path"] = raw("GET", nowhere, headers=sign(cid, key, "GET", "/v1/status"))[0]
results["other_method"] = raw("POST", "/v1/status", {}, sign(cid, key, "GET", "/v1/status", b"{}"))[0]
results["other_body"] = raw("POST", "/v1/meeting/start", b'{"a":1}', sign(cid, key, "POST", "/v1/meeting/start", b"{}"))[0]
results["other_query"] = raw("GET", "/v1/status?x=1", headers=sign(cid, key, "GET", "/v1/status"))[0]
once = sign(cid, key, "GET", "/v1/status")
results["first"] = raw("GET", "/v1/status", headers=once)[0]
results["replayed"] = raw("GET", "/v1/status", headers=once)[1]["error"]
results["old"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status", when=int(time.time()) - 90))[1]["error"]
results["future"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status", when=int(time.time()) + 90))[1]["error"]
before_open = int(it.opened_at) - 2
results["before_open"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status", when=before_open))[1]["error"]
store.disconnect()      # the key is gone even while the port is still there
results["revoked"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status"))[0]
print(json.dumps([unsigned, results, pipeline.state, Capture.started]))
""")
        unsigned, results, state, captured = out
        self.assertEqual(unsigned, [401])
        self.assertEqual(results, {"other_key": 401, "other_id": 401, "other_path": 401, "other_method": 401,
                                   "other_body": 401, "other_query": 401, "first": 200, "replayed": "replayed",
                                   "old": "stale", "future": "stale", "before_open": "stale", "revoked": 401})
        self.assertEqual((state, captured), ("idle", []))

    def test_web_pages_other_hosts_preflights_and_oversized_requests(self):
        out = self.run_app("""
who = pair()
cid, key = who
def signed(**extra):
    return {**sign(cid, key, "GET", "/v1/status"), **extra}
web = [raw("GET", "/v1/status", headers=signed(**h))[0] for h in (
    {"Origin": "https://example.com"}, {"Origin": "null"}, {"Origin": f"http://127.0.0.1:{PORT}"},
    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-origin"}, {"sec-fetch-site": "none"})]
web.append(raw("POST", "/v1/pair", {"nonce": "0" * 32, "file": "0" * 32}, {"Origin": "https://example.com"})[0])
hosts = [raw("GET", "/v1/status", headers=signed(), host=h)[0] for h in
         (f"localhost:{PORT}", "127.0.0.1", f"evil.example:{PORT}", f"127.0.0.1.evil.example:{PORT}", "127.0.0.1:1")]
hosts.append(raw("GET", "/v1/status", headers={**signed(), "host": "evil.example"})[0])  # two of them
preflight = raw("OPTIONS", "/v1/status", headers={"Origin": "https://example.com", "Access-Control-Request-Method": "GET"})
plain_preflight = raw("OPTIONS", "/v1/meeting/start")
cors = [k for r in (preflight, plain_preflight, raw("GET", "/v1/status", headers=signed()), raw("GET", "/v1/hello"))
        for k in r[2] if k.lower().startswith("access-control")]
big = [raw("POST", "/v1/pair", b"x" * (17 * 1024))[0],
       raw("POST", "/v1/pair", headers={"Content-Length": "999999999"})[0],
       raw("GET", "/v1/status", headers=signed(**{"X-Filler": "a" * 9000}))[0],
       raw("POST", "/v1/pair", b"0\\r\\n\\r\\n", {"Transfer-Encoding": "chunked"})[0],
       raw("GET", "/v1/status", b"{}", signed())[0],
       raw("POST", "/v1/pair", b"[" * 8000)[0],
       raw("PUT", "/v1/status", headers=signed())[0]]
elsewhere = [raw(m, p, headers=signed())[0] for m, p in
             (("GET", "/api/status"), ("GET", "/api/history"), ("GET", "/"), ("POST", "/api/meeting/start"),
              ("GET", "http://127.0.0.1/v1/status"))]
gone = [ask(who, "GET", "/v1/history")[0], ask(who, "POST", "/v1/request/" + "0" * 32 + "/cancel", {})[0],
        raw("DELETE", "/v1/connection", headers=sign(cid, key, "DELETE", "/v1/connection"))[0]]
print(json.dumps([web, hosts, preflight[0], plain_preflight[0], cors, big, elsewhere, raw("GET", "/v1/status", headers=signed())[0],
                  gone, state()["connection"] is not None]))
""")
        web, hosts, preflight, plain, cors, big, elsewhere, fine, gone, connected = out
        self.assertEqual(web, [403] * 7)
        self.assertEqual(hosts, [421] * 6)
        self.assertEqual((preflight, plain, cors), (405, 405, []))
        self.assertEqual(big, [413, 413, 431, 400, 413, 400, 405])
        self.assertNotIn(200, elsewhere)
        self.assertEqual(fine, 200)
        self.assertEqual((gone, connected), ([404, 404, 405], True))  # addresses the plugin has no use for

    def test_slow_strangers_cannot_keep_the_connected_app_out(self):
        out = self.run_app("""
who = pair()
door.DEADLINE_SECONDS = 2.0
slow = []
for i in range(40):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=10)
    s.sendall(b"GET /v1/status HTTP/1.1\\r\\nHost: 127.0.0.1:%d\\r\\nX-Slow: " % PORT)
    slow.append(s)
began = time.monotonic()
status = ask(who, "GET", "/v1/status")[0]
waited = time.monotonic() - began
# One that keeps trickling is still cut off at the deadline.
trickle = socket.create_connection(("127.0.0.1", PORT), timeout=10)
started = time.monotonic()
closed_after = None
trickle.settimeout(0.3)
while time.monotonic() - started < 8:
    try:
        trickle.sendall(b"a")
        if not trickle.recv(1000):
            closed_after = time.monotonic() - started
            break
    except socket.timeout:
        continue
    except OSError:
        closed_after = time.monotonic() - started
        break
print(json.dumps([status, waited, closed_after, len(it.server._open)]))
""")
        status, waited, closed_after, held = out
        self.assertEqual(status, 200)
        self.assertLess(waited, 1.5)
        self.assertIsNotNone(closed_after)
        self.assertLess(closed_after, 4)
        self.assertLessEqual(held, 16)


class PairingTests(Case):
    def test_only_a_fresh_private_file_in_the_one_folder_counts(self):
        out = self.run_app("""
it.open()
secret = secrets.token_bytes(32)
results = {}
def tried(name, key="", **how):
    results[key or name] = hello(secret, name)[0]
outside = pathlib.Path(tempfile.mkdtemp())
target = pair_file(secret, folder=outside)
tried("../" + outside.name + "/" + target, key="climbing")
tried(str(outside / target), key="absolute")
tried("notthere" , key="bad_name")
tried(secrets.token_hex(16), key="missing")
link = secrets.token_hex(16); os.symlink(outside / target, pairs / link)
tried(link, key="link")
results["target_kept"] = (outside / target).exists()
hard = secrets.token_hex(16); os.link(outside / target, pairs / hard)
tried(hard, key="hard_link")
if os.name == "posix":                                  # permission bits: Windows has none
    tried(pair_file(secret, mode=0o644), key="readable_by_others")
    tried(pair_file(secret, mode=0o660), key="writable_by_group")
old = pair_file(secret); os.utime(pairs / old, (time.time() - 600,) * 2)
tried(old, key="stale")
bad = pair_file(b"short"); tried(bad, key="not_a_secret")
folder_link = secrets.token_hex(16); (pairs / folder_link).mkdir(); tried(folder_link, key="folder")
name = pair_file(secret)
if os.name == "posix":                                  # permission bits and owners: Windows has neither
    os.chmod(pairs, 0o755); tried(name, key="open_folder"); os.chmod(pairs, 0o700)
    real = os.getuid
    os.getuid = lambda: real() + 1; tried(name, key="someone_elses"); os.getuid = real
door.PAIR_DIR = pairs.parent / "no-such-folder"; tried(name, key="no_folder"); door.PAIR_DIR = pairs
linked_dir = pathlib.Path(tempfile.mkdtemp()) / "d"; os.symlink(pairs, linked_dir)
door.PAIR_DIR = linked_dir; tried(name, key="linked_folder"); door.PAIR_DIR = pairs
results["wrong_proof"] = hello(secret, name, proof="0" * 64)[0]
results["left_there"] = (pairs / name).exists()
tried(name, key="good")
results["gone"] = not (pairs / name).exists()
asked = {"nonce": "0" * 32, "file": "0" * 32, "proof": "0" * 64}
results["claims"] = raw("POST", "/v1/pair", {**asked, "approved": True})[0]
results["no_proof"] = raw("POST", "/v1/pair", {"nonce": "0" * 32, "file": "0" * 32})[0]
results["no_file"] = raw("POST", "/v1/pair", {"nonce": "0" * 32, "proof": "0" * 64})[0]
results["used_up"] = hello(secret, name)[0]
print(json.dumps([results, state()["connection"], state()["pair"], stranger.post("/api/connector/manual-code").status_code]))
""")
        results, connection, asked, manual = out
        expected = {"good": 200, "used_up": 409, "gone": True, "target_kept": True, "left_there": True, "claims": 400,
                    "no_proof": 400, "no_file": 400, "climbing": 400, "absolute": 400, "bad_name": 400}  # not a name at all
        for name, value in results.items():
            self.assertEqual(value, expected.get(name, 403), name)
        self.assertEqual((connection, asked), (None, None))
        self.assertIn(manual, (401, 404, 405))  # the way in by a copied code is gone

    def test_nothing_is_connected_without_the_click_or_the_proof(self):
        out = self.run_app("""
it.open()
secret = secrets.token_bytes(32)
name = pair_file(secret)
wrong = hello(secrets.token_bytes(32), name)[0]             # names the file, does not know it
untouched = [(pairs / name).exists(), state()["pair"]]
status, body, nonce = hello(secret, name)
code = int(hm(secret, "deban-pair-code", body["pair_id"], nonce, body["server_nonce"])[:8], 16) % 10000
shown = state()["pair"]["code"] == "%04d" % code
before = raw("GET", "/v1/status", headers=sign(body["pair_id"], key_from(secret, body, nonce), "GET", "/v1/status"))[0]
outsider = [stranger.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code,
            raw("POST", f"/api/connector/pair/{body['pair_id']}/approve", {})[0],
            raw("POST", "/v1/pair/confirm", {})[0]]                # the old second step is gone
print(json.dumps([wrong, untouched, status, shown, before, outsider, state()["connection"]]))
""")
        self.assertEqual(out, [403, [True, None], 200, True, 401, [401, 404, 401], None])

    def test_after_dont_allow_nothing_is_asked_until_turned_back_on(self):
        out = self.run_app("""
it.open()
secret, pair_id = begin_pairing()
denied = window.post(f"/api/connector/pair/{pair_id}/deny").status_code
told = pair_status(secret, pair_id)[1]["status"]
late = window.post(f"/api/connector/pair/{pair_id}/approve").status_code
def again():
    s = secrets.token_bytes(32)
    name = pair_file(s)
    status, body, _ = hello(s, name)
    return [status, body.get("error"), (pairs / name).exists()]
it.quiet_until = 0
now = again()
it.close(); store.reload()                          # Deban is restarted
ordinary = it.start_if_wanted(background=False)
it.start_if_wanted(background=True)
restarted = again()
stopped = state()["stopped"]
outsider = stranger.post("/api/connector/ask-again").status_code
window.post("/api/connector/ask-again")
print(json.dumps([denied, told, late, now, ordinary, restarted, stopped, outsider, again()[0], state()["stopped"]]))
""")
        no = [403, "turned_off", True]              # the file is not even read
        self.assertEqual(out, [200, "denied", 409, no, False, no, True, 401, 200, False])

    def test_one_question_at_a_time_and_one_app_at_a_time(self):
        out = self.run_app("""
it.open()
def other():
    s = secrets.token_bytes(32)
    name = pair_file(s)
    status, body, _ = hello(s, name)
    return [status, body.get("error"), (pairs / name).exists()]
secret, pair_id = begin_pairing()
shown = state()["pair"]["code"]
results = [other(), state()["pair"]["code"] == shown]      # the question up stays the same one
window.post(f"/api/connector/pair/{pair_id}/approve")
results.append(other() + [state()["pair"]["replaces"]])     # asked about in the window, nothing replaced yet
print(json.dumps([results, store.key(pair_id) is not None]))
""")
        self.assertEqual(out, [[[429, "asking", True], True, [200, None, False, True]], True])

    def test_requests_that_prove_nothing_cannot_keep_the_app_from_pairing(self):
        out = self.run_app("""
it.open()
stop, sent = threading.Event(), [0]
def flood():
    # Its own files, again and again, and a proof it made up.
    while not stop.is_set():
        s = secrets.token_bytes(32)
        hello(s, pair_file(s), proof=secrets.token_hex(32))
        sent[0] += 1
threads = [threading.Thread(target=flood, daemon=True) for _ in range(4)]
for t in threads: t.start()
time.sleep(0.5)
got = []
for round in range(5):
    secret = secrets.token_bytes(32)
    status, body, nonce = hello(secret, pair_file(secret))
    got.append(status)
    window.post(f"/api/connector/pair/{body['pair_id']}/approve")
    got.append(ask((body["pair_id"], key_from(secret, body, nonce)), "GET", "/v1/status")[0])
    store.disconnect(); store.ask_again()
stop.set()
for t in threads: t.join(20)
print(json.dumps([got, sent[0] > 50, state()["stopped"]]))
""")
        self.assertEqual(out, [[200] * 10, True, False])

    def test_naming_the_apps_file_over_and_over_does_not_stop_its_pairing(self):
        out = self.run_app("""
it.open()
secret = secrets.token_bytes(32)
name = pair_file(secret)
stop, sent = threading.Event(), [0]
def replay():
    # Knows the name of the file, not what is in it.
    while not stop.is_set():
        hello(secret, name, proof=secrets.token_hex(32))
        sent[0] += 1
threading.Thread(target=replay, daemon=True).start()
time.sleep(0.3)
status, body, nonce = hello(secret, name)                  # the plugin
before = sent[0]
time.sleep(0.5)
after = sent[0]
s = state()
approved = window.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code
stop.set()
works = ask((body["pair_id"], key_from(secret, body, nonce)), "GET", "/v1/status")[0]
print(json.dumps([status, after - before > 10, s["pair"] is not None, s["notice"], s["stopped"], approved, works]))
""")
        self.assertEqual(out, [200, True, True, "", False, 200, 200])

    def test_a_one_time_file_proved_twice_connects_nobody_and_says_so(self):
        out = self.run_app("""
it.open()
told = []
it._attention = lambda wanted, card=False: told.append(wanted)
def proved_twice():
    it.quiet_until = 0
    secret = secrets.token_bytes(32)
    name = pair_file(secret)
    _, theirs, _ = hello(secret, name)             # something else has read the file and is first
    del told[:]
    status, body, _ = hello(secret, name)          # the plugin, a moment later
    s = state()
    approve = window.post(f"/api/connector/pair/{theirs['pair_id']}/approve").status_code
    code, answer = pair_status(secret, theirs["pair_id"])
    return [status, body["error"], s["pair"], s["notice"], approve, answer["status"], told, s["stopped"]]
print(json.dumps([proved_twice(), proved_twice(), state()["connection"]]))
""")
        said = [409, "taken", None, "taken", 409, "taken", [True], False]
        self.assertEqual(out, [said, said, None])

    def test_every_try_for_chosen_digits_puts_a_question_on_the_screen(self):
        out = self.run_app("""
it.open()
def attempt():
    s = secrets.token_bytes(32)
    name = pair_file(s)
    status, body, nonce = hello(s, name)
    if status != 200:
        return body["error"]
    digits = "%04d" % (int(hm(s, "deban-pair-code", body["pair_id"], nonce, body["server_nonce"])[:8], 16) % 10000)
    card = state()["pair"]["code"] == digits
    hello(s, name)              # not the digits wanted: withdrawn the only way there is
    return [card, state()["notice"]]
results = [attempt(), attempt()]
it.quiet_until = 0
print(json.dumps(results + [attempt()]))
""")
        self.assertEqual(out, [[True, "taken"], "not_now", [True, "taken"]])

    def test_unanswered_twice_or_a_closed_window_stops_the_questions(self):
        out = self.run_app("""
it.open()
def unanswered():
    it.quiet_until = 0
    door.PAIR_SECONDS = 0.5
    secret, pair_id = begin_pairing()
    time.sleep(0.8)
    late = window.post(f"/api/connector/pair/{pair_id}/approve").status_code
    door.PAIR_SECONDS = 120
    return [late, pair_status(secret, pair_id)[1]["status"], state()["stopped"]]
first = unanswered()
s = secrets.token_bytes(32)
quiet = hello(s, pair_file(s))[0]
second = unanswered()
window.post("/api/connector/ask-again")
secret, pair_id = begin_pairing()
window.post("/api/connector/window-closed")
closed = [pair_status(secret, pair_id)[1]["status"], window.post(f"/api/connector/pair/{pair_id}/approve").status_code, state()["stopped"]]
print(json.dumps([first, quiet, second, closed, state()["connection"]]))
""")
        self.assertEqual(out, [[409, "expired", False], 429, [409, "expired", True], ["denied", 409, True], None])


class ConsentTests(Case):
    def test_without_a_plain_agreement_nothing_records_until_the_window_says_yes(self):
        out = self.run_app("""
who = pair()
consent.set_recording_notice(False)   # the person's own reminder is off: the plugin still asks
claims = [ask(who, "POST", "/v1/meeting/start", body)[0] for body in
          ({"consent": "yes"}, {"confirmed": True}, {"record": True}, {"mic": True})]
claims.append(raw("POST", "/v1/meeting/start?consent=true", b"{}", sign(who[0], who[1], "POST", "/v1/meeting/start?consent=true", b"{}"))[0])
pending_after_claims = window.get("/api/connector/state").json()["start"]
status, asked = ask(who, "POST", "/v1/meeting/start", {})
waiting = [pipeline.state, len(Capture.started), db.query_one("SELECT COUNT(*) c FROM meetings")["c"]]
second = ask(who, "POST", "/v1/meeting/start", {})[1]["error"]
outsiders = [stranger.post(f"/api/connector/start/{asked['request']}/confirm").status_code,
             raw("POST", f"/api/connector/start/{asked['request']}/confirm", {})[0],
             ask(who, "POST", f"/v1/request/{asked['request']}/confirm", {})[0]]
cancelled = window.post(f"/api/connector/start/{asked['request']}/cancel").status_code
late = window.post(f"/api/connector/start/{asked['request']}/confirm").status_code
told = request_status(who, asked["request"])
print(json.dumps([claims, pending_after_claims, status, waiting, second, outsiders, cancelled, late, told,
                  pipeline.state, Capture.started, db.query_one("SELECT COUNT(*) c FROM meetings")["c"]]))
""")
        self.assertEqual(out, [[400] * 5, None, 200, ["idle", 0, 0], "not_now", [401, 404, 404], 200, 409, "denied",
                               "idle", [], 0])

    def test_two_requests_without_a_yes_and_nothing_more_is_asked(self):
        out = self.run_app("""
who = pair()
def refuse(how):
    it.quiet_until = 0
    request = ask_start(who)
    if how == "no":
        window.post(f"/api/connector/start/{request}/cancel")
    elif how == "closed":
        window.post("/api/connector/window-closed")
    else:
        time.sleep(0.6)
    late = window.post(f"/api/connector/start/{request}/confirm").status_code
    return [request_status(who, request), late, state()["stopped"]]
results = [refuse("no"), ask_start(who), refuse("closed"), ask_start(who), state()["start"]]
it.quiet_until = 0
results.append(ask_start(who))
it.close(); store.reload(); it.start_if_wanted(background=False)      # Deban is restarted
results.append(ask_start(who))
still_reads = ask(who, "GET", "/v1/status")[0]
window.post("/api/connector/ask-again")
door.CONFIRM_SECONDS = 0.3
results += [refuse("left"), refuse("left")]
window.post("/api/connector/ask-again"); door.CONFIRM_SECONDS = 120
# A yes in between starts the count again.
refuse("no"); it.quiet_until = 0
start(who); window.post("/api/meeting/end")
results.append(refuse("no"))
print(json.dumps([results, still_reads, len(Capture.started)]))
""")
        results, reads, captures = out
        off = [403, "turned_off"]
        self.assertEqual(results, [["denied", 409, False], [409, "not_now"], ["denied", 409, True], off, None, off, off,
                                   ["expired", 409, False], ["expired", 409, True], ["denied", 409, False]])
        self.assertEqual((reads, captures), (200, 1))

    def test_the_persons_own_meeting_and_disconnecting_end_a_waiting_request(self):
        out = self.run_app("""
who = pair()
request = ask_start(who)
window.post("/api/meeting/start", json={"consent": True})
asked = state()["start"]
late = window.post(f"/api/connector/start/{request}/confirm").status_code
told = request_status(who, request)
window.post("/api/meeting/end")
time.sleep(0.3)
request = ask_start(who)                                # not counted, and no pause after it
window.post("/api/connector/disconnect")
late2 = window.post(f"/api/connector/start/{request}/confirm").status_code
print(json.dumps([asked, late, told, len(request), late2, state()["start"], len(Capture.started), pipeline.state]))
""")
        self.assertEqual(out, [None, 409, "cancelled", 32, 409, None, 1, "idle"])

    def test_one_yes_starts_one_meeting_with_the_saved_settings(self):
        out = self.run_app("""
who = pair()
config.update({"record_audio": True, "translate_default": False, "mic_enabled": False})
uuid = start(who)
again = window.post(f"/api/connector/start/{it.request['id']}/confirm").status_code
busy = ask(who, "POST", "/v1/meeting/start", {})[1]["error"]
used = [pipeline.cur_record, pipeline.cur_translate, pipeline.cur_mic]
print(json.dumps([pipeline.state, len(Capture.started), again, busy, used, ask(who, "GET", "/v1/status")[1]["meeting"] == uuid]))
""")
        self.assertEqual(out, ["recording", 1, 409, "not_now", [True, False, False], True])


class VoiceprintQuestionTests(Case):
    def test_a_meeting_from_the_apps_page_does_not_wait_on_the_voiceprint_question(self):
        out = self.run_app("""
import datetime
encoded, raised, said = [], [], []
def encode(audio):
    encoded.append(1)
    return np.eye(192)[len(encoded)]                 # each a voice of its own
pipeline.speakers._encode = encode
pipeline.speaker_recognition_ready = True            # as though the speaker model were there
NoDetector.speech_ratio = lambda self, *a: 0.0
pipeline.asr.transcribe = lambda audio, language=None: (said.pop(), "ja")
it._attention = lambda wanted, card=False: raised.append(card)

def prints():
    return [db.query_one("SELECT COUNT(*) c FROM speakers WHERE embedding IS NOT NULL")["c"],
            int(pipeline.speakers._self_path().exists()), len(encoded)]

def from_the_page(who):
    status, asked = ask(who, "POST", "/v1/meeting/start", {"consent": True})
    waiting = [state()["start"], state()["pair"], request_status(who, asked["request"]), pipeline.state]
    for channel, text in (("sys", "架空の会議の一つ目の発言です"), ("mic", "こちらは別の内容をお伝えします")):
        said.append(text)
        pipeline._process_segment(pipeline.meeting_id, channel, datetime.datetime.now(),
                                  np.full(16000 * 8, 0.1, dtype="float32"))
    lines = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (pipeline.meeting_id,))["c"]
    kept = prints()                                  # unnamed voices are dropped at the end
    window.post("/api/meeting/end")
    time.sleep(0.3)
    return [asked["status"], waiting, lines, kept, consent.voiceprint_status()]

who = pair()
raised.clear()
never_asked = from_the_page(who)
consent.set_voiceprint(False)                        # "not now", said in Deban's window
declined = from_the_page(who)
consent.set_voiceprint(True)                         # agreed there: the count below can move
agreed = from_the_page(who)
print(json.dumps([never_asked, declined, agreed, any(raised)]))
""")
        never_asked, declined, agreed, card = out
        started = ["started", [None, None, "started", "recording"], 2]
        self.assertEqual(never_asked, started + [[0, 0, 0], "undecided"])
        self.assertEqual(declined, started + [[0, 0, 0], "declined"])
        self.assertEqual(agreed[:3] + [agreed[4]], started + ["granted"])
        self.assertTrue(all(agreed[3]), agreed)       # a voice, one's own, and the model used
        self.assertFalse(card)                        # the window was never called up for a question


class OwnMeetingsOnlyTests(Case):
    def test_another_meeting_looks_like_no_meeting(self):
        out = self.run_app("""
config.update({"src_lang": "ja"})                  # status says it: not left to this computer's
# One of an app connected earlier, one started in Deban's window.
earlier = pair()
old_uuid = start(earlier)
say(old_uuid, "EARLIERSECRET")
window.post("/api/meeting/end")
time.sleep(0.3)
window.post("/api/connector/disconnect"); window.post("/api/connector/ask-again")
mine = pair()
assert window.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
window_uuid = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"]
db.insert("utterances", {"meeting_id": pipeline.meeting_id, "speaker_id": 0, "start_time": 1, "ts": time.time(), "text": "WINDOWSECRET"})
while_window = ask(mine, "GET", "/v1/status")[1]
start_refused = ask(mine, "POST", "/v1/meeting/start", {})
reach = []
for uuid in (window_uuid, old_uuid):
    reach.append(ask(mine, "GET", "/v1/meeting/" + uuid)[0])
    reach += [ask(mine, "POST", f"/v1/meeting/{uuid}/{a}", {})[0] for a in ("pause", "resume", "end")]
numbers = ask(mine, "GET", "/v1/meeting/1")[0]
print(json.dumps([while_window, start_refused, reach, pipeline.state, numbers]))
""")
        status = {"ready": True, "meeting": None, "models": {"state": "ready", "done": 0, "total": 486212372}, "quittable": False, "meeting_language": "ja",
                  "features": ["consent", "disconnect", "setup", "locale", "locale_zh_hant", "saved_audio", "past_meetings", "pauses", "title_by",
                               "meeting_language"],
                  "saves_audio": False, "ai_pending": False, "microphone": "unknown"}
        self.assertEqual(out, [status, [409, {"error": "not_now"}], [404] * 8, "recording", 404])

    def test_a_pause_made_in_deban_is_ended_only_there(self):
        out = self.run_app("""
who = pair()
uuid = start(who)
def app_does(action):
    status, body = ask(who, "POST", f"/v1/meeting/{uuid}/{action}", {})
    return body.get("state") or body["error"]
def person(action):
    window.post(f"/api/meeting/{action}")
def seen():
    told = window.get("/api/status").json()["paused_by_app"]   # what the window shows it by
    assert pipeline.state != "paused" or told == (ask(who, "GET", "/v1/meeting/" + uuid)[1]["reason"] is None)
    return [pipeline.state, ask(who, "GET", "/v1/meeting/" + uuid)[1]["reason"]]
results = []
results += [app_does("pause"), seen(), app_does("resume")]                      # its own pause
person("pause"); results += [seen(), app_does("resume"), pipeline.state]        # the person's
results += [app_does("pause"), app_does("resume"), pipeline.state]              # pausing again does not take it over
person("resume"); results += [app_does("pause"), app_does("resume")]
results += [app_does("pause")]; person("pause"); results += [app_does("resume")]  # pressed in Deban: now theirs
results += [app_does("end")]
print(json.dumps(results))
""")
        theirs = ["paused", "paused_in_deban"]
        self.assertEqual(out[:-1], ["paused", ["paused", None], "recording", theirs, "paused_in_deban", "paused",
                                    "paused", "paused_in_deban", "paused", "paused", "recording", "paused",
                                    "paused_in_deban"])
        self.assertIn(out[-1], ("finishing", "final"))

    def test_lines_names_pages_and_controls_of_its_own_meeting(self):
        out = self.run_app("""
who = pair()
config.update({"self_name": "Me"})
uuid = start(who)
ada = db.insert("speakers", {"name": "Ada", "count": 1, "created_at": db.now()})
pipeline.speakers.reload()
say(uuid, "first", ada); say(uuid, "second", -1); say(uuid, "third", 7)
view = ask(who, "GET", "/v1/meeting/" + uuid)[1]
door.PAGE_LINES = 2
page = ask(who, "GET", "/v1/meeting/" + uuid)[1]
rest = ask(who, "GET", f"/v1/meeting/{uuid}?after={page['lines'][-1]['id']}")[1]
bad = [ask(who, "GET", f"/v1/meeting/{uuid}?after=x")[0], ask(who, "GET", f"/v1/meeting/{uuid}?limit=9")[0]]
states = []
for action in ("pause", "resume", "end"):
    states.append(ask(who, "POST", f"/v1/meeting/{uuid}/{action}", {})[1]["state"])
after = ask(who, "POST", f"/v1/meeting/{uuid}/pause", {})[1]["error"]
final = settled(who, uuid)
print(json.dumps([view["state"], view["complete"], [(l["speaker"], l["self"], l["text"]) for l in view["lines"]], view["line_count"],
                  [len(page["lines"]), page["more"], len(rest["lines"]), rest["more"]], bad, states, after,
                  [final["state"], final["complete"], final["reason"], final["line_count"]]]))
""")
        state, complete, lines, count, pages, bad, states, after, final = out
        self.assertEqual((state, complete, count), ("recording", False, 3))
        self.assertEqual([tuple(l) for l in lines], [("Ada", False, "first"), ("Me", True, "second"), (lines[2][0], False, "third")])
        self.assertTrue(lines[2][0])
        self.assertEqual((pages, bad, after), ([2, True, 1, False], [400, 400], "not_running"))
        self.assertEqual(states[:2], ["paused", "recording"])
        self.assertIn(states[2], ("finishing", "final"))
        self.assertEqual(final, ["final", True, None, 3])


class WholeOrNotTests(Case):
    def test_final_only_when_every_line_is_written(self):
        out = self.run_app("""
who = pair()
held = []
# The recognition of the last line takes a while.
real_put = pipeline.transcribe_q.put
uuid = start(who)
gate = threading.Event()
class Slow:
    def set(self): pass
def slow_put(item):
    if item[0] is None and not held:
        held.append(item)
        def later():
            gate.wait(20)
            say(uuid, "the last words")
            real_put(item)
        threading.Thread(target=later, daemon=True).start()
    elif item[0] is None:
        def behind():
            gate.wait(20); time.sleep(0.3); real_put(item)
        threading.Thread(target=behind, daemon=True).start()
    else:
        real_put(item)
pipeline.transcribe_q.put = slow_put
ask(who, "POST", f"/v1/meeting/{uuid}/end", {})
time.sleep(0.5)
during = ask(who, "GET", "/v1/meeting/" + uuid)[1]
gate.set()
view = settled(who, uuid)
print(json.dumps([during["state"], during["complete"], view["state"], view["complete"], [l["text"] for l in view["lines"]]]))
""")
        self.assertEqual(out, ["finishing", False, "final", True, ["the last words"]])

    def test_cut_off_failed_quit_and_crashed_meetings_are_never_whole(self):
        out = self.run_app("""
who = pair()
results = {}
for reason in ("interrupted", "stalled"):
    uuid = start(who); say(uuid, "x")
    pipeline.end_meeting(expected_mid=number(uuid), cut_off=reason)
    results[reason] = settled(who, uuid)
uuid = start(who); say(uuid, "x")
real = pipeline._write_recording
def broken(*a): raise OSError("disk")
pipeline._write_recording = broken
ask(who, "POST", f"/v1/meeting/{uuid}/end", {})
results["error"] = settled(who, uuid)
pipeline._write_recording = real
uuid = start(who); say(uuid, "x")
pipeline.lines_dropped.add(number(uuid))                    # something said could not be written down
ask(who, "POST", f"/v1/meeting/{uuid}/end", {})
results["lost"] = settled(who, uuid)
uuid = start(who); say(uuid, "x")
pipeline.shutdown()
results["quit"] = settled(who, uuid)
pipeline.quitting = False
# Deban went away in the middle: the next start closes the meeting.
uuid = start(who); say(uuid, "x")
pipeline.state, pipeline.meeting_id = "idle", None
pipeline._close_left_open([])
results["crashed"] = ask(who, "GET", "/v1/meeting/" + uuid)[1]
ids = [row["uuid"] for row in db.query("SELECT uuid FROM meetings")]
store.reload()  # what is remembered is on disk
again = [ask(who, "GET", "/v1/meeting/" + uuid)[1]["state"] for uuid in ids]
print(json.dumps([{k: [v["state"], v["complete"], v["reason"]] for k, v in results.items()}, sorted(set(again))]))
""")
        results, states = out
        self.assertEqual(results, {name: ["incomplete", False, reason] for name, reason in
                                   (("interrupted", "interrupted"), ("stalled", "stalled"), ("error", "error"),
                                    ("lost", "error"), ("quit", "quit"), ("crashed", "unknown"))})
        self.assertEqual(states, ["incomplete"])


class FailureTests(Case):
    def test_a_database_that_cannot_answer_never_keeps_a_meeting_from_ending(self):
        out = self.run_app("""
import sqlite3
who = pair()
uuid = start(who)
window.post("/api/meeting/end"); time.sleep(0.3)
real = db.query_one
def broken(sql, params=()):
    if sql.startswith("SELECT uuid FROM meetings WHERE id"):
        raise sqlite3.OperationalError("disk I/O error")
    return real(sql, params)
db.query_one = broken
results = []
for how in (lambda: window.post("/api/meeting/end").status_code, lambda: pipeline.shutdown()):
    assert window.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
    results.append([how(), pipeline.state])
print(json.dumps(results))
""")
        self.assertEqual(out, [[200, "idle"], [None, "idle"]])

    def test_a_disconnect_that_cannot_be_written_holds_for_this_run_and_says_so(self):
        out = self.run_app("""
who = pair()
told = []
it._attention = lambda wanted, card=False: told.append(wanted)
real = store.tempfile.mkstemp
def full(*a, **k): raise OSError(28, "No space left on device")
store.tempfile.mkstemp = full
reads = ask(who, "GET", "/v1/status")[0]                       # a full disk does not stop the app working
status = window.post("/api/connector/disconnect").status_code
gone = [it.is_open(), refused_to_connect(), store.key(who[0]) is None]
s = state()
said = [s["unsaved"], s["notice"], s["connection"], s["stopped"], told[-1]]
store.reload()                                                 # as after a restart: the file still has it
back = store.key(who[0]) is not None
store.tempfile.mkstemp = real
window.post("/api/connector/disconnect")
s = state()
store.reload()
print(json.dumps([reads, status, gone, said, back, s["unsaved"], store.key(who[0]) is None, store.stopped()]))
""")
        self.assertEqual(out, [200, 200, [False, True, True], [True, "revoke_unsaved", None, True, True], True, False, True, True])

    def test_an_allow_that_cannot_be_written_connects_nothing_and_says_so(self):
        out = self.run_app("""
it.open()
told = []
it._attention = lambda wanted, card=False: told.append(wanted)
secret = secrets.token_bytes(32)
_, body, nonce = hello(secret, pair_file(secret))
real = store.tempfile.mkstemp
def full(*a, **k): raise OSError(28, "No space left on device")
store.tempfile.mkstemp = full
del told[:]
status = window.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code
s = state()
results = [status, s["connection"], s["notice"], s["pair"], told, pair_status(secret, body["pair_id"])[1]["status"],
           ask((body["pair_id"], key_from(secret, body, nonce)), "GET", "/v1/status")[0], s["stopped"]]
store.stop_asking()
results.append([window.post("/api/connector/ask-again").status_code, state()["stopped"]])
store.tempfile.mkstemp = real
results.append([window.post("/api/connector/ask-again").status_code, state()["stopped"]])
print(json.dumps(results))
""")
        self.assertEqual(out, [200, None, "not_saved", None, [], "failed", 401, False, [507, True], [200, False]])

    def test_a_port_taken_by_something_else_is_said_and_asks_nothing(self):
        out = self.run_app("""
told = []
it._attention = lambda wanted, card=False: told.append(wanted)
squatter = socket.socket()
squatter.bind(("127.0.0.1", PORT)); squatter.listen()
opened = it.open()
s = state()
results = [opened, s["port_busy"], s["pair"], s["start"], told]
squatter.close()
results += [it.open(), state()["port_busy"]]
print(json.dumps(results))
""")
        self.assertEqual(out, [False, True, None, None, [], True, False])

    def test_with_a_connection_the_next_start_of_the_plugin_tries_the_port_again(self):
        out = self.run_app("""
it.open()
who = pair()
it.close()
squatter = socket.socket()
squatter.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)          # past the pairing just closed
squatter.bind(("127.0.0.1", PORT)); squatter.listen()
it.asked_for()
results = [it.is_open(), state()["port_busy"], list(pairs.iterdir())]    # no one-time file
squatter.close()
it.asked_for()
results += [it.is_open(), state()["port_busy"], ask(who, "GET", "/v1/status")[0]]
window.post("/api/connector/disconnect")
it.asked_for()
results += [it.is_open(), refused_to_connect()]                          # no connection: as before
print(json.dumps(results))
""")
        self.assertEqual(out, [False, True, [], True, False, 200, False, True])


class WhatTheAppIsToldTests(Case):
    def test_an_alert_says_that_and_where_but_none_of_its_words(self):
        out = self.run_app("""
who = pair()
uuid = start(who)
line = say(uuid, "a line")
for kind in ("RESPOND", "SOMETHING-ELSE ELSEWHERE"):
    db.insert("interventions", {"meeting_id": number(uuid), "utterance_id": line, "type": kind, "by_speaker": "ELSEWHERE",
                                "question": "ELSEWHERE", "suggested_answer": "ELSEWHERE", "created_at": db.now()})
view = ask(who, "GET", "/v1/meeting/" + uuid)[1]
print(json.dumps([sorted({k for a in view["alerts"] for k in a}), sorted(a["type"] for a in view["alerts"]),
                  "ELSEWHERE" in json.dumps(view)]))
""")
        self.assertEqual(out, [["at", "id", "line", "type"], ["", "RESPOND"], False])


# Every word the Mac app is told, as it is told.
TOLD = """
from app import shell
words = []
os.environ["MC_SHELL_WINDOW"] = "1"
shell.from_app = lambda: True
shell.tell_app = words.append
def heard():
    # "began-<language>" goes with the first word of each meeting: see test_panel_start.
    said = [w for w in words if not w.startswith("began-")]
    del words[:]
    return said
def own_start():
    assert window.post("/api/meeting/start", json={"consent": True}).json().get("meeting_id")
def own_end():
    window.post("/api/meeting/end"); time.sleep(0.3)
"""


class DockTests(Case):
    def test_the_app_is_told_while_any_meeting_records(self):
        out = self.run_app(TOLD + """
results = []
own_start(); results.append(heard())                                  # the person's own meeting too
own_end(); results.append(heard())
who = pair(); heard()
request = ask_start(who); results.append(heard())
window.post(f"/api/connector/start/{request}/confirm"); results.append(heard())    # the plugin's: recording, window away
uuid = request_status_view = ask(who, "GET", "/v1/request/" + request)[1]["meeting"]
ask(who, "POST", f"/v1/meeting/{uuid}/pause", {}); results.append(heard())         # paused: it stays
window.post("/api/meeting/resume"); window.post("/api/connector/disconnect"); results.append(heard())  # the app gone: it stays
own_end(); results.append(heard())
window.post("/api/connector/ask-again")
who = pair(); heard()
start(who); heard(); pipeline.end_meeting(cut_off="stalled"); results.append(heard())   # ended for it
time.sleep(0.3)
start(who); heard(); pipeline.shutdown(); results.append(heard())                       # quit
pipeline.quitting = False
time.sleep(0.3)
class Broken:
    def start(self, mid): raise RuntimeError("no capture")
    def stop(self, mid=None): pass
server.desktop_capture = Broken()
it.quiet_until = 0
request = ask_start(who); heard(); window.post(f"/api/connector/start/{request}/confirm"); results.append(heard())  # never began
time.sleep(0.3)
class Fine:
    def start(self, mid): pass
server.desktop_capture = Fine()
class BadStop:
    def __call__(self, mid=None): raise RuntimeError("the capture would not stop")
it.quiet_until = 0
start(who); heard(); pipeline.native_capture_stop = BadStop()
try:
    pipeline.end_meeting()
except RuntimeError:
    pass
results.append([pipeline.meeting_id, heard()])                        # stopped all the same
print(json.dumps(results))
""")
        self.assertEqual(out, [["recording"], ["idle"], ["show"], ["recording", "hide"], ["paused"], ["recording", "hide"], ["idle"],
                               ["idle"], ["idle"], ["recording", "idle"], [None, ["idle"]]])

    def test_a_card_answered_during_the_persons_own_meeting_leaves_the_window(self):
        out = self.run_app(TOLD + """
it.open()
results = []
for answer in ("approve", "deny", "expire"):
    if answer != "approve":
        it.open()
    secret, pair_id = begin_pairing()
    own_start(); heard()                              # the card is up, and the person starts a meeting
    if answer == "expire":
        it.waiting["expires"] = 0
        state()
    else:
        window.post(f"/api/connector/pair/{pair_id}/{answer}")
    results.append(heard())
    own_end(); heard()
    window.post("/api/connector/disconnect"); window.post("/api/connector/ask-again"); heard()
    it.quiet_until = 0
it.open()
who = pair(); heard()
ask_start(who); own_start(); heard()              # the start card is up, and the person starts one themselves
shown = state()["start"]
results.append([shown, heard()])
print(json.dumps(results))
""")
        self.assertEqual(out, [["keep"], ["keep"], ["keep"], [None, ["keep"]]])

    def test_two_threads_cannot_leave_the_older_word_last(self):
        out = self.run_app(TOLD + """
def slow(word):
    if word == "recording":
        time.sleep(0.5)                               # still being said when the meeting ends
    words.append(word)
shell.tell_app = slow
starting = threading.Thread(target=own_start)
starting.start()
for _ in range(200):
    if pipeline._shell_word != "idle":
        break
    time.sleep(0.01)
pipeline.end_meeting(by_user=True)
starting.join()
print(json.dumps([word.split("-")[0] for word in words]))     # "began-<language>" among them, before the end
""")
        self.assertEqual(out, ["recording", "began", "idle"])


class RecordingNotSavedTests(Case):
    def test_the_plugin_is_told_the_recording_failed_apart_from_whether_the_lines_are_whole(self):
        out = self.run_app("""
who = pair()
def full(*a, **k): raise OSError(28, "No space left on device")
def view(uuid):
    v = settled(who, uuid)
    return [v["state"], v["complete"], v["recording_failed"], v["recording_in_copy"], v["recording_copy_partial"]]
uuid = start(who); say(uuid, "x"); pipeline.end_meeting(by_user=True)
results = [view(uuid)]
time.sleep(0.3)
real = pipeline.recorder.save_segment
pipeline.recorder.save_segment = full
uuid = start(who); say(uuid, "x"); pipeline.end_meeting(by_user=True)
results.append(view(uuid))
db.insert("audio_segments", {"meeting_id": number(uuid), "path": "x.wav", "start_off": 0, "duration": 4})
results.append(view(uuid))                              # a later start made it from the copy
time.sleep(0.3)
uuid = start(who); say(uuid, "x")
pipeline.recorder.unprotected, pipeline.cur_record = True, True    # no copy was being kept
pipeline.end_meeting(by_user=True)
view(uuid)
db.insert("audio_segments", {"meeting_id": number(uuid), "path": "y.wav", "start_off": 0, "duration": 1})
results.append(view(uuid))                              # only part came back
time.sleep(0.3)
config.update({"record_audio": True})                   # a running copy is kept
uuid = start(who); say(uuid, "x")
pipeline.recorder.feed("sys", np.zeros(32000, dtype="float32"))  # two seconds, in the running copy too
pipeline.end_meeting(by_user=True)
results.append(view(uuid))                              # not written, and the copy is there
time.sleep(0.3)
uuid = start(who); say(uuid, "x")
pipeline.recorder.feed("sys", np.zeros(32000, dtype="float32"))
pipeline.recorder.unprotected = True                    # and here the copy had stopped early
pipeline.end_meeting(by_user=True)
results.append(view(uuid))
print(json.dumps(results))
""")
        self.assertEqual(out, [["final", True, False, False, False], ["final", True, True, False, False],
                               ["final", True, False, False, False], ["final", True, True, False, False],
                               ["final", True, True, True, False], ["final", True, True, True, True]])


class MissingSoundTests(Case):
    def test_a_start_waiting_for_the_systems_questions_does_not_run_out(self):
        out = self.run_app("""
who = pair()
request = ask_start(who)
it.request["expires"] = time.time() + 1
held = window.post(f"/api/connector/start/{request}/hold").status_code
left = it.request["expires"] - time.time()
it.request["expires"] = time.time() - 1
state()
print(json.dumps([held, left > 70, request_status(who, request), window.post(f"/api/connector/start/{request}/hold").status_code]))
""")
        self.assertEqual(out, [200, True, "expired", 409])

    def test_a_meeting_without_the_computers_sound_is_never_whole_and_says_so(self):
        out = self.run_app(TOLD + """
who = pair()
def view(uuid):
    v = settled(who, uuid)
    return [v["state"], v["complete"], v["reason"], v["missing_audio"]]
results = []
for words in (["computer-waiting", "computer-ok"], ["computer-denied"], ["computer-unsure", "computer-ok"],
              ["computer-unsure"], ["mic-missing"], ["mic-missing", "mic-ok"], []):
    uuid = start(who); say(uuid, "x")
    for word in words:
        pipeline.sound_note(number(uuid), word)
    running = ask(who, "GET", "/v1/meeting/" + uuid)[1]["missing_audio"]
    shown = [pipeline.snapshot()["sound"]["computer"], pipeline.snapshot()["sound"]["microphone"]]
    pipeline.end_meeting(by_user=True)
    listed = [m for m in window.get("/api/history").json() if m["id"] == number(uuid)][0]["missing_audio"]
    results.append([running, shown, view(uuid), listed])
    time.sleep(0.3)
pipeline.sound_note(number(uuid), "computer-denied")          # about a meeting that has ended: nothing
results.append(db.query_one("SELECT missing_audio FROM meetings WHERE id=?", (number(uuid),))["missing_audio"])
print(json.dumps(results))
""")
        gone = ["incomplete", False, "no_computer_sound", ["computer"]]
        self.assertEqual(out, [
            [["computer"], ["", ""], gone, "computer"],          # part of it was missed while macOS asked
            [["computer"], ["denied", ""], gone, "computer"],
            [[], ["", ""], ["final", True, None, []], ""],       # it was only quiet
            [[], ["unsure", ""], ["final", True, None, []], ""],  # said, never told apart: not marked as missing
            [["microphone"], ["", "missing"], ["incomplete", False, "no_microphone", ["microphone"]], "microphone"],
            [["microphone"], ["", ""], ["incomplete", False, "no_microphone", ["microphone"]], "microphone"],  # came back
            [[], ["", ""], ["final", True, None, []], ""],
            ""])

    def test_the_window_comes_once_for_a_plugin_meeting_that_cannot_hear_the_computer(self):
        out = self.run_app(TOLD + """
results = []
who = pair()
uuid = start(who); heard()
for word in ("computer-waiting", "computer-unsure", "computer-denied", "computer-denied", "computer-lost"):
    pipeline.sound_note(number(uuid), word)
results.append([w for w in heard() if w == "show"])
pipeline.end_meeting(by_user=True); time.sleep(0.3); heard()
for word in ("computer-waiting", "computer-unsure", "computer-lost", "mic-missing"):   # each calls for it by itself
    time.sleep(it.quiet_until - time.time() if it.quiet_until > time.time() else 0)
    uuid = start(who); heard()
    pipeline.sound_note(number(uuid), word)
    results.append([w for w in heard() if w == "show"])
    pipeline.end_meeting(by_user=True); time.sleep(0.3); heard()
own_start(); heard()                                          # the person's own: the window is theirs already
pipeline.sound_note(pipeline.meeting_id, "computer-denied")
results.append([w for w in heard() if w == "show"])
print(json.dumps(results))
""")
        self.assertEqual(out, [["show"]] * 5 + [[]])

    def test_a_microphone_that_cannot_be_had_is_missing_as_soon_as_it_is_wanted(self):
        out = self.run_app("""
mid = window.post("/api/meeting/start", json={"consent": True, "mic": False}).json()["meeting_id"]
def now():
    return [pipeline.snapshot()["sound"]["microphone"],
            db.query_one("SELECT missing_audio FROM meetings WHERE id=?", (mid,))["missing_audio"]]
pipeline.sound_note(mid, "mic-missing")
results = [now()]
pipeline.set_mic(True);  results.append(now())
pipeline.set_mic(False); results.append(now())
pipeline.sound_note(mid, "mic-ok")
pipeline.set_mic(True);  results.append(now())
print(json.dumps(results))
""")
        self.assertEqual(out, [["", ""], ["missing", "microphone"], ["", "microphone"], ["", "microphone"]])

    def test_a_gap_is_only_for_the_record_and_others_playing_over_silence_is_only_a_warning(self):
        out = self.run_app(TOLD + """
who = pair()
def now(uuid):
    return [pipeline.snapshot()["sound"]["computer"],
            db.query_one("SELECT missing_audio FROM meetings WHERE id=?", (number(uuid),))["missing_audio"] or ""]
uuid = start(who); heard(); say(uuid, "x")
pipeline.sound_note(number(uuid), "computer-silent")
def told(): return ask(who, "GET", "/v1/meeting/" + uuid)[1]["computer_silent"]
results = [now(uuid), [w for w in heard() if w == "show"]]
maybe = [told()]
pipeline.sound_note(number(uuid), "computer-ok"); results.append(now(uuid)); maybe.append(told())
pipeline.sound_note(number(uuid), "computer-silent"); results.append(now(uuid))      # once in a meeting
pipeline.pause(); pipeline.sound_note(number(uuid), "computer-gap"); results.append(now(uuid)); pipeline.resume()
pipeline.sound_note(number(uuid), "computer-gap"); results.append(now(uuid))
results.append([w for w in heard() if w == "show"])
pipeline.end_meeting(by_user=True)
v = settled(who, uuid)
results.append([v["state"], v["complete"], v["reason"]])
uuid = start(who); say(uuid, "y"); pipeline.sound_note(number(uuid), "computer-silent"); maybe.append(told())
pipeline.end_meeting(by_user=True); v = settled(who, uuid)
maybe.append(v["computer_silent"])                      # over: nothing left to warn of
results.append([maybe, v["complete"], v["missing_audio"]])
print(json.dumps(results))
""")
        self.assertEqual(out, [["silent", ""], [], ["", ""], ["", ""], ["", ""], ["", "computer"], [],
                               ["incomplete", False, "no_computer_sound"], [[True, False, True, False], True, []]])

    def test_a_microphone_the_person_turned_off_is_not_missing(self):
        out = self.run_app("""
mid = window.post("/api/meeting/start", json={"consent": True, "mic": False}).json()["meeting_id"]
pipeline.sound_note(mid, "mic-missing")
print(json.dumps([pipeline.snapshot()["sound"]["microphone"],
                  db.query_one("SELECT missing_audio FROM meetings WHERE id=?", (mid,))["missing_audio"]]))
""")
        self.assertEqual(out, ["", ""])


class NothingSecretLeavesTests(Case):
    def test_keys_secrets_and_words_are_not_in_logs_backups_or_exports(self):
        out = self.run_app("""
from app import exporter
it.open()
secret = secrets.token_bytes(32)
_, body, nonce = hello(secret, pair_file(secret))
window.post(f"/api/connector/pair/{body['pair_id']}/approve")
who = (body["pair_id"], key_from(secret, body, nonce))
uuid = start(who)
say(uuid, "SPOKENWORDS")
headers = sign(*who, "GET", "/v1/meeting/" + uuid)
raw("GET", "/v1/meeting/" + uuid, headers=headers)
raw("GET", "/v1/meeting/" + uuid, headers=headers)        # refused: replayed
raw("GET", "/v1/status", headers={**headers, "Origin": "x"})
raw("POST", "/v1/pair", b"SPOKENWORDS" + secret.hex().encode())
ask(who, "POST", f"/v1/meeting/{uuid}/end", {})
settled(who, uuid)
path = store._path()
modes = [oct(path.stat().st_mode & 0o777), oct(path.parent.stat().st_mode & 0o777)]
secrets_ = [secret.hex().encode(), who[1].hex().encode(), who[1], headers["X-Deban-Sign"].encode()]
words = logged.getvalue().encode()
in_log = [s for s in secrets_ + [b"SPOKENWORDS"] if s in words]
backup = db.backup().read_bytes()
archive = config.DATA_DIR / "exports" / "all.deban"
exporter.export_archive(archive)
with zipfile.ZipFile(archive) as z:
    packed = b"".join(z.read(n) for n in z.namelist())
    names = z.namelist()
in_copies = sum(s in backup or s in packed for s in secrets_[:3])
copies = [p.relative_to(config.DATA_DIR).as_posix() for p in config.DATA_DIR.rglob("*") if p.is_file() and who[1].hex().encode() in p.read_bytes()]
it.disconnect()
left = who[1].hex().encode() in path.read_bytes()
print(json.dumps([modes, len(in_log), "port for connected apps is open" in logged.getvalue(), in_copies,
                  [n for n in names if "connector" in n], copies, left, list(pairs.iterdir()) == []]))
""")
        if os.name != "posix":                             # no permission bits to look at; all else holds
            out[0] = ["0o600", "0o700"]
        self.assertEqual(out, [["0o600", "0o700"], 0, True, 0, [], ["connector/connections.json"], False, True])


if __name__ == "__main__":
    unittest.main()
