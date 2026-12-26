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
pairs = pathlib.Path(tempfile.mkdtemp())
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
    os.fchmod(fd, mode)
    os.write(fd, secret.hex().encode())
    os.close(fd)
    return name

def hello(secret, **how):
    nonce = secrets.token_hex(16)
    status, body, _, _ = raw("POST", "/v1/pair", {"nonce": nonce, **how})
    if status != 200:
        return status, body, nonce
    assert body["proof"] == hm(secret, "deban-pair-server", body["pair_id"], nonce, body["server_nonce"]), "Deban did not prove first"
    return status, body, nonce

def confirm(secret, body, nonce):
    status, answer, _, _ = raw("POST", "/v1/pair/confirm", {"pair_id": body["pair_id"], "proof":
        hm(secret, "deban-pair-client", body["pair_id"], nonce, body["server_nonce"])})
    return status, answer

def pair_status(secret, pair_id):
    status, answer, _, _ = raw("POST", "/v1/pair/status", {"pair_id": pair_id, "proof": hm(secret, "deban-pair-status", pair_id)})
    if status == 200:
        assert answer["proof"] == hm(secret, "deban-pair-result", pair_id, answer["status"])
    return status, answer

def key_from(secret, body, nonce):
    return bytes.fromhex(hm(secret, "deban-connector-key", body["pair_id"], nonce, body["server_nonce"]))

def pair():
    it.open()
    it.cooldown_until = 0
    secret = secrets.token_bytes(32)
    status, body, nonce = hello(secret, file=pair_file(secret))
    assert status == 200, body
    assert confirm(secret, body, nonce)[1]["status"] == "waiting"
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

def settled(who, uuid):
    for _ in range(200):
        view = ask(who, "GET", "/v1/meeting/" + uuid)[1]
        if view["state"] not in ("recording", "paused", "finishing"):
            return view
        time.sleep(0.05)
    return view

def refused_to_connect():
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return False
    except ConnectionRefusedError:
        return True
"""


class Case(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(PRELUDE + code, pathlib.Path(data_dir))


class WhenItIsOpenTests(Case):
    def test_shut_for_someone_who_never_connected_and_writes_nothing(self):
        out = self.run_app("""
opened = it.start_if_wanted(background=False)
print(json.dumps([opened, it.is_open(), refused_to_connect(), (config.DATA_DIR / "connector").exists(),
                  window.get("/api/connector/state").json()]))
""")
        self.assertEqual(out[:4], [False, False, True, False])
        self.assertEqual(out[4], {"open": False, "connections": [], "pair": None, "start": None,
                                  "manual": None, "notice": ""})

    def test_open_in_the_background_start_and_while_connected_then_shut_at_the_last_revoke(self):
        out = self.run_app("""
a = it.start_if_wanted(background=True)
first, second = pair(), pair()
it.close(); store.reload()
b = it.start_if_wanted(background=False)          # an earlier connection: open without the plugin asking
assert window.delete("/api/connector/connections/" + first[0]).status_code == 200
still = it.is_open()
after_one = ask(first, "GET", "/v1/status")[0], ask(second, "GET", "/v1/status")[0]
assert window.delete("/api/connector/connections/" + second[0]).status_code == 200
shut = [it.is_open(), refused_to_connect()]
it.close(); store.reload()
print(json.dumps([a, b, still, after_one, shut, it.start_if_wanted(background=False)]))
""")
        self.assertEqual(out, [True, True, True, [401, 200], [False, True], False])

    def test_an_app_can_disconnect_itself(self):
        out = self.run_app("""
who = pair()
status = ask(who, "DELETE", "/v1/connection")[0]
for _ in range(100):
    if not it.is_open():
        break
    time.sleep(0.05)
print(json.dumps([status, store.connections(), it.is_open()]))
""")
        self.assertEqual(out, [200, [], False])


class RefusedRequestTests(Case):
    def test_unsigned_wrongly_signed_replayed_stale_and_revoked(self):
        out = self.run_app("""
