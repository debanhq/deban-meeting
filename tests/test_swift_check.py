"""The runner the compiled Swift checks go through: whatever a check leaves running
is found and ended, and said. Scripts stand in for the checks; nothing is compiled."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from swift_check import HELPER_LEAVES, run_check

ROOT = pathlib.Path(__file__).resolve().parents[1]


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@unittest.skipIf(sys.platform == "win32", "needs process groups")
class RunCheckTests(unittest.TestCase):
    def run_script(self, body, *args):
        """(what run_check did, the pid the script noted) with `body` as the check."""
        with tempfile.TemporaryDirectory() as work:
            work = pathlib.Path(work)
            check = work / "check"
            check.write_text(f"#!{sys.executable}\nimport os, subprocess, sys, time\n"
                             f"here = os.path.dirname(os.path.abspath(sys.argv[0]))\n{body}", encoding="utf-8")
            check.chmod(0o700)
            try:
                done = run_check(check, *args, timeout=20)
            except AssertionError as said:
                done = said
            note = work / "pid"
            pid = int(note.read_text()) if note.exists() else None
            time.sleep(0.2)
            return done, pid

    def test_a_copy_of_itself_that_outlives_it_is_said_and_ended(self):
        # As a helper is: the same program, in a process group of its own, and the parent gone at once.
        done, pid = self.run_script("""
if sys.argv[1:] == ["child"]:
    os.setpgid(0, 0)
    open(os.path.join(here, "pid"), "w").write(str(os.getpid()))
    time.sleep(8)
else:
    subprocess.Popen([sys.argv[0], "child"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not os.path.exists(os.path.join(here, "pid")):
        time.sleep(0.01)
""")
        self.assertIsInstance(done, AssertionError)
        self.assertFalse(alive(pid))

    def test_a_copy_started_by_the_folders_other_name_is_said_and_ended(self):
        # /var/... and /private/var/... are one folder: the path a child was started by need not be the resolved one.
        with tempfile.TemporaryDirectory() as work:
            work = pathlib.Path(work)
            folder = work / "tmpcheck_alias"
            folder.mkdir()
            (work / "other").symlink_to(work)
            check = folder / "check"
            check.write_text(f"""#!{sys.executable}
import os, subprocess, sys, time
note = {str(folder / "pid")!r}
if sys.argv[1:] == ["child"]:
    os.setpgid(0, 0)
    open(note, "w").write(str(os.getpid()))
    time.sleep(8)
else:
    subprocess.Popen([{str(work / "other" / folder.name / "check")!r}, "child"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not os.path.exists(note):
        time.sleep(0.01)
""", encoding="utf-8")
            check.chmod(0o700)
            with self.assertRaises(AssertionError):
                run_check(check, timeout=20)
            time.sleep(0.2)
            self.assertFalse(alive(int((folder / "pid").read_text())))

    def test_another_program_it_started_and_left_is_said_and_ended(self):
        # Nothing in its command line says where it came from.
        done, pid = self.run_script("""
child = subprocess.Popen(["/bin/sleep", "8"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
open(os.path.join(here, "pid"), "w").write(str(child.pid))
time.sleep(1.5)
""")
        self.assertIsInstance(done, AssertionError)
        self.assertFalse(alive(pid))

    def test_a_check_that_cleans_up_after_itself_answers_as_usual(self):
        done, _ = self.run_script("""
subprocess.run(["/bin/sleep", "0.2"])
print("all well")
""")
        self.assertEqual(done[:2], (0, "all well\n"))


class EveryCheckTests(unittest.TestCase):
    """Said of the checks themselves, so that one written later is held to the same."""

    def test_every_check_that_compiles_the_capture_leaves_as_a_helper_and_runs_bounded(self):
        held = []
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            source = path.read_text(encoding="utf-8")
            if path.name == pathlib.Path(__file__).name or '"swiftc"' not in source:
                continue
            if "native/mac/SystemAudio" not in source and "native/mac/NativeAudio" not in source:
                continue
            held.append(path.name)
            with self.subTest(path.name):
                writes = source.count('(work / "main.swift").write_text(')
                self.assertGreater(writes, 0)
                self.assertEqual(source.count('(work / "main.swift").write_text(HELPER_LEAVES + '), writes)
                self.assertNotRegex(source, r'subprocess\.run\(\[str\(work / "check"\)')
        self.assertGreaterEqual(len(held), 3, held)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
    def test_what_every_check_starts_with_leaves_at_once_as_a_helper(self):
        # Nothing of the capture is compiled here: only the lines themselves, and one that would show they did not.
        with tempfile.TemporaryDirectory() as work:
            work = pathlib.Path(work)
            (work / "main.swift").write_text(HELPER_LEAVES + 'print("ran on")\n', encoding="utf-8")
            build = subprocess.run(["swiftc", str(work / "main.swift"), "-o", str(work / "check")],
                                   capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr)
            self.assertEqual(run_check(work / "check", "--probe-tone", "15", timeout=30)[:2], (0, ""))
            self.assertEqual(run_check(work / "check", timeout=30)[:2], (0, "ran on\n"))

    def test_the_app_leaves_as_a_helper_before_anything_else_it_does_at_launch(self):
        main = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        hal = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
        self.assertIn('static let flag = "--probe-tone"', hal)
        leaves = main.index("if CommandLine.arguments.contains(ProbeTone.flag) { ProbeTone.run() }")
        # Nothing at file level runs before it: only declarations.
        declarations = ("import ", "final class ", "class ", "private ", "fileprivate ", "func ", "enum ",
                        "struct ", "extension ", "protocol ", "}", "//", "#", "@")
        self.assertEqual([line for line in main[:leaves].splitlines()
                          if line and not line[0].isspace() and not line.startswith(declarations)], [])


if __name__ == "__main__":
    unittest.main()
