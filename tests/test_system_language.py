"""The system's language is read from its code, and a new installation starts in it.

Windows and macOS are played here: what their calls answer is given to the program, which
does the rest. Nothing here has run on Windows.
"""
import ast
import ctypes
import json
import locale
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

from test_data_layer import ROOT, run

from app import agent_mcp, config

MODULES = (config, agent_mcp)

# The number Windows gives for its display language, what Python's getlocale() says on the
# same machine, and what Deban is to make of it. The name is never read.
WINDOWS = [(0x0804, "Chinese (Simplified)_China", "zh"),
           (0x1004, "Chinese (Simplified)_Singapore", "zh"),
           (0x0404, "Chinese (Traditional)_Taiwan", "zh-Hant"),
           (0x0C04, "Chinese (Traditional)_Hong Kong SAR", "zh-Hant"),
           (0x7C04, "Chinese (Traditional)", "zh-Hant"),
           (0x0409, "English_United States", "en"),
           (0x0809, "English_United Kingdom", "en"),
           (0x0411, "Japanese_Japan", "ja"),
           (0x040C, "French_France", None),
           (0, "", None)]

# The list macOS keeps, the preferred language first.
MAC = [(["zh-Hans-CN", "en-CN"], "zh"),
       (["zh-CN"], "zh"),
       (["zh-Hant-TW"], "zh-Hant"),
       (["zh-TW"], "zh-Hant"),
       (["zh-HK"], "zh-Hant"),
       (["zh-Hans-TW"], "zh"),  # simplified characters, whatever the place
       (["en-US"], "en"),
       (["en-JP", "ja-JP"], "en"),
       (["ja-JP"], "ja"),
       (["fr-FR", "ja-JP"], "ja"),
       (["fr-FR"], None),
       ([], None)]

# Elsewhere, what the locale the program was started in is called.
OTHER = [("zh_CN", "zh"), ("zh_TW", "zh-Hant"), ("en_US", "en"), ("ja_JP", "ja"),
         ("fr_FR", None), ("C", None), (None, None)]


class SystemLanguageTests(unittest.TestCase):
    def test_windows_by_the_language_number_and_never_the_name(self):
        for number, name, expected in WINDOWS:
            windll = mock.Mock()
            windll.kernel32.GetUserDefaultUILanguage.return_value = number
            with mock.patch.object(sys, "platform", "win32"), \
                    mock.patch.object(ctypes, "windll", windll, create=True), \
                    mock.patch.object(locale, "getlocale", return_value=(name, "1252")):
                for module in MODULES:
                    with self.subTest(module=module.__name__, name=name):
                        self.assertEqual(module._system_lang(), expected)

    def test_mac_by_the_list_of_preferred_languages(self):
        for codes, expected in MAC:
            for module in MODULES:
                with self.subTest(module=module.__name__, codes=codes), \
                        mock.patch.object(sys, "platform", "darwin"), \
                        mock.patch.object(module, "_mac_languages", return_value=codes):
                    self.assertEqual(module._system_lang(), expected)

    def test_elsewhere_by_the_locale(self):
        for name, expected in OTHER:
            for module in MODULES:
                with self.subTest(module=module.__name__, name=name), \
                        mock.patch.object(sys, "platform", "linux"), \
                        mock.patch.object(locale, "getlocale", return_value=(name, "UTF-8")):
                    self.assertEqual(module._system_lang(), expected)

    @unittest.skipUnless(sys.platform == "darwin", "asks macOS itself")
    def test_macos_answers_with_codes(self):
        # Whatever this Mac is set to, and also with nothing in the environment to read.
        for module in MODULES:
            codes = module._mac_languages()
            self.assertTrue(codes)
            for code in codes:
                self.assertRegex(code, r"^[a-z]{2,3}(-[A-Za-z0-9]+)*$")

    def test_the_two_copies_are_the_same(self):
        def functions(path):
            tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
            return {f.name: ast.dump(f) for f in tree.body
                    if isinstance(f, ast.FunctionDef)
                    and f.name in ("_system_lang", "_language_of", "_system_codes", "_mac_languages")}
        ours = functions("app/config.py")
        self.assertEqual(len(ours), 4)
        self.assertEqual(functions("app/agent_mcp.py"), ours)


