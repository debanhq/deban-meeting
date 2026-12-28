"""The builds that are not the released one: a trial copy that shares nothing with
an installed Deban, and the blind-test copy, whose entry points no other build has."""
import hashlib
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

import fake_app
from test_connector_start import free_port, listening, wait_for
from test_data_layer import ROOT, service_python

sys.path.insert(0, str(ROOT / "scripts"))
import check_blind_free  # noqa: E402
import flavor  # noqa: E402

LANGUAGES = ("en", "zh-Hans", "zh-Hant", "ja")


def built_plist(which):
    """The Info.plist this flavor's build writes: in a file by itself, no part of anything."""
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / "written.plist"
        shutil.copy(ROOT / "native/mac/Info.plist", path)
        flavor.plist(which, path)
        return plistlib.loads(path.read_bytes())


def staged(folder, which):
    """What build-macos.sh puts into the app for this flavor, less the bundled Python. The
    folder is no ".app", and its identifier and name are a test's own."""
    app = pathlib.Path(folder) / f"{fake_app.NAME}-{which}"
    contents = app / "Contents"
    approot = contents / "Resources" / "backend" / "approot"
    approot.mkdir(parents=True)
    shutil.copytree(ROOT / "app", approot / "app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "main.py", approot / "main.py")
    flavor.stage(which, approot)
    shutil.copy(ROOT / "native/mac/Info.plist", contents / "Info.plist")
    flavor.plist(which, contents / "Info.plist")
    name = plistlib.loads((contents / "Info.plist").read_bytes())["CFBundleDisplayName"]
    for language in LANGUAGES:
        lproj = contents / "Resources" / f"{language}.lproj"
        lproj.mkdir()
        text = (ROOT / f"native/mac/lproj/{language}.lproj/InfoPlist.strings").read_text(encoding="utf-8")
        (lproj / "InfoPlist.strings").write_text(text.replace("{app}", name), encoding="utf-8")
    flavor.localize(which, contents / "Resources")
    (contents / "MacOS").mkdir()
    (contents / "MacOS" / "Deban").write_bytes(b"an executable\n")   # the name the build checks look for
    fake_app.rename(contents / "Info.plist")
    return app, approot


def snapshot(folder):
    return {str(p.relative_to(folder)): (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "folder",
                                        p.stat().st_mtime_ns) for p in sorted(folder.rglob("*"))}


SHOWN_NAME = (ROOT / "app/appname.txt").read_text(encoding="utf-8").strip()


def sentences(which):
    """Every place a build says its name to the system, finished."""
    with tempfile.TemporaryDirectory() as folder:
        app, _ = staged(folder, which)
        info = built_plist(which)
        found = {"name": info["CFBundleName"], "shown": info["CFBundleDisplayName"],
                 "mic": info["NSMicrophoneUsageDescription"], "audio": info["NSAudioCaptureUsageDescription"]}
        for language in LANGUAGES:
            found[language] = (app / f"Contents/Resources/{language}.lproj/InfoPlist.strings").read_text(encoding="utf-8")
        return found


class NameTests(unittest.TestCase):
    def check(self, which, names):
        found = sentences(which)
        self.assertEqual((found["name"], found["shown"]), (names["en"], names["en"]))
        self.assertEqual(found["mic"], f"{names['en']} uses the microphone to record your speech in meetings.")
        self.assertTrue(found["audio"].startswith(f"{names['en']} records the sound your computer plays"), found["audio"])
        for language in LANGUAGES:
            name = names.get(language, names["en"])
            for key in ("NSMicrophoneUsageDescription", "NSAudioCaptureUsageDescription"):
                line = next(l for l in found[language].splitlines() if l.startswith(key))
                self.assertTrue(line.startswith(f'{key} = "{name} '), line)
                self.assertEqual(line.count("Deban"), 1, line)          # no name put inside a name
            self.assertNotIn("{app}", found[language])

    def test_every_identity_in_every_language(self):
        self.check("release", {"en": SHOWN_NAME})
        for which in ("trial", "blind"):
            self.check(which, flavor.SHOWN[which])

    def test_the_old_name_comes_back_by_changing_one_file(self):
        real = flavor.release_name
        flavor.release_name = lambda: "Deban"
        try:
            self.check("release", {"en": "Deban"})
        finally:
            flavor.release_name = real

    def test_a_trial_copy_can_be_given_the_old_name_and_a_lower_version(self):
        with unittest.mock.patch.dict(os.environ, {"DEBAN_SHOWN_NAME": "Deban 测试", "DEBAN_BUILD_VERSION": "1.0.6"}):
            self.check("trial", {"en": "Deban 测试"})
            info = built_plist("trial")
            self.assertEqual((flavor.file_name("trial"), info["CFBundleIdentifier"], info["CFBundleShortVersionString"]),
                             ("Deban 测试2.app", "app.deban.desktop.trial2", "1.0.6"))
            self.check("release", {"en": SHOWN_NAME})                # the released build takes neither

    def test_nothing_else_writes_the_name_out(self):
        import re
        said = re.compile(r"(?<![\w$.\\-])Deban(?![\w-])")
        for path in ("ui/src/i18n.js", "ui/src/statusStrings.js", "ui/src/consentStrings.js", "ui/src/captureStrings.js"):
            for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
                if not line.lstrip().startswith(("//", "import ")):
                    self.assertIsNone(said.search(line), f"{path}: {line[:80]}")
        for path in ("app/db.py", "app/exporter.py"):     # errors a person reads
            for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
                self.assertNotRegex(line, r"(please update|a newer) Deban\b", path)
        # Windows: plain text in Rust and in its splash page, neither built here, held to the same file.
        for path in ("src-tauri/src/lib.rs", "src-tauri/src/quit.rs", "src-tauri/splash/index.html"):
            for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
                if line.lstrip().startswith("//") or ".expect(" in line:
                    continue
                quoted = r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|<title>[^<]*</title>''' if path.endswith(".html") else r'"(?:[^"\\]|\\.)*"'
                for text in re.findall(quoted, line):
                    for at in re.finditer(r"(?<![\w.-])Deban(?![\w-])", text):
                        self.assertTrue(text[at.start():].startswith(SHOWN_NAME), f"{path}: {text[:80]}")


# The trial copy handed out before this one: still installed where it was tried, with its data.
EARLIER_TRIAL = ("Deban 测试.app", "app.deban.desktop.trial", "Deban-Desktop-Trial", "deban-trial", 47652,
                 "Deban-Orca-Trial")
RELEASED = ("Deban.app", "app.deban.desktop", "Deban-Desktop", "deban", 47651, "Deban-Orca")


class TrialTests(unittest.TestCase):
    def test_the_released_the_earlier_trial_and_this_one_can_all_be_there_at_once(self):
        # File name, identifier, launcher lock, data folder, port, pairing folder: no two alike.
        all_of_them = (RELEASED, EARLIER_TRIAL, *flavor.COPIES.values())
        for at, what in enumerate(("file", "identifier", "lock", "data", "port", "pairing")):
            values = [str(each[at]).lower() for each in all_of_them]
            self.assertEqual(len(set(values)), len(values), what)
        # The plugin's own download is told by where it lies: every pairing folder starts alike.
        self.assertTrue(all(each[5].startswith("Deban-Orca") for each in all_of_them))

    def test_the_released_build_is_the_sources_with_the_shown_name_put_in(self):
        with tempfile.TemporaryDirectory() as folder:
            app, approot = staged(folder, "release")
            self.assertEqual(flavor.file_name("release"), "Deban.app")
            for name in ("main.py", "app/identity.py"):
                self.assertEqual((approot / name).read_bytes(), (ROOT / name).read_bytes(), name)
            source = plistlib.loads((ROOT / "native/mac/Info.plist").read_bytes())
            built = built_plist("release")
            self.assertEqual(built, {key: value.replace("{app}", SHOWN_NAME) if key in flavor.NAMED else value
                                     for key, value in source.items()})
            self.assertEqual((built["CFBundleIdentifier"], built["CFBundleExecutable"]), ("app.deban.desktop", "Deban"))
            self.assertFalse((approot / "blind.py").exists())
        sys.path.insert(0, str(ROOT))
        from app import identity
        self.assertEqual((identity.FLAVOR, identity.DATA_FOLDER, identity.CONNECTOR_PORT, identity.PAIR_FOLDER),
                         ("release", None, 47651, "Deban-Orca"))

    def test_a_trial_build_has_its_own_of_everything_and_says_it_is_a_trial(self):
        with tempfile.TemporaryDirectory() as folder:
            app, approot = staged(folder, "trial")
            info = built_plist("trial")
            self.assertEqual((flavor.file_name("trial"), info["CFBundleIdentifier"], info["CFBundleDisplayName"],
                              info["DebanSupportFolder"]),
                             ("Deban 测试2.app", "app.deban.desktop.trial2", "Deban Meeting Trial", "Deban-Desktop-Trial2"))
            self.assertTrue(info["NSMicrophoneUsageDescription"].startswith("Deban Meeting Trial uses "))
            self.assertTrue(info["LSHasLocalizedDisplayName"])
            for language, shown in (("zh-Hans", "Deban Meeting 测试"), ("zh-Hant", "Deban Meeting 測試"),
                                    ("ja", "Deban Meeting テスト"), ("en", "Deban Meeting Trial")):
                text = (app / f"Contents/Resources/{language}.lproj/InfoPlist.strings").read_text(encoding="utf-8")
                self.assertIn(f'CFBundleDisplayName = "{shown}";', text, language)
                self.assertRegex(text, rf'NSAudioCaptureUsageDescription = "{shown} ', language)
            code = """
import json
from app import config, identity, connector
print(json.dumps([str(config.DATA_DIR), identity.CONNECTOR_PORT, connector.PORT, str(connector.pair_dir())]))
"""
            home = pathlib.Path(folder) / "home"
            run = subprocess.run([sys.executable, "-c", code], cwd=approot, capture_output=True, text=True, timeout=120,
                                 env={**os.environ, "HOME": str(home), "USERPROFILE": str(home), "MC_DATA_DIR": str(home / "elsewhere"),
                                      "XDG_DATA_HOME": ""})
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            data, port, served, pairs = json.loads(run.stdout.strip().splitlines()[-1])
            # Whatever the environment says, and the models with it (DATA_DIR/models).
            self.assertEqual(pathlib.Path(data), home / ".local/share/deban-trial2")
            self.assertEqual((port, served), (47654, 47654))
            pairs = pathlib.Path(pairs).as_posix()
            self.assertTrue(pairs.endswith("Deban-Orca-Trial2/pair") or pairs.endswith("deban-orca-trial2/pair"), pairs)

    @unittest.skipIf(sys.platform == "win32", "the Mac app")
    def test_a_running_trial_neither_reads_nor_writes_the_installed_debans_data(self):
        """The real service of a trial build, started and stopped, with every file it
        opens, lists or renames watched."""
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder).resolve()
            _, approot = staged(folder, "trial")
            home = folder / "home"
            installed = home / ".local" / "share" / "deban"
            (installed / "models").mkdir(parents=True)
            (installed / "connector").mkdir(mode=0o700)
            for name in ("config.json", "database.sqlite", "app.log", "instance.lock", "connector/connections.json"):
                (installed / name).write_bytes(b"the installed Deban's " + name.encode())
            older = home / ".local" / "share" / "deban-oss"   # an even earlier folder must not be moved either
            older.mkdir()
            (older / "config.json").write_bytes(b"{}")
            earlier = home / ".local" / "share" / "deban-trial"    # the trial copy somebody has now
            (earlier / "connector").mkdir(parents=True, mode=0o700)
            for name in ("config.json", "database.sqlite", "app.log", "instance.lock", "connector/connections.json"):
                (earlier / name).write_bytes(b"the earlier trial's " + name.encode())
            before = snapshot(installed), snapshot(older), snapshot(earlier)
            seen = folder / "seen.txt"
            port, door = free_port(), free_port()
            identity = approot / "app" / "identity.py"       # only the port: 47654 may be in use here
            identity.write_text(identity.read_text().replace("CONNECTOR_PORT = 47654", f"CONNECTOR_PORT = {door}"))
            start = f"""
import os, sys
seen = open({str(seen)!r}, "a", buffering=1)
def watch(event, args):
    if event in ("open", "os.listdir", "os.scandir", "os.rename", "os.remove", "os.mkdir", "os.chmod",
                 "sqlite3.connect", "shutil.copyfile", "shutil.copytree"):
        for value in args[:2]:
            if isinstance(value, (str, bytes, os.PathLike)):
                seen.write(event + " " + os.path.abspath(os.fsdecode(value)) + "\\n")
sys.addaudithook(watch)
sys.path.insert(0, os.getcwd())
import main
main.main()
"""
            python, env = service_python({
                **os.environ, "HOME": str(home), "XDG_DATA_HOME": "", "MC_DATA_DIR": str(installed),
                "MC_PORT": str(port), "MC_PARENT_PIPE": "1", "MC_OPEN_CODE_STDIN": "1", "MC_ORCA": "1",
                "HF_HUB_OFFLINE": "1"})
            env.pop("MC_SHELL_WINDOW", None)
            errors = (folder / "errors.txt").open("w+b")
            self.addCleanup(errors.close)
            process = subprocess.Popen([python, "-c", start], cwd=approot, env=env, stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=errors)
            try:
                process.stdin.write(("0" * 64 + "\n").encode() * 3)
                process.stdin.flush()
                trial = home / ".local" / "share" / "deban-trial2"
                self.assertTrue(wait_for(lambda: listening(door), 90))
                self.assertTrue(wait_for(lambda: (trial / "database.sqlite").exists()
                                         and list((trial).glob("backups*/*")) , 60))
                time.sleep(1)
            finally:
                process.stdin.close()
                process.wait(60)
            errors.seek(0)
            self.assertEqual(process.returncode, 0, errors.read()[-2000:])
            watched = seen.read_text().splitlines()
            self.assertTrue(any(str(trial) in line for line in watched), "nothing was watched")
            touched = [line for line in watched
                       if any((line.split(" ", 1)[1] + "/").startswith(str(p) + "/") for p in (installed, older, earlier))]
            self.assertEqual(touched, [])
            self.assertEqual((snapshot(installed), snapshot(older), snapshot(earlier)), before)
            self.assertFalse(older.is_symlink())


class BlindTests(unittest.TestCase):
    def test_the_check_passes_the_released_and_trial_builds_and_fails_a_blind_one(self):
        with tempfile.TemporaryDirectory() as folder:
            for which in ("release", "trial"):
                app, approot = staged(folder, which)
                self.assertEqual(check_blind_free.problems(app), [], which)
            app, approot = staged(folder, "blind")
            found = "\n".join(check_blind_free.problems(app)).replace("\\", "/")
            for expected in ("blind-test file: Contents/Resources/backend/approot/blind.py", "app_main.py",
                             "bundle identifier", "deban-blind"):
                self.assertIn(expected, found)
            self.assertEqual(subprocess.run([sys.executable, "-I", str(ROOT / "scripts/check_blind_free.py"), str(app)],
                                            capture_output=True).returncode, 1)
            self.assertIn("cannot check", check_blind_free.problems(pathlib.Path(folder) / "nothing.app")[0])

    def test_the_check_finds_an_entry_slipped_into_a_released_build(self):
        with tempfile.TemporaryDirectory() as folder:
            app, approot = staged(folder, "release")
            (approot / "app" / "extra.py").write_text('SETTINGS = "blind-test.json"\n')
            self.assertTrue(check_blind_free.problems(app))
            (approot / "app" / "extra.py").unlink()
            (app / "Contents/MacOS/Deban").write_bytes(b"...BlindTest...")
            self.assertTrue(check_blind_free.problems(app))

    def test_the_build_checks_every_build_but_the_blind_one_and_only_that_one_gets_the_entries(self):
        build = (ROOT / "scripts/build-macos.sh").read_text(encoding="utf-8")
        for line in ('[ "$FLAVOR" = blind ] && BLIND_ONLY=(-D BLIND_TEST blindtest/Blind.swift)',
                     '[ "$FLAVOR" = blind ] || "$PY" -I scripts/check_blind_free.py "$APP"',
                     'flavor.py stage "$FLAVOR"', 'flavor.py plist "$FLAVOR"', 'flavor.py localize "$FLAVOR"'):
            self.assertIn(line, build)
        self.assertEqual(build.count("Blind.swift"), 1)
        package = (ROOT / "scripts/package-macos-release.sh").read_text(encoding="utf-8")
        self.assertIn('check_blind_free.py" "$SOURCE"', package)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
    def test_the_swift_entry_is_compiled_only_with_its_flag(self):
        sources = [str(p) for p in sorted((ROOT / "native/mac").glob("*.swift"))]
        with tempfile.TemporaryDirectory() as folder:
            for name, extra, holds in (("plain", [], False), ("blind", ["-D", "BLIND_TEST", str(ROOT / "blindtest/Blind.swift")], True)):
                out = pathlib.Path(folder) / name
                built = subprocess.run(["swiftc", "-target", "arm64-apple-macos15.0", *extra, *sources, "-o", str(out)],
                                       capture_output=True, text=True, timeout=600)
                self.assertEqual(built.returncode, 0, built.stderr[-3000:])
                content = out.read_bytes()
                self.assertEqual(any(mark in content for mark in check_blind_free.MARKS), holds, name)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
    def test_the_first_use_window_comes_for_someone_who_has_not_finished_the_guide(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            (folder / "main.swift").write_text('print(BlindTest.firstUse())\n', encoding="utf-8")
            built = subprocess.run(["swiftc", str(ROOT / "blindtest/Blind.swift"), str(folder / "main.swift"), "-o",
                                    str(folder / "check")], capture_output=True, text=True, timeout=600)
            self.assertEqual(built.returncode, 0, built.stderr[-3000:])
            data = folder / "data" / "deban-blind"
            data.mkdir(parents=True)

            def first():
                return subprocess.run([str(folder / "check")], capture_output=True, text=True, timeout=60,
                                      env={**os.environ, "XDG_DATA_HOME": str(folder / "data")}).stdout.strip()

            self.assertEqual(first(), "true")
            (data / "config.json").write_text('{"desktop_onboarded": true}')
            self.assertEqual(first(), "false")
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("orca.showsWindow(screenAllowed: true, micAsked: !BlindTest.firstUse())", shell)

    def test_made_up_sound_and_missing_permissions_make_the_meeting_they_should(self):
        from test_connector import PRELUDE
        from test_data_layer import run
        code = PRELUDE + r"""
import shutil, wave
sys.path.insert(0, str(pathlib.Path("blindtest").resolve()))
import blind
from app.audio import desktop
tone = (np.sin(np.arange(16000) * 0.2) * 8000).astype("<i2")
sound = pathlib.Path(tempfile.mkdtemp()) / "a.wav"
with wave.open(str(sound), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(tone.tobytes())
heard = {}
class Ears(NoDetector):
    def __init__(self, channel, *a):
        self.channel = channel
    def feed(self, samples):
        heard[self.channel] = max(heard.get(self.channel, 0.0), float(np.abs(samples).max()))
meeting_pipeline.ChannelVAD = Ears
blind.install()
server.desktop_capture = desktop.DesktopCapture(pipeline)
pipeline.native_capture_stop = server.desktop_capture.stop
out = []
for denied in ([], ["computer"], ["microphone"], ["computer", "microphone"]):
    (config.DATA_DIR / "blind-test.json").write_text(json.dumps(
        {"computer_audio": str(sound), "microphone_audio": str(sound), "loop": True, "denied": denied}))
    heard.clear()
    mid = window.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
    time.sleep(1.0)
    running = [window.get("/api/status").json()["sound"], {k: v > 0.1 for k, v in sorted(heard.items())}]
    window.post("/api/meeting/end")
    time.sleep(0.3)
    out.append(running + [db.query_one("SELECT missing_audio FROM meetings WHERE id=?", (mid,))["missing_audio"] or ""])
print(json.dumps(out))
"""
        with tempfile.TemporaryDirectory() as data:
            out = run(code, pathlib.Path(data))
        self.assertEqual(out, [
            [{"computer": "", "microphone": ""}, {"mic": True, "sys": True}, ""],
            [{"computer": "denied", "microphone": ""}, {"mic": True, "sys": False}, "computer"],
            [{"computer": "", "microphone": "missing"}, {"sys": True}, "microphone"],
            [{"computer": "denied", "microphone": "missing"}, {"sys": False}, "computer,microphone"],
        ])

    def test_the_waits_can_be_shortened_and_the_blind_service_starts(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder).resolve()
            _, approot = staged(folder, "blind")
            home = folder / "home"
            data = home / ".local" / "share" / "deban-blind"
            data.mkdir(parents=True)
            (data / "blind-test.json").write_text(json.dumps({"seconds": {
                "gone": 1, "quit": 2, "long": 3, "idle": 0, "answer": 4, "again": 5, "remind": 6}}))
            code = """
import json, blind
from app.lifecycle import Lifecycle
from app.audio import desktop
blind.install()
print(json.dumps([[getattr(Lifecycle, n) for n in blind.WAITS.values()], type(desktop.create_source()).__name__]))
"""
            env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "XDG_DATA_HOME": "",
                   "PYTHONDONTWRITEBYTECODE": "1"}  # identity.py is edited below
            run = subprocess.run([sys.executable, "-c", code], cwd=approot, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            self.assertEqual(json.loads(run.stdout.strip().splitlines()[-1]), [[1, 2, 3, 0, 4, 5, 6], "FedSound"])
            # And main.py, the entry the app starts, gets to the ordinary one.
            port, door = free_port(), free_port()
            identity = approot / "app" / "identity.py"
            identity.write_text(identity.read_text().replace("CONNECTOR_PORT = 47653", f"CONNECTOR_PORT = {door}"))
            python, environment = service_python({**env, "MC_PORT": str(port), "MC_ORCA": "1", "MC_PARENT_PIPE": "1",
                                                  "MC_OPEN_CODE_STDIN": "1", "HF_HUB_OFFLINE": "1"})
            environment.pop("MC_SHELL_WINDOW", None)
            errors = (folder / "errors.txt").open("w+b")
            self.addCleanup(errors.close)
            process = subprocess.Popen([python, "main.py"], cwd=approot, env=environment, stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=errors)
            try:
                process.stdin.write(("0" * 64 + "\n").encode() * 3)
                process.stdin.flush()
                wait_for(lambda: listening(door) or process.poll() is not None, 90)
                errors.seek(0)
                self.assertTrue(listening(door), errors.read()[-3000:])
            finally:
                process.stdin.close()
                self.assertEqual(process.wait(60), 0)
                errors.close()                             # Windows removes no folder with an open file in it


if __name__ == "__main__":
    unittest.main()
