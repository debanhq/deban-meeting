"""The room left on the disk the data is on. Text comes before sound: below the stop
line a meeting's sound is no longer recorded, so that what is left is its text's."""
import logging
import os
import shutil

from . import config
from .logging_setup import describe

log = logging.getLogger("recorder")

STOP_LINE = 500 * 1000 * 1000  # 500 MB; defined here and nowhere else
CHECK_SEC = 3  # how often it is looked at
# What the database needs to be opened again. Held as a real file while the last
# recording is written into what is left: the figure for free space cannot be
# relied on to the last megabytes.
FOR_DATABASE = 5 * 1000 * 1000


def _held_back():
    return config.DATA_DIR / "room-for-database.tmp"


def hold_back() -> bool:
    """Takes the database's room out of what is free. False where there is not that much."""
    try:
        fd = os.open(_held_back(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(os.urandom(FOR_DATABASE))  # nothing a file system can store as less
            handle.flush()
            os.fsync(handle.fileno())
        return True
    except OSError:
        give_back()
        return False


def give_back():
    try:
        _held_back().unlink(missing_ok=True)
    except OSError as error:
        log.warning("could not give back the room held for the database: %s", describe(error))


def free():
    """Bytes left, or None where that cannot be told."""
    try:
        return shutil.disk_usage(config.DATA_DIR).free
    except OSError:
        return None


def low() -> bool:
    left = free()
    return left is not None and left < STOP_LINE