who, other = pair(), pair()
cid, key = who
addresses = [("GET", "/v1/status"), ("GET", "/v1/meetings"), ("GET", "/v1/meeting/" + "0" * 32),
             ("GET", "/v1/request/" + "0" * 32), ("POST", "/v1/meeting/start"),
             ("POST", "/v1/meeting/" + "0" * 32 + "/end"), ("DELETE", "/v1/connection")]
unsigned = sorted({raw(m, p, {} if m == "POST" else None)[0] for m, p in addresses})
results = {}
results["other_key"] = raw("GET", "/v1/status", headers=sign(cid, other[1], "GET", "/v1/status"))[0]
results["other_id"] = raw("GET", "/v1/status", headers=sign(other[0], key, "GET", "/v1/status"))[0]
results["other_path"] = raw("GET", "/v1/meetings", headers=sign(cid, key, "GET", "/v1/status"))[0]
results["other_method"] = raw("DELETE", "/v1/connection", headers=sign(cid, key, "GET", "/v1/connection"))[0]
results["other_body"] = raw("POST", "/v1/meeting/start", b'{"a":1}', sign(cid, key, "POST", "/v1/meeting/start", b"{}"))[0]
results["other_query"] = raw("GET", "/v1/status?x=1", headers=sign(cid, key, "GET", "/v1/status"))[0]
once = sign(cid, key, "GET", "/v1/status")
results["first"] = raw("GET", "/v1/status", headers=once)[0]
results["replayed"] = raw("GET", "/v1/status", headers=once)[1]["error"]
results["old"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status", when=int(time.time()) - 90))[1]["error"]
results["future"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status", when=int(time.time()) + 90))[1]["error"]
before_open = int(it.opened_at) - 2
results["before_open"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status", when=before_open))[1]["error"]
it.revoke(cid)
results["revoked"] = raw("GET", "/v1/status", headers=sign(cid, key, "GET", "/v1/status"))[0]
results["window"] = it.is_open()
print(json.dumps([unsigned, results, pipeline.state, Capture.started]))
""")
        unsigned, results, state, captured = out
        self.assertEqual(unsigned, [401])
        self.assertEqual(results, {"other_key": 401, "other_id": 401, "other_path": 401, "other_method": 401,
                                   "other_body": 401, "other_query": 401, "first": 200, "replayed": "replayed",
                                   "old": "stale", "future": "stale", "before_open": "stale", "revoked": 401,
                                   "window": True})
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
web.append(raw("POST", "/v1/pair", {"nonce": "0" * 32, "manual": True}, {"Origin": "https://example.com"})[0])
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
print(json.dumps([web, hosts, preflight[0], plain_preflight[0], cors, big, elsewhere, raw("GET", "/v1/status", headers=signed())[0]]))
""")
        web, hosts, preflight, plain, cors, big, elsewhere, fine = out
        self.assertEqual(web, [403] * 7)
        self.assertEqual(hosts, [421] * 6)
        self.assertEqual((preflight, plain, cors), (405, 405, []))
        self.assertEqual(big, [413, 413, 431, 400, 413, 400, 405])
        self.assertNotIn(200, elsewhere)
        self.assertEqual(fine, 200)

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
    results[key or name] = hello(secret, file=name)[0]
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
tried(pair_file(secret, mode=0o644), key="readable_by_others")
tried(pair_file(secret, mode=0o660), key="writable_by_group")
old = pair_file(secret); os.utime(pairs / old, (time.time() - 600,) * 2)
tried(old, key="stale")
bad = pair_file(b"short"); tried(bad, key="not_a_secret")
folder_link = secrets.token_hex(16); (pairs / folder_link).mkdir(); tried(folder_link, key="folder")
name = pair_file(secret)
os.chmod(pairs, 0o755); tried(name, key="open_folder"); os.chmod(pairs, 0o700)
real = os.getuid
os.getuid = lambda: real() + 1; tried(name, key="someone_elses"); os.getuid = real
door.PAIR_DIR = pairs.parent / "no-such-folder"; tried(name, key="no_folder"); door.PAIR_DIR = pairs
linked_dir = pathlib.Path(tempfile.mkdtemp()) / "d"; os.symlink(pairs, linked_dir)
door.PAIR_DIR = linked_dir; tried(name, key="linked_folder"); door.PAIR_DIR = pairs
tried(name, key="good")
results["used_up"] = hello(secret, file=name)[0]
results["gone"] = not (pairs / name).exists()
results["both"] = raw("POST", "/v1/pair", {"nonce": "0" * 32, "file": "0" * 32, "manual": True})[0]
results["claims"] = raw("POST", "/v1/pair", {"nonce": "0" * 32, "manual": True, "approved": True})[0]
results["no_code"] = raw("POST", "/v1/pair", {"nonce": "0" * 32, "manual": True})[0]
print(json.dumps([results, store.connections(), it.window_state()["pair"]]))
""")
        results, connections, asked = out
        good = {"good": 200, "used_up": 403, "gone": True, "target_kept": True, "both": 400, "claims": 400, "no_code": 403}
        for name, value in results.items():
            self.assertEqual(value, good.get(name, 403), name)
        self.assertEqual((connections, asked), ([], None))

    def test_nothing_is_connected_without_the_click_or_the_proof(self):
        out = self.run_app("""
it.open()
secret = secrets.token_bytes(32)
_, body, nonce = hello(secret, file=pair_file(secret))
wrong = confirm(secrets.token_bytes(32), body, nonce)[0]
status, answer = confirm(secret, body, nonce)
state = window.get("/api/connector/state").json()
code = int(hm(secret, "deban-pair-code", body["pair_id"], nonce, body["server_nonce"])[:8], 16) % 10000
before = raw("GET", "/v1/status", headers=sign(body["pair_id"], key_from(secret, body, nonce), "GET", "/v1/status"))[0]
outsider = [stranger.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code,
            raw("POST", f"/api/connector/pair/{body['pair_id']}/approve", {})[0],
            raw("POST", f"/v1/pair/{body['pair_id']}/approve", {})[0]]
denied = window.post(f"/api/connector/pair/{body['pair_id']}/deny").status_code
told = pair_status(secret, body["pair_id"])[1]["status"]
late = window.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code
cooling = hello(secret, file=pair_file(secret))[0]
print(json.dumps([wrong, status, answer["status"], state["pair"]["code"] == "%04d" % code, before, outsider, denied, told, late, cooling, store.connections()]))
""")
        self.assertEqual(out, [403, 200, "waiting", True, 401, [401, 404, 401], 200, "denied", 409, 429, []])

    def test_two_at_once_connect_neither(self):
        out = self.run_app("""
it.open()
one, two = secrets.token_bytes(32), secrets.token_bytes(32)
_, first, n1 = hello(one, file=pair_file(one))
_, second, n2 = hello(two, file=pair_file(two))
a = confirm(one, first, n1)[1]["status"]
b = confirm(two, second, n2)[1]["status"]
state = window.get("/api/connector/state").json()
approved = [window.post(f"/api/connector/pair/{p['pair_id']}/approve").status_code for p in (first, second)]
told = [pair_status(one, first["pair_id"])[1]["status"], pair_status(two, second["pair_id"])[1]["status"]]
print(json.dumps([a, b, state["pair"], state["notice"], approved, told, store.connections()]))
""")
        self.assertEqual(out, ["waiting", "denied", None, "competing", [409, 409], ["denied", "denied"], []])

    def test_a_question_left_unanswered_runs_out_and_closing_the_window_is_no(self):
        out = self.run_app("""
it.open()
door.PAIR_SECONDS = 0.5
secret = secrets.token_bytes(32)
_, body, nonce = hello(secret, file=pair_file(secret))
confirm(secret, body, nonce)
time.sleep(0.8)
late = window.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code
door.PAIR_SECONDS = 120
told = pair_status(secret, body["pair_id"])[1]["status"]
it.cooldown_until = 0
_, body, nonce = hello(secret, file=pair_file(secret))
confirm(secret, body, nonce)
window.post("/api/connector/window-closed")
closed = [pair_status(secret, body["pair_id"])[1]["status"], window.post(f"/api/connector/pair/{body['pair_id']}/approve").status_code]
print(json.dumps([late, told, closed, store.connections()]))
""")
        self.assertEqual(out, [409, "expired", ["denied", 409], []])

    def test_a_code_from_the_window_works_once(self):
        out = self.run_app("""
import base64
it.open()
assert stranger.post("/api/connector/manual-code").status_code == 401
code = window.post("/api/connector/manual-code").json()["code"]
secret = base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))
wrong = secrets.token_bytes(32)
_, body, nonce = hello(secret, manual=True)
guess = confirm(wrong, body, nonce)[0]
status, answer = confirm(secret, body, nonce)
who = (body["pair_id"], key_from(secret, body, nonce))
works = ask(who, "GET", "/v1/status")[0]
again = hello(secret, manual=True)[0]
print(json.dumps([len(secret), guess, answer["status"], works, again, window.get("/api/connector/state").json()["manual"]]))
""")
        self.assertEqual(out, [32, 403, "approved", 200, 403, None])


class ConsentTests(Case):
    def test_nothing_records_until_the_window_says_yes_whatever_the_app_sends(self):
        out = self.run_app("""
