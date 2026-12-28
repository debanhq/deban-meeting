"""Nothing of the internal builds' switches is in anything given to anyone."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHECK = ROOT / "scripts/check_bench_free.py"
NATIVE = ("main", "NativeAudio", "SystemAudio", "SystemAudioHAL", "Files", "Quit", "Orca", "ServiceEnvironment")


def check(app):
    return subprocess.run([sys.executable, "-I", str(CHECK), str(app)], capture_output=True, text=True, timeout=300)


def made(work, name, files):
    app = work / name
    for relative, content in {"Contents/MacOS/Deban": b"\xcf\xfa\xed\xfe plain", **files}.items():
        (app / relative).parent.mkdir(parents=True, exist_ok=True)
        (app / relative).write_bytes(content)
    return app


class CheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = pathlib.Path(temporary.name)

    def test_a_normal_package_passes(self):
        done = check(made(self.work, "TestFake", {"Contents/Resources/backend/python/lib/x.so": b"benchmark"}))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_mark_in_the_program_or_in_any_binary_inside_refuses_it(self):
        for index, (where, mark) in enumerate((
                ("Contents/MacOS/Deban", b"DebanBenchBreakTap"), ("Contents/MacOS/Helper", b"_$s5Deban10benchVoiceSo"),
                ("Contents/Resources/backend/python/lib/x.dylib", b"INTERNAL_BENCH"),
                ("Contents/Frameworks/y", b"check: bench_say=1"))):
            with self.subTest(mark=mark):
                done = check(made(self.work, f"TestFake-{index}", {where: b"\0" * 70000 + mark + b"\0"}))
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(where, done.stdout.replace("\\", "/"))

    def test_looking_at_nothing_is_never_a_pass(self):
        self.assertEqual(check(self.work / "TestFake-gone").returncode, 1)


class ScriptTests(unittest.TestCase):
    """Both ways a package is made for anyone refuse the flag and look at what came out."""

    def refused(self, script, **environment):
        return subprocess.run(["/bin/bash", str(ROOT / "scripts" / script)], capture_output=True, text=True, timeout=30,
                              env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty", **environment})

    @unittest.skipIf(sys.platform == "win32", "build-macos.sh and package-macos-release.sh are shell scripts of the Mac build")
    def test_the_flag_among_the_compilers_arguments_is_refused(self):
        for script in ("build-macos.sh", "package-macos-release.sh"):
            for name in ("SWIFTFLAGS", "OTHER_SWIFT_FLAGS", "DEBAN_SWIFT_FLAGS"):
                with self.subTest(script=script, name=name):
                    done = self.refused(script, **{name: "-O -D INTERNAL_BENCH"})
                    self.assertEqual(done.returncode, 1, done.stderr)
                    self.assertIn("internal build", done.stderr)

    def test_what_came_out_is_looked_at(self):
        built = (ROOT / "scripts/build-macos.sh").read_text(encoding="utf-8")
        self.assertLess(built.index("swiftc -O"), built.index('scripts/check_bench_free.py "$APP"'))
        packaged = (ROOT / "scripts/package-macos-release.sh").read_text(encoding="utf-8")
        self.assertIn('scripts/check_bench_free.py" "$SOURCE"', packaged)
        self.assertLess(packaged.index('codesign --verify --deep --strict'), packaged.index('scripts/check_bench_free.py" "$APP"'))
        self.assertLess(packaged.index('scripts/check_bench_free.py" "$APP"'), packaged.index("dmgbuild -s"))
        workflow = (ROOT / ".github/workflows/desktop-build.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/check_bench_free.py dist/Deban.app", workflow)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class CompiledTests(unittest.TestCase):
    """The program as it is, compiled both ways: the marks survive the optimiser."""

    def test_only_the_internal_compile_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            for name, flags, expected in (("given", [], 0), ("internal", ["-D", "INTERNAL_BENCH"], 1)):
                binary = work / f"TestFake-{name}/Contents/MacOS/Deban"
                binary.parent.mkdir(parents=True)
                done = subprocess.run(["swiftc", "-O", "-target", "arm64-apple-macos15.0", *flags,
                                       *[str(ROOT / f"native/mac/{part}.swift") for part in NATIVE], "-o", str(binary)],
                                      capture_output=True, text=True, timeout=600)
                self.assertEqual(done.returncode, 0, done.stderr[-3000:])
                found = check(work / f"TestFake-{name}")
                self.assertEqual(found.returncode, expected, name + ": " + found.stdout + found.stderr)
                if expected:
                    self.assertIn("INTERNAL_BENCH BUILD, never", found.stdout)  # the mark that does not go by any switch
                    self.assertIn("DebanBench", found.stdout)                   # and a switch's name
                    # With the symbols taken off, the mark is still there.
                    done = subprocess.run(["strip", str(binary)], capture_output=True, text=True, timeout=120)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    stripped = check(work / f"TestFake-{name}")
                    self.assertEqual(stripped.returncode, 1, stripped.stdout + stripped.stderr)
                    self.assertIn("INTERNAL_BENCH BUILD, never", stripped.stdout)


if __name__ == "__main__":
    unittest.main()
