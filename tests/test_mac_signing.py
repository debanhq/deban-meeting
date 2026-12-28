"""A real certificate is used only where it is named in DEBAN_MAC_SIGN_ID.

The two build scripts run as they are, in a copy of what they read, with every
command they call stood in for. PATH holds the stand-ins and a few file tools
only, so the system's security, codesign, xcrun and spctl cannot be reached: no
keychain and no certificate is ever touched.
"""
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import fake_app

ROOT = pathlib.Path(__file__).resolve().parents[1]
NAMED = "Developer ID Application: Example Co (ABCDE12345)"
TOOLS = ("bash", "basename", "cat", "chmod", "cp", "dirname", "find", "grep", "mkdir", "mktemp", "mv", "rm",
         "sed", "touch")

LOG = 'printf "%s\\n" "$(basename "$0") $*" >> "$CALLS"\n'
STAND_INS = {
    # One Developer ID in the keychain: what used to be picked up without being named.
    "security": LOG + 'printf \'  1) 0000 "%s"\\n     1 valid identities found\\n\' "$FAKE_IDENTITY"\n',
    "codesign": LOG,
    "xcrun": LOG,
    "spctl": LOG,
    "npm": "",
    "uname": 'case "$1" in -s) echo Darwin ;; -m) echo arm64 ;; esac\n',
    "curl": "exit 1\n",
    "shasum": "cat >/dev/null 2>&1 < /dev/null; echo checked\n",
    "swiftc": 'while [ $# -gt 0 ]; do [ "$1" = -o ] && { : > "$2"; }; shift; done\n',
    "file": "echo data\n",
    "ditto": 'cp -R "$1" "$2"\n',
    "python3": "",
    # "uv run ... dmgbuild ... <name> <output>": the output is the last argument.
    "uv": 'if [ "$1" = run ]; then for last; do :; done; : > "$last"; fi\n',
    # The bundled Python, as unpacking the archive would leave it.
    "tar": '''dest="${@: -1}"
mkdir -p "$dest/python/bin"
cat > "$dest/python/bin/python3" <<'PY'
#!/bin/bash
case "$*" in
  *"-m compileall"*) for a; do case "$a" in */approot) : > "$a/main.pyc"; mkdir -p "$a/app"; : > "$a/app/agent_mcp.pyc" ;; esac; done ;;
  *"flavor.py name"*) echo TestFake-built.app ;;
esac
PY
chmod +x "$dest/python/bin/python3"
''',
}


@unittest.skipUnless(sys.platform == "darwin", "macOS build scripts")
class SigningTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = pathlib.Path(folder.name).resolve()
        self.repo, bin_ = self.tmp / "repo", self.tmp / "bin"
        bin_.mkdir()
        for name in TOOLS:
            (bin_ / name).symlink_to(shutil.which(name, path="/bin:/usr/bin"))
        for name, body in STAND_INS.items():
            (bin_ / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
            (bin_ / name).chmod(0o755)
        self.calls = self.tmp / "calls"
        self.env = {"PATH": str(bin_), "HOME": str(self.tmp), "CALLS": str(self.calls), "FAKE_IDENTITY": NAMED,
                    "DEBAN_FLAVOR": "trial"}  # a release build would register itself with the system
        for name in ("security", "codesign", "xcrun", "spctl"):
            self.assertEqual(shutil.which(name, path=self.env["PATH"]), str(bin_ / name))
        for part in ("scripts", "native"):
            shutil.copytree(ROOT / part, self.repo / part, ignore=shutil.ignore_patterns("__pycache__"))
        for path in ("app/x.py", "main.py", "ui/dist/index.html", "src-tauri/icons/icon.icns",
                     ".build-cache/cpython-3.12.14+20260901-aarch64-apple-darwin-install_only_stripped.tar.gz"):
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text("x", encoding="utf-8")
        fake_app.rename_sources(self.repo)
        self.env["DEBAN_APP"] = str(self.repo / "dist" / "TestFake-package")

    def run_script(self, name, sign_id=None):
        env = dict(self.env) if sign_id is None else {**self.env, "DEBAN_MAC_SIGN_ID": sign_id}
        self.calls.write_text("", encoding="utf-8")
        done = subprocess.run(["bash", str(self.repo / "scripts" / name)], env=env, cwd=self.repo,
                              capture_output=True, text=True, timeout=60, executable=str(self.tmp / "bin" / "bash"))
        return done, self.calls.read_text(encoding="utf-8").splitlines()

    def signed_with(self, calls):
        """The identity each signing call used."""
        found = []
        for line in calls:
            words = line.split(" ")
            if words[0] == "codesign" and "--sign" in words:
                rest = line.split("--sign ", 1)[1]
                found.append(NAMED if rest.startswith(NAMED) else rest.split(" ")[0])
        return found

    def built(self):
        app = self.repo / "dist" / "TestFake-package" / "Contents"
        app.mkdir(parents=True)
        (app / "Info.plist").write_bytes(plistlib.dumps(
            {"CFBundleShortVersionString": "1.0.5", "CFBundleIdentifier": fake_app.IDENTIFIER + ".package"}))

    def test_a_build_with_nothing_named_is_signed_ad_hoc_and_looks_for_no_certificate(self):
        for sign_id in (None, "", "none", "-"):
            with self.subTest(sign_id=sign_id):
                done, calls = self.run_script("build-macos.sh", sign_id)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.signed_with(calls), ["-"])
                self.assertEqual([c for c in calls if c.startswith("security")], [])

    def test_a_build_signs_with_the_certificate_named(self):
        done, calls = self.run_script("build-macos.sh", NAMED)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.signed_with(calls), [NAMED])

    def test_packaging_stops_at_once_unless_the_certificate_is_named(self):
        self.built()
        for sign_id in (None, "", "none", "-"):
            with self.subTest(sign_id=sign_id):
                done, calls = self.run_script("package-macos-release.sh", sign_id)
                self.assertNotEqual(done.returncode, 0, done.stdout)
                self.assertIn("DEBAN_MAC_SIGN_ID", done.stderr)
                self.assertEqual(calls, [])

    def test_packaging_signs_with_the_certificate_named_and_notarizes(self):
        self.built()
        done, calls = self.run_script("package-macos-release.sh", NAMED)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(set(self.signed_with(calls)), {NAMED})
        self.assertEqual([c.split(" ")[1:3] for c in calls if c.startswith("xcrun")],
                         [["notarytool", "history"], ["notarytool", "submit"], ["stapler", "staple"],
                          ["stapler", "validate"]])

    def test_packaging_stops_where_the_named_certificate_is_not_there(self):
        self.built()
        done, calls = self.run_script("package-macos-release.sh", "Developer ID Application: Somebody Else")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.signed_with(calls), [])


if __name__ == "__main__":
    unittest.main()
