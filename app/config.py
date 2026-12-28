import json
import locale
import os
import pathlib
import sqlite3
import sys
import threading
import time

from . import identity


def _resolve_data_dir():
    if identity.DATA_FOLDER:  # a copy to be tried beside an installed Deban: never its data
        base = pathlib.Path(os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local" / "share")
        return base / identity.DATA_FOLDER
    override = os.environ.get("MC_DATA_DIR")
    if override:
        return pathlib.Path(override).expanduser()
    base = pathlib.Path(os.environ.get("XDG_DATA_HOME") or pathlib.Path.home() / ".local" / "share")
    target = base / "deban"
    legacy = base / "deban-oss"
    if legacy.is_dir() and not legacy.is_symlink() and not target.exists():
        import socket
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", int(os.environ.get("MC_PORT", "8765")))) == 0:
                raise RuntimeError("Stop the running Deban instance before migrating the data directory.")
        legacy.rename(target)
        legacy.symlink_to(target, target_is_directory=True)
    return target


DATA_DIR = _resolve_data_dir()


DEFAULTS = {
    "desktop_onboarded": False,
    "port": 8765,
    "src_lang": "ja",
    "out_lang": "zh",
    # Settled once, for whichever of the two above is not stored: the system's language where
    # nothing has been recorded yet, or "none" where Deban has no such language; either way the
    # person is asked with the first meeting what it is held in. "kept" once they have chosen,
    # and where meetings were recorded under the two above: nothing is asked then.
    "first_lang": "",
    "max_spk": 0,
    "record_audio": False,
    "translate_default": True,
    "mic_enabled": True,
    "spk_threshold": 0.45,
    "self_name": "",
    "ui_lang": "",  # chosen by the person, and only by them
    "window_lang": "",  # what the window speaks of itself while nothing is chosen
    "plugin_lang": "",  # the language of the plugin's panel: see panel_language
    "my_names": [],
    "names_asked": False,  # whether the question of them has been answered, "skip" included
    "mic_left_told": False,  # a meeting without a microphone not given has been said once
    "agent_access": False,  # agents may look up meetings: turned in Settings alone (agent_access.py)
    "alerts_enabled": True,
    "alert_respond": True, "alert_consider": True, "alert_contribute": True, "alert_ask": True,
    "respond_threshold": 0.75,
    "consider_threshold": 0.60,
    "contribute_threshold": 0.80,
    "ask_threshold": 0.6,
    "contribute_max_per_meeting": 4,
    "ask_max_per_meeting": 1,
    "scan_interval_sec": 30,
    "topic_pause_sec": 20,
    "topic_max_chars": 400,
    "auto_end_min": 10,
    # Notices of a lost recording that were closed. Kept here: the desktop window
    # has a new address at every start, so what it stores itself is gone by then.
    "recording_lost_seen": [],
}

_lock = threading.Lock()
_cfg = None
hold_defaults = False  # nothing is written while the earlier data has no copy


def _config_path():
    return DATA_DIR / "config.json"


def ensure_dirs():
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    for d in ("audio", "speakers", "contexts", "exports", "models"):
        (DATA_DIR / d).mkdir(parents=True, exist_ok=True)


def _keep_previous_defaults():
    """1.0.3 turned "save recordings" off for new installations only.

    Older installations never stored the setting while it was on by default, so
    write the old value down once. An installation is older if it already has
    settings or a database the first time this version looks.
    """
    marker = DATA_DIR / "defaults.json"
    if marker.exists():
        return
    path = _config_path()
    if path.exists() or (DATA_DIR / "database.sqlite").exists():
        try:
            stored = json.loads(path.read_text()) if path.exists() else {}
        except (OSError, ValueError):
            stored = None
        if isinstance(stored, dict) and "record_audio" not in stored:
            if not path.exists():
                # Without a settings file the languages follow the system; keep
                # them that way now that one is about to exist.
                # As that version read it: the desktop apps had no locale to read and recorded Japanese.
                stored.update(_meeting_languages(_language_of(locale.getlocale()[0] or "")))
            stored["record_audio"] = True
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(stored, ensure_ascii=True, indent=2), encoding="utf-8")
            temp.replace(path)
    marker.write_text(json.dumps({"checked_by": "1.0.3"}), encoding="utf-8")


def _meeting_languages(language):
    if not language:
        return {}
    return {"src_lang": "zh" if language.startswith("zh") else language, "out_lang": language}


def _has_meetings():
    path = DATA_DIR / "database.sqlite"
    if not path.exists():
        return False
    try:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meetings'").fetchone():
                return False
            return db.execute("SELECT 1 FROM meetings LIMIT 1").fetchone() is not None
        finally:
            db.close()
    except sqlite3.Error:
        return True  # in doubt, one that has been recording


