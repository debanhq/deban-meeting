"""The door for a connected app: the Deban plugin in Orca.

It is a second listener on 127.0.0.1, apart from the window's own service, with
its own few addresses. It is shut unless the plugin started Deban, or an app is
already connected, or the plugin asked for a running Deban and left its one-time
file; disconnecting shuts it.

What the connected app can do: ask for a meeting to start, and pause, end and read
the meetings it started. It has no way to reach other meetings, recordings,
exports, settings or stored keys, with these exceptions: it may set whether sound
files are kept, have Deban select one of its meetings' sound files in Finder, and,
the copy the plugin downloaded only, read the ended meetings an earlier connection
of the plugin started in that copy.

Consent to record. A meeting starts once the person has said that everyone agreed:
in Deban's window, or in the app's own page, in which case its request says so.
Deban cannot tell whether a person really pressed there: whoever holds the key can
say it. When and where it was said is kept with the meeting.

What Deban does when the app goes quiet, and when it leaves, is in lifecycle.py.

What the person does in Deban always wins: a pause made there is ended only there,
and after a no there, nothing is asked again until they turn it back on.

Pairing. One app at a time. The app writes a one-time secret to a file only this
account can read, in one fixed folder, and asks once: it names the file and proves
it knows what is in it. A request without that proof changes nothing, so it cannot
take the place of another or disturb it. With it, Deban proves the same back and
asks the person, who compares four digits; they depend on a number Deban draws
after the proof, so every try for chosen digits puts a question on the screen.
The long-term key is derived from the secret and never travels. Every later
request and every answer is signed with that key.

Nothing here logs a secret, a key, a signature or anything said in a meeting.
"""
import collections
import hashlib
import hmac
import itertools
import json
import logging
import os
import pathlib
import re
import secrets
import socket
import socketserver
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qsl, urlsplit

from . import APP_VERSION, config, connector_store as store, db, identity, meetings, shell
from .events import bus
from .lifecycle import Lifecycle
from .logging_setup import describe

log = logging.getLogger("server.connector")

API = 1
PORT = identity.CONNECTOR_PORT
PAIR_SECONDS = 120
CONFIRM_SECONDS = 120
QUIET_SECONDS = 60   # after a request that got no yes
UNAGREED_LIMIT = 2   # such requests in a row, and nothing is asked until turned back on
SKEW_SECONDS = 60
MAX_BODY = 16 * 1024
MAX_HEADERS = 8 * 1024
MAX_CONNECTIONS = 16
DEADLINE_SECONDS = 5.0  # for a whole request to arrive, however it trickles
MAX_NONCES = 2000
PAGE_LINES = 500
PAST_MEETINGS = 100     # as many as the list of earlier meetings gives
REVEAL_GAP_SECONDS = 1  # between two files selected in Finder
LOCALES = ("zh", "zh-Hant", "ja", "en")
TRADITIONAL = ("zh-TW", "zh-HK", "zh-MO")  # and anything under "zh-Hant": all one here
MAYBE_SILENT = ("silent", "reconnecting", "still_silent")  # the computer's sound may not be recorded
ALERT_KINDS = ("RESPOND", "CONSIDER", "ASK", "CONTRIBUTE")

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
        return pathlib.Path(os.environ["LOCALAPPDATA"]) / identity.PAIR_FOLDER / "pair"
    import pwd
    home = pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir)
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / identity.PAIR_FOLDER / "pair"
    return home / ".local" / "share" / identity.PAIR_FOLDER.lower() / "pair"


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


FEATURES = ("consent",        # a meeting may be started with the person's agreement in the request
            "disconnect",     # the app may give up its own connection
            "setup",          # its page can show and ask for what a first meeting needs
            "locale",         # it may say which language its page is in
            "locale_zh_hant",  # that language may be Traditional Chinese
            "saved_audio",    # it may set whether sound files are kept, and have one shown
            "past_meetings",  # it may list what earlier connections started in the plugin's copy
            "pauses",         # a meeting says when it was paused
            "title_by",       # a meeting says who gave its title: "", "auto", "ai" or "user" (titles.py)
            "meeting_language")  # it says what meetings are held in, and a start may name it
SOUND = ("microphone", "computer")
ACCESS = ("granted", "denied", "notAsked", "asking", "unknown")  # as the Mac app says them
SOUND_GAP_SECONDS = 3   # between two of: asking macOS about sound, opening its settings
SOUND_ASK_SECONDS = 60  # a question with no answer by then is taken to be gone
LINE_LANGUAGES = ("zh", "ja", "en")
NAMES, NAME_LENGTH = 10, 20
# How long after the port opens the one-time file named at the start is still taken without
# asking. The plugin that started Deban asks within seconds.
LAUNCH_SECONDS = 60


def own_copy() -> bool:
    """Whether this is the copy the plugin downloaded: the service runs from inside the
    app the plugin keeps beside its pairing files. An app put anywhere else, as one
    installed by hand is, never counts."""
    try:
        kept = pair_dir().parent / "app"
        if kept.is_symlink():  # pointing at wherever another Deban lies
            return False
        return kept.resolve() in pathlib.Path(__file__).resolve().parents
    except (OSError, KeyError):
        return False


