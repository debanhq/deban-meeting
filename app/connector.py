"""The door for a connected app: the Deban plugin in Orca.

It is a second listener on 127.0.0.1, apart from the window's own service, with
its own few addresses. It is shut unless Deban was started in the background for
the plugin, or an app is already connected, and it shuts again the moment the
last connection is revoked.

What a connected app can do: ask for a meeting to start (someone still has to
agree in Deban's window), and pause, end and read the meetings it started. It has
no way to reach other meetings, recordings, exports, settings or stored keys,
and nothing it sends counts as consent.

Pairing. A one-time secret reaches both sides outside this port: the app writes it
to a file only this account can read, in one fixed folder, and names the file; or
the person copies a code from Deban's window into the app. Each side then proves
it holds the secret, Deban first. The long-term key is derived from it and never
travels. Every later request and every answer is signed with that key.

Nothing here logs a secret, a key, a signature or anything said in a meeting.
"""
import base64
import collections
import hashlib
import hmac
import json
import logging
import os
import pathlib
import re
import secrets
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qsl, urlsplit

from . import APP_VERSION, config, connector_store as store, db, meetings, shell
from .events import bus
from .logging_setup import describe

log = logging.getLogger("server.connector")

API = 1
PORT = 47651
PAIR_SECONDS = 120
CONFIRM_SECONDS = 120
COOLDOWN_SECONDS = 60
COMPETING_COOLDOWN_SECONDS = 10
SKEW_SECONDS = 60
MAX_BODY = 16 * 1024
MAX_HEADERS = 8 * 1024
MAX_CONNECTIONS = 16
DEADLINE_SECONDS = 5.0  # for a whole request to arrive, however it trickles
MAX_NONCES = 2000
MAX_HELLOS = 8
PAGE_LINES = 500

HEX32 = re.compile(r"[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")

PAIR_DIR = None  # set by tests; never read from the environment


def pair_dir() -> pathlib.Path:
    """Where a one-time pairing file must be. Fixed: the request only names a file
    in it. The home folder is asked of the system, not taken from HOME, so
    starting Deban with another environment does not move it."""
    if PAIR_DIR is not None:
        return pathlib.Path(PAIR_DIR)
    if sys.platform == "win32":
        return pathlib.Path(os.environ["LOCALAPPDATA"]) / "Deban-Orca" / "pair"
    import pwd
    home = pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir)
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Deban-Orca" / "pair"
    return home / ".local" / "share" / "deban-orca" / "pair"


def mac(secret: bytes, *parts: str) -> str:
    return hmac.new(secret, "\n".join(parts).encode(), hashlib.sha256).hexdigest()


def derive_key(secret: bytes, pair_id: str, client_nonce: str, server_nonce: str) -> bytes:
    return bytes.fromhex(mac(secret, "deban-connector-key", pair_id, client_nonce, server_nonce))


def pair_code(secret: bytes, pair_id: str, client_nonce: str, server_nonce: str) -> str:
    """Four digits both sides show, so the person can see it is their own request."""
    return f"{int(mac(secret, 'deban-pair-code', pair_id, client_nonce, server_nonce)[:8], 16) % 10000:04d}"


def request_signature(key: bytes, method: str, target: str, when: str, nonce: str, body: bytes) -> str:
    return mac(key, "deban1", method, target, when, nonce, hashlib.sha256(body).hexdigest())


def response_signature(key: bytes, nonce: str, status: int, body: bytes) -> str:
    return mac(key, "deban1-response", nonce, str(status), hashlib.sha256(body).hexdigest())


