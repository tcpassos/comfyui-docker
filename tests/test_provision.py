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


class MissingSecretTest(unittest.TestCase):
    """Runpod leaves "{{ RUNPOD_SECRET_x }}" as it is when that secret does not exist."""

    def ask(self, **tokens):
        """What curl was asked for, with these tokens on the pod, and what was said."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "bin").mkdir()
            curl = base / "bin" / "curl"
            curl.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" >> {base}/asked\nexit 22\n')
            curl.chmod(0o755)
            for name in ("aria2c", "python3"):   # neither downloads here
                (base / "bin" / name).write_text("#!/bin/bash\nexit 1\n")
                (base / "bin" / name).chmod(0o755)
            config = base / "config.json"
            config.write_text(json.dumps({"schemaVersion": 1, "nodes": [], "models": [
                {"category": "vae", "url": "https://huggingface.co/a/b/resolve/main/x.safetensors"},
                {"category": "loras", "url": "https://civitai.com/api/download/models/1", "filename": "y.safetensors"}]}))
            env = {**os.environ, "PATH": f"{base}/bin:{os.environ['PATH']}", "CONFIG": str(config),
                   "PROVISION_TARGET": str(base / "workspace"), "COMFY_SCRATCH_DIR": str(base / "scratch"), **tokens}
            done = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
            return (base / "asked").read_text(), done.stdout + done.stderr

    def test_the_reference_is_not_sent_as_a_token(self):
        asked, said = self.ask(HF_TOKEN="{{ RUNPOD_SECRET_HF_TOKEN }}", CIVITAI_TOKEN="{{ RUNPOD_SECRET_CIVITAI_TOKEN }}")
        self.assertIn("https://civitai.com/api/download/models/1", asked)
        self.assertNotIn("RUNPOD_SECRET", asked)
        self.assertNotIn("Bearer", asked)
        for name in ("HF_TOKEN", "CIVITAI_TOKEN"):
            self.assertIn(f"{name} is '{{{{ RUNPOD_SECRET_{name} }}}}': Runpod did not find that secret", said)

    def test_a_token_is_sent(self):
        asked, said = self.ask(HF_TOKEN="hf_x", CIVITAI_TOKEN="civ")
        self.assertIn("Bearer hf_x", asked)
        self.assertIn("token=civ", asked)
        self.assertNotIn("did not find", said)


class RequirementsTest(unittest.TestCase):
    """`requirements: false` on a node: its requirements.txt is never installed."""

    def test_left_out_now_and_at_the_next_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "bin").mkdir()
            for tool in ("uv", "pip"):   # writes down what it is asked to install
                (base / "bin" / tool).write_text(f'#!/bin/sh\necho "$@" >> {base}/asked\n')
                (base / "bin" / tool).chmod(0o755)
            for name in ("alone", "plain"):
                (base / name).mkdir()
                (base / name / "requirements.txt").write_text("something\n")
                for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t",
                                                          "-c", "commit.gpgsign=false", "commit", "-qm", "x"]):
                    subprocess.run(["git", "-C", str(base / name), *args], check=True)
            config = base / "config.json"
            env = {**os.environ, "CONFIG": str(config), "PROVISION_TARGET": str(base / "workspace"),
                   "MODELS_DIR": str(base / "workspace/models"), "COMFY_MODELS_OBJECT_STORE": "",
                   "COMFY_SCRATCH_DIR": tmp + "/scratch", "PATH": f"{base}/bin:{os.environ['PATH']}"}
            nodes = [{"url": f"file://{base}/alone", "requirements": False}, f"file://{base}/plain"]
            # The second start: only the marker says it. The third: the config asks for them.
            for listed in (nodes, [], [nodes[0]["url"]]):
                config.write_text(json.dumps({"nodes": listed, "models": []}))
                (base / "asked").unlink(missing_ok=True)
                done = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                asked = (base / "asked").read_text()
                self.assertIn("custom_nodes/plain/requirements.txt", asked)
                self.assertEqual("alone" in asked, listed == [nodes[0]["url"]])


if __name__ == "__main__":
    unittest.main()
