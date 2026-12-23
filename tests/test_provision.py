"""Tests for comfy-provision (provision.sh). Run: python3 -m unittest discover tests"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "provision.sh"


class ReplacedModelTest(unittest.TestCase):
    """A model the person deleted for another one is not downloaded again."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.target, self.models = base / "workspace", base / "global"
        self.host = base / "host"
        self.host.mkdir()
        self.target.mkdir()
        (self.models / "diffusion_models").mkdir(parents=True)
        (self.target / "models").symlink_to(self.models)   # as comfy-storage leaves it
        for name in ("own", "other"):
            (self.host / f"{name}.safetensors").write_bytes(name.encode())
        self.config = base / "config.json"
        self.config.write_text(json.dumps({"schemaVersion": 1, "nodes": [], "models": [
            {"category": "diffusion_models", "url": f"file://{self.host}/own.safetensors"},
            {"category": "vae", "url": f"file://{self.host}/other.safetensors"}]}))
        self.own = self.models / "diffusion_models" / "own.safetensors"
        self.new = self.models / "diffusion_models" / "sub" / "new.safetensors"

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, replaced=None):
        listed = self.models / ".replaced.json"
        if replaced is not None:
            listed.write_text(replaced if isinstance(replaced, str) else json.dumps(replaced))
        # Without aria2, which does not take the file:// links of this test.
        env = {**os.environ, "CONFIG": str(self.config), "PROVISION_TARGET": str(self.target),
               "MODELS_DIR": str(self.models), "COMFY_MODELS_OBJECT_STORE": "",
               "COMFY_SCRATCH_DIR": self.tmp.name + "/scratch"}
        done = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((self.models / "vae" / "other.safetensors").exists())
        return done.stdout

    def put_new(self):
        self.new.parent.mkdir()
        self.new.write_bytes(b"new")

    PAIR = {"diffusion_models/own.safetensors": "diffusion_models/sub/new.safetensors"}

    def test_skipped_while_the_other_file_is_there(self):
        self.put_new()
        said = self.run_it(self.PAIR)
        self.assertFalse(self.own.exists())
        self.assertIn("diffusion_models/sub/new.safetensors is used in its place", said)

    def test_a_name_with_two_dots_is_a_name(self):
        (self.models / "diffusion_models" / "eros..v2.safetensors").write_bytes(b"x")
        self.run_it({"diffusion_models/own.safetensors": "diffusion_models/eros..v2.safetensors"})
        self.assertFalse(self.own.exists())

    def test_downloaded_when_the_other_file_is_gone(self):
        self.run_it(self.PAIR)
        self.assertTrue(self.own.exists())

    def test_downloaded_without_a_list_or_with_one_that_says_nothing_usable(self):
        self.put_new()
        outside = Path(self.tmp.name) / "host" / "other.safetensors"
        for listed in (None, "{not json", "[]", {"diffusion_models/own.safetensors": 3},
                       {"diffusion_models/own.safetensors": f"../{outside.parent.name}/other.safetensors"},
                       {"diffusion_models/another.safetensors": self.PAIR[
                           "diffusion_models/own.safetensors"]}):
            self.run_it(listed)
            self.assertTrue(self.own.exists(), listed)
            self.own.unlink()


if __name__ == "__main__":
    unittest.main()