# The system is what the test says it is, before anything reads it.
SYSTEM = """
import asyncio, datetime, json
from app import config
config._system_codes = lambda: {codes!r}
"""

FIRST_AND_LATER = """
def now():
    return [config.get("src_lang"), config.get("out_lang"), config.language_unchosen()]
out = {"first": now()}
config.update({"desktop_onboarded": True, "window_lang": "en"})  # what a first start writes
config.update({"ui_lang": "en"})  # and what choosing the interface's language writes
config.reload()
out["again"] = now()
config._system_codes = lambda: ["ja-JP"]  # the system's language is changed later
config.reload()
out["moved"] = now()
print(json.dumps(out))
"""

ASKED = """
from app import server
server.consent.recording_notice_needed = lambda: False
server.pipeline.ready = True
out = {"consent": server._consent_state()["language"],
       "start": server.meeting_start(server.StartIn()),
       "meetings": server.db.query_one("SELECT COUNT(*) n FROM meetings")["n"]}
server.settings_post({"translate_default": False})
out["other_settings"] = config.language_to_ask()
server.settings_post({"src_lang": "zh"})  # what the box saves
out["chosen"] = [config.language_to_ask(), server._consent_state()["language"]]
config.reload()
out["later"] = [config.get("src_lang"), config.get("out_lang"), config.language_to_ask()]
print(json.dumps(out))
"""

# A meeting from the question to its captions. Recognition is a stand-in that writes a
# sentence of whichever language it is told to listen for: no model, no sound device.
MEETING = """
import numpy as np
from app import server
SENTENCES = {"ja": "来週の予定を確認します", "zh": "我们确认一下下周的安排", "en": "Let us check the plan for next week"}
told = []
class Heard:
    engine, last_conf, last_drop = True, {}, None
    def set_glossary(self, terms):
        pass
    def transcribe(self, audio, language=None):
        told.append(language)
        return SENTENCES[language], language
pipeline = server.pipeline
pipeline.asr, pipeline.ready = Heard(), True
server.consent.recording_notice_needed = lambda: False
def say(mid):
    pipeline._process_segment(mid, "computer", datetime.datetime.now(), np.full(16000 * 3, 0.1, dtype=np.float32))
    row = server.db.query_one("SELECT text, lang FROM utterances WHERE meeting_id=? ORDER BY id DESC", (mid,))
    return [told[-1], row["lang"], row["text"] == SENTENCES[told[-1]]]
out = {"asked": server._consent_state()["language"]}
server.settings_post({"src_lang": "{first}"})  # chosen in the box
mid = server.meeting_start(server.StartIn(consent=True))["meeting_id"]
out["first"] = say(mid)
server.settings_post({"src_lang": "{second}", "translate_default": False})  # put right during the meeting
out["second"] = say(mid)
out["rest_of_the_settings_wait"] = config.get("translate_default")
pipeline.end_meeting(expected_mid=mid, by_user=True)
config.reload()
out["kept"] = [config.get("src_lang"), config.get("out_lang"), server._consent_state()["language"]]
print(json.dumps(out, ensure_ascii=False))
"""

# Whoever starts a meeting and says its language: saved only where the meeting starts.
SAID = """
from app import server
server.pipeline.ready, server.pipeline.asr.engine = True, True
def now():
    config.reload()
    return [config.get("src_lang"), config.get("out_lang"), config.language_to_ask()]
def start(**more):
    result = server.meeting_start(server.StartIn(**more))
    return result.get("error") or "started"
out = {"before": now()}
server.consent.recording_notice_needed = lambda: True
out["not_agreed"] = [start(meeting_language="en"), now()]
server.consent.recording_notice_needed = lambda: False
server.pipeline.ready = False
out["not_ready"] = [start(meeting_language="en"), now()]
server.pipeline.ready = True
real = server._start_meeting
server._start_meeting = lambda s: {"error": "capture_unavailable"}
out["no_capture"] = [start(meeting_language="en"), now()]
server._start_meeting = real
def full(path, settings):
    raise OSError(28, "No space left on device")
write, config._write = config._write, full
out["not_saved"] = [start(meeting_language="en"), server.db.query_one("SELECT COUNT(*) n FROM meetings")["n"]]
config._write = write
out["after_not_saved"] = now()
out["started"] = [start(meeting_language="en"), now()]
out["while_one_goes_on"] = [start(meeting_language="ja"), now()]
print(json.dumps(out))
"""

