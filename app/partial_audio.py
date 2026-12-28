"""A copy on disk of the sound a meeting is recording, so that a crash loses seconds
and not the meeting.

Nothing about the finished recording changes: it is still mixed from what is held
in memory and written when the meeting ends. Beside that, each block is appended
to a raw file as it arrives. The copy is deleted once the recording is written and
listed; if Deban goes away first, the next start makes the recording from it.
Where there is no copy, a note of the recording's name is left the same way while
it is written, so that a full disk cannot leave a file that no meeting lists.

Only a meeting that saves recordings gets one. With that setting off, not a byte
of sound reaches the disk.

    recording-unfinished/meeting-<id>-<n>/
        meta.json   which meeting, and the recording's name once it has one
        sys.s16     mono 16-bit at the service's sample rate, appended to
        mic.s16

About 230 MB an hour for the two. It stops, and the window says so, when less
than MIN_FREE is left: the finished recording (about 115 MB an hour, written when
the meeting ends) and the database need that room more than the copy does. Further
down, at disk_room.STOP_LINE, the recording itself stops too.
"""
import json
import logging
import os
import pathlib
import re
import shutil
import threading
import time

import numpy as np

from . import config
from .audio.base import SAMPLE_RATE
from .logging_setup import describe

log = logging.getLogger("recorder")

FOLDER = "recording-unfinished"
CHANNELS = ("sys", "mic")
SYNC_SEC = 5  # what a power cut may lose; a crash of Deban alone loses nothing written
MIN_FREE = 2 * 1024 ** 3  # room for ten hours of finished recording and the database
# A recording being written when Deban stopped, under the only name it is ever written as.
TEMP = re.compile(r"meeting-(\d+)(?:-p\d+)?\.wav\.tmp")


def root() -> pathlib.Path:
    return config.DATA_DIR / FOLDER


def low_on_space() -> bool:
    try:
        return shutil.disk_usage(config.DATA_DIR).free < MIN_FREE
    except OSError:
        return False


class Left:
    """A copy on disk that nothing is being added to."""

    def __init__(self, folder, meta):
        self.folder, self.meta = folder, meta

    def close(self):
        pass

    def naming(self, name: str):
        """The recording is about to be written under this name. Noted first, so a
        stop between writing it and listing it cannot make a second copy."""
        self.meta["final"] = name
        try:
            _write_meta(self.folder, self.meta)
        except OSError as error:
            log.warning("could not note the recording's name: %s", describe(error))

    def discard(self):
        self.close()
        _remove(self.folder)


def note(meeting_id: int, uuid: str, start_off: float):
    """For a recording that has no copy: says under which name it is being written.
    None where not even that can be written."""
    try:
        folder = _new_folder(meeting_id)
    except OSError:
        return None
    meta = {"meeting_id": meeting_id, "uuid": uuid, "start_off": start_off, "final": None}
    try:
        _write_meta(folder, meta)
    except OSError:
        _remove(folder)  # made just now, and says nothing
        return None
    return Left(folder, meta)


def _new_folder(meeting_id: int) -> pathlib.Path:
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    n = 0
    while True:
        folder = root() / f"meeting-{meeting_id}-{n}"
        try:
            folder.mkdir(mode=0o700)
            return folder
        except FileExistsError:
            n += 1