def read_pair_file(name: str) -> bytes:
    """The secret in the named file, which is deleted as it is read. Anything that
    is not exactly a fresh private file of this account is refused."""
    refused = Refused(403, "pair_file")
    if not isinstance(name, str) or not HEX32.fullmatch(name):
        raise refused
    folder = pair_dir()
    posix = os.name == "posix"
    try:
        info = os.lstat(folder)
        if not stat.S_ISDIR(info.st_mode) or (posix and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
            raise refused
        path = folder / name
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode):  # a link is not followed
            raise refused
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            age = time.time() - info.st_mtime
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not -5 <= age <= PAIR_SECONDS:
                raise refused
            if posix and (info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise refused
            text = handle.read(100).decode("ascii", "replace").strip()
        os.unlink(path)  # one use
    except OSError:
        raise refused from None
    if not HEX64.fullmatch(text):
        raise refused
    return bytes.fromhex(text)


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


def _fields(body: dict, required=(), optional=()):
    """Exactly the named fields. Anything more, a claim of consent among them,
    refuses the request."""
    if not isinstance(body, dict) or set(body) - set(required) - set(optional) or set(required) - set(body):
        raise Refused(400, "fields")
    return body


def _text(body: dict, name: str, pattern) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise Refused(400, "fields")
    return value


class Connector:
    def __init__(self):
        self.lock = threading.RLock()
        self.server = None
        self.port = PORT
        self.opened_at = 0.0
        self._reset()
        self.watching = set()  # meetings of a connection whose lines are still being written
        self._watched_pipeline = None

    def _reset(self):
        self.hellos = collections.OrderedDict()  # pair_id -> what was said so far
        self.waiting = None    # the pairing Deban's window is asking about
        self.results = {}      # pair_id -> how it ended, for the app to read
        self.manual = None     # the code shown in the window
        self.start_request = None
        self.requests = collections.OrderedDict()
        self.cooldown_until = 0.0
        self.notice = ""
        self.nonces = collections.defaultdict(dict)

    # --- open and shut ---

    def start_if_wanted(self, background: bool):
        if background or store.connected():
            return self.open()
        return False

    def open(self) -> bool:
        with self.lock:
            if self.server:
                return True
            try:
                server = _Server(("127.0.0.1", self.port), _Handler)
            except OSError as error:
                log.error("the port for connected apps could not be opened: %s", describe(error))
                return False
            server.connector = self
            self.server = server
            self.opened_at = time.time()
            threading.Thread(target=server.serve_forever, daemon=True, name="connector").start()
            log.info("the port for connected apps is open")
        self._changed()
        return True

    def close(self):
        with self.lock:
            server, self.server = self.server, None
            self._reset()
        if server:
            server.shutdown()
            server.server_close()
            server.drop_all()
            log.info("the port for connected apps is shut")
        self._changed()

    def is_open(self) -> bool:
        return self.server is not None

    # --- what Deban's window is told and may do ---

    def _changed(self):
        bus.publish({"type": "connector"}, store=False)

    def _attention(self, wanted: bool):
        """Asks the Mac app to bring the window forward, or to put it away again."""
        if os.environ.get("MC_CONNECTOR_SIGNAL") != "1" or not shell.from_app() or not hasattr(signal, "SIGUSR1"):
            return
        parent = os.getppid()
        if parent > 1:
            try:
                os.kill(parent, signal.SIGUSR1 if wanted else signal.SIGUSR2)
            except OSError as error:
                log.warning("the app could not be told: %s", describe(error))

    def _expire(self):
        now = time.time()
        if self.waiting and now > self.waiting["expires"]:
            self._end_pair(self.waiting, "expired")
            self.waiting = None
            self._attention(False)
        if self.manual and now > self.manual["expires"]:
            self.manual = None
        if self.start_request and self.start_request["status"] == "waiting" and now > self.start_request["expires"]:
            self.start_request["status"] = "expired"
            self._attention(False)
        for pair_id, hello in list(self.hellos.items()):
            if now > hello["expires"]:
                del self.hellos[pair_id]

    def window_state(self) -> dict:
        with self.lock:
            self._expire()
            start = self.start_request
            return {
                "open": self.is_open(),
                "connections": store.connections(),
                "pair": {"id": self.waiting["id"], "code": self.waiting["code"]} if self.waiting else None,
                "start": {"id": start["id"]} if start and start["status"] == "waiting" else None,
                "manual": ({"code": self.manual["code"], "expires_in": int(self.manual["expires"] - time.time())}
                           if self.manual else None),
                "notice": self.notice,
            }

    def new_manual_code(self):
        with self.lock:
            if not self.is_open():
                return None
            secret = secrets.token_bytes(32)
            self.manual = {"secret": secret, "code": base64.urlsafe_b64encode(secret).decode().rstrip("="),
                           "expires": time.time() + PAIR_SECONDS}
        self._changed()
        return {"code": self.manual["code"], "expires_in": PAIR_SECONDS}

    def _end_pair(self, pair: dict, status: str):
        self.results[pair["id"]] = {"status": status, "secret": pair["secret"], "until": time.time() + PAIR_SECONDS}

    def approve_pair(self, pair_id: str) -> bool:
        with self.lock:
            self._expire()
            pair = self.waiting
            if not pair or pair["id"] != pair_id or not self.is_open():
                return False
            store.add(pair_id, derive_key(pair["secret"], pair_id, pair["client_nonce"], pair["server_nonce"]))
            self._end_pair(pair, "approved")
            self.waiting = None
            log.info("an app was connected")
        self._changed()
        self._attention(False)
        return True

    def deny_pair(self, pair_id: str) -> bool:
        with self.lock:
            pair = self.waiting
            if not pair or pair["id"] != pair_id:
                return False
            self._end_pair(pair, "denied")
            self.waiting = None
            self.cooldown_until = time.time() + COOLDOWN_SECONDS
            log.info("a connection was not allowed")
        self._changed()
        self._attention(False)
        return True

    def revoke(self, connection_id: str) -> bool:
        with self.lock:
            if not store.revoke(connection_id):
                return False
            self.nonces.pop(connection_id, None)
            if self.start_request and self.start_request["connection"] == connection_id:
                self.start_request["status"] = "cancelled"
            last = not store.connected()
        log.info("a connection was revoked")
        if last:
            self.close()
        else:
            self._changed()
        return True

    def confirm_start(self, request_id: str) -> bool:
        """Deban's window says the person agreed. Only the window can reach this:
        it needs the window's token, which no connected app has."""
        with self.lock:
            self._expire()
            request = self.start_request
            if (not request or request["id"] != request_id or request["status"] != "waiting"
                    or store.key(request["connection"]) is None):
                return False
            request["status"] = "starting"
        self._watch_ends()
        try:
            result = self._start_meeting()
        except Exception:
            log.exception("a meeting could not be started for a connected app")
            result = {"error": "failed"}
        with self.lock:
            mid = result.get("meeting_id")
            if mid:
                uuid = db.query_one("SELECT uuid FROM meetings WHERE id=?", (mid,))["uuid"]
                store.own(uuid, request["connection"])
                request.update(status="started", meeting=uuid)
                log.info("meeting %s started for a connected app, after agreement in the window", mid)
            else:
                request.update(status="failed", reason=str(result.get("error") or "failed"))
        self._changed()
        if mid:
            self._attention(False)  # on failure the window stays, to show why
        return True

    def _start_meeting(self) -> dict:
        from . import server
        # The one place consent is set for a connection: here, after the window.
        return server.meeting_start(server.StartIn(consent=True))

    def cancel_start(self, request_id: str) -> bool:
        with self.lock:
            request = self.start_request
            if not request or request["id"] != request_id or request["status"] != "waiting":
                return False
            request["status"] = "denied"
        self._changed()
        self._attention(False)
        return True

    def window_closed(self):
        """Closing the window answers nothing with yes."""
        state = self.window_state()
        if state["pair"]:
            self.deny_pair(state["pair"]["id"])
        if state["start"]:
            self.cancel_start(state["start"]["id"])
        with self.lock:
            self.manual, self.notice = None, ""

    # --- when a connection's meeting ends ---

    def _watch_ends(self):
        """From the first meeting started for a connection, note for each of them
        whether all its lines were written. Done from outside the pipeline."""
        from .pipeline import pipeline
        with self.lock:
            if self._watched_pipeline is pipeline:
                return
            self._watched_pipeline = pipeline
            original = pipeline.end_meeting

            def end_meeting(expected_mid=None, by_user=False, cut_off=None):
                current = pipeline.meeting_id
                row = db.query_one("SELECT uuid FROM meetings WHERE id=?", (current,)) if current else None
                uuid = row["uuid"] if row else None
                if not uuid or not store.owner_exists(uuid):
                    return original(expected_mid=expected_mid, by_user=by_user, cut_off=cut_off)
                events, _ = bus.subscribe()  # before the end, so its report is not missed
                self.watching.add(uuid)
                mid = original(expected_mid=expected_mid, by_user=by_user, cut_off=cut_off)
                if mid is None:
                    bus.unsubscribe(events)
                    self.watching.discard(uuid)
                    return None
                written = threading.Event()
                pipeline.transcribe_q.put((None, None, None, written))  # behind every line of this meeting
                threading.Thread(target=self._judge, daemon=True, name="connector-verdict",
                                 args=(pipeline, uuid, mid, events, written, cut_off, pipeline.quitting)).start()
                return mid

            pipeline.end_meeting = end_meeting

    def _judge(self, pipeline, uuid, mid, events, written, cut_off, quitting):
        title, idle = None, 0
        try:
            while title is None and idle < 3:
                try:
                    event = events.get(timeout=1)
                except Exception:  # queue.Empty
                    idle = idle + 1 if mid not in pipeline.archiving_ids else 0
                    continue
                if event.get("type") == "meeting_done" and event.get("meeting_id") == mid:
                    title = event.get("title") or ""
            heard = written.wait(5)
            row = db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))
            # A meeting that could not be saved properly is reported without a title.
            if not title or not heard or not row or row["status"] != "done":
                store.set_verdict(uuid, False, "error")
            elif cut_off:
                store.set_verdict(uuid, False, cut_off)
            elif quitting:
                store.set_verdict(uuid, False, "quit")
            else:
                store.set_verdict(uuid, True)
        except Exception as error:
            log.warning("could not note how meeting %s ended: %s", mid, describe(error))
        finally:
            bus.unsubscribe(events)
            self.watching.discard(uuid)
            self._changed()

    # --- what a connected app may ask ---

    def _state_of(self, row) -> tuple:
        """(state, reason). Only "final" says the lines are all there and settled."""
        from .pipeline import pipeline
        if pipeline.meeting_id == row["id"] and pipeline.state in ("recording", "paused"):
            return pipeline.state, None
        if row["uuid"] in self.watching or row["id"] in pipeline.archiving_ids:
            return "finishing", None
        verdict = store.verdict(row["uuid"])
        if verdict and verdict["complete"] and row["status"] == "done":
            return "final", None
        # Deban stopped in the middle, or before it could say: never taken as whole.
        return "incomplete", (verdict or {}).get("reason") or "unknown"

    def _own_row(self, connection_id: str, uuid: str):
        row = db.query_one("SELECT * FROM meetings WHERE uuid=?", (uuid,)) if store.owns(connection_id, uuid) else None
        if not row:
            raise Refused(404, "not_found")  # another's meeting looks like none at all
        return row

    def status(self, connection_id: str) -> dict:
        from .pipeline import pipeline
        with self.lock:
            self._expire()
            request = self.start_request
        current = None
        if pipeline.meeting_id and pipeline.state != "idle":
            row = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))
            current = row["uuid"] if row and store.owns(connection_id, row["uuid"]) else None
        pending = request and request["status"] in ("waiting", "starting")
        return {"api": API, "version": APP_VERSION, "ready": bool(pipeline.can_record),
                "loading": bool(pipeline.asr_loading), "busy": pipeline.state != "idle" or bool(pending),
                "meeting": current,
                "request": request["id"] if pending and request["connection"] == connection_id else None}

    def meeting_list(self, connection_id: str) -> dict:
        out = []
        for uuid in store.owned(connection_id):
            row = db.query_one("SELECT * FROM meetings WHERE uuid=?", (uuid,))
            if row:
                state, reason = self._state_of(row)
                out.append({"id": uuid, "title": row["title"], "started_at": row["started_at"],
                            "ended_at": row["ended_at"], "state": state, "reason": reason})
        return {"meetings": sorted(out, key=lambda m: m["started_at"], reverse=True)[:100]}

    def meeting_view(self, connection_id: str, uuid: str, after: int) -> dict:
        from .pipeline import pipeline
        row = self._own_row(connection_id, uuid)
        state, reason = self._state_of(row)  # before the lines: "final" must not be ahead of them
        mid = row["id"]
        running = state in ("recording", "paused")
        lines = db.query("""SELECT id, speaker_id, start_time, text, corrected_text, translation FROM utterances
                            WHERE meeting_id=? AND id>? ORDER BY id LIMIT ?""", (mid, after, PAGE_LINES + 1))
        names = None if running else meetings.speaker_labels(mid)
        own_name = config.get("self_name") or ""

        def speaker(number):
            if number < 0:
                return own_name
            return pipeline.disp(number, mid) if running else names.get(number, "")

        out = {
            "id": uuid, "state": state, "reason": reason, "complete": state == "final",
            "title": row["title"] or (pipeline.live_title() if running else ""),
            "started_at": row["started_at"], "duration": row["duration"],
            "line_count": db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (mid,))["c"],
            "lines": [{"id": u["id"], "at": round(u["start_time"], 2), "speaker": speaker(u["speaker_id"]),
                       "self": u["speaker_id"] < 0, "text": u["corrected_text"] or u["text"],
                       "translation": u["translation"] or ""} for u in lines[:PAGE_LINES]],
            "more": len(lines) > PAGE_LINES,
            "alerts": [{"id": a["id"], "type": a["type"], "by": a["by_speaker"], "question": a["question"],
                        "at": a["created_at"]} for a in db.query(
                "SELECT id, type, by_speaker, question, created_at FROM interventions "
                "WHERE meeting_id=? ORDER BY id DESC LIMIT 20", (mid,))],
        }
        for name in ("summary", "todos", "decisions"):
            try:
                out[name] = [] if running else json.loads(row.get(name) or "[]")
            except ValueError:
                out[name] = []
        return out

    def ask_to_start(self, connection_id: str) -> dict:
        from . import server
        from .pipeline import pipeline
        with self.lock:
            self._expire()
            if not server.DESKTOP_NATIVE_AUDIO:
                raise Refused(409, "unsupported")  # a browser would have to be asked to share its sound
            if not pipeline.can_record:
                raise Refused(409, "not_ready")
            if pipeline.state != "idle" or (self.start_request
                                            and self.start_request["status"] in ("waiting", "starting")):
                raise Refused(409, "busy")
            request = {"id": secrets.token_hex(16), "connection": connection_id, "status": "waiting",
                       "expires": time.time() + CONFIRM_SECONDS}
            self.start_request = request
            self.requests[request["id"]] = request
            while len(self.requests) > 20:
                self.requests.popitem(last=False)
        self._changed()
        self._attention(True)
        return {"request": request["id"], "status": "waiting", "expires_in": CONFIRM_SECONDS}

    def request_view(self, connection_id: str, request_id: str, cancel=False) -> dict:
        with self.lock:
            self._expire()
            request = self.requests.get(request_id)
            if not request or request["connection"] != connection_id:
                raise Refused(404, "not_found")
        if cancel:
            self.cancel_start(request_id)
        return {"request": request_id, "status": request["status"], "meeting": request.get("meeting"),
                "reason": request.get("reason")}

    def control(self, connection_id: str, uuid: str, action: str) -> dict:
        from .pipeline import pipeline
        row = self._own_row(connection_id, uuid)
        if pipeline.meeting_id != row["id"] or pipeline.state == "idle":
            raise Refused(409, "not_running")
        if action == "pause":
            pipeline.pause()
        elif action == "resume":
            pipeline.resume()
        else:
            pipeline.end_meeting(expected_mid=row["id"], by_user=True)
        return {"state": self._state_of(db.query_one("SELECT * FROM meetings WHERE id=?", (row["id"],)))[0]}

    # --- pairing, asked by anything on this computer ---

    def pair_hello(self, body: dict) -> dict:
        _fields(body, required=("nonce",), optional=("file", "manual"))
        client_nonce = _text(body, "nonce", HEX32)
        if ("file" in body) == ("manual" in body) or body.get("manual") not in (None, True):
            raise Refused(400, "fields")
        with self.lock:
            self._expire()
            if time.time() < self.cooldown_until:
                raise Refused(429, "cooling_down")
            if "file" in body:
                secret, manual = read_pair_file(body["file"]), False
            elif self.manual:
                secret, manual = self.manual["secret"], True
            else:
                raise Refused(403, "no_code")
            pair_id, server_nonce = secrets.token_hex(16), secrets.token_hex(16)
            self.hellos[pair_id] = {"id": pair_id, "secret": secret, "manual": manual, "client_nonce": client_nonce,
                                    "server_nonce": server_nonce, "expires": time.time() + PAIR_SECONDS}
            while len(self.hellos) > MAX_HELLOS:
                self.hellos.popitem(last=False)
        return {"pair_id": pair_id, "server_nonce": server_nonce,
                "proof": mac(secret, "deban-pair-server", pair_id, client_nonce, server_nonce)}

    def pair_confirm(self, body: dict) -> dict:
        _fields(body, required=("pair_id", "proof"))
        pair_id, proof = _text(body, "pair_id", HEX32), _text(body, "proof", HEX64)
        competing = False
        with self.lock:
            self._expire()
            pair = self.hellos.get(pair_id)
            if not pair or not hmac.compare_digest(proof, mac(pair["secret"], "deban-pair-client", pair_id,
                                                              pair["client_nonce"], pair["server_nonce"])):
                raise Refused(403, "proof")
            del self.hellos[pair_id]
            if pair["manual"]:
                # The person fetched the code from the window: that was the agreement.
                if not self.manual or self.manual["secret"] != pair["secret"]:
                    raise Refused(403, "no_code")
                self.manual = None
                store.add(pair_id, derive_key(pair["secret"], pair_id, pair["client_nonce"], pair["server_nonce"]))
                self._end_pair(pair, "approved")
                status = "approved"
                log.info("an app was connected with a code from the window")
            elif self.waiting:
                # Two at once: which is the person's cannot be told, so neither is offered.
                self._end_pair(self.waiting, "denied")
                self._end_pair(pair, "denied")
                self.waiting = None
                self.cooldown_until = time.time() + COMPETING_COOLDOWN_SECONDS
                self.notice, status, competing = "competing", "denied", True
                log.warning("two apps asked to connect at once; neither was offered")
            else:
                pair["code"] = pair_code(pair["secret"], pair_id, pair["client_nonce"], pair["server_nonce"])
                pair["expires"] = time.time() + PAIR_SECONDS
                self.waiting, self.notice, status = pair, "", "waiting"
        self._changed()
        if status == "waiting":  # after a collision the window stays, to say why
            self._attention(True)
        return {"status": status, "proof": mac(pair["secret"], "deban-pair-result", pair_id, status)}

    def pair_status(self, body: dict) -> dict:
        _fields(body, required=("pair_id", "proof"))
        pair_id, proof = _text(body, "pair_id", HEX32), _text(body, "proof", HEX64)
        with self.lock:
            self._expire()
            now = time.time()
            self.results = {k: v for k, v in self.results.items() if v["until"] > now}
            if self.waiting and self.waiting["id"] == pair_id:
                secret, status = self.waiting["secret"], "waiting"
            elif pair_id in self.results:
                secret, status = self.results[pair_id]["secret"], self.results[pair_id]["status"]
            else:
                raise Refused(404, "not_found")
        if not hmac.compare_digest(proof, mac(secret, "deban-pair-status", pair_id)):
            raise Refused(403, "proof")
        return {"status": status, "proof": mac(secret, "deban-pair-result", pair_id, status)}

    # --- a request ---

    def authenticate(self, method: str, target: str, headers, body: bytes) -> tuple:
        """(connection id, key, nonce) of a properly signed request made now and
        for the first time. Every failure looks the same from outside."""
        refused = Refused(401, "not_authorised")
        connection_id = headers.get("X-Deban-Conn", "")
        when = headers.get("X-Deban-Time", "")
        nonce = headers.get("X-Deban-Nonce", "")
        signature = headers.get("X-Deban-Sign", "")
        if not (HEX32.fullmatch(connection_id) and HEX32.fullmatch(nonce) and HEX64.fullmatch(signature)
                and re.fullmatch(r"\d{1,12}", when)):
            raise refused
        key = store.key(connection_id)
        if key is None or not hmac.compare_digest(
                signature, request_signature(key, method, target, when, nonce, body)):
            raise refused
        now = time.time()
        # Nothing signed before the port opened: what was used then is not remembered.
        if abs(now - int(when)) > SKEW_SECONDS or int(when) < int(self.opened_at):
            raise Refused(401, "stale")
        with self.lock:
            seen = self.nonces[connection_id]
            if len(seen) >= MAX_NONCES:
                for old, until in list(seen.items()):
                    if until < now:
                        del seen[old]
                if len(seen) >= MAX_NONCES:
                    raise Refused(429, "too_many")
            if nonce in seen:
                raise Refused(401, "replayed")
            seen[nonce] = int(when) + SKEW_SECONDS + 1
        store.used(connection_id)
        return connection_id, key, nonce

    def dispatch(self, method: str, path: str, query: dict, body: dict, connection_id: str) -> dict:
        parts = path.split("/")[2:]  # after "/v1"
        of_meeting = method == "GET" and len(parts) == 2 and parts[0] == "meeting"
        if set(query) - ({"after"} if of_meeting else set()):
            raise Refused(400, "fields")
        if method == "GET":
            if parts == ["status"]:
                return self.status(connection_id)
            if parts == ["meetings"]:
                return self.meeting_list(connection_id)
            if len(parts) == 2 and parts[0] == "meeting" and HEX32.fullmatch(parts[1]):
                after = query.get("after", "0")
                if not re.fullmatch(r"\d{1,15}", after):
                    raise Refused(400, "fields")
                return self.meeting_view(connection_id, parts[1], int(after))
            if len(parts) == 2 and parts[0] == "request" and HEX32.fullmatch(parts[1]):
                return self.request_view(connection_id, parts[1])
        elif method == "POST":
            _fields(body)  # these take nothing: no setting, no claim
            if parts == ["meeting", "start"]:
                return self.ask_to_start(connection_id)
            if len(parts) == 3 and parts[0] == "meeting" and HEX32.fullmatch(parts[1]) \
                    and parts[2] in ("pause", "resume", "end"):
                return self.control(connection_id, parts[1], parts[2])
            if len(parts) == 3 and parts[0] == "request" and HEX32.fullmatch(parts[1]) and parts[2] == "cancel":
                return self.request_view(connection_id, parts[1], cancel=True)
        elif method == "DELETE" and parts == ["connection"]:
            return {"revoked": True}
        raise Refused(404, "not_found")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = os.name != "nt"  # on Windows it would let another program share the port
    request_queue_size = 32

    def __init__(self, address, handler):
        self._open = collections.OrderedDict()  # socket -> has it proved who it is
        self._open_lock = threading.Lock()
        super().__init__(address, handler)

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        with self._open_lock:
            if len(self._open) >= MAX_CONNECTIONS:
                # Make room by dropping the oldest that has proved nothing, so slow
                # strangers cannot keep the connected app out.
                stranger = next((s for s, proved in self._open.items() if not proved), None)
                if stranger is None:
                    self.shutdown_request(request)
                    return
                del self._open[stranger]
                _hang_up(stranger)
            self._open[request] = False
        super().process_request(request, client_address)

    def proved(self, request):
        with self._open_lock:
            if request in self._open:
                self._open[request] = True

    def shutdown_request(self, request):
        with self._open_lock:
            self._open.pop(request, None)
        super().shutdown_request(request)

    def drop_all(self):
        with self._open_lock:
            waiting, self._open = list(self._open), collections.OrderedDict()
        for request in waiting:
            _hang_up(request)

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            log.exception("a request from a connected app failed")