# Chosen on the start page: what it posts, then the next start.
PICKED = """
from app import server
server.settings_post({picked})
config.reload()
print(json.dumps([config.get("src_lang"), config.get("out_lang")]))
"""

# An installation with a database, and a meeting in it where `meetings` says so; then its
# settings as an earlier version left them, with no language in them.
USED = """
import json
from app import config, db
config.update({{"src_lang": "ja", "out_lang": "zh"}})
db.query("SELECT 1")
if {meetings}:
    db.insert("meetings", {{"title": "t", "started_at": 1.0, "created_at": 1.0, "status": "done"}})
(config.DATA_DIR / "config.json").write_text(json.dumps({{"desktop_onboarded": True, "ui_lang": "zh"}}))
print("null")
"""

TITLES = """
from app.pipeline import Pipeline
out = {}
for window, chosen, src in (("zh", "", "ja"), ("zh-Hant", "", "zh"), ("en", "", "ja"), ("ja", "", "en"), ("en", "zh", "ja")):
    config.update({"window_lang": window, "ui_lang": chosen, "src_lang": src})
    title = Pipeline._fallback_title(datetime.datetime(2026, 12, 29, 9, 5))
    out[f"{window}/{chosen}/{src}"] = [title, config.ai_title_language()]
print(json.dumps(out, ensure_ascii=False))
"""

RESTORE = """
import io, zipfile
from app import exporter
config.load()
data = io.BytesIO()
with zipfile.ZipFile(data, "w") as z:
    z.writestr("settings/config.json", json.dumps({"src_lang": "ja", "out_lang": "zh"}))
with zipfile.ZipFile(data) as z:
    exporter._restore_config(z, z.namelist())
config.reload()
print(json.dumps([config.get("src_lang"), config.get("out_lang")]))
"""


