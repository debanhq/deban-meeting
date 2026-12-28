import base64
import json
import logging
import re
import time
import wave

from . import config, db, erase, erased_files, partial_audio, upgrade_backup

log = logging.getLogger("trash")

RETENTION_DAYS = 30
FOLDERS = {"meeting": "audio", "context": "contexts"}


def _row(r):
    d = dict(r)
    for k, v in list(d.items()):
        if isinstance(v, bytes):
            d[k] = None
            d["__b64_" + k] = base64.b64encode(v).decode()
    return d


def _insert(table, d):
    d = dict(d)
    for k in [k for k in d if k.startswith("__b64_")]:
        d[k[len("__b64_"):]] = base64.b64decode(d.pop(k))
    db.insert(table, d)


def _put(kind, ref_id, label, payload, files=None):
    db.insert("trash", {"kind": kind, "ref_id": ref_id, "label": (label or "")[:80],
                        "payload": json.dumps(payload, ensure_ascii=False),
                        "files": json.dumps(files or []), "deleted_at": db.now()})


def trash_meeting(mid: int):
    m = db.query_one("SELECT * FROM meetings WHERE id=?", (mid,))
    if not m:
        return False
    payload = {"meetings": [_row(m)]}
    files = []
    for t in ("utterances", "topics", "interventions", "meeting_contexts",
              "meeting_participants", "audio_segments", "meeting_anon_labels", "my_facts", "near_misses"):
        payload[t] = [_row(r) for r in db.query(f"SELECT * FROM {t} WHERE meeting_id=?", (mid,))]
    if m["audio_path"]:
        files.append(m["audio_path"])
    files += [r["path"] for r in payload["audio_segments"] if r.get("path")]
    _put("meeting", mid, m["title"] or f"#{mid}", payload, sorted(set(files)))
    db.execute("DELETE FROM meetings WHERE id=?", (mid,))
    return True  # a running copy of its sound stays too, to be restored with: it goes at erasing


def keep_line(row):
    """A line that could only be written after its meeting was moved here joins it,
    so that restoring brings it back and erasing takes it too. False if the
    meeting is not here."""
    r = db.query_one("SELECT id, payload FROM trash WHERE kind='meeting' AND ref_id=?", (row["meeting_id"],))
    if not r:
        return False
    payload = json.loads(r["payload"])
    payload.setdefault("utterances", []).append(row)
    db.execute("UPDATE trash SET payload=? WHERE id=?", (json.dumps(payload, ensure_ascii=False), r["id"]))
    return True


def deleted_meetings() -> set:
    """(id, uuid) of the meetings in Recently deleted: what can still be restored."""
    found = set()
    for r in db.query("SELECT ref_id, payload FROM trash WHERE kind='meeting'"):
        try:
            found.add((r["ref_id"], (json.loads(r["payload"]).get("meetings") or [{}])[0].get("uuid")))
        except (ValueError, AttributeError, TypeError):
            found.add((r["ref_id"], None))
    return found


def trash_context(cid: int):
    c = db.query_one("SELECT * FROM contexts WHERE id=?", (cid,))
    if not c:
        return False
    payload = {"contexts": [_row(c)],
               "context_chunks": [_row(r) for r in db.query(
                   "SELECT * FROM context_chunks WHERE context_id=?", (cid,))]}
    files = [c["path"]] if c["path"] else []
    _put("context", cid, c["name"], payload, files)
    db.execute("DELETE FROM contexts WHERE id=?", (cid,))
    return True


def trash_speaker(sid: int, store):
    r = db.query_one("SELECT * FROM speakers WHERE id=?", (sid,))
    if not r:
        return False
    _put("speaker", sid, r["name"] or f"#{sid}", {"speakers": [_row(r)]})
    store.remove(sid)
    return True


def list_items():
    out = []
    for r in db.query("SELECT id, kind, ref_id, label, deleted_at FROM trash ORDER BY deleted_at DESC"):
        left = max(0, RETENTION_DAYS - (db.now() - r["deleted_at"]) / 86400)
        out.append({"id": r["id"], "kind": r["kind"], "ref_id": r["ref_id"],
                    "label": r["label"], "deleted_at": r["deleted_at"],
                    "days_left": round(left, 1)})
    return out


def in_earlier_copy(kind=None, trash_id=None):
    """Whether the copy made before upgrading still has what is about to be erased."""
    rows = db.query("SELECT id, kind, ref_id FROM trash")
    return upgrade_backup.holds([(r["kind"], r["ref_id"]) for r in rows
                                 if trash_id in (None, r["id"]) and kind in (None, r["kind"])])