def _hang_up(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class _Handler(BaseHTTPRequestHandler):
    """One request on one connection, answered in JSON. No CORS header is ever
    sent, and anything a browser would add refuses the request."""

    timeout = DEADLINE_SECONDS

    def setup(self):
        super().setup()
        self._deadline = threading.Timer(DEADLINE_SECONDS, _hang_up, (self.connection,))
        self._deadline.daemon = True
        self._deadline.start()

    def finish(self):
        self._deadline.cancel()
        try:
            super().finish()
        except OSError:
            pass

    def version_string(self):
        return "Deban"

    def log_message(self, *args):
        pass  # the request line can name a meeting

    def send_error(self, code, message=None, explain=None):
        self._answer(code, {"error": "bad_request"})

    def _answer(self, status: int, content: dict, key: bytes = None, nonce: str = ""):
        body = json.dumps(content, ensure_ascii=False).encode()
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        if key:
            self.send_header("X-Deban-Sign", response_signature(key, nonce, status, body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")

    def do_DELETE(self):
        self._serve("DELETE")

    def do_OPTIONS(self):
        self._answer(405, {"error": "method"})

    do_PUT = do_PATCH = do_HEAD = do_OPTIONS

    def _serve(self, method: str):
        connector = self.server.connector
        key, nonce, revoke = None, "", None
        try:
            headers = self.headers
            if sum(len(k) + len(v) for k, v in headers.items()) > MAX_HEADERS:
                raise Refused(431, "too_large")
            if headers.get_all("Host") != [f"127.0.0.1:{self.server.server_address[1]}"]:
                raise Refused(421, "misdirected")
            # A browser adds Sec-Fetch-Site to every request here. Not the other
            # Sec-Fetch headers: Node's own fetch, which the plugin may use, sends one.
            if "Origin" in headers or "Sec-Fetch-Site" in headers:
                raise Refused(403, "from_a_web_page")
            if "Transfer-Encoding" in headers:
                raise Refused(400, "bad_request")
            length = headers.get("Content-Length", "0")
            if not re.fullmatch(r"\d{1,9}", length):
                raise Refused(400, "bad_request")
            if int(length) > (MAX_BODY if method == "POST" else 0):
                raise Refused(413, "too_large")
            raw = self.rfile.read(int(length)) if int(length) else b""
            if len(raw) != int(length):
                raise Refused(400, "bad_request")
            self._deadline.cancel()

            address = urlsplit(self.path)
            path = address.path
            if address.scheme or address.netloc or not path.startswith("/v1/"):
                raise Refused(404, "not_found")
            try:
                body = json.loads(raw) if raw else {}
            except (ValueError, RecursionError):
                raise Refused(400, "bad_request") from None

            if path == "/v1/hello" and method == "GET":
                return self._answer(200, {"api": API})
            pairing = {"/v1/pair": connector.pair_hello, "/v1/pair/confirm": connector.pair_confirm,
                       "/v1/pair/status": connector.pair_status}.get(path)
            if pairing and method == "POST":
                return self._answer(200, pairing(body))

            connection_id, key, nonce = connector.authenticate(method, self.path, headers, raw)
            self.server.proved(self.request)
            query = dict(parse_qsl(address.query, keep_blank_values=True))
            content = connector.dispatch(method, path, query, body, connection_id)
            if method == "DELETE":
                revoke = connection_id
            self._answer(200, content, key, nonce)
        except Refused as refusal:
            self._answer(refusal.status, {"error": refusal.reason}, key, nonce)
        except OSError:
            self.close_connection = True
        except Exception:
            log.exception("a request from a connected app failed")
            self._answer(500, {"error": "failed"}, key, nonce)
        finally:
            if revoke:
                # Answered first: revoking the last connection shuts the port.
                threading.Thread(target=connector.revoke, args=(revoke,), daemon=True).start()


connector = Connector()