who = pair()
consent.set_recording_notice(False)   # the person's own reminder is off: the plugin still asks
claims = [ask(who, "POST", "/v1/meeting/start", body)[0] for body in
          ({"consent": True}, {"confirmed": True}, {"record": True}, {"mic": True})]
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
told = ask(who, "GET", "/v1/request/" + asked["request"])[1]["status"]
# Closing the window, running out of time and withdrawing are all no.
_, asked = ask(who, "POST", "/v1/meeting/start", {})
window.post("/api/connector/window-closed")
closed = [ask(who, "GET", "/v1/request/" + asked["request"])[1]["status"], window.post(f"/api/connector/start/{asked['request']}/confirm").status_code]
door.CONFIRM_SECONDS = 0.3
_, asked = ask(who, "POST", "/v1/meeting/start", {})
time.sleep(0.6)
expired = [window.post(f"/api/connector/start/{asked['request']}/confirm").status_code, ask(who, "GET", "/v1/request/" + asked["request"])[1]["status"]]
door.CONFIRM_SECONDS = 120
_, asked = ask(who, "POST", "/v1/meeting/start", {})
withdrawn = [ask(who, "POST", f"/v1/request/{asked['request']}/cancel", {})[1]["status"], window.post(f"/api/connector/start/{asked['request']}/confirm").status_code]
_, asked = ask(who, "POST", "/v1/meeting/start", {})
it.revoke(who[0])
revoked = window.post(f"/api/connector/start/{asked['request']}/confirm").status_code
print(json.dumps([claims, pending_after_claims, status, waiting, second, outsiders, cancelled, late, told, closed, expired, withdrawn, revoked,
                  pipeline.state, Capture.started, db.query_one("SELECT COUNT(*) c FROM meetings")["c"]]))