def _settle_first_language(stored, readable):
    """Once, and written down: the settings file holds other things from the first start
    on, and what it does not say must not turn into Japanese by that."""
    if _has_meetings():
        first = "kept"
    else:
        first = _system_lang() or ("kept" if "src_lang" in stored else "none")
    if readable:  # a file that cannot be read is left for the person to look at
        try:
            _write(_config_path(), {**stored, "first_lang": first})
        except OSError:
            pass  # no room: settled again at the next start
    return first


def load():
    global _cfg
    with _lock:
        if _cfg is None:
            ensure_dirs()
            if not hold_defaults:
                _keep_previous_defaults()
            cfg = dict(DEFAULTS)
            stored, readable = {}, True
            try:
                stored = {k: v for k, v in json.loads(_config_path().read_text()).items() if k in DEFAULTS}
            except FileNotFoundError:
                pass
            except Exception:
                readable = False
            first = stored.get("first_lang", "")
            # Not while the earlier data has no copy: that data stays as it is, defaults and all.
            if not first and not hold_defaults and not ("src_lang" in stored and "out_lang" in stored):
                first = _settle_first_language(stored, readable)
            if first in _ENUMS["out_lang"]:
                cfg.update(_meeting_languages(first))
            cfg.update(stored)
            cfg["first_lang"] = "kept" if first and "src_lang" in stored else first
            for k in DEFAULTS:
                env = os.environ.get("MC_" + k.upper())
                if env is None:
                    continue
                if isinstance(DEFAULTS[k], bool):
                    cfg[k] = env == "1"
                elif isinstance(DEFAULTS[k], list):
                    cfg[k] = [x.strip() for x in env.split(",") if x.strip()]
                else:
                    cfg[k] = type(DEFAULTS[k])(env)
            if cfg.get("src_lang") == "auto":
                sl = _system_lang()
                cfg["src_lang"] = "zh" if (sl or "").startswith("zh") else sl if sl in {"ja", "en"} else "ja"
            _cfg = cfg
        return _cfg


# agent_mcp.py has these four as well, since it imports nothing of Deban: a test holds them equal.
def _system_lang():
    """The system's own language: "zh", "zh-Hant", "ja", "en", or None where it is none of
    these. Told by its code (zh-CN, zh-Hant-TW, ja-JP), never by a name it is shown under."""
    return next(filter(None, map(_language_of, _system_codes())), None)


def _language_of(code):
    parts = code.lower().replace("_", "-").split(".")[0].split("-")
    if parts[0] == "zh":  # the script, where told, counts before the place
        hant = "hans" not in parts and any(p in ("hant", "cht", "tw", "hk", "mo") for p in parts[1:])
        return "zh-Hant" if hant else "zh"
    return parts[0] if parts[0] in ("ja", "en") else None


