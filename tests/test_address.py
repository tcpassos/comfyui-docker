"""Tests for comfy-address (address.sh). Run: python3 -m unittest discover tests"""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VAST = {"PUBLIC_IPADDR": "203.0.113.7", "VAST_TCP_PORT_8080": "40080"}


class AddressTest(unittest.TestCase):
    def url(self, port="8080", code=0, **env):
        done = subprocess.run(["bash", "-c", 'set -u; source "$1/address.sh"; comfy_public_url "$2"',
                               "bash", str(ROOT), port], env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (code, ""))
        return done.stdout.strip()

    def test_runpod(self):
        self.assertEqual(self.url(RUNPOD_POD_ID="abc"), "https://abc-8080.proxy.runpod.net")

    def test_vast(self):
        self.assertEqual(self.url(**VAST), "http://203.0.113.7:40080")

    def test_a_port_vast_does_not_map_and_a_plain_container(self):
        self.assertEqual(self.url("8188", code=1, **VAST), "")
        self.assertEqual(self.url(code=1), "")
