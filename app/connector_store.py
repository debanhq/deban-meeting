"""What is remembered about connected apps: connector/connections.json in the data folder.

The folder and the file are made readable by this account only; they are never
made open first and closed afterwards. They are not part of database backups,
exported archives or the copy made before an upgrade: each of those takes a fixed
list of files, and these are not on it. So putting any of them back cannot bring
back a connection that was revoked.

The key is the same one the other side holds. No public-key signing library comes
with Deban, and one was not added for this.

Only one app can be connected at a time; a new one is possible after the old one
is disconnected. Meetings are remembered by their uuid, never by row number, so a
database put back from a copy cannot hand the app another meeting.

Also remembered: that the person said no in Deban. Until they turn it back on in
Settings, nothing a connected app does brings up a question again.

And that something has been connected before, or been asked about and refused.
The copy of Deban the plugin downloaded takes its first connection without a
question only where neither has happened.
"""
import ctypes
import json
import logging
import os
import plistlib
import re
import sys
import tempfile
import threading
import time

from . import config
from .logging_setup import describe

log = logging.getLogger("server.connector")

_lock = threading.RLock()
_state = None
_revoke_unsaved = False  # a disconnect the file still does not know about


def _folder():
    return config.DATA_DIR / "connector"


def _path():
    return _folder() / "connections.json"


def _leave_out_of_backups(path):
    """Marks the file so that Time Machine does not copy the key in it. The mark is on the
    file itself and needs no leave of anyone."""
    if sys.platform != "darwin":
        return
    value = plistlib.dumps("com.apple.backupd", fmt=plistlib.FMT_BINARY)
    setxattr = ctypes.CDLL(None, use_errno=True).setxattr
    setxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    if setxattr(os.fsencode(path), b"com.apple.metadata:com_apple_backup_excludeItem", value, len(value), 0, 0):
        log.warning("the list of connections could not be left out of backups: error %d", ctypes.get_errno())


def _ensure_folder():
    config.ensure_dirs()
    folder = _folder()
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        if folder.is_symlink() or not folder.is_dir():
            raise OSError("the connector folder is not a folder")
        if os.name == "posix":
            os.chmod(folder, 0o700)


def _load():
    global _state
    if _state is None:
        try:
            data = json.loads(_path().read_text(encoding="utf-8"))
            _leave_out_of_backups(_path())  # one written by a version from before the mark
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            # Unreadable means nobody is connected: the port stays shut. Whether there
            # ever was a connection is not known, so the next one is asked about.
            log.warning("Unable to read the list of connections")
            data = {"ever": True}
        if not isinstance(data, dict):
            data = {}
        connection = data.get("connection")
        if not (isinstance(connection, dict) and isinstance(connection.get("id"), str)
                and re.fullmatch(r"[0-9a-f]{64}", str(connection.get("key")))):
            connection = None
        meetings = data.get("meetings") if connection else None
        refusals = data.get("refusals")
        _state = {"connection": connection,
                  "meetings": {key: value for key, value in meetings.items() if isinstance(value, dict)}
                  if isinstance(meetings, dict) else {},
                  "stopped": data.get("stopped") is True,
                  "ever": data.get("ever") is True or connection is not None,
                  "refusals": refusals if isinstance(refusals, int) else 0}
    return _state


def _write(state) -> bool:
    """Whether it is on disk. A full disk or a folder that cannot be written is
    said in the log, never raised: a meeting must not fail over this list."""
    global _revoke_unsaved
    try:
        _ensure_folder()
        fd, temp = tempfile.mkstemp(dir=_folder(), prefix="connections-", suffix=".tmp")  # made with mode 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle)
            _leave_out_of_backups(temp)  # each write makes a new file, and the mark goes with it
            os.replace(temp, _path())
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    except OSError as error:
        log.warning("Unable to save the list of connections: %s", describe(error))
        return False
    _revoke_unsaved = False
    return True


def _save() -> bool:
    """For what takes something away or only notes something: it holds in this
    run even if it cannot be written."""
    return _write(_load())


def _save_first(**changes) -> bool:
    """For what gives something: nothing is given unless it could be written."""
    global _state
    state = {**_load(), **changes}
    if not _write(state):
        return False
    _state = state
    return True


