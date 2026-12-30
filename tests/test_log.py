"""Tests for comfy-log (log.sh). Run: python3 -m unittest discover tests

The script runs as PID 1 of its own PID namespace, as in a container: there, everything
else is killed the moment it ends. Without that, a late tee would still write its lines
and these tests would prove nothing.
"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "log.sh"
SUDO = [] if os.geteuid() == 0 else ["sudo", "-n"]
AS_PID_1 = [*SUDO, "unshare", "--pid", "--fork", "--kill-child"]


def can_isolate():
    return bool(shutil.which("unshare")) and (not SUDO or bool(shutil.which("sudo"))) and \
        subprocess.run([*AS_PID_1, "true"], capture_output=True).returncode == 0


# In CI a skip would hide that nothing was checked.
@unittest.skipUnless(os.environ.get("CI") or can_isolate(), "needs a PID namespace (root)")
class LogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "boot.log"

    def run_it(self, body, start='source "$1"; comfy_log_start "$2"'):
        began = time.monotonic()
        done = subprocess.run(
            [*AS_PID_1, "bash", "-c", f"set -uo pipefail\n{start}\n{body}", "test",
             str(LIB), str(self.file)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=30)
        return done.returncode, done.stdout, time.monotonic() - began

    def test_the_last_lines_are_kept(self):
        for _ in range(10):
            self.file.unlink(missing_ok=True)
            code, out, _took = self.run_it("echo first; echo the reason >&2; exit 3")
            self.assertEqual((code, out), (3, "first\nthe reason\n"))
            self.assertEqual(self.file.read_text(), out)

    def test_they_are_lost_without_it(self):
        """The setup of these tests does reproduce the problem."""
        kept = sum("the reason" in self.run_it(
            "echo the reason; exit 3", 'exec > >(tee -a "$2") 2>&1')[1] for _ in range(10))
        self.assertLess(kept, 10)

    def test_a_program_in_the_background_does_not_hold_it_up(self):
        code, out, took = self.run_it("sleep 60 & echo the reason; exit 1")
        self.assertEqual((code, out), (1, "the reason\n"))
        self.assertLess(took, 3)

    def test_a_program_that_does_not_stop_holds_it_up_for_a_while_only(self):
        code, out, took = self.run_it(
            "(trap '' TERM; exec sleep 60) & sleep 0.3; echo the reason; exit 1")
        self.assertEqual((code, out), (1, "the reason\n"))
        self.assertGreater(took, 4)
        self.assertLess(took, 9)

    def test_a_stopped_container_keeps_them_too(self):
        code, out, took = self.run_it(
            "trap 'echo stopping; exit' INT TERM; (sleep 0.3; kill -TERM 1) & sleep 60 & wait $!")
        self.assertIn("stopping\n", out)
        self.assertLess(took, 3)

    def test_stopped_before_the_caller_handles_it(self):
        code, out, took = self.run_it("(sleep 0.3; kill -TERM 1) & echo installing; sleep 60")
        self.assertEqual(code, 143)
        self.assertIn("installing\n", out)
        self.assertLess(took, 9)

    def test_fd_3_is_not_in_the_file(self):
        _code, out, _took = self.run_it("echo a secret >&3; echo the rest")
        self.assertIn("a secret", out)
        self.assertEqual(self.file.read_text(), "the rest\n")


if __name__ == "__main__":
    unittest.main()
