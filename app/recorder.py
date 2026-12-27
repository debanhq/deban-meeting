import logging
import os
import threading
import wave

import numpy as np

from .audio.base import SAMPLE_RATE
from . import config, partial_audio

log = logging.getLogger("recorder")


DUCK_FRAME = SAMPLE_RATE // 50
DUCK_THRESH = 0.004
DUCK_TAIL_SEC = 0.35
DUCK_GAIN = 0.12

def _duck_mic(sys_a, mic_a):
    if len(mic_a) == 0 or len(sys_a) == 0:
        return mic_a
    f = DUCK_FRAME
    n_f = (max(len(sys_a), len(mic_a)) + f - 1) // f
    s = np.zeros(n_f * f, np.float32); s[:len(sys_a)] = sys_a
    rms = np.sqrt((s.reshape(n_f, f) ** 2).mean(axis=1))
    active = rms > DUCK_THRESH
    tail = int(DUCK_TAIL_SEC * SAMPLE_RATE / f)
    if tail > 0:
        idx = np.flatnonzero(active)
        ext = np.zeros(n_f, bool)
        for k in range(tail + 1):
            j = idx + k
            ext[j[j < n_f]] = True
        active = ext
    gain_f = np.where(active, DUCK_GAIN, 1.0).astype(np.float32)
    k = 5
    gain_f = np.convolve(np.pad(gain_f, (k // 2, k // 2), mode="edge"), np.ones(k, np.float32) / k, mode="valid")
    gain = np.repeat(gain_f, f)[:len(mic_a)]
    return mic_a * gain


class Recorder:
    SAMPLE_RATE = SAMPLE_RATE

    def __init__(self):
        self.lock = threading.Lock()
        self.buf = {"sys": [], "mic": []}
        self.active = False
        self.mirror = None  # the copy on disk of what is being recorded
        self.unprotected = False  # this recording has no copy, or no longer one
        self.changed = lambda: None  # told when that becomes so
        self.write_failed = lambda: None  # told when sound could not be written to the disk
        self.ended = {}     # copies of ended meetings whose recording is not yet listed

    def start(self, meeting_id=None, uuid="", start_off=0.0):
        mirror, self.unprotected = None, False
        if meeting_id is not None:
            if partial_audio.low_on_space():
                self.unprotected = True
                log.warning("meeting %s is recorded in memory only: little space left", meeting_id)
            else:
                try:
                    mirror = partial_audio.Mirror(meeting_id, uuid, start_off, self._copy_stopped)
                except OSError:
                    self.unprotected = True
                    log.exception("meeting %s is recorded in memory only", meeting_id)
        with self.lock:
            self.buf = {"sys": [], "mic": []}
            self.active = True
            self.mirror = mirror

    def _copy_stopped(self):
        self.unprotected = True
        self.write_failed()
        self.changed()

    def feed(self, channel, samples):
        if not self.active:
            return
        with self.lock:
            self.buf[channel].append(samples)
            if self.mirror and not self.mirror.failed:
                self.mirror.feed(channel, samples)
                if self.mirror.failed:
                    self.write_failed()

    def halt(self):
        """Stops in the middle of a meeting: what there is, to be written."""
        with self.lock:
            self.active = False
            mirror = self.mirror
        if mirror:
            mirror.stop_early()
        return self.stop_snapshot()

    def stop_snapshot(self):
        with self.lock:
            self.active = False
            sys_a = np.concatenate(self.buf["sys"]) if self.buf["sys"] else np.zeros(0, np.float32)
            mic_a = np.concatenate(self.buf["mic"]) if self.buf["mic"] else np.zeros(0, np.float32)
            self.buf = {"sys": [], "mic": []}
            mirror, self.mirror = self.mirror, None
        if mirror:
            mirror.close()
            self.ended[mirror.meta["meeting_id"]] = mirror
        return sys_a, mic_a

    def listed(self, meeting_id):
        """The recording is on disk and in the database: the copy has done its work."""
        mirror = self.ended.pop(meeting_id, None)
        if mirror:
            mirror.discard()

    def save_segment(self, meeting_id, snap, part=0):
        sys_a, mic_a = snap
        n = max(len(sys_a), len(mic_a))
        if n < SAMPLE_RATE:
            self.listed(meeting_id)
            return None
        mix = np.zeros(n, np.float32)
        mix[:len(sys_a)] += sys_a
        mix[:len(mic_a)] += _duck_mic(sys_a, mic_a)
        np.clip(mix, -1, 1, out=mix)
        while True:
            suffix = "" if part == 0 else f"-p{part}"
            wav = config.DATA_DIR / "audio" / f"meeting-{meeting_id}{suffix}.wav"
            temp = wav.with_name(wav.name + ".tmp")
            # Never over an earlier recording, whatever the count said. A .tmp that is
            # already there was not made by this write, so it is left alone too.
            if not wav.exists() and not temp.exists():
                break
            part += 1
        if meeting_id in self.ended:
            self.ended[meeting_id].naming(wav.name)
        # Under another name until it is whole: a file with this name is complete.
        # Readable by this account alone from the first byte. Never a file that was
        # there: what is removed below is what this call made.
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle, wave.open(handle, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes((mix * 32767).astype(np.int16).tobytes())
            os.replace(temp, wav)
        finally:
            try:
                temp.unlink(missing_ok=True)  # half a file on a full disk only takes room
            except OSError:
                log.warning("half-written recording left behind: %s", temp.name)
        dur = n / SAMPLE_RATE
        return str(wav), dur