def show_in_finder(path: pathlib.Path) -> bool:
    """Deban itself selects the file in Finder. Nothing of it goes to the app."""
    if sys.platform != "darwin":
        return False
    try:
        return subprocess.run(["/usr/bin/open", "-R", str(path)], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _private(info) -> bool:
    """A plain file of this account that nobody else can read, written just now."""
    if not stat.S_ISREG(info.st_mode) or not -5 <= time.time() - info.st_mtime <= PAIR_SECONDS:
        return False
    return os.name != "posix" or (info.st_uid == os.getuid() and not info.st_mode & 0o077)


def pair_file_waiting() -> bool:
    """Whether the app has a one-time file out for Deban to read."""
    try:
        with os.scandir(pair_dir()) as entries:
            return any(HEX32.fullmatch(entry.name) and _private(entry.stat(follow_symlinks=False))
                       for entry in itertools.islice(entries, 200))
    except OSError:
        return False


def read_pair_file(name: str) -> tuple:
    """(secret, path) of the named file. Anything that is not exactly a fresh
    private file of this account is refused. It is left there: only a request that
    proves it knows the secret uses it up."""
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
            if not _private(info) or info.st_nlink != 1:
                raise refused
            text = handle.read(100).decode("ascii", "replace").strip()
    except OSError:
        raise refused from None
    if not HEX64.fullmatch(text):
        raise refused
    return bytes.fromhex(text), path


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


def _one_line(text: str) -> bool:
    """No line break and nothing unseen: no control, formatting or surrogate characters. A
    space of any width is fine, and the two joiners some scripts are written with."""
    return all(unicodedata.category(char) not in ("Cc", "Cf", "Cs", "Zl", "Zp") or char in "\u200c\u200d" for char in text)


def _locale(body: dict):
    """The language the app's page is in, or None where it does not say."""
    said = body.get("locale")
    if isinstance(said, str) and (said in TRADITIONAL or said.startswith("zh-Hant-")):
        said = "zh-Hant"
    if "locale" in body and said not in LOCALES:
        raise Refused(400, "fields")
    return said


def _meeting_language(body: dict):
    """The language the meeting asked for is to be held in, or None where the request
    does not say: then the one kept in the settings holds."""
    if "meeting_language" not in body:
        return None
    said = body["meeting_language"]
    if not isinstance(said, str) or said not in LINE_LANGUAGES:
        raise Refused(400, "fields")
    return said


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
        self.port_busy = False  # the port was wanted and could not be had
        self.plugin_meeting = None  # the last one the window agreed to for the plugin
        self.shown_for_sound = None  # the meeting whose missing sound has brought the window up
        self.called = None  # what Deban brought its window up for by itself: a meeting, or "lines"
        self.lines_said = False  # lines that cannot be written have been told of
        self.came_for = None  # the meeting the window last came for, kept after it has gone again
        self.held_back = {}   # meeting -> (uuid, reason, recording lost): only lines not yet written are against it
        self._window_lock = threading.Lock()  # so that "away again" never follows a newer "come"
        # The one-time file the plugin named when it started Deban: see pair_request.
        named = os.environ.get("MC_ORCA_PAIR", "")
        self.launch_pair = named if HEX32.fullmatch(named) else None
        self.launch_until = None  # set when the port opens
        self.replace_denials = 0  # "don't allow" to another connection while one is kept
        self.sound_access = dict.fromkeys(SOUND, "unknown")  # as the Mac app last said
        self.sound_asked = None              # (which, until when): the question macOS is putting
        self.sound_acted = float("-inf")     # the last time it was asked, or its settings opened
        self.revealed = float("-inf")        # the last time a file was selected in Finder
        self._reset()
        self.lifecycle = Lifecycle(self)
        self.watching = set()  # meetings of a connection whose lines are still being written
        self._watched_pipeline = None

    def _reset(self):
        self.waiting = None   # the pairing Deban's window is asking about
        self.result = None    # how the last pairing ended, for the app to read
        self.used = None      # (file, secret) of that pairing, until it is answered
        self.request = None   # the one request to start a meeting
        self.quiet_until = 0.0
        self.notice = ""
        self.nonces = {}

    # --- open and shut ---

    def start_if_wanted(self, background: bool):
        if background:
            self.lifecycle.start()  # also when the port cannot be had: then it leaves
            if not config.get("desktop_onboarded"):
                self._tell("setup-needed")  # the app may still think first use is behind the person
        if background or store.connected():
            return self.open()
        return False

    def asked_for(self):
        """The plugin started Deban again while it was running. Anything on this
        computer could say so. With a connection the port belongs open, so it is tried
        again (something else may have held it); without one, only the plugin's
        one-time file opens it."""
        self.lifecycle.failure_shown = False  # asked for again: a start-up that failed is shown again
        if store.connected() or pair_file_waiting():
            self.open()

    def open(self) -> bool:
        with self.lock:
            if self.server:
                return True
            try:
                server = _Server(("127.0.0.1", self.port), _Handler)
            except OSError as error:
                log.error("the port for connected apps could not be opened: %s", describe(error))
                self.port_busy = True
                self._changed()  # said in Settings; no question, no window
                return False
            self.port_busy = False
            server.connector = self
            self.server = server
            self.opened_at = time.time()
            if self.launch_pair and self.launch_until is None:
                self.launch_until = self.opened_at + LAUNCH_SECONDS
            threading.Thread(target=server.serve_forever, daemon=True, name="connector").start()
            log.info("the port for connected apps is open")
        self.lifecycle.start()
        self._changed()
        return True

    def close(self):
        with self.lock:
            server, self.server = self.server, None
            self.port_busy = False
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

    def windowless(self) -> bool:
        """The copy the plugin downloaded, until the person opens it: nothing that happens
        puts a window on the screen. The plugin's page, the mark in the menu bar and
        quiet notifications say it."""
        return self.lifecycle.for_plugin and not self.lifecycle.by_person and own_copy()

    def own_copy(self) -> bool:
        return own_copy()

    def pair_dir(self):
        return pair_dir()

    def _attention(self, wanted: bool, card: bool = False):
        """Asks the Mac app to bring the window forward, or to put it away again.
        "card": only a click in this window can answer, so it comes for any copy."""
        if wanted and not card and self.windowless():
            return
        word = "show" if wanted else "hide"
        if not wanted:
            from .pipeline import pipeline
            if pipeline.boot_error:
                return  # the window says why Deban could not start: nothing answered puts it away
            if pipeline.meeting_id not in (None, self.plugin_meeting):
                word = "keep"  # the person's own meeting is running: the window stays with them
                self.called = None
        with self._window_lock:
            if wanted:
                from .pipeline import pipeline
                if pipeline.meeting_id is not None and pipeline.state != "idle":
                    self.called = self.came_for = pipeline.meeting_id
            self._tell(word)
        if word == "hide" and config.get("desktop_onboarded"):
            self._tell("setup-done")  # nor is the window of the plugin's start needed any more

    def _tell(self, word: str):
        """One word to the Mac app, when it is the one listening."""
        if os.environ.get("MC_SHELL_WINDOW") == "1" and shell.from_app():
            shell.tell_app(word)

    def put_away_if_done(self):
        """A window Deban brought up by itself, during a meeting or for lines that could
        not be written, goes again once nothing is wanted of the person. One rule for
        every reason it came; the Mac app leaves it where they have used it."""
        from .pipeline import pipeline
        with self._window_lock:
            if self.called is None or self._wanted(pipeline):
                return
            self.called = None
            self._tell("putaway")

    def say_lines_unwritten(self):
        """Once for as long as it lasts."""
        self.lines_said = True
        self._attention(True)
        with self._window_lock:
            self.called = self.called or "lines"

    def _wanted(self, pipeline) -> bool:
        """Is there still something in the window for the person?"""
        request, life = self.request, self.lifecycle
        if self.waiting or (request and request["status"] in ("waiting", "starting")):
            return True  # a question to be answered
        if pipeline.boot_error or pipeline.unsaved_recording or pipeline.recording_notices or self.notice:
            return True  # said until it has been seen
        if self.lines_said and pipeline.unsaved:
            return True
        if self.called != pipeline.meeting_id or pipeline.state == "idle":
            # The meeting it came for is over, but not put away before all of it has been
            # seen to: writing the recording comes last, and its failure is said there.
            return self.called in pipeline.archiving_ids or bool(self.watching)
        return bool(life.question or (life.away and not life.away["seen"]) or self._sound_missing(pipeline)
                    or pipeline.room_stop)

    SOUND_CALLS = ("waiting", "denied", "unsure", "lost", "stuck", "still_silent")  # said of the computer's sound

    def _sound_missing(self, pipeline) -> bool:
        return pipeline.sound_now["computer"] in self.SOUND_CALLS or bool(pipeline.sound_now["microphone"])

    def sound_trouble(self, meeting_id, word):
        """Sound is not being recorded, or may not be, in a meeting with no window on
        screen: the person has to act, so the window comes, once. All of it back, the
        window goes again, and another failure brings it again."""
        from .pipeline import pipeline
        if meeting_id != self.plugin_meeting:
            return
        if word == "no-room":  # the recording is off for lack of room: the window comes, to say so
            self._attention(True)
            return
        if word != "mic-missing" and word not in tuple("computer-" + kind.replace("_", "-") for kind in self.SOUND_CALLS):
            if not self._sound_missing(pipeline):
                self.shown_for_sound = None
                self.put_away_if_done()
            return
        if meeting_id != self.shown_for_sound:
            self.shown_for_sound = meeting_id
            self._attention(True)

    def _expire(self):
        from .pipeline import pipeline
        now = time.time()
        if self.waiting and now > self.waiting["expires"]:
            pair = self.waiting
            self._end_pair(pair, "expired")
            if pair["replaces"]:
                self.replace_denials += 1                # or it could be put up again and again
                self.quiet_until = now + QUIET_SECONDS  # the connection there is stays as it was
            else:
                self._not_agreed()
            self._attention(False)
        request = self.request
        if request and request["status"] == "waiting":
            if pipeline.state != "idle":
                request["status"] = "cancelled"  # the person began a meeting of their own
                self._attention(False)           # the card goes, the window stays with them
            elif now > request["expires"]:
                request["status"] = "expired"
                self._not_agreed()
                self._attention(False)

    def window_state(self) -> dict:
        with self.lock:
            self._expire()
            request = self.request
            return {
                "open": self.is_open(),
                "connection": store.connection(),
                "pair": {"id": self.waiting["id"], "code": self.waiting["code"],
                         "replaces": self.waiting["replaces"], "own": own_copy()} if self.waiting else None,
                # With a language the app named, the window has none to ask for.
                "start": {"id": request["id"], **({"meeting_language": request["language"]} if request.get("language") else {})}
                         if request and request["status"] == "waiting" else None,
                "stopped": store.stopped(),
                "unsaved": store.revoke_unsaved(),
                "port_busy": self.port_busy,
                "notice": self.notice,
                **{name: value for name, value in self.lifecycle.window_state().items() if value},
            }

    def _end_pair(self, pair: dict, status: str):
        self.result = {"id": pair["id"], "status": status, "secret": pair["secret"],
                       "until": time.time() + PAIR_SECONDS}
        self.waiting = self.used = None

    def approve_pair(self, pair_id: str) -> bool:
        with self.lock:
            self._expire()
            pair = self.waiting
            if not pair or pair["id"] != pair_id or not self.is_open() or (store.connected() and not pair["replaces"]):
                return False
            if pair["replaces"] and self.request and self.request["status"] == "waiting":
                self.request["status"] = "cancelled"  # asked with the key that is being replaced
            saved = store.connect(pair_id, derive_key(pair["secret"], pair_id, pair["client_nonce"], pair["server_nonce"]))
            self._end_pair(pair, "approved" if saved else "failed")
            if saved:
                log.info("an app was connected")
            else:
                self.notice = "not_saved"
        if saved:
            self.speak(pair["locale"])  # allowed: the panel's language from here on
        self._changed()
        if saved:  # otherwise the window stays, to say so
            self._attention(False)
        return True

    def deny_pair(self, pair_id: str) -> bool:
        with self.lock:
            pair = self.waiting
            if not pair or pair["id"] != pair_id:
                return False
            self._end_pair(pair, "denied")
            if pair["replaces"]:  # no to the new one, not to the one there is
                self.replace_denials += 1
                self.quiet_until = time.time() + QUIET_SECONDS
            else:
                store.stop_asking()
            log.info("a connection was not allowed")
        self._changed()
        self._attention(False)
        return True

    def notice_seen(self) -> bool:
        """"OK" on something Deban brought its window up to say."""
        with self.lock:
            self.notice = ""
        self._changed()
        self._attention(False)
        return True

    def end_from_menu(self):
        """"End and save" in the menu bar: the person's, for whichever meeting records."""
        from .pipeline import pipeline
        if pipeline.meeting_id is not None and pipeline.state != "idle":
            pipeline.end_meeting(by_user=True)

    def resume_from_menu(self):
        """"Resume" in the menu bar: the person's, whoever paused."""
        from .pipeline import pipeline
        pipeline.resume()

    def fault_seen(self):
        """"OK" in the menu bar, beside what it said went wrong."""
        self.lifecycle.fault_seen()

    def still_there_from_menu(self):
        """"Keep recording" in the menu bar, the answer to the question it was asked there."""
        self.lifecycle.still_there()

    def end_from_card(self) -> bool:
        """"End meeting" on the card about a meeting the plugin left behind."""
        from .pipeline import pipeline
        ended = self.plugin_meeting is not None and pipeline.end_meeting(expected_mid=self.plugin_meeting, by_user=True)
        if ended:
            self._attention(False)
        return bool(ended)

    def disconnect(self) -> bool:
        """The person's, from Deban's window: the app is out, and stays out until
        they turn the questions back on."""
        with self.lock:
            if self.request and self.request["status"] == "waiting":
                self.request["status"] = "denied"
            saved = store.disconnect()  # the key is gone for this run either way
            log.info("the connected app was disconnected")
        self.close()
        if not saved:
            self.notice = "revoke_unsaved"
            self._changed()
        self._attention(not saved)
        return True

    # --- the language of the app's page, and whether sound files are kept ---

    def speak(self, locale) -> bool:
        """The plugin's page is in this language. Taken by the copy the plugin
        downloaded only; an installed Deban stays in the person's choice."""
        if not locale or not own_copy():
            return False
        if config.get("plugin_lang") != locale:
            try:
                config.update({"plugin_lang": locale})
            except OSError as error:  # it holds for this run
                log.warning("the panel's language could not be saved: %s", describe(error))
            from .pipeline import pipeline
            pipeline.tell_shell()  # the menu bar too, with a meeting going
            pipeline._pub_state()
        return True

    def keep_sound(self, body: dict) -> dict:
        """The person moved the switch on the app's page: the same setting as in
        Deban's window. A meeting already running goes on as it was started."""
        from .pipeline import pipeline
        on = _fields(body, required=("on",))["on"]
        if not isinstance(on, bool):
            raise Refused(400, "fields")
        with pipeline.lock:  # not between a meeting's start and its reading of the setting
            before = config.get("record_audio")
            try:
                cfg = config.update({"record_audio": on})
            except OSError as error:
                config.load()["record_audio"] = before
                log.warning("whether to keep sound files could not be saved: %s", describe(error))
                raise Refused(507, "not_saved") from None
        bus.publish({"type": "settings", **{name: cfg[name] for name in
                     ("src_lang", "out_lang", "max_spk", "record_audio")}}, store=False)
        return {"saves_audio": on}

    # --- what a first meeting needs, shown on the app's page ---

    def sound_is(self, line: str):
        """"sound microphone=granted computer=unknown", from the Mac app."""
        said = dict(part.split("=", 1) for part in line.split()[1:] if "=" in part)
        for which in SOUND:
            if which in said:
                state = said[which] if said[which] in ACCESS else "unknown"
                if self.sound_asked and self.sound_asked[0] == which:
                    if state not in ("notAsked", "unknown"):
                        self.sound_asked = None
                    elif time.monotonic() < self.sound_asked[1]:
                        state = "asking"  # the question is still up: nothing is known yet
                self.sound_access[which] = state

    def setup(self) -> dict:
        self._tell("sound-check")  # said again by the time it is next read
        names = config.get("my_names") or []
        return {"permissions": dict(self.sound_access),
                "names": names if names or config.get("names_asked") else None}

    def setup_change(self, what: str, body: dict) -> dict:
        """The person's click on the app's page: asks macOS through the Mac app, opens
        its settings, or keeps the names others call them."""
        if what == "names":
            names = _fields(body, required=("names",))["names"]
            if not (isinstance(names, list) and len(names) <= NAMES
                    and all(isinstance(name, str) and len(name.strip()) <= NAME_LENGTH and _one_line(name)
                            for name in names)):
                raise Refused(400, "fields")
            config.update({"my_names": names, "names_asked": True})
            self._changed()
            return self.setup()
        which = _fields(body, required=("which",))["which"]
        if which not in SOUND or what not in ("permission", "settings"):
            raise Refused(400, "fields")
        now = time.monotonic()
        with self.lock:  # one at a time, however often the page asks
            if self.sound_asked and now < self.sound_asked[1]:
                raise Refused(429, "asking")
            if now - self.sound_acted < SOUND_GAP_SECONDS:
                raise Refused(429, "not_now")
            self.sound_acted = now
            self.sound_asked = (which, now + SOUND_ASK_SECONDS) if what == "permission" else None
        if what == "permission":
            self.sound_access[which] = "asking"
            self._tell("sound-ask-" + which)
        else:
            self._tell("sound-open-" + which)
        return {"permissions": dict(self.sound_access)}

    def disconnect_by_app(self, connection_id: str) -> dict:
        """The person, on the app's own page: the key stops working at once. Unlike a
        disconnect in Deban's window the app may ask again, which takes a click in that
        window. A meeting of the app's goes on, as one left behind. Where it cannot be
        written nothing changes, and the app is told that."""
        from .pipeline import pipeline
        with self.lock:
            if not store.give_up_connection():
                return {"state": "connected", "saved": False, "recording": False}
            starting = bool(self.request and self.request["status"] == "starting")
            if self.request and self.request["status"] == "waiting":
                self.request["status"] = "cancelled"
            mid = pipeline.meeting_id
            goes_on = mid is not None and mid == self.plugin_meeting and pipeline.state != "idle"
            if goes_on:
                self.lifecycle.cut_off = mid
            log.info("the connected app disconnected itself")
        self._changed()
        return {"state": "disconnected", "saved": True, "recording": goes_on or starting}

    def ask_again(self) -> bool:
        with self.lock:
            saved = store.ask_again()
            if saved:
                self.quiet_until = 0.0
        self._changed()
        return saved

    def confirm_start(self, request_id: str) -> bool:
        """Deban's window says the person agreed. Only the window can reach this:
        it needs the window's token, which no connected app has."""
        with self.lock:
            self._expire()
            request = self.request
            if (not request or request["id"] != request_id or request["status"] != "waiting"
                    or store.key(request["connection"]) is None):
                return False
            request["status"] = "starting"
            store.agreed()
        self._begin(request, "window")
        return True

    def _begin(self, request: dict, via: str):
        """Starts the meeting the person agreed to, in Deban's window or, "panel",
        in the connected app's."""
        self._watch_ends()
        with self.lock:
            if store.key(request["connection"]) is None:  # disconnected meanwhile: that wins
                request["status"] = "cancelled"
                return
        language = request.get("language")
        try:
            result = self._start_meeting(language) if language else self._start_meeting()
        except Exception:
            log.exception("a meeting could not be started for a connected app")
            result = {"error": "failed"}
        with self.lock:
            mid = result.get("meeting_id")
            if mid:
                uuid = db.query_one("SELECT uuid FROM meetings WHERE id=?", (mid,))["uuid"]
                store.own(uuid, request["connection"])
                request.update(status="started", meeting=uuid)
                log.info("meeting %s started for a connected app, after agreement in the %s", mid, via)
            else:
                request.update(status="failed", reason=str(result.get("error") or "failed"))
        if mid:
            try:  # who said consent was obtained, and when: a full disk must not cost the meeting
                # Said by the app's page, it is put down as that connection's, not as though
                # the person had clicked in Deban.
                db.update("meetings", mid, {"consent_at": time.time(), "consent_via": via,
                                            "consent_by": (config.get("self_name") or "") if via == "window" else "",
                                            "consent_app": request["connection"],
                                            "consent_copy": int(own_copy())})
            except Exception as error:
                log.warning("meeting %s: the agreement could not be noted: %s", mid, describe(error))
        self._changed()
        if mid:
            self.plugin_meeting = mid
            if store.key(request["connection"]) is None:
                self.lifecycle.cut_off = mid  # disconnected while capture came up: left behind
            from .pipeline import pipeline
            if pipeline.room_stop:  # not recorded for lack of room: that is said in the window
                self.sound_trouble(mid, "no-room")
            elif via == "window":
                self._attention(False)  # on failure the window stays, to show why

    def _start_meeting(self, language=None) -> dict:
        from . import server
        # The one place consent is set for a connection: here, after the window.
        # Everything else is left out, so the saved settings apply: but for a language
        # the app named. The start saves that, tells the window, and takes it back
        # where no meeting comes of it.
        named = {"meeting_language": language} if language else {}
        return server.meeting_start(server.StartIn(consent=True, **named))

    def _not_agreed(self):
        self.quiet_until = time.time() + QUIET_SECONDS
        store.not_agreed(UNAGREED_LIMIT)

    def hold_start(self, request_id: str) -> bool:
        """The person said yes, and macOS is asking them something first: the
        request does not run out while they answer."""
        with self.lock:
            request = self.request
            if not request or request["id"] != request_id or request["status"] != "waiting":
                return False
            request["expires"] = max(request["expires"], time.time() + 75)
            return True

    def cancel_start(self, request_id: str) -> bool:
        with self.lock:
            request = self.request
            if not request or request["id"] != request_id or request["status"] != "waiting":
                return False
            request["status"] = "denied"
            self._not_agreed()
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
            self.notice = ""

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
            pipeline.sound_trouble = self.sound_trouble
            pipeline.lines_saved = self.lines_written
            pipeline.recording_written_late = self.recording_written

            def end_meeting(expected_mid=None, by_user=False, cut_off=None):
                # Ending a meeting, or quitting, never depends on this succeeding.
                uuid = None
                try:
                    current = pipeline.meeting_id
                    row = db.query_one("SELECT * FROM meetings WHERE id=?", (current,)) if current else None
                    if row and (store.owner_exists(row["uuid"]) or row.get("consent_copy") == 1):
                        uuid = row["uuid"]
                except Exception:
                    log.exception("could not tell whose meeting is ending")
                if not uuid:
                    mid = original(expected_mid=expected_mid, by_user=by_user, cut_off=cut_off)
                    if mid is not None and cut_off:
                        self.lifecycle.cut_short = mid
                    return mid
                events, _ = bus.subscribe()  # before the end, so its report is not missed
                self.watching.add(uuid)
                mid = original(expected_mid=expected_mid, by_user=by_user, cut_off=cut_off)
                if mid is None:
                    bus.unsubscribe(events)
                    self.watching.discard(uuid)
                    return None
                if cut_off:
                    self.lifecycle.cut_short = mid  # its sound stopped: said with nobody there
                if cut_off and self.came_for == mid:
                    # It stopped by itself: the window that came for it says so, also if it
                    # had gone again meanwhile, and is the person's to close.
                    self.called = None
                    self._attention(True)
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
            lost = pipeline.recordings_lost.get(mid)  # None: written; else whether a copy falls short
            if lost is not None:
                self._attention(True)  # a recording that could not be written is told of
            row = db.query_one("SELECT * FROM meetings WHERE id=?", (mid,))  # a column may be missing
            # A meeting that could not be saved properly is reported without a title.
            if not title or not heard or not row or row["status"] != "done" or mid in pipeline.lines_dropped:
                self._note_verdict(uuid, mid, False, "error", lost)
                return
            reason = cut_off or ("quit" if quitting else "")
            if not reason and row.get("missing_audio"):  # written down to the last line, of the sound there was
                reason = "no_computer_sound" if "computer" in row["missing_audio"] else "no_microphone"
            if pipeline._unsaved_of(mid):
                # Not whole while a line waits. Kept, to be judged again when all are in.
                self._note_verdict(uuid, mid, False, "error", lost)
                self.held_back[mid] = (uuid, reason, lost)
                self.lines_written()  # they may have gone in meanwhile
            else:
                self._note_verdict(uuid, mid, not reason, reason, lost)
        except Exception as error:
            log.warning("could not note how meeting %s ended: %s", mid, describe(error))
        finally:
            bus.unsubscribe(events)
            self.watching.discard(uuid)
            self._changed()
            self.put_away_if_done()  # all of it done: at once, not at the watch's next look

    def _note_verdict(self, uuid, mid, complete, reason, lost):
        """How a meeting ended, with its connection and, for one a later connection
        may read, in its own row."""
        store.set_verdict(uuid, complete, reason, recording_lost=lost)
        noted = {"complete": bool(complete), "reason": reason}
        if lost is not None:
            noted["recording"] = "partial" if lost else "copy"
        self._keep_verdict(mid, noted)

    @staticmethod
    def _keep_verdict(mid, noted):
        try:
            db.execute("UPDATE meetings SET consent_verdict=? WHERE id=? AND consent_copy=1", (json.dumps(noted), mid))
        except Exception as error:
            log.warning("could not keep how meeting %s ended: %s", mid, describe(error))

    def recording_written(self, meeting_id):
        """A recording held for lack of room has been written: what was noted of it as
        not there goes, so that it is not said for good."""
        row = db.query_one("SELECT * FROM meetings WHERE id=?", (meeting_id,))
        if row:
            store.forget_recording(row["uuid"])
            noted = store.verdict_of({**row, "uuid": None})  # what the row itself keeps
            if noted and noted.pop("recording", None) is not None:
                self._keep_verdict(meeting_id, noted)
        if meeting_id in self.held_back:
            uuid, reason, _ = self.held_back[meeting_id]
            self.held_back[meeting_id] = (uuid, reason, None)
        self._changed()

    def lines_written(self):
        """A meeting that was held back only for lines the database would not take
        is judged again once every one of them is in it."""
        from .pipeline import pipeline
        for mid in list(self.held_back):
            if pipeline._unsaved_of(mid):
                continue
            held = self.held_back.pop(mid, None)
            if not held:
                continue
            uuid, reason, lost = held
            try:
                self._note_verdict(uuid, mid, not reason, reason, lost)
            except Exception as error:  # told from the thread that writes the lines
                log.warning("could not note that meeting %s is whole: %s", mid, describe(error))
            self._changed()

    # --- what a connected app may ask ---

    def _state_of(self, row) -> tuple:
        """(state, reason). Only "final" says the lines are all there and settled."""
        from .pipeline import pipeline
        if pipeline.meeting_id == row["id"] and pipeline.state in ("recording", "paused"):
            in_deban = pipeline.state == "paused" and not pipeline.paused_by_app
            return pipeline.state, "paused_in_deban" if in_deban else None
        if row["uuid"] in self.watching or row["id"] in pipeline.archiving_ids:
            return "finishing", None
        if row["id"] in self.held_back:
            self.lines_written()  # one may have left the queue without being written: an echo
        verdict = store.verdict_of(row)
        if verdict and verdict["complete"] and row["status"] == "done":
            return "final", None
        # Deban stopped in the middle, or before it could say: never taken as whole.
        return "incomplete", (verdict or {}).get("reason") or "unknown"

    def _own_row(self, connection_id: str, uuid: str, past: bool = False):
        """The row of a meeting of this connection's; "past": or of one that may
        still be read though an earlier connection started it."""
        row = db.query_one("SELECT * FROM meetings WHERE uuid=?", (uuid,))
        if row and (store.owns(connection_id, uuid) or (past and self._past(connection_id, row))):
            return row
        raise Refused(404, "not_found")  # another's meeting looks like none at all

    @staticmethod
    def _past(connection_id: str, row) -> bool:
        """An ended meeting that the plugin's copy started for the plugin, asked for
        in that copy by whatever is connected to it now. A connection is only ever
        made by the plugin's first start or by a click in Deban's window. Meetings
        the person started themselves, or an installed Deban started, never."""
        from .pipeline import pipeline
        return (own_copy() and store.key(connection_id) is not None and row.get("consent_copy") == 1
                and row["status"] != "live" and row["id"] != pipeline.meeting_id)

    def past_meetings(self, connection_id: str) -> dict:
        """The meetings above, newest first. An installed Deban gives none."""
        if not own_copy():
            return {"available": False, "meetings": [], "more": False}
        rows = []
        if db.present("meetings", {"consent_copy": 1}):  # adding the column can fail: a full disk
            rows = db.query("SELECT * FROM meetings WHERE consent_copy=1 AND status!='live' "
                            "ORDER BY started_at DESC, id DESC LIMIT ?", (PAST_MEETINGS + 1,))
        found = [{"id": row["uuid"], "title": row["title"], "title_by": row.get("title_by") or "",
                  "started_at": row["started_at"],
                  "duration": row["duration"], "state": self._state_of(row)[0],
                  "line_count": db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (row["id"],))["c"]}
                 for row in rows[:PAST_MEETINGS] if self._past(connection_id, row)]
        return {"available": True, "meetings": found, "more": len(rows) > PAST_MEETINGS}

    @staticmethod
    def _sound_files(mid) -> list:
        """The sound files of a meeting that are there now, in the data folder."""
        from .exporter import _recordings_here
        folder = (config.DATA_DIR / "audio").resolve()
        return [found for _, found in _recordings_here(mid) if found and found.resolve().parent == folder]

    def reveal(self, connection_id: str, uuid: str) -> dict:
        row = self._own_row(connection_id, uuid, past=True)
        if self._state_of(row)[0] in ("recording", "paused", "finishing"):
            raise Refused(409, "not_yet")
        files = self._sound_files(row["id"])
        if not files:
            raise Refused(409, "no_audio")
        with self.lock:
            if time.monotonic() - self.revealed < REVEAL_GAP_SECONDS:
                raise Refused(429, "not_now")
            self.revealed = time.monotonic()
        if not show_in_finder(files[0]):
            raise Refused(500, "failed")
        return {"revealed": True}

    @staticmethod
    def _problem(error: dict) -> dict:
        """Why Deban could not start, in one of a few words for the app's page. Nothing
        of the error's own text, which can name a folder of the person's."""
        code = error.get("code")
        if code == "backup_failed":
            if error.get("reason") == "space":
                return {"problem": "backup_space", "need_bytes": int(error.get("need") or 0)}
            return {"problem": "backup_failed"}
        if error.get("damaged"):
            return {"problem": "data_damaged"}
        return {"problem": {"db_too_new": "data_too_new", "db_error": "data_error"}.get(code, "unknown")}

    def _holding(self) -> dict:
        """What quitting now would cut short or lose, for a Deban the plugin started
        and nobody has opened, the only one it may quit."""
        from .pipeline import pipeline
        if not self.lifecycle.quittable():
            return {}
        if pipeline.meeting_id is not None and pipeline.state != "idle" and pipeline.only_in_memory():
            return {"holding": "unsaved"}  # quitting would lose it, yes or no
        if pipeline.meeting_id is not None and pipeline.state != "idle":
            return {"holding": "recording"}
        if pipeline.archiving_ids:
            return {"holding": "finishing"}
        if pipeline.recordings_waiting() or pipeline.unsaved:
            return {"holding": "unsaved"}
        return {"holding": None}

    def _fault(self) -> dict:
        """What no window says, for the copy that shows none: the app's page says it."""
        told = self.lifecycle.told_fault
        return {"fault": told[0]} if told and self.windowless() else {}

    def status(self, connection_id: str) -> dict:
        """Nothing here says whether a meeting that is not the app's is running."""
        from .pipeline import pipeline
        with self.lock:
            self._expire()
        current = None
        if pipeline.meeting_id and pipeline.state != "idle":
            row = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))
            current = row["uuid"] if row and store.owns(connection_id, row["uuid"]) else None
        return {"ready": bool(pipeline.can_record), "meeting": current, "models": self._models(),
                # What this Deban takes beyond the first interface, for the app to go by.
                "features": list(FEATURES),
                # A connected AI service whose notice was never answered: nothing is sent to it.
                "ai_pending": bool(pipeline.llm.notice_pending),
                "quittable": self.lifecycle.quittable(),
                # Whether the next meeting's sound is kept in a file.
                "saves_audio": bool(config.get("record_audio")),
                # What meetings are held in: "" where nobody has chosen and the system's
                # language is none of Deban's. It is never guessed for the app.
                "meeting_language": "" if config.get("first_lang") == "none" else config.get("src_lang"),
                # For the app to say, before a meeting, that it has not been given.
                "microphone": self.sound_access["microphone"],
                **self._fault(),
                **self._holding(),
                **({"start_failed": True, **self._problem(pipeline.boot_error)} if pipeline.boot_error else {})}

    def sound(self, connection_id: str) -> dict:
        """Loudness and the one sentence, to be asked a few times a second: no lines, nothing
        of the sound. Of a meeting that is not the app's, not even that there is one."""
        from .pipeline import pipeline
        mid, mine = pipeline.meeting_id, None
        if mid is not None and pipeline.state != "idle":
            row = db.query_one("SELECT uuid FROM meetings WHERE id=?", (mid,))
            mine = row["uuid"] if row and store.owns(connection_id, row["uuid"]) else None
        if not mine:
            lid = pipeline.lid_closed and config.get("mic_enabled")
            return {"meeting": None, "notice": "lid_closed" if lid else None}
        return {"meeting": mine, **pipeline.sound_channels(), "notice": pipeline.sound_notice}

    def _models(self) -> dict:
        from . import models
        from .pipeline import pipeline
        done, total = models.fetched()
        state = pipeline.model_state()
        reason = pipeline.asr_error_reason if state == "failed" and not pipeline.boot_error else ""
        return {"state": state, "done": done, "total": total, **({"reason": reason} if reason else {})}

    def download(self) -> dict:
        """The person pressed "download" in the plugin's panel."""
        from .pipeline import pipeline
        pipeline.release_downloads()
        return {"models": self._models()}

    def quit_for_plugin(self, connection_id: str) -> dict:
        """"End the meeting and quit Deban": only for a Deban the plugin started
        and the person has not opened, and never over a meeting of their own."""
        from .pipeline import pipeline
        if not self.lifecycle.for_plugin:
            raise Refused(409, "not_yours")
        with self.lock:
            self._expire()
            mid = pipeline.meeting_id
            row = db.query_one("SELECT uuid FROM meetings WHERE id=?", (mid,)) if mid else None
            if not self.lifecycle.quittable() or (mid and not (row and store.owns(connection_id, row["uuid"]))):
                raise Refused(409, "in_use")
            if self.request and self.request["status"] == "starting":
                raise Refused(409, "not_now")
            withdrawn = bool(self.request and self.request["status"] == "waiting")
            if withdrawn:
                self.request["status"] = "cancelled"
        if withdrawn:
            self._attention(False)
        if mid:
            pipeline.end_meeting(expected_mid=mid, by_user=True)
        self.lifecycle.quit_asked()
        return {"state": "quitting"}

    def meeting_view(self, connection_id: str, uuid: str, after: int) -> dict:
        from .pipeline import pipeline
        row = self._own_row(connection_id, uuid, past=True)
        state, reason = self._state_of(row)  # before the lines: "final" must not be ahead of them
        mid = row["id"]
        running = state in ("recording", "paused")
        lines = db.query("""SELECT id, speaker_id, unsure, start_time, text, corrected_text, translation, lang FROM utterances
                            WHERE meeting_id=? AND id>? ORDER BY id LIMIT ?""", (mid, after, PAGE_LINES + 1))
        names = None if running else meetings.speaker_labels(mid)
        own_name = config.own_label()

        def speaker(number, unsure=False):
            if unsure:
                return config.unsure_label()
            if number < 0:
                return own_name
            return pipeline.disp(number, mid) if running else names.get(number, "")

        recording = pipeline.recording_result(mid, row)  # the same judgement History shows
        failed = recording["saved"] in ("part", "none")
        copy = pipeline.copy_of(mid) if failed and not running else ""
        out = {
            "id": uuid, "state": state, "reason": reason, "complete": state == "final",
            "recording_failed": failed,  # says nothing about the lines
            "recording_saved": recording["saved"],  # "full", "part", "none", or null while not settled
            "recording_stopped_at": recording["stopped_at"],  # when it stopped during the meeting
            # The part was made from the running copy: recording_stopped_at is then how far it goes.
            "recording_from_copy": recording.get("from_copy", False),
            # Still only in memory: written once there is room, and lost by quitting before.
            "recording_held": pipeline.recording_held(mid),
            **self._fault(),
            # Not there yet, and its running copy is: a later start tries again. The second:
            # the copy stopped before the meeting did, so only the first part can come back.
            "recording_in_copy": bool(copy),
            "recording_copy_partial": copy == "part",
            "unsaved_lines": pipeline._unsaved_of(mid),  # said, and not yet in the database: being tried again
            "missing_audio": [part for part in (row.get("missing_audio") or "").split(",") if part],
            # Only a maybe (others play, zeros arrive), for a meeting going on; nothing to do with missing_audio.
            "computer_silent": mid == pipeline.meeting_id and pipeline.sound_now["computer"] in MAYBE_SILENT,
            "title": row["title"] or (pipeline.live_title() if running else ""),
            "title_by": row.get("title_by") or "",
            "started_at": row["started_at"], "duration": row["duration"],
            "pauses": pipeline.pauses_of(mid, row),
            # As this meeting was started, whatever the setting is now; null for one of an earlier version.
            "saves_audio": None if row.get("record_on") is None else bool(row["record_on"]),
            "has_audio": state not in ("recording", "paused", "finishing") and bool(self._sound_files(mid)),
            "line_count": db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (mid,))["c"],
            "lines": [{"id": u["id"], "at": round(u["start_time"], 2), "speaker": speaker(u["speaker_id"], u["unsure"]),
                       **({"unsure": True} if u["unsure"] else {}),
                       "self": u["speaker_id"] < 0, "text": u["corrected_text"] or u["text"],
                       "translation": u["translation"] or "",
                       **({"lang": u["lang"]} if u["lang"] in LINE_LANGUAGES else {})} for u in lines[:PAGE_LINES]],
            "more": len(lines) > PAGE_LINES,
            # That an alert happened, of which of a few kinds, and at which line. None of
            # its text: that is written with the person's documents and earlier meetings at hand.
            "alerts": [{"id": a["id"], "type": a["type"] if a["type"] in ALERT_KINDS else "",
                        "line": a["utterance_id"], "at": a["created_at"]} for a in db.query(
                "SELECT id, type, utterance_id, created_at FROM interventions "
                "WHERE meeting_id=? ORDER BY id DESC LIMIT 20", (mid,))],
        }
        for name in ("summary", "todos", "decisions"):
            try:
                out[name] = [] if running else json.loads(row.get(name) or "[]")
            except ValueError:
                out[name] = []
        return out

    def ask_to_start(self, connection_id: str, agreed: bool = False, language: str = None) -> dict:
        """Deban's window asks the person before anything records, unless the request
        says they have just agreed where the app shows it ("agreed")."""
        from . import server
        from .pipeline import pipeline
        # A new installation that has yet to be asked, and an app that names no language:
        # Deban's window asks, with the choice in it, whatever the app says of consent.
        if language is None and config.language_to_ask() is not None:
            agreed = False
        with self.lock:
            self._expire()
            if store.key(connection_id) is None:  # disconnected since the signature was checked
                raise Refused(401, "not_authorised")
            if not server.DESKTOP_NATIVE_AUDIO:
                raise Refused(409, "unsupported")  # a browser would have to be asked to share its sound
            if store.stopped():
                raise Refused(403, "turned_off")
            if not pipeline.can_record:
                raise Refused(409, "not_ready")
            # One answer for every other reason, another meeting among them.
            if (pipeline.state != "idle" or time.time() < self.quiet_until
                    or (self.request and self.request["status"] in ("waiting", "starting"))):
                raise Refused(409, "not_now")
            self.request = request = {"id": secrets.token_hex(16), "connection": connection_id,
                                      "status": "starting" if agreed else "waiting",
                                      "expires": time.time() + CONFIRM_SECONDS, "language": language}
            self.lifecycle.quit_wanted = False
            if agreed:
                store.agreed()
        if agreed:
            self._begin(request, "panel")
        else:
            self._changed()
            self._attention(True, card=True)
        return {"request": request["id"], "status": request["status"], "expires_in": CONFIRM_SECONDS}

    def request_view(self, connection_id: str, request_id: str) -> dict:
        with self.lock:
            self._expire()
            request = self.request
            if not request or request["id"] != request_id or request["connection"] != connection_id:
                raise Refused(404, "not_found")
            return {"request": request_id, "status": request["status"], "meeting": request.get("meeting"),
                    "reason": request.get("reason")}

    def control(self, connection_id: str, uuid: str, action: str) -> dict:
        from .pipeline import pipeline
        row = self._own_row(connection_id, uuid)
        if pipeline.meeting_id != row["id"] or pipeline.state == "idle":
            raise Refused(409, "not_running")
        if action == "pause":
            pipeline.pause(by_app=True)
        elif action == "resume":
            if not pipeline.resume(by_app=True) and pipeline.state == "paused":
                raise Refused(409, "paused_in_deban")
        else:
            pipeline.end_meeting(expected_mid=row["id"], by_user=True)
        return {"state": self._state_of(db.query_one("SELECT * FROM meetings WHERE id=?", (row["id"],)))[0]}

    # --- pairing, asked by anything on this computer ---

    def _taken(self):
        """A second request proved it knows the same one-time secret: something else
        has read the file. Neither is offered, the person is told, and nothing new
        is asked for a while. Where the first was connected with no question, that
        connection goes: it cannot be told which of the two was the plugin."""
        if self.waiting:
            self._end_pair(self.waiting, "taken")
        else:
            store.forget_connection()
            self.result["status"] = "taken"
            self.used = None
        self.notice = "taken"
        self.quiet_until = time.time() + QUIET_SECONDS
        log.warning("two programs used one pairing file; nothing was connected")

    def pair_request(self, body: dict) -> dict:
        """The proof comes first. Without it nothing here changes: no file is used
        up, no place is taken and nobody else's pairing is touched.

        Deban's window asks before anything is connected, with one exception: the
        copy the plugin downloaded, started by it with this very file named, while
        nothing has ever been connected. With a connection there already, the
        question is whether to replace it."""
        _fields(body, required=("nonce", "file", "proof"), optional=("locale",))
        locale = _locale(body)
        client_nonce, name = _text(body, "nonce", HEX32), _text(body, "file", HEX32)
        proof = _text(body, "proof", HEX64)

        def proves(secret):
            return hmac.compare_digest(proof, mac(secret, "deban-pair-client", name, client_nonce))

        with self.lock:
            self._expire()
            taken = bool(self.used) and self.used[0] == name and proves(self.used[1])
            auto = False
            if taken:
                self._taken()
            else:
                replaces = store.connected()
                if replaces and self.replace_denials >= UNAGREED_LIMIT:
                    raise Refused(409, "already_connected")
                if store.stopped():
                    raise Refused(403, "turned_off")
                if self.waiting:
                    raise Refused(429, "asking")  # its question is on the screen
                if time.time() < self.quiet_until:
                    raise Refused(429, "not_now")
                if self.launch_until is not None and time.time() > self.launch_until:
                    self.launch_pair = None
                secret, path = read_pair_file(name)
                if not proves(secret):
                    raise Refused(403, "proof")
                try:
                    os.unlink(path)  # one use
                except OSError:
                    raise Refused(403, "pair_file") from None
                named = name == self.launch_pair
                if named:
                    self.launch_pair = None  # once
                auto = named and self.lifecycle.for_plugin and own_copy() and not store.ever_connected()
                pair_id, server_nonce = secrets.token_hex(16), secrets.token_hex(16)
                self.used, self.notice = (name, secret), ""
                if auto:
                    saved = store.connect(pair_id, derive_key(secret, pair_id, client_nonce, server_nonce))
                    self.result = {"id": pair_id, "status": "approved" if saved else "failed", "secret": secret,
                                   "until": time.time() + PAIR_SECONDS}
                    if saved:
                        log.info("the plugin that started Deban was connected")
                else:
                    self.waiting = {"id": pair_id, "secret": secret, "client_nonce": client_nonce,
                                    "server_nonce": server_nonce, "expires": time.time() + PAIR_SECONDS,
                                    "code": pair_code(secret, pair_id, client_nonce, server_nonce),
                                    "replaces": replaces, "locale": locale}
                self.lifecycle.heard()
        if auto:  # connected: before that, nothing of the app's changes Deban
            self.speak(locale)
        self._changed()
        if not auto:
            self._attention(True, card=True)
        if taken:
            raise Refused(409, "taken")
        return {"pair_id": pair_id, "server_nonce": server_nonce,
                "proof": mac(secret, "deban-pair-server", pair_id, client_nonce, server_nonce),
                **({"approved": True} if auto and self.result["status"] == "approved" else {})}

    def pair_status(self, body: dict) -> dict:
        _fields(body, required=("pair_id", "proof"))
        pair_id, proof = _text(body, "pair_id", HEX32), _text(body, "proof", HEX64)
        with self.lock:
            self._expire()
            if self.waiting and self.waiting["id"] == pair_id:
                secret, status = self.waiting["secret"], "waiting"
            elif self.result and self.result["id"] == pair_id and self.result["until"] > time.time():
                secret, status = self.result["secret"], self.result["status"]
            else:
                raise Refused(404, "not_found")
        if not hmac.compare_digest(proof, mac(secret, "deban-pair-status", pair_id)):
            raise Refused(403, "proof")
        self.lifecycle.heard()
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
        if now < self.opened_at:
            self.opened_at = now  # the clock was set back: or every request would look older than the port
        # Nothing signed before the port opened: what was used then is not remembered.
        if abs(now - int(when)) > SKEW_SECONDS or int(when) < int(self.opened_at):
            raise Refused(401, "stale")
        with self.lock:
            seen = self.nonces
            if len(seen) >= MAX_NONCES:
                for old, until in list(seen.items()):
                    # Over, or from before the clock was set back: too far ahead to pass now.
                    if until < now or until > now + 2 * SKEW_SECONDS + 1:
                        del seen[old]
                if len(seen) >= MAX_NONCES:
                    raise Refused(429, "too_many")
            if nonce in seen:
                raise Refused(401, "replayed")
            seen[nonce] = int(when) + SKEW_SECONDS + 1
        self.lifecycle.heard()
        store.used()
        return connection_id, key, nonce

    def dispatch(self, method: str, path: str, query: dict, body: dict, connection_id: str) -> dict:
        parts = path.split("/")[2:]  # after "/v1"
        of_meeting = method == "GET" and len(parts) == 2 and parts[0] == "meeting"
        if set(query) - ({"after"} if of_meeting else set()):
            raise Refused(400, "fields")
        if method == "GET":
            if parts == ["status"]:
                return self.status(connection_id)
            if parts == ["sound"]:
                return self.sound(connection_id)
            if len(parts) == 2 and parts[0] == "meeting" and HEX32.fullmatch(parts[1]):
                after = query.get("after", "0")
                if not re.fullmatch(r"\d{1,15}", after):
                    raise Refused(400, "fields")
                return self.meeting_view(connection_id, parts[1], int(after))
            if len(parts) == 2 and parts[0] == "request" and HEX32.fullmatch(parts[1]):
                return self.request_view(connection_id, parts[1])
            if parts == ["setup"]:
                return self.setup()
            if parts == ["meetings"]:
                return self.past_meetings(connection_id)
        elif method == "POST":
            if parts == ["meeting", "start"]:
                # Nothing but the person's "consent obtained — start", and only as a plain yes.
                if ("consent" in _fields(body, optional=("consent", "locale", "meeting_language"))
                        and body["consent"] is not True):
                    raise Refused(400, "fields")
                language = _meeting_language(body)
                self.speak(_locale(body))  # before the meeting gets its name
                return self.ask_to_start(connection_id, agreed=body.get("consent") is True, language=language)
            if parts == ["locale"]:
                locale = _locale(_fields(body, required=("locale",)))
                return {"applied": self.speak(locale)}
            if parts == ["setup", "saves_audio"]:
                return self.keep_sound(body)
            if len(parts) == 2 and parts[0] == "setup":
                return self.setup_change(parts[1], body)
            _fields(body)  # these take nothing: no setting, no claim
            if parts == ["models", "download"]:
                return self.download()
            if parts == ["quit"]:
                return self.quit_for_plugin(connection_id)
            if parts == ["disconnect"]:
                return self.disconnect_by_app(connection_id)
            if len(parts) == 3 and parts[0] == "meeting" and HEX32.fullmatch(parts[1]) and parts[2] == "reveal":
                return self.reveal(connection_id, parts[1])
            if len(parts) == 3 and parts[0] == "meeting" and HEX32.fullmatch(parts[1]) \
                    and parts[2] in ("pause", "resume", "end"):
                return self.control(connection_id, parts[1], parts[2])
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

    def do_OPTIONS(self):
        self._answer(405, {"error": "method"})

    do_DELETE = do_PUT = do_PATCH = do_HEAD = do_OPTIONS

    def _serve(self, method: str):
        connector = self.server.connector
        key, nonce = None, ""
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
            pairing = {"/v1/pair": connector.pair_request, "/v1/pair/status": connector.pair_status}.get(path)
            if pairing and method == "POST":
                return self._answer(200, pairing(body))

            connection_id, key, nonce = connector.authenticate(method, self.path, headers, raw)
            self.server.proved(self.request)
            query = dict(parse_qsl(address.query, keep_blank_values=True))
            self._answer(200, connector.dispatch(method, path, query, body, connection_id), key, nonce)
        except Refused as refusal:
            self._answer(refusal.status, {"error": refusal.reason}, key, nonce)
        except OSError:
            self.close_connection = True
        except Exception:
            log.exception("a request from a connected app failed")
            self._answer(500, {"error": "failed"}, key, nonce)


connector = Connector()
