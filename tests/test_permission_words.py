"""What the system's two questions about sound say, in the four languages the system may be in,
read from a package as the build script makes it (every command it calls stood in for, but the
one that names the app). Names and identifiers are a test's own."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import fake_app
import test_mac_signing as signing

ROOT = signing.ROOT
MICROPHONE = {
    "en": "{app} uses the microphone to record your speech in meetings.",
    "zh-Hans": "{app} 用麦克风把你在会议里说的话转成文字。",
    "zh-Hant": "{app} 用麥克風把你在會議裡說的話轉成文字。",
    "ja": "{app} は、会議でのご自身の発言を文字にするためにマイクを使います。",
}
COMPUTER = {
    "en": "{app} records the sound your computer plays during a meeting, to write down what others say. "
          "This includes sound from other apps. The screen is not recorded.",
    "zh-Hans": "{app} 会在开会时录下电脑播放的声音，把别人说的话转成文字。其他应用的声音也会录进去。不录屏幕。",
    "zh-Hant": "{app} 會在開會時錄下電腦播放的聲音，把別人說的話轉成文字。其他應用程式的聲音也會錄進去。不錄螢幕。",
    "ja": "{app} は、会議中にコンピューターで再生される音声を録音し、相手の発言を文字にします。ほかのアプリの音声も録音されます。画面は収録しません。",
}
NAMED_PYTHON = '''  *flavor.py*) exec "{python}" "$@" ;;
  *"-m compileall"*)'''


@unittest.skipUnless(sys.platform == "darwin", "macOS build scripts")
class PackageWordsTests(unittest.TestCase):
    def build(self, **environment):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        tmp = pathlib.Path(folder.name).resolve()
        repo, bin_ = tmp / "repo", tmp / "bin"
        bin_.mkdir()
        for name in signing.TOOLS:
            (bin_ / name).symlink_to(shutil.which(name, path="/bin:/usr/bin"))
        stands = dict(signing.STAND_INS)
        stands["tar"] = stands["tar"].replace('  *"-m compileall"*)', NAMED_PYTHON.format(python=sys.executable))
        for name, body in stands.items():
            (bin_ / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
            (bin_ / name).chmod(0o755)
        for part in ("scripts", "native"):
            shutil.copytree(ROOT / part, repo / part, ignore=shutil.ignore_patterns("__pycache__"))
        for path in ("app/identity.py", "main.py", "ui/dist/index.html", "src-tauri/icons/icon.icns",
                     ".build-cache/cpython-3.12.14+20260901-aarch64-apple-darwin-install_only_stripped.tar.gz"):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text("x", encoding="utf-8")
        fake_app.rename_sources(repo)
        env = {"PATH": str(bin_), "HOME": str(tmp), "CALLS": str(tmp / "calls"), "FAKE_IDENTITY": signing.NAMED,
               **environment}
        done = subprocess.run(["bash", str(repo / "scripts/build-macos.sh")], env=env, cwd=repo, capture_output=True,
                              text=True, timeout=60, executable=str(bin_ / "bash"))
        self.assertEqual(done.returncode, 0, done.stderr)
        built = [path for path in (repo / "dist").iterdir() if path.suffix == ".app"]
        self.assertEqual(len(built), 1, built)
        return built[0] / "Contents"

    def read(self, path):
        done = subprocess.run(["/usr/bin/plutil", "-convert", "json", "-o", "-", str(path)], capture_output=True,
                              text=True, timeout=30)
        self.assertEqual(done.returncode, 0, f"{path}: {done.stdout}{done.stderr}")   # as the system reads it
        return json.loads(done.stdout)

    def check(self, names, **environment):
        contents = self.build(**environment)
        info = self.read(contents / "Info.plist")
        self.assertTrue(info["CFBundleIdentifier"].startswith("test.fake."), info["CFBundleIdentifier"])
        self.assertEqual(info["NSMicrophoneUsageDescription"], MICROPHONE["en"].format(app=names["en"]))
        self.assertEqual(info["NSAudioCaptureUsageDescription"], COMPUTER["en"].format(app=names["en"]))
        for language, name in names.items():
            words = self.read(contents / "Resources" / f"{language}.lproj" / "InfoPlist.strings")
            with self.subTest(language=language):
                self.assertEqual(words.get("NSMicrophoneUsageDescription"), MICROPHONE[language].format(app=name))
                self.assertEqual(words.get("NSAudioCaptureUsageDescription"), COMPUTER[language].format(app=name))

    def test_the_released_build(self):
        self.check(dict.fromkeys(MICROPHONE, "TestFake"), DEBAN_FLAVOR="release")

    def test_a_trial_build_says_its_name_in_each_language(self):
        self.check({"en": "TestFake Trial", "zh-Hans": "TestFake 测试", "zh-Hant": "TestFake 測試", "ja": "TestFake テスト"},
                   DEBAN_FLAVOR="trial")

    def test_a_build_given_a_name_of_its_own_as_the_internal_ones_are(self):
        self.check(dict.fromkeys(MICROPHONE, "TestFake 内部"), DEBAN_FLAVOR="trial", DEBAN_SHOWN_NAME="TestFake 内部")


if __name__ == "__main__":
    unittest.main()