def restore(trash_id: int, store=None):
    r = db.query_one("SELECT * FROM trash WHERE id=?", (trash_id,))
    if not r:
        return {"error": "not found"}
    payload = json.loads(r["payload"])
    order = ("meetings", "contexts", "speakers", "utterances", "topics", "interventions",
             "meeting_contexts", "meeting_participants", "audio_segments",
             "meeting_anon_labels", "context_chunks", "my_facts", "near_misses")
    try:
        for table in order:
            for row in payload.get(table, []):
                _insert(table, row)
    except Exception as e:
        log.exception("restore failed")
        return {"error": f"restore failed: {e}"}
    if r["kind"] == "speaker" and store is not None:
        store.reload()
    db.mark_named_titles()  # one deleted by an earlier version does not say who named it
    db.execute("DELETE FROM trash WHERE id=?", (trash_id,))
    log.info("restored %s %s from trash", r["kind"], r["ref_id"])
    return {"ok": True, "kind": r["kind"]}


def _names_in_use():
    """Names of files something else still needs. The same document uploaded
    again is stored under the same name as the copy waiting to be erased."""
    used = {r["path"] for r in db.query("SELECT path FROM contexts UNION SELECT path FROM audio_segments")}
    used |= {r["audio_path"] for r in db.query("SELECT audio_path FROM meetings")}
    for r in db.query("SELECT files FROM trash"):
        used |= set(json.loads(r["files"] or "[]"))
    return {erased_files.name_of(path).casefold() for path in used if path}


def _sound_began(path, written):
    """When the sound in a recording began, or None where the file does not say."""
    try:
        with wave.open(str(path), "rb") as w:
            return written - w.getnframes() / w.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def _unlisted_recordings(meeting):
    """Recording files of an erased meeting that no entry names: written when the
    database would not take the entry. Only the meeting's number is in the name, and
    a database that was replaced counts from the start again, so a file is taken for
    this meeting only if it was last written between its start and a day after its end,
    and its sound had begun by a minute after the end. A meeting with no end noted
    counts as ended when it started."""
    mid, started = meeting.get("id"), meeting.get("started_at")
    if not isinstance(mid, int) or not started or db.query_one("SELECT 1 x FROM meetings WHERE id=?", (mid,)):
        return []
    name = re.compile(rf"meeting-{mid}(-p\d+)?\.wav(\.tmp)?")  # .tmp: cut off while written
    ended = meeting.get("ended_at") or started
    found = []
    for path in (config.DATA_DIR / "audio").glob(f"meeting-{mid}*"):
        try:
            written = path.stat().st_mtime
            if name.fullmatch(path.name) and started - 5 <= written <= ended + 86400:
                began = _sound_began(path, written)
                if began is None or began <= ended + 60:
                    found.append(str(path))
        except OSError:
            log.warning("a recording file could not be looked at")
    return found


def _purge(trash_id: int, store=None, undeleted=None):
    r = db.query_one("SELECT * FROM trash WHERE id=?", (trash_id,))
    if not r:
        return False
    db.to_be_emptied()  # first: a run that ends during the erasing is finished at the next start
    db.execute("DELETE FROM trash WHERE id=?", (trash_id,))
    used = _names_in_use()
    payload = json.loads(r["payload"])
    files = json.loads(r["files"] or "[]")
    if r["kind"] == "meeting":
        meeting = (payload.get("meetings") or [{}])[0]
        files += _unlisted_recordings(meeting)
        # A recording made again from the copy, which the database never listed.
        files += partial_audio.named_recordings(r["ref_id"], meeting.get("uuid"))
    left = [erased_files.remove(FOLDERS[r["kind"]], f, used) for f in files]
    left = [entry for entry in left if entry]
    erased_files.record(left)  # at once: the row that named these files is gone
    if undeleted is not None:
        undeleted += left
    if r["kind"] == "meeting":
        partial_audio.discard_temps(r["ref_id"])
        partial_audio.discard_meeting(r["ref_id"], meeting.get("uuid"))
        erase.forget_meeting(r["ref_id"], payload, speakers=store)
    elif r["kind"] == "context":
        erase.forget_document(r["ref_id"], (payload.get("contexts") or [{}])[0].get("name", ""),
                              [c["text"] for c in payload.get("context_chunks", [])])
    return True


def purge_one(trash_id: int, store=None, undeleted=None):
    done = _purge(trash_id, store, undeleted)
    if done:
        db.scrub_deleted()
    return done


def _purge_all(rows, store=None, undeleted=None):
    n = sum(1 for r in rows if _purge(r["id"], store, undeleted))
    if n:
        db.scrub_deleted()
    return n


def purge_kind(kind: str, store=None, undeleted=None):
    return _purge_all(db.query("SELECT id FROM trash WHERE kind=?", (kind,)), store, undeleted)


def purge_expired(store=None):
    cutoff = db.now() - RETENTION_DAYS * 86400
    n = _purge_all(db.query("SELECT id FROM trash WHERE deleted_at < ?", (cutoff,)), store)
    if n:
        log.info("trash: purged %d expired item(s)", n)
    return n


def retry_undeleted():
    return erased_files.retry(_names_in_use())
