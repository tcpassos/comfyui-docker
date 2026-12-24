"""Tests for comfy-config (config.sh): which config.json a start uses.
Run: python3 -m unittest discover tests"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = f"""
set -uo pipefail
getent() {{ :; }}   # a machine with no network keeps its resolv.conf
source {Path(__file__).resolve().parent.parent}/config.sh >&2 || exit 10
cat "$WORKSPACE/config.json"
"""


class ConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.volume = self.base / "workspace"
        self.volume.mkdir()

    def write(self, path: Path, name: str) -> Path:
        path.write_text(json.dumps({"schemaVersion": 1, "name": name}))
        return path

    def start(self, code=0, **env):
        """The name in the config this start uses."""
        clean = {k: v for k, v in os.environ.items() if k not in ("CONFIG_URL", "COMFY_CONFIG_SETTLED")}
        done = subprocess.run(["bash", "-c", SCRIPT], capture_output=True, text=True, env={
            **clean, "WORKSPACE": str(self.volume), "COMFY_BAKED_CONFIG": str(self.base / "baked.json"), **env})
        self.assertEqual(done.returncode, code, done.stderr)
        return None if code else json.loads(done.stdout)["name"]

    def test_the_link_is_read_and_kept_for_when_it_expires(self):
        link = self.write(self.base / "link.json", "link")
        self.assertEqual(self.start(CONFIG_URL=link.as_uri()), "link")
        link.unlink()
        self.assertEqual(self.start(CONFIG_URL=link.as_uri()), "link")

    def test_the_volume_comes_before_the_image(self):
        self.write(self.base / "baked.json", "baked")
        self.assertEqual(self.start(), "baked")
        self.write(self.volume / "config.json", "volume")
        self.assertEqual(self.start(), "volume")

    def test_no_config_stops(self):
        self.start(code=10)
        self.start(code=10, CONFIG_URL=(self.base / "gone.json").as_uri())

    def test_the_link_replaces_the_volume_once_per_start(self):
        self.write(self.volume / "config.json", "volume")
        link = self.write(self.base / "link.json", "link")
        self.assertEqual(self.start(COMFY_CONFIG_SETTLED="1", CONFIG_URL=link.as_uri()), "volume")
        self.assertEqual(self.start(CONFIG_URL=link.as_uri()), "link")
        self.assertEqual(self.start(), "link")


if __name__ == "__main__":
    unittest.main()
