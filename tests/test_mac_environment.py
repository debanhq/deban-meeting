"""The service the Mac app starts gets nothing of the environment the app was given."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

try:
    import pwd
except ImportError:  # Windows: the test that asks it is of the Mac app, and skipped there
    pwd = None

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "native/mac/ServiceEnvironment.swift"
HOSTILE = {
    "PYTHONPATH": "/tmp/theirs", "PYTHONHOME": "/tmp/theirs", "PYTHONSTARTUP": "/tmp/theirs.py",
    "PYTHONWARNINGS": "error::theirs.Warning", "PYTHONBREAKPOINT": "theirs.run",
    "MC_DATA_DIR": "/tmp/theirs", "MC_PORT": "1", "MC_ORCA": "1", "MC_ORCA_PAIR": "x", "MC_NEVER_HEARD_OF": "1",
    "DYLD_LIBRARY_PATH": "/tmp/theirs", "DYLD_FRAMEWORK_PATH": "/tmp/theirs",
    "HOME": "/tmp/theirs", "CFFIXED_USER_HOME": "/tmp/theirs", "XDG_DATA_HOME": "/tmp/theirs",
    "TMPDIR": "/tmp/theirs", "PATH": "/tmp/theirs", "USER": "somebody", "SHELL": "/tmp/theirs",
    "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1", "SSL_CERT_FILE": "/tmp/theirs",
    "HF_HOME": "/tmp/theirs", "BASH_ENV": "/tmp/theirs", "BASH_FUNC_sleep%%": "() { :; }",
    "LANG": "ja_JP.UTF-8", "LC_ALL": "C;/tmp/theirs", "LC_CTYPE": "../../theirs",
}


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class ServiceEnvironmentTests(unittest.TestCase):
    def given(self, *flags):
        with tempfile.TemporaryDirectory() as folder:
            work = pathlib.Path(folder)
            (work / "main.swift").write_text(
                "import Foundation\n"
                "print(String(data: try! JSONSerialization.data(withJSONObject: ServiceEnvironment.base()), encoding: .utf8)!)\n")
            built = subprocess.run(["swiftc", *flags, str(SOURCE), str(work / "main.swift"), "-o", str(work / "check")],
                                   capture_output=True, text=True, timeout=600)
            self.assertEqual(built.returncode, 0, built.stderr[-3000:])
            done = subprocess.run([str(work / "check")], env=HOSTILE, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr[-3000:])
            return json.loads(done.stdout)

    def test_nothing_of_the_apps_environment_reaches_the_service_but_the_name_of_a_language(self):
        given = self.given()
        account = pwd.getpwuid(os.getuid())
        self.assertEqual(sorted(given), ["HOME", "LANG", "LOGNAME", "PATH", "SHELL", "TMPDIR", "USER"])
        self.assertEqual((given["HOME"], given["USER"], given["LOGNAME"], given["SHELL"]),
                         (account.pw_dir, account.pw_name, account.pw_name, account.pw_shell))
        self.assertEqual(given["PATH"], "/usr/bin:/bin:/usr/sbin:/sbin")
        self.assertEqual(given["LANG"], "ja_JP.UTF-8")
        self.assertTrue(given["TMPDIR"].startswith("/var/folders/"), given["TMPDIR"])
        self.assertFalse([value for value in given.values() if "theirs" in value])

    def test_the_blind_test_build_alone_takes_the_folder_its_window_reads(self):
        self.assertEqual(self.given("-D", "BLIND_TEST")["XDG_DATA_HOME"], "/tmp/theirs")

    def test_the_app_builds_what_it_starts_from_that_alone(self):
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertNotIn("ProcessInfo.processInfo.environment", shell)
        self.assertEqual(shell.count("ServiceEnvironment.base()"), 2)   # the service, and the helper that reopens
        self.assertEqual(shell.count("Process()"), 2)
        self.assertIn("ServiceEnvironment.swift", (ROOT / "scripts/build-macos.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
