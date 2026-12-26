"""The interface's decisions about connected apps, so CI covers them without extra steps."""
import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class InterfaceConnectorTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required")
    def test_connector_flow_and_wording(self):
        result = subprocess.run([shutil.which("node"), "--test", "tests/ui_connector.test.mjs"],
                                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
