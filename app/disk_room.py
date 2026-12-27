"""The room left on the disk the data is on. Text comes before sound: below the stop
line a meeting's sound is no longer recorded, so that what is left is its text's."""
import shutil

from . import config

STOP_LINE = 500 * 1000 * 1000  # 500 MB; defined here and nowhere else
CHECK_SEC = 3  # how often it is looked at


def free():
    """Bytes left, or None where that cannot be told."""
    try:
        return shutil.disk_usage(config.DATA_DIR).free
    except OSError:
        return None


def low() -> bool:
    left = free()
    return left is not None and left < STOP_LINE
