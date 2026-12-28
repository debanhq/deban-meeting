"""What the running meeting has had of each channel's sound, and the one thing
about it that is most worth saying. Numbers only: nothing of the sound is kept
beyond its loudness."""
import collections
import math
import time

import numpy as np

HEARD_FLOOR = 0.002   # a sample above this is sound from the computer, not silence
MIC_FLOOR = 0.0005    # an open microphone always has more than this, in a quiet room too
NO_CAPTION_SEC = 15.0
MIC_SILENT_SEC = 15.0
NO_COMPUTER_SEC = 20.0
LEVEL_SEC = 0.3       # a level is the loudness of this last stretch
STALE_SEC = 1.0       # nothing for this long: not being measured, rather than silent
LOG_SEC = 5.0
NAMES = {"sys": "computer", "mic": "microphone"}

# What the capture says of the computer's sound (pipeline.sound_now), in the order the
# sentences are worth saying. The first group stands above a microphone that is missing.
FIRST = {"waiting": "computer_waiting", "denied": "computer_denied", "still_silent": "computer_still_silent",
         "reconnecting": "computer_silent", "stuck": "computer_stuck", "lost": "computer_lost"}
AFTER = {"silent": "computer_maybe_silent", "unsure": "computer_unsure"}


def choose(*, lid, computer, mic_missing, mic_on, recorded, computer_heard, mic_heard, captions, voice, others=None):
    """The one sentence, or None. `lid`: shut, with the built-in microphone in use.
    `others`: whether another program is playing; None where the capture cannot say."""
    if mic_on and lid:
        return "lid_closed"
    if computer in FIRST:
        return FIRST[computer]
    if mic_on and mic_missing:
        return "mic_missing"
    if computer in AFTER:
        return AFTER[computer]
    if mic_on and not mic_heard and recorded >= MIC_SILENT_SEC:
        return "mic_silent"
    # A meeting across a table: captions are coming and nothing is playing, so there is
    # nothing of the computer's to be heard, and no sentence about it for the whole of it.
    if not computer_heard and recorded >= NO_COMPUTER_SEC and not (captions and others is False):
        return "computer_not_heard"
    if not captions and recorded >= NO_CAPTION_SEC:
        return "not_recognised" if voice else "no_voice"
    return None


class _Channel:
    def __init__(self):
        self.ever = 0.0                     # the loudest sample of the meeting
        self.recent = collections.deque()   # (when, sum of squares, samples)
        self.clear()

    def clear(self):
        """What the next line of the log counts from."""
        self.frames, self.peak, self.squares = 0, 0.0, 0.0


class SoundWatch:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.start()
        self.running = False

    def start(self):
        now = self.clock()
        self.channels = {name: _Channel() for name in NAMES}
        self.captions, self.voiced = 0, False
        self.before, self.since = 0.0, now   # recorded before the last pause; recording since then
        self.logged = now
        self.running = True

    def pause(self):
        if self.running:
            self.before += self.clock() - self.since
            self.running = False
            for channel in self.channels.values():
                channel.recent.clear()

    def resume(self):
        if not self.running:
            self.since = self.logged = self.clock()
            self.running = True

    def recorded(self) -> float:
        """Seconds recorded, pauses left out."""
        return self.before + (self.clock() - self.since if self.running else 0.0)

    @property
    def mic_heard(self) -> bool:
        return self.channels["mic"].ever > MIC_FLOOR

    def feed(self, name, samples):
        if not self.running or not len(samples):
            return
        channel, now = self.channels[name], self.clock()
        peak = float(np.abs(samples).max())
        squares = float(np.dot(samples.astype(np.float64), samples.astype(np.float64)))
        channel.ever = max(channel.ever, peak)
        channel.frames += len(samples)
        channel.peak = max(channel.peak, peak)
        channel.squares += squares
        channel.recent.append((now, squares, len(samples)))
        while channel.recent and now - channel.recent[0][0] > LEVEL_SEC:
            channel.recent.popleft()

    def level(self, name):
        """0 to 1 for -60 to 0 dBFS. None: nothing is being measured."""
        channel, now = self.channels[name], self.clock()
        if not self.running or not channel.recent or now - channel.recent[-1][0] > STALE_SEC:
            return None
        newest = channel.recent[-1][0]
        squares = sum(s for when, s, _ in channel.recent if newest - when <= LEVEL_SEC)
        count = sum(n for when, _, n in channel.recent if newest - when <= LEVEL_SEC)
        rms = math.sqrt(squares / count)
        if rms <= 0:
            return 0.0
        return round(min(1.0, max(0.0, (20 * math.log10(rms) + 60) / 60)), 2)

    def line(self, mic_on, last=False):
        """Every LOG_SEC of recording, what arrived since the line before."""
        now = self.clock()
        if not last and (not self.running or now - self.logged < LOG_SEC):
            return None
        if last and not any(channel.frames for channel in self.channels.values()):
            return None
        self.logged = now
        parts = []
        for name, channel in self.channels.items():
            if name == "mic" and not mic_on:
                parts.append("microphone off")
            elif not channel.frames:
                parts.append(f"{NAMES[name]} frames=0")
            else:
                parts.append(f"{NAMES[name]} frames={channel.frames} peak={channel.peak:.4f} "
                             f"rms={math.sqrt(channel.squares / channel.frames):.4f} "
                             f"zero={'yes' if channel.peak == 0 else 'no'}")
            channel.clear()
        return f"sound t={round(self.recorded())} " + " | ".join(parts)