def _system_codes():
    """The codes of the languages the system is shown in, the preferred one first."""
    if sys.platform == "win32":  # getlocale() says "Chinese (Simplified)_China" there
        import ctypes
        return [locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")]
    if sys.platform == "darwin":  # the app starts the service with no LANG to read
        return _mac_languages()
    return [locale.getlocale()[0] or ""]


def _mac_languages():
    """The list in System Settings, such as ["zh-Hans-CN", "en-CN"]."""
    import ctypes
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ref, index = ctypes.c_void_p, ctypes.c_long
    cf.CFLocaleCopyPreferredLanguages.restype = ref
    cf.CFArrayGetCount.argtypes, cf.CFArrayGetCount.restype = [ref], index
    cf.CFArrayGetValueAtIndex.argtypes, cf.CFArrayGetValueAtIndex.restype = [ref, index], ref
    cf.CFStringGetCString.argtypes = [ref, ctypes.c_char_p, index, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ref]
    languages = cf.CFLocaleCopyPreferredLanguages()
    if not languages:
        return []
    try:
        text, said = ctypes.create_string_buffer(64), []
        for i in range(cf.CFArrayGetCount(languages)):
            if cf.CFStringGetCString(cf.CFArrayGetValueAtIndex(languages, i), text, len(text), 0x08000100):  # UTF-8
                said.append(text.value.decode("utf-8"))
        return said
    finally:
        cf.CFRelease(languages)


def language_to_ask():
    """None where the meeting's language is not to be asked. On a new installation where nobody
    has chosen it: what to have selected in the question, "" for nothing."""
    first = get("first_lang")
    if first in ("", "kept") or "MC_SRC_LANG" in os.environ:
        return None
    return "" if first == "none" else get("src_lang")


def language_unchosen():
    """Nobody has said what meetings are held in and the system's language does not tell:
    not to be taken for Japanese."""
    return language_to_ask() == ""


def keep_meeting_language(language):
    """For a meeting that is being started in it: saved, or OSError and nothing changed.
    Returns what puts the settings back, for a meeting that did not start after all."""
    keys = ("src_lang", "out_lang", "first_lang")
    cfg = load()
    with _lock:
        held = {k: cfg[k] for k in keys}
        stored = _stored()

    def put_back():
        with _lock:
            cfg.update(held)
            disk = {k: v for k, v in _stored().items() if k not in keys}
            disk.update({k: stored[k] for k in keys if k in stored})
            if not hold_defaults:
                try:
                    _write(_config_path(), disk)
                except OSError:
                    pass  # no room: what was just written stays

    try:
        update({"src_lang": language})
    except OSError:
        cfg.update(held)
        raise
    return put_back


def _stored():
    try:
        return {k: v for k, v in json.loads(_config_path().read_text()).items() if k in DEFAULTS}
    except Exception:
        return {}


def reload():
    global _cfg
    with _lock:
        _cfg = None
    return load()


def get(key):
    return load()[key]


_ENUMS = {"src_lang": {"ja", "en", "zh"}, "out_lang": {"zh", "zh-Hant", "ja", "en"},
          "ui_lang": {"", "ja", "en", "zh", "zh-Hant"},
          "window_lang": {"", "ja", "en", "zh", "zh-Hant"}, "plugin_lang": {"", "ja", "en", "zh", "zh-Hant"},
          "first_lang": {"", "none", "kept", "ja", "en", "zh", "zh-Hant"}}


def _validate(k, v):
    d = DEFAULTS[k]
    try:
        if isinstance(d, bool):
            return bool(v)
        if isinstance(d, int):
            return int(v)
        if isinstance(d, float):
            v = float(v)
            return min(1.0, max(0.0, v)) if k.endswith("_threshold") else v
        if isinstance(d, list):
            return [str(x).strip()[:30] for x in v if str(x).strip()][:50] if isinstance(v, list) else None
        v = str(v).strip()
        if k in _ENUMS and v not in _ENUMS[k]:
            return None
        return v[:100]
    except Exception:
        return None


def update(patch: dict):
    cfg = load()
    with _lock:
        disk = _stored()
        chosen = False
        for k, v in patch.items():
            if k not in DEFAULTS or v is None:
                continue
            v = _validate(k, v)
            if v is None:
                continue
            cfg[k] = v
            disk[k] = v
            chosen = chosen or k == "src_lang"
        if chosen and cfg["first_lang"] not in ("", "kept"):  # the first time: not asked again
            if "out_lang" not in disk:  # still the system's, or with none, the one just chosen
                if cfg["first_lang"] == "none":
                    cfg["out_lang"] = cfg["src_lang"]
                disk["out_lang"] = cfg["out_lang"]
            cfg["first_lang"] = disk["first_lang"] = "kept"
        # While the earlier data has no copy, its settings file is part of what
        # must stay as it is (the page saves its language as soon as it opens).
        if not hold_defaults:
            _write(_config_path(), disk)
    return cfg


def _write(path, settings):
    """In one step, so that a full disk leaves the settings as they were and not empty."""
    temp = path.with_suffix(".tmp")
    try:
        temp.write_text(json.dumps(settings, ensure_ascii=True, indent=2), encoding="utf-8")
        for left in reversed(range(10)):
            try:
                temp.replace(path)
                break
            except PermissionError:  # Windows: somebody is reading it at this instant
                if not left:
                    raise
                time.sleep(0.02)
    finally:
        temp.unlink(missing_ok=True)


_ANON_LABEL = {"ja": "話者{}", "zh": "发言人{}", "zh-Hant": "發言人{}", "en": "Speaker {}"}


_UNSURE = {"ja": "話者不明", "zh": "不确定是谁", "zh-Hant": "不確定是誰", "en": "Speaker unsure"}


_OWN = {"ja": "自分", "zh": "我", "zh-Hant": "我", "en": "Me"}


def panel_language():
    """The language of the plugin's panel, for the copy of Deban the plugin downloaded;
    "" for every other copy, whatever a plugin has said: there the person's choice holds.
    The two share their settings, so this is decided when read, not when written."""
    said = get("plugin_lang")
    if not said:
        return ""
    from .connector import own_copy
    return said if own_copy() else ""


def window_language():
    """What the window speaks when no panel says: the person's choice, else its system's."""
    return get("ui_lang") or get("window_lang")


def language():
    """What Deban's own words are said in."""
    return panel_language() or window_language() or _system_lang() or "en"


def title_language():
    """What a meeting with no name of its own is called in: the language of the interface."""
    return language()


def ai_title_language():
    """What the AI is asked to name a meeting in: the meeting's language, or the panel's."""
    return panel_language() or str(get("src_lang") or "ja")


def own_label():
    """What the person's own lines are put down to."""
    return get("self_name") or _OWN.get(language(), _OWN["en"])


def unsure_label():
    """Who said a line that may or may not be the person's."""
    return _UNSURE.get(language(), _UNSURE["en"])


def anon_label(n):
    return _ANON_LABEL.get(language(), _ANON_LABEL["en"]).format(n)