""")
        self.assertEqual(out, [[400] * 5, None, 200, ["idle", 0, 0], "busy", [401, 404, 404], 200, 409, "denied",
                               ["denied", 409], [409, "expired"], ["denied", 409], 409, "idle", [], 0])

    def test_one_yes_starts_one_meeting(self):
        out = self.run_app("""
who = pair()
uuid = start(who)
request = next(iter(it.requests))
again = window.post(f"/api/connector/start/{request}/confirm").status_code
busy = ask(who, "POST", "/v1/meeting/start", {})[1]["error"]
print(json.dumps([pipeline.state, len(Capture.started), again, busy, ask(who, "GET", "/v1/status")[1]["meeting"] == uuid]))
""")
        self.assertEqual(out, ["recording", 1, 409, "busy", True])


class OwnMeetingsOnlyTests(Case):
    def test_another_meeting_looks_like_no_meeting(self):
        out = self.run_app("""
mine, theirs = pair(), pair()
# One started in Deban's window, one by the other connection.
assert window.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
window_uuid = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"]
db.insert("utterances", {"meeting_id": pipeline.meeting_id, "speaker_id": 0, "start_time": 1, "ts": time.time(), "text": "WINDOWSECRET"})
while_window = ask(mine, "GET", "/v1/status")[1]
reach = [ask(mine, "GET", "/v1/meeting/" + window_uuid)[0]] + [ask(mine, "POST", f"/v1/meeting/{window_uuid}/{a}", {})[0] for a in ("pause", "resume", "end")]
still = pipeline.state
window.post("/api/meeting/end")
other_uuid = start(theirs)
say(other_uuid, "THEIRSECRET")
while_theirs = ask(mine, "GET", "/v1/status")[1]
reach += [ask(mine, "GET", "/v1/meeting/" + other_uuid)[0]] + [ask(mine, "POST", f"/v1/meeting/{other_uuid}/{a}", {})[0] for a in ("pause", "end")]
listed = ask(mine, "GET", "/v1/meetings")[1]["meetings"]
own_list = [m["id"] == other_uuid for m in ask(theirs, "GET", "/v1/meetings")[1]["meetings"]]
numbers = ask(mine, "GET", "/v1/meeting/1")[0]
ask(theirs, "POST", f"/v1/meeting/{other_uuid}/end", {})
print(json.dumps([while_window["busy"], while_window["meeting"], reach, still, while_theirs["meeting"], while_theirs["request"], listed, own_list, numbers]))
""")
        self.assertEqual(out, [True, None, [404] * 7, "recording", None, None, [], [True], 404])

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
pipeline.shutdown()
results["quit"] = settled(who, uuid)
pipeline.quitting = False
# Deban went away in the middle: the next start closes the meeting.
uuid = start(who); say(uuid, "x")
pipeline.state, pipeline.meeting_id = "idle", None
pipeline._close_left_open([])
results["crashed"] = ask(who, "GET", "/v1/meeting/" + uuid)[1]
store.reload()  # what is remembered is on disk
again = {m["id"]: m["state"] for m in ask(who, "GET", "/v1/meetings")[1]["meetings"]}
print(json.dumps([{k: [v["state"], v["complete"], v["reason"]] for k, v in results.items()}, sorted(set(again.values()))]))
""")
        results, states = out
        self.assertEqual(results, {name: ["incomplete", False, reason] for name, reason in
                                   (("interrupted", "interrupted"), ("stalled", "stalled"), ("error", "error"),
                                    ("quit", "quit"), ("crashed", "unknown"))})
        self.assertEqual(states, ["incomplete"])


class NothingSecretLeavesTests(Case):
    def test_keys_secrets_and_words_are_not_in_logs_backups_or_exports(self):
        out = self.run_app("""
from app import exporter
it.open()
secret = secrets.token_bytes(32)
_, body, nonce = hello(secret, file=pair_file(secret))
confirm(secret, body, nonce)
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
copies = [str(p.relative_to(config.DATA_DIR)) for p in config.DATA_DIR.rglob("*") if p.is_file() and who[1].hex().encode() in p.read_bytes()]
it.revoke(who[0])
left = who[1].hex().encode() in path.read_bytes()
print(json.dumps([modes, len(in_log), "port for connected apps is open" in logged.getvalue(), in_copies,
                  [n for n in names if "connector" in n], copies, left, list(pairs.iterdir()) == []]))
""")
        self.assertEqual(out, [["0o600", "0o700"], 0, True, 0, [], ["connector/connections.json"], False, True])


if __name__ == "__main__":
    unittest.main()
