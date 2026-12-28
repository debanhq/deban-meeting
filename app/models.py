import logging
import pathlib
import threading
import time
import urllib.error
import urllib.request
import hashlib
import json

from . import APP_VERSION, config
from .logging_setup import describe

log = logging.getLogger("models")

ECAPA = "speechbrain/spkrec-ecapa-voxceleb"
WHISPER = "Systran/faster-whisper-small"
REVISIONS = {
    ECAPA: "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286",
    WHISPER: "536b0662742c02347bc0e980a01041f333bce120",
}
SHA256 = {
    WHISPER: {
        "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
        "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
        "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    },
    ECAPA: {
        "hyperparams.yaml": "6f78854fa04ba59e761437b76a2575d3aba5e5016de3e9b69f0c9a5077fb1a41",
        "embedding_model.ckpt": "0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2",
        "mean_var_norm_emb.ckpt": "cd70225b05b37be64fc5a95e24395d804231d43f74b2e1e5a513db7b69b34c33",
        "classifier.ckpt": "fd9e3634fe68bd0a427c95e354c0c677374f62b3f434e45b78599950d860d535",
        "label_encoder.txt": "e13c3a167bb4112685670ee896d20e2b565af16b3a4ceeaa8689fa4d22adb8b9",
    },
}
FILES = {repo: tuple(hashes) for repo, hashes in SHA256.items()}
# Bytes of the recognition model's files, as scripts/model_sizes.json records them.
SIZES = {"config.json": 2370, "model.bin": 483546902, "tokenizer.json": 2203239, "vocabulary.txt": 459861}
_locks = {}
_locks_guard = threading.Lock()
_items = {}
_status = {"active": "", "file": "", "done": 0, "total": 0, "error": "", "updated": 0.0}


class Altered(RuntimeError):
    """A model's file is no longer what was downloaded: it is not loaded."""


def file_url(repo, name):
    return f"https://huggingface.co/{repo}/resolve/{REVISIONS[repo]}/{name}?download=true"


def local_dir(repo):
    return config.DATA_DIR / "models" / repo.replace("/", "--")


def is_ready(repo):
    d = local_dir(repo)
    try:
        complete = json.loads((d / ".complete").read_text())
    except Exception:
        return False
    return complete == {"version": APP_VERSION, "sha256": SHA256.get(repo)} and all((d / f).exists() for f in FILES.get(repo, []))


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def intact(repo):
    """Every file is there and is what it should be, whatever was marked before.
    Where it is not, the mark is taken off, so that the next try fetches it.
    A file that is there and cannot be read says neither, and the error goes on."""
    d = local_dir(repo)
    try:
        good = all(_digest(d / name) == wanted for name, wanted in SHA256[repo].items())
    except FileNotFoundError:
        good = False
    if not good:
        (d / ".complete").unlink(missing_ok=True)
    return good


def needs_fetch(repo):
    """Whether getting this model ready would use the network."""
    if is_ready(repo):
        return False
    d = local_dir(repo)
    try:
        return not all(_digest(d / name) == wanted for name, wanted in SHA256[repo].items())
    except OSError:  # not there, or not to be read
        return True


def fetched():
    """(bytes on disk, bytes in all) of the recognition model."""
    d, done = local_dir(WHISPER), 0
    for name, size in SIZES.items():
        for path in (d / name, (d / name).with_suffix((d / name).suffix + ".part")):
            try:
                done += min(path.stat().st_size, size)
                break
            except OSError:
                pass
    return done, sum(SIZES.values())


def needs_download_now():
    """Whether a file is being fetched at this moment."""
    return bool(_items)


def status():
    out = dict(_status)
    out["size"] = sum(SIZES.values())  # of the recognition model: what a first run downloads
    # Only what is needed now: the speaker model is wanted only after the user
    # has agreed to speaker recognition, and first-run setup waits for this list.
    from . import consent
    out["ready"] = {r: is_ready(r) for r in FILES if r != ECAPA or consent.voiceprint_allowed()}
    return out


def _lock(repo):
    with _locks_guard:
        return _locks.setdefault(repo, threading.Lock())


def _progress(key, done=None, total=None, finished=False):
    if finished:
        _items.pop(key, None)
    else:
        it = _items.setdefault(key, {"done": 0, "total": 0})
        if done is not None:
            it["done"] = done
        if total is not None:
            it["total"] = total
    cur = next(iter(_items), "")
    _publish(active=cur.split("/", 2)[0] + "/" + cur.split("/", 2)[1] if cur.count("/") >= 2 else "", file=cur.rsplit("/", 1)[-1] if cur else "",
             done=sum(v["done"] for v in _items.values()), total=sum(v["total"] for v in _items.values()))


def _publish(**kw):
    _status.update(kw, updated=time.time())
    try:
        from .events import bus
        bus.publish({"type": "models", **{k: _status[k] for k in ("active", "file", "done", "total", "error")},
                     "items": {k: dict(v) for k, v in _items.items()}}, store=False)
    except Exception:
        pass


def _fetch(url, dest: pathlib.Path, key=""):
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": f"Deban/{APP_VERSION}"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        if not (have and e.code == 416):
            raise
        part.unlink()  # nothing comes after what is here, so no try could ever go on from it
        return _fetch(url, dest, key)
    with response as r:
        if have and r.status != 206:
            have = 0
        total = have + int(r.headers.get("Content-Length") or 0)
        mode = "ab" if have else "wb"
        last = 0.0
        _progress(key, done=have, total=total)
        with open(part, mode) as f:
            done = have
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if time.time() - last > 0.5:
                    _progress(key, done=done, total=total)
                    last = time.time()
        if total and done < total:
            raise IOError(f"short read {done}/{total}")
    part.replace(dest)


def ensure(repo, force=False):
    files = FILES.get(repo)
    hashes = SHA256.get(repo)
    if not files or not hashes or set(files) != set(hashes):
        raise KeyError(repo)
    with _lock(repo):
        if is_ready(repo) and not force:
            return local_dir(repo)
        _publish(error="")  # what went wrong last time is not this try's
        d = local_dir(repo)
        d.mkdir(parents=True, exist_ok=True)
        try:
            for f in files:
                dest = d / f
                if dest.exists() and not force and _digest(dest) == hashes[f]:
                    continue
                if dest.exists():
                    dest.unlink()
                key = f"{repo}/{f}"
                _progress(key, done=0, total=0)
                log.info("models: downloading %s", key)
                try:
                    _fetch(file_url(repo, f), dest, key=key)
                    if _digest(dest) != hashes[f]:
                        dest.unlink(missing_ok=True)
                        raise IOError(f"integrity check failed for {f}")
                finally:
                    _progress(key, finished=True)
            (d / ".complete").write_text(json.dumps({"version": APP_VERSION, "sha256": hashes}, sort_keys=True))
            _publish(error="")
            log.info("models: %s ready", repo)
            return d
        except Exception as e:
            _publish(error=f"{repo}: {str(e)[:120]}")
            log.warning("models: %s download failed (%s)", repo, describe(e))
            raise