def reload():
    """For tests and for a start: read the file again."""
    global _state, _revoke_unsaved
    with _lock:
        _state, _revoke_unsaved = None, False


def connected() -> bool:
    with _lock:
        return bool(_load()["connection"])


def connection():
    """For the window. Never the key."""
    with _lock:
        found = _load()["connection"]
        return {"created_at": found.get("created_at"), "last_used": found.get("last_used")} if found else None


def key(connection_id: str):
    with _lock:
        found = _load()["connection"]
        return bytes.fromhex(found["key"]) if found and found["id"] == connection_id else None


def connect(connection_id: str, secret: bytes) -> bool:
    with _lock:
        return _save_first(connection={"id": connection_id, "key": secret.hex(), "created_at": time.time(),
                                       "last_used": None}, meetings={}, refusals=0, ever=True)


def ever_connected() -> bool:
    with _lock:
        return _load()["ever"]


def give_up_connection() -> bool:
    """The app's own disconnect: done only where it can be written, or a restart would
    bring back a key the app has by then thrown away."""
    with _lock:
        return _save_first(connection=None, meetings={})


def forget_connection() -> bool:
    """The key stops working at once, and with it what said which meetings were its
    own. Unlike a disconnect in Deban's window, it may ask to be connected again,
    which takes a click there. False: the file still has it."""
    with _lock:
        _load().update(connection=None, meetings={})
        return _save()


def used():
    """When it was last used, for Settings. Written at most once a minute."""
    with _lock:
        found = _load()["connection"]
        if found and time.time() - (found.get("last_used") or 0) > 60:
            found["last_used"] = time.time()
            _save()


def disconnect() -> bool:
    """The key and everything that said which meetings were its own go at once;
    nothing is asked again until turned back on. False: the file still has them,
    so a restart would bring the connection back."""
    global _revoke_unsaved
    with _lock:
        _load().update(connection=None, meetings={}, stopped=True)
        saved = _save()
        _revoke_unsaved = not saved
        return saved


def revoke_unsaved() -> bool:
    return _revoke_unsaved


def stopped() -> bool:
    with _lock:
        return _load()["stopped"]


def stop_asking():
    with _lock:
        # Asked and answered: allowed to ask again, it asks, and connects nothing by itself.
        _load().update(stopped=True, ever=True)
        _save()


def ask_again() -> bool:
    with _lock:
        return _save_first(stopped=False, refusals=0)


def not_agreed(limit: int):
    """A request to start ended without a yes. So many in a row stop the questions."""
    with _lock:
        state = _load()
        state["refusals"] += 1
        if state["refusals"] >= limit:
            state["stopped"] = True
        _save()


def agreed():
    with _lock:
        if _load()["refusals"]:
            _load()["refusals"] = 0
            _save()


def own(uuid: str, connection_id: str):
    with _lock:
        if key(connection_id) is not None:
            _load()["meetings"][uuid] = {"verdict": None}
            _save()


def owns(connection_id: str, uuid: str) -> bool:
    with _lock:
        return key(connection_id) is not None and uuid in _load()["meetings"]


def owner_exists(uuid: str) -> bool:
    with _lock:
        return uuid in _load()["meetings"]


def set_verdict(uuid: str, complete: bool, reason: str = "", recording_lost=None):
    with _lock:
        found = _load()["meetings"].get(uuid)
        if found:
            found["verdict"] = {"complete": bool(complete), "reason": reason}
            if recording_lost is not None:
                found["verdict"]["recording"] = "partial" if recording_lost else "copy"
            _save()


def forget_recording(uuid: str):
    with _lock:
        found = _load()["meetings"].get(uuid)
        if found and found.get("verdict", {}).pop("recording", None) is not None:
            _save()


def verdict(uuid: str):
    with _lock:
        found = _load()["meetings"].get(uuid)
        return dict(found["verdict"]) if found and found.get("verdict") else None


def verdict_of(row: dict):
    """The same, or else what the meeting's own row keeps of it, for a meeting whose
    connection is gone."""
    noted = verdict(row.get("uuid"))
    if noted:
        return noted
    try:
        kept = json.loads(row.get("consent_verdict") or "null")
    except ValueError:
        return None
    return kept if isinstance(kept, dict) else None
