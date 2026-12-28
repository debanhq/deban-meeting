"""The desktop app's side of this process: being told to quit, and waiting for an
earlier run to finish writing.

The app keeps a pipe open to this process (MC_PARENT_PIPE). The line "orca" means
the plugin asked for Deban while it was running, "person" that the person opened
a Deban the plugin had started; any other line means the app is quitting; the pipe closing means the app is gone, however it went.
The other way, the Mac app reads this process's output for the words it is told with
(tell_app). Only the app and what it started hold either end."""
import functools
import html
import json
import logging
import os
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import SHOWN_NAME, access, config, localization

# After this long the window also says to quit another Deban, in case one has the data.
PATIENCE_SEC = 30

PAGE = """<!doctype html><meta charset="utf-8"><title>__NAME__</title>
<body style="font:15px -apple-system,'Segoe UI',sans-serif;display:flex;align-items:center;justify-content:center;height:90vh;margin:0;padding:0 40px;color:#334;text-align:center">
<p id="m">%s</p>
<script>
// The service that takes over refuses this question (no token here), so any answer
// that is not "still waiting" means: load the same address again.
setInterval(() => fetch('/api/status', {cache: 'no-store'}).then((r) => r.ok ? r.json() : {}).then((s) => {
  if (!s.waiting) location.reload(); else document.getElementById('m').textContent = s.message
}).catch(() => {}), 1000)
</script>"""


def from_app():
    return os.environ.get("MC_PARENT_PIPE") == "1"


def read_line():
    """One line the app sent. Read from the pipe itself, a byte at a time: what
    follows may be the word to quit, and a buffered reader would swallow it."""
    line = bytearray()
    while True:
        byte = os.read(0, 1)
        if not byte or byte == b"\n":
            return line.decode("ascii", "replace").strip()
        line += byte


def _next_line():
    """The next thing the app says; "" once the pipe has closed."""
    if sys.platform == "win32":
        # A thread blocked reading the pipe can stall the loading of DLLs, so look instead.
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(0))
        waiting = wintypes.DWORD()
        while ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(waiting), None) and not waiting.value:
            time.sleep(0.2)
    return read_line()  # not sys.stdin: a thread inside its lock can abort the exit


def tell_app(word):
    """One word to the Mac app, on a line of its own."""
    try:
        os.write(1, b"\n@deban " + word.encode("ascii") + b"\n")
    except OSError:
        pass  # the app is gone, and the other pipe says so too


def _language():
    # Not config.load(): that can write, and nothing here holds the data yet.
    try:
        kept = json.loads((config.DATA_DIR / "config.json").read_bytes())
        chosen, panel = kept.get("ui_lang") or kept.get("window_lang"), kept.get("plugin_lang")
    except (OSError, ValueError, AttributeError):
        chosen = panel = None
    if panel in ("zh", "zh-Hant", "ja", "en"):
        from .connector import own_copy
        if own_copy():
            return panel
    return chosen or config._system_lang() or "en"


def said_in():
    """The language of a word to the Mac app, before the settings are read."""
    language = _language()
    return language if language in ("zh", "zh-Hant", "ja") else "en"


def when_told_to_quit(then, hurry=lambda: None, vanished=lambda: None,
                      asked_for_the_plugin=lambda: None, opened_by_person=lambda: None,
                      asked_to_end=lambda: None, said_still_there=lambda: None,
                      said_sound=lambda line: None, said_seen=lambda: None, asked_to_resume=lambda: None):
    """then() at the first word to quit or when the pipe closes. hurry() on "now":
    the person will not wait. vanished() when the pipe closes and no such word was
    ever said: nobody chose anything, and there is nobody left to ask. "orca" and
    "person" do not mean quit, nor do "end", "resume", "still" and "seen", chosen in the menu
    bar, or a line starting "sound ", which says whether sound may be recorded."""
    def watch():
        saving = None
        line = True
        said = False
        try:
            while line:
                line = _next_line()
                heard = {"orca": asked_for_the_plugin, "person": opened_by_person,
                         "end": asked_to_end, "resume": asked_to_resume, "still": said_still_there,
                         "seen": said_seen}.get(line)
                if line.startswith("sound "):
                    heard = functools.partial(said_sound, line)
                if heard:
                    try:
                        heard()
                    except Exception:  # never a reason to quit
                        logging.getLogger("server.shell").exception("a word from the app could not be taken")
                    continue
                said = said or bool(line)
                if line == "now":
                    hurry()
                if saving is None:
                    saving = threading.Thread(target=then, daemon=True, name="quit")
                    saving.start()
        finally:
            if not said:
                vanished()
            if saving is None:
                then()
    threading.Thread(target=watch, daemon=True, name="shell-pipe").start()


class _WaitingServer(ThreadingHTTPServer):
    """HTTPServer looks the address it bound up by name before it listens. On some
    Macs that takes half a minute, and until then the app cannot show that it is
    waiting. Nothing here needs the name."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def acquire_when_free(instance, waiting=lambda stage: None):
    """The app was killed and its service is still writing the recording it held, or
    another copy has this data. The window says which until the lock is free; the
    lock itself is not bent. waiting("began"), ("long") after PATIENCE_SEC and
    ("over") tell of it to who has no window to read it in."""
    if instance.acquire():
        waiting("over")  # nothing noted by an earlier run is left standing
        return
    port = int(os.environ.get("MC_PORT") or config.DEFAULTS["port"])
    began = time.monotonic()

    def message():
        key = "waiting_for_save" if time.monotonic() - began < PATIENCE_SEC else "data_in_use"
        return localization.message(key, _language())

    class Waiting(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                # The app's start-up check, answered as the service itself would.
                self.send_response(204)
                if access.instance():
                    self.send_header("X-Deban-Instance", access.instance())
                self.end_headers()
                return
            if self.path == "/api/shell/status":
                # Nothing is recorded here: quitting now loses nothing.
                body, kind = json.dumps({"state": "idle", "archiving": [], "unfinished": 0}), "application/json"
            elif self.path.startswith("/api/status"):
                body, kind = json.dumps({"waiting": True, "message": message()}), "application/json"
            else:
                body, kind = PAGE.replace("__NAME__", html.escape(os.environ.get("MC_APP_NAME") or SHOWN_NAME)) % html.escape(message()), "text/html"
            body = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    server = _WaitingServer(("127.0.0.1", port), Waiting)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    waiting("began")
    long = False
    try:
        while not instance.acquire():
            if not long and time.monotonic() - began >= PATIENCE_SEC:
                long = True
                waiting("long")
            time.sleep(0.3)
    finally:
        server.shutdown()
        server.server_close()
    waiting("over")
