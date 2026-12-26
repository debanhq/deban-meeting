"""What is remembered about connected apps: connector/connections.json in the data folder.

The folder and the file are made readable by this account only; they are never
made open first and closed afterwards. They are not part of database backups,
exported archives or the copy made before an upgrade: each of those takes a fixed
list of files, and these are not on it. So putting any of them back cannot bring
back a connection that was revoked.

The key is the same one the other side holds. No public-key signing library comes
with Deban, and one was not added for this.

Meetings are remembered by their uuid, never by row number, so a database put
back from a copy cannot hand one connection another meeting.
"""
import json
import logging
import os
import tempfile
import threading
import time

from . import config

log = logging.getLogger("server.connector")

_lock = threading.RLock()
_state = None


def _folder():
    return config.DATA_DIR / "connector"


def _path():
    return _folder() / "connections.json"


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
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            # Unreadable means nobody is connected: the port stays shut.
            log.warning("Unable to read the list of connections")
            data = {}
        if not isinstance(data, dict):
            data = {}
        connections = {key: value for key, value in (data.get("connections") or {}).items()
                       if isinstance(value, dict) and isinstance(value.get("key"), str)}
        meetings = {key: value for key, value in (data.get("meetings") or {}).items()
                    if isinstance(value, dict) and value.get("connection") in connections}
        _state = {"connections": connections, "meetings": meetings}
    return _state


def _save():
    _ensure_folder()
    fd, temp = tempfile.mkstemp(dir=_folder(), prefix="connections-", suffix=".tmp")  # made with mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(_load(), handle)
        os.replace(temp, _path())
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def reload():
    """For tests and for a start: read the file again."""
    global _state
    with _lock:
        _state = None


def connected() -> bool:
    with _lock:
        return bool(_load()["connections"])


def connections() -> list:
    """For the window's list. Never the keys."""
    with _lock:
        return [{"id": cid, "created_at": c.get("created_at"), "last_used": c.get("last_used")}
                for cid, c in sorted(_load()["connections"].items(), key=lambda item: item[1].get("created_at") or 0)]


def key(connection_id: str):
    with _lock:
        found = _load()["connections"].get(connection_id)
        return bytes.fromhex(found["key"]) if found else None


def add(connection_id: str, secret: bytes):
    with _lock:
        _load()["connections"][connection_id] = {"key": secret.hex(), "created_at": time.time(), "last_used": None}
        _save()


def used(connection_id: str):
    """When it was last used, for the list. Written at most once a minute."""
    with _lock:
        found = _load()["connections"].get(connection_id)
        if found and time.time() - (found.get("last_used") or 0) > 60:
            found["last_used"] = time.time()
            _save()


def revoke(connection_id: str) -> bool:
    """The key and everything that said which meetings were its own."""
    with _lock:
        state = _load()
        if state["connections"].pop(connection_id, None) is None:
            return False
        state["meetings"] = {uuid: m for uuid, m in state["meetings"].items() if m["connection"] != connection_id}
        _save()
        return True


def own(uuid: str, connection_id: str):
    with _lock:
        state = _load()
        if connection_id in state["connections"]:
            state["meetings"][uuid] = {"connection": connection_id, "verdict": None}
            _save()


def owns(connection_id: str, uuid: str) -> bool:
    with _lock:
        found = _load()["meetings"].get(uuid)
        return bool(found) and found["connection"] == connection_id


def owned(connection_id: str) -> list:
    with _lock:
        return [uuid for uuid, m in _load()["meetings"].items() if m["connection"] == connection_id]


def owner_exists(uuid: str) -> bool:
    with _lock:
        return uuid in _load()["meetings"]


def set_verdict(uuid: str, complete: bool, reason: str = ""):
    with _lock:
        found = _load()["meetings"].get(uuid)
        if found:
            found["verdict"] = {"complete": bool(complete), "reason": reason}
            _save()


def verdict(uuid: str):
    with _lock:
        found = _load()["meetings"].get(uuid)
        return dict(found["verdict"]) if found and found.get("verdict") else None