class NewInstallationTests(unittest.TestCase):
    def play(self, codes, code, before=None, used=None):
        with tempfile.TemporaryDirectory() as d:
            data = pathlib.Path(d) / "data"
            if before is not None:
                data.mkdir()
                for name, content in before.items():
                    (data / name).write_text(content)
            if used is not None:
                run(USED.format(meetings=used), data)
            out = run(SYSTEM.format(codes=codes) + code, data)
            try:
                stored = json.loads((data / "config.json").read_text())
            except FileNotFoundError:
                stored = None
        return out, stored

    def test_it_starts_in_the_systems_language_and_stays_there(self):
        for system, expected in (("zh-CN", ["zh", "zh", False]), ("zh-TW", ["zh", "zh-Hant", False]),
                                 ("en-US", ["en", "en", False]), ("ja-JP", ["ja", "ja", False])):
            with self.subTest(system=system):
                out, stored = self.play([system], FIRST_AND_LATER)
                self.assertEqual(out, {"first": expected, "again": expected, "moved": expected})
                self.assertNotIn("src_lang", stored)  # found, not chosen: a restored choice still wins

    def test_nothing_recorded_yet_follows_the_system(self):
        # Opened before, and only other things written: a settings file alone, or an empty database too.
        for case in ({"before": {"config.json": json.dumps({"ui_lang": "zh"})}}, {"used": False}):
            with self.subTest(case=case):
                out, stored = self.play(["zh-TW"], FIRST_AND_LATER, **case)
                self.assertEqual(out["again"], ["zh", "zh-Hant", False])
                self.assertEqual(stored["first_lang"], "zh-Hant")
                out, _ = self.play(["fr-FR"], FIRST_AND_LATER, **case)
                self.assertEqual(out["again"], ["ja", "zh", True])  # asked, not taken for Japanese

    def test_one_that_has_recorded_and_never_chosen_stays_japanese(self):
        for system in ("zh-CN", "en-US", "fr-FR"):
            with self.subTest(system=system):
                out, stored = self.play([system], FIRST_AND_LATER, used=True)
                self.assertEqual(out, {name: ["ja", "zh", False] for name in ("first", "again", "moved")})
                self.assertEqual(stored["first_lang"], "kept")

    def test_what_was_stored_is_left_as_it_was(self):
        both = {"config.json": json.dumps({"src_lang": "en", "out_lang": "ja"})}
        out, stored = self.play(["zh-CN"], FIRST_AND_LATER, both)
        self.assertEqual(out["again"], ["en", "ja", False])
        self.assertNotIn("first_lang", stored)
        # One of the two alone: the other is filled in from the system, the stored one stays.
        out, _ = self.play(["zh-CN"], FIRST_AND_LATER, {"config.json": json.dumps({"src_lang": "en"})})
        self.assertEqual(out["again"], ["en", "zh", False])

    def test_the_language_picked_on_the_start_page_outlasts_a_restart(self):
        for system in ("zh-CN", "ja-JP", "fr-FR"):
            with self.subTest(system=system):
                out, stored = self.play([system], PICKED.replace("{picked}", '{"src_lang": "en"}'))
                self.assertEqual(out[0], "en")
                self.assertEqual(stored["src_lang"], "en")

    def test_no_known_language_is_asked_for_before_a_meeting_and_never_taken_for_japanese(self):
        out, stored = self.play(["fr-FR"], ASKED)
        self.assertEqual(out, {"consent": {"selected": ""}, "start": {"error": "language_required"}, "meetings": 0,
                               "other_settings": "", "chosen": [None, None], "later": ["zh", "zh", None]})
        self.assertEqual(stored["first_lang"], "kept")

    def test_three_meetings_in_another_language_than_the_systems_or_the_same(self):
        for system, first, second, selected, out_lang in (
                ("zh-CN", "ja", "zh", "zh", "zh"),    # a Chinese system, a meeting in Japanese
                ("en-US", "en", "ja", "en", "en"),    # an English system, a meeting in English
                ("ja-JP", "zh", "en", "ja", "ja"),    # a Japanese system, a meeting in Chinese
                ("zh-TW", "ja", "en", "zh", "zh-Hant")):
            with self.subTest(system=system, meeting=first):
                out, stored = self.play([system], MEETING.replace("{first}", first).replace("{second}", second))
                self.assertEqual(out, {"asked": {"selected": selected}, "first": [first, first, True],
                                       "second": [second, second, True], "rest_of_the_settings_wait": True,
                                       "kept": [second, out_lang, None]})
                self.assertEqual(stored["out_lang"], out_lang)  # what the person reads stays the system's

    def test_a_language_said_with_the_start_is_saved_only_if_the_meeting_starts(self):
        self.maxDiff = None
        out, stored = self.play(["zh-CN"], SAID)
        untouched = ["zh", "zh", "zh"]
        self.assertEqual(out, {"before": untouched, "not_agreed": ["consent_required", untouched],
                               "not_ready": ["not_ready", untouched], "no_capture": ["capture_unavailable", untouched],
                               "not_saved": ["not_saved", 0], "after_not_saved": untouched,
                               "started": ["started", ["en", "zh", None]],
                               "while_one_goes_on": ["busy", ["en", "zh", None]]})

    def test_a_default_name_is_in_the_interfaces_language(self):
        out, _ = self.play(["ja-JP"], TITLES)
        self.assertEqual(out, {"zh//ja": ["会议 2026-12-29 09:05", "ja"],
                               "zh-Hant//zh": ["會議 2026-12-29 09:05", "zh"],
                               "en//ja": ["Meeting 2026-12-29 09:05", "ja"],
                               "ja//en": ["会議 2026-12-29 09:05", "en"],
                               "en/zh/ja": ["会议 2026-12-29 09:05", "ja"]})

    def test_a_backup_brings_its_languages_to_a_new_installation(self):
        out, _ = self.play(["zh-TW"], RESTORE)
        self.assertEqual(out, ["ja", "zh"])


if __name__ == "__main__":
    unittest.main()