class Mirror(Left):
    """The copy of one recording. Its failures are its own: the recording goes on."""

    def __init__(self, meeting_id: int, uuid: str, start_off: float = 0.0, stopped=lambda: None):
        self.folder = _new_folder(meeting_id)
        self.meta = {"meeting_id": meeting_id, "uuid": uuid, "start_off": start_off, "final": None}
        self._lock = threading.Lock()
        self._files = {}
        try:
            _write_meta(self.folder, self.meta)
            for channel in CHANNELS:
                fd = os.open(self.folder / f"{channel}.s16", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                self._files[channel] = os.fdopen(fd, "ab", buffering=0)  # each write reaches the system at once
        except OSError:
            for handle in self._files.values():
                handle.close()
            _remove(self.folder)  # this call's own, with no sound in it
            raise
        self.failed = False
        self._stopped = stopped  # said once, from the thread below
        self._done = threading.Event()
        threading.Thread(target=self._sync, daemon=True, name="recording-sync").start()

    def _note_partial(self):
        """Noted in the copy itself: a later start says that only the first part is in it."""
        if not self.meta.get("partial"):
            self.meta["partial"], self.meta["stopped_at"] = True, time.time()
            try:
                _write_meta(self.folder, self.meta)
            except OSError as error:
                log.warning("could not note that the unfinished recording stopped early: %s", describe(error))

    def feed(self, channel: str, samples):
        with self._lock:
            if self.failed or not self._files:
                return
            try:
                sound = np.clip(np.asarray(samples, dtype=np.float32), -1, 1)
                data = memoryview((sound * 32767).astype(np.int16).tobytes())
                while data:  # a nearly full disk can take part of a block
                    data = data[self._files[channel].write(data):]
            except OSError as error:
                self.failed = True
                log.warning("the unfinished recording of meeting %s could not be written: %s",
                            self.meta["meeting_id"], describe(error))

    def _sync(self):
        said = False
        while not self._done.wait(SYNC_SEC):
            if not self.failed and low_on_space():
                self.failed = True  # what is there stays; nothing is added
                log.warning("meeting %s: little space left, the unfinished recording stops here", self.meta["meeting_id"])
            if self.failed and not said:
                said = True
                self._note_partial()
                self._stopped()
            self._flush_to_disk()

    def _flush_to_disk(self):
        with self._lock:
            numbers = [f.fileno() for f in self._files.values()]
        for number in numbers:
            try:
                os.fsync(number)
            except OSError:
                return

    def stop_early(self):
        """The meeting goes on and its sound does not: what is here is its first part."""
        with self._lock:
            self.failed = True
        # The recording stops, not only this copy of it, which may have stopped before.
        self.meta["halted_at"] = time.time()
        try:
            _write_meta(self.folder, self.meta)
        except OSError as error:
            log.warning("could not note that the recording stopped: %s", describe(error))
        self.close()

    def close(self):
        """No more sound is coming. The files stay."""
        if self._done.is_set():
            return
        self._done.set()
        if self.failed:
            self._note_partial()
        self._flush_to_disk()
        with self._lock:
            files, self._files = self._files, {}
        for handle in files.values():
            try:
                handle.close()
            except OSError:
                pass

def _write_meta(folder, meta):
    temp = folder / "meta.json.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(meta, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, folder / "meta.json")


def _remove(folder):
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        pass
    except OSError as error:
        log.warning("could not delete an unfinished recording: %s", describe(error))


def pending() -> list:
    """(folder, meta) for every copy left on disk; meta is None where unreadable."""
    try:
        folders = sorted(p for p in root().iterdir() if p.is_dir())
    except FileNotFoundError:
        return []
    out = []
    for folder in folders:
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            meta = meta if isinstance(meta, dict) and isinstance(meta.get("meeting_id"), int) else None
        except (OSError, ValueError):
            meta = None
        out.append((folder, meta))
    return out


def _of_meeting(meeting_id: int, uuid) -> list:
    """The copies of one meeting. A copy that says it is another database's
    meeting of the same number is not this one's."""
    return [(folder, meta) for folder, meta in pending()
            if (meta["meeting_id"] == meeting_id and (not uuid or meta.get("uuid") in (uuid, None))
                if meta else folder.name.rsplit("-", 1)[0] == f"meeting-{meeting_id}")]


def named_recordings(meeting_id: int, uuid=None) -> list:
    """The recording files a meeting's copies were about to be written as."""
    return [str(config.DATA_DIR / "audio" / pathlib.PurePath(str(meta["final"])).name)
            for _, meta in _of_meeting(meeting_id, uuid) if meta and meta.get("final")]


def discard_meeting(meeting_id: int, uuid=None):
    """An erased meeting takes its unfinished sound with it."""
    for folder, _ in _of_meeting(meeting_id, uuid):
        _remove(folder)


def held() -> set:
    """The meetings that have sound on disk not yet turned into a recording."""
    ids = set()
    for folder, meta in pending():
        named = re.fullmatch(r"meeting-(\d+)-\d+", folder.name)
        if meta:
            ids.add(meta["meeting_id"])
        elif named:
            ids.add(int(named[1]))
    return ids


def with_sound() -> dict:
    """The meetings whose copy still has something to make a recording from: a
    second of sound or more, or a recording already written under the name it notes.
    For each, whether the copy stopped before the meeting did."""
    found = {}
    for folder, meta in pending():
        if not meta:
            continue
        try:
            sizes = [(folder / f"{c}.s16").stat().st_size for c in CHANNELS if (folder / f"{c}.s16").exists()]
            final = meta.get("final")
            if max(sizes, default=0) >= 2 * SAMPLE_RATE or \
                    (final and (config.DATA_DIR / "audio" / pathlib.PurePath(str(final)).name).is_file()):
                found[meta["meeting_id"]] = found.get(meta["meeting_id"], False) or bool(meta.get("partial"))
        except OSError:
            found[meta["meeting_id"]] = bool(meta.get("partial"))  # it is there, and cannot be looked at
    return found


def discard_temps(meeting_id=None):
    """Half-written recordings: of one meeting that is being deleted, or at a
    start all of them, when nothing is being written."""
    try:
        entries = list(os.scandir(config.DATA_DIR / "audio"))
    except FileNotFoundError:
        return
    except OSError as error:  # a folder that cannot be read never stops a start
        log.warning("could not look for half-written recordings: %s", describe(error))
        return
    for entry in entries:
        match = TEMP.fullmatch(entry.name)
        if match and (meeting_id is None or int(match[1]) == meeting_id) and entry.is_file(follow_symlinks=False):
            try:
                os.unlink(entry.path)
            except OSError as error:
                log.warning("could not delete a half-written recording: %s", describe(error))


def _note_path():
    return config.DATA_DIR / "recording-warning.json"


def note_unsaved(note):
    """Keeps, or with None removes, the warning about a recording that could not be
    written. Whole or not at all: it is written when the disk is likely full."""
    path = _note_path()
    temp = path.with_suffix(".tmp")
    try:
        if note is None:
            path.unlink(missing_ok=True)
            return
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(note, handle)
        os.replace(temp, path)
    except OSError as error:
        log.warning("could not keep the warning about a recording: %s", describe(error))
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def unsaved_note():
    try:
        note = json.loads(_note_path().read_text(encoding="utf-8"))
        return note if isinstance(note.get("meeting_id"), int) and str(note.get("warning", "")).startswith("not_recorded") else None
    except (OSError, ValueError, AttributeError):
        return None


def _samples(path) -> np.ndarray:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        data = b""
    return np.frombuffer(data[:len(data) - len(data) % 2], dtype=np.int16).astype(np.float32) / 32767


def recover(db, recorder) -> int:
    """At a start, before meetings left open are closed: finish what was recording.
    A copy that cannot be finished now (a full disk) is kept for the next start."""
    made = 0
    discard_temps()
    for folder, meta in pending():
        try:
            made += _recover_one(folder, meta, db, recorder)
        except Exception as error:
            log.warning("could not recover an unfinished recording: %s", describe(error))
    return made


def _last_written(folder):
    """When the last sound reached a copy, or None where it holds none."""
    times = []
    for channel in CHANNELS:
        try:
            found = (folder / f"{channel}.s16").stat()
        except OSError:
            continue
        if found.st_size:
            times.append(found.st_mtime)
    return max(times, default=None)


def _recover_one(folder, meta, db, recorder) -> int:
    if meta is None:
        # Stopped before it could say what it was. Without sound there is nothing to keep.
        if not any((folder / f"{c}.s16").exists() and (folder / f"{c}.s16").stat().st_size for c in CHANNELS):
            _remove(folder)
        return 0
    mid = meta["meeting_id"]
    meeting = db.query_one("SELECT uuid, audio_path FROM meetings WHERE id=?", (mid,))
    if not meeting or meeting["uuid"] != meta.get("uuid"):
        from . import trash  # which imports this module
        if (mid, meta.get("uuid")) not in trash.deleted_meetings():
            _remove(folder)  # erased since, or another database
        return 0  # in Recently deleted: kept, to be made into its recording once restored
    rows = db.query("SELECT path FROM audio_segments WHERE meeting_id=?", (mid,))
    final = meta.get("final")
    written = config.DATA_DIR / "audio" / pathlib.PurePath(str(final)).name if final else None
    if written is not None and written.is_file():
        if any(pathlib.PurePath(r["path"]).name == written.name for r in rows):
            _remove(folder)
            return 0
        path, duration = str(written), max(0, written.stat().st_size - 44) / 2 / recorder.SAMPLE_RATE
    else:
        # Where the copy had stopped early, or the recording had been stopped, it may
        # hold less than was recorded. How far it goes is when it was last written
        # to; noted before the file is made, so that a later start that finds it knows.
        noted = db.query_one("SELECT * FROM meetings WHERE id=?", (mid,))
        if meta.get("partial") or noted.get("recording_stopped_at"):
            reached = _last_written(folder)
            if reached:
                db.update("meetings", mid, {"recording_saved_to": reached})
            if meta.get("stopped_at") and not noted.get("recording_stopped_at"):
                db.update("meetings", mid, {"recording_stopped_at": meta["stopped_at"]})
        recorder.ended[mid] = Left(folder, meta)  # so that the name is noted here too
        try:
            saved = recorder.save_segment(mid, (_samples(folder / "sys.s16"), _samples(folder / "mic.s16")),
                                          part=len(rows))
        finally:
            recorder.ended.pop(mid, None)
        if not saved:  # under a second
            _remove(folder)
            return 0
        path, duration = saved
    earlier = meeting["audio_path"]
    if earlier and not rows and pathlib.PurePath(earlier).name != pathlib.PurePath(path).name:
        db.insert("audio_segments", {"meeting_id": mid, "path": earlier, "start_off": 0, "duration": None})
    db.insert("audio_segments", {"meeting_id": mid, "path": path, "start_off": float(meta.get("start_off") or 0),
                                 "duration": duration})
    # A file that was there already may be the whole recording, however early the copy
    # stopped. Only where the recording itself had stopped is it a first part.
    if meta.get("halted_at"):
        noted = db.query_one("SELECT * FROM meetings WHERE id=?", (mid,))
        if not noted.get("recording_stopped_at"):
            db.update("meetings", mid, {"recording_stopped_at": meta["halted_at"]})
    if not earlier:
        db.execute("UPDATE meetings SET audio_path=? WHERE id=?", (path, mid))
    if not db.query_one("SELECT 1 x FROM utterances WHERE meeting_id=? LIMIT 1", (mid,)):
        db.execute("UPDATE meetings SET duration=?, ended_at=started_at + ? "
                   "WHERE id=? AND COALESCE(duration, 0)=0", (duration, duration, mid))
    _remove(folder)
    log.info("meeting %s: recording recovered (%.0f s)", mid, duration)
    return 1
