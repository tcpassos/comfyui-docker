"""Tests for the config a start uses (config.sh) and the LLM it chooses (chat/llm-config.sh).
Run: python3 -m unittest discover tests"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRESETS = ROOT / "chat" / "presets"
NAMES = ["CHAT", "LLM_URL", "LLM_SHA256", "MMPROJ_URL", "MMPROJ_SHA256", "LLM_CTX", "LLM_PARALLEL", "LLM_EXTRA_ARGS"]
SCRIPT = f"""
set -uo pipefail
say() {{ echo "$*" >&2; }}
getent() {{ :; }}   # a machine with no network keeps its resolv.conf
source {ROOT}/config.sh >&2 || exit 10
source {ROOT}/chat/llm-config.sh || exit 11
for name in {' '.join(NAMES)}; do printf '%s=%s\\n' "$name" "${{!name:-}}"; done
"""
LISTS = {"schemaVersion": 1, "nodes": [], "models": [], "workflows": []}
HASH = "a" * 64
OWN = {"urls": ["https://host/own-1.gguf", "https://host/own-2.gguf"], "sha256": [HASH, HASH],
       "mmprojUrl": "https://host/mm.gguf", "mmprojSha256": HASH,
       "ctx": 65536, "parallel": 3, "args": "--temp 1.0 $(touch hacked) -ctk q8_0"}


def template_default() -> dict[str, str]:
    index = json.loads((PRESETS / "index.json").read_text())
    file = next(p["file"] for p in index["presets"] if p["id"] == index["template_default"])
    lines = (PRESETS / file).read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.volume = self.base / "workspace"
        self.volume.mkdir()

    def write(self, path: Path, chat=None) -> Path:
        path.write_text(json.dumps(LISTS if chat is None else {**LISTS, "chat": chat}))
        return path

    def start(self, code=0, **env) -> dict[str, str]:
        clean = {k: v for k, v in os.environ.items() if k not in NAMES and k != "CONFIG_URL"}
        done = subprocess.run(["bash", "-c", SCRIPT], capture_output=True, text=True, cwd=self.base, env={
            **clean, "WORKSPACE": str(self.volume), "LLM_PRESETS_DIR": str(PRESETS),
            "COMFY_BAKED_CONFIG": str(self.base / "baked.json"), **env})
        self.assertEqual(done.returncode, code, done.stderr)
        self.said = done.stderr
        return dict(line.split("=", 1) for line in done.stdout.splitlines())

    # ----- where the config comes from

    def test_the_link_is_read_and_kept_for_when_it_expires(self):
        link = self.write(self.base / "link.json", {"llm": OWN})
        self.assertIn("own-1.gguf", self.start(CONFIG_URL=link.as_uri())["LLM_URL"])
        link.unlink()
        self.assertIn("own-1.gguf", self.start(CONFIG_URL=link.as_uri())["LLM_URL"])

    def test_the_volume_comes_before_the_image(self):
        self.write(self.base / "baked.json", {"llm": "none"})
        self.assertEqual(self.start()["LLM_URL"], "none")
        self.write(self.volume / "config.json", {"llm": OWN})
        self.assertIn("own-1.gguf", self.start()["LLM_URL"])

    def test_no_config_stops(self):
        self.start(code=10)
        self.start(code=10, CONFIG_URL=(self.base / "gone.json").as_uri())

    def test_a_config_already_settled_is_not_fetched_again(self):
        self.write(self.volume / "config.json", {"llm": "none"})
        self.assertEqual(self.start(COMFY_CONFIG_SETTLED="1", CONFIG_URL="file:///gone")["LLM_URL"], "none")

    # ----- which LLM

    def chat(self, chat=None, code=0, **env):
        self.write(self.volume / "config.json", chat)
        return self.start(code, **env)

    def test_without_a_block_the_image_brings_its_own(self):
        for chat in (None, {}, {"enabled": True}):
            with self.subTest(chat):
                self.assertEqual(self.chat(chat), {"CHAT": "on", **template_default()})

    def test_the_config_chooses_it_whole(self):
        self.assertEqual(self.chat({"llm": OWN}), {
            "CHAT": "on", "LLM_URL": " ".join(OWN["urls"]), "LLM_SHA256": f"{HASH} {HASH}",
            "MMPROJ_URL": OWN["mmprojUrl"], "MMPROJ_SHA256": HASH, "LLM_CTX": "65536",
            "LLM_PARALLEL": "3", "LLM_EXTRA_ARGS": OWN["args"]})
        self.assertFalse((self.base / "hacked").exists())

    def test_what_the_config_leaves_out_is_not_the_images(self):
        got = self.chat({"llm": {"urls": ["https://host/own.gguf"]}})
        self.assertEqual({k: v for k, v in got.items() if v}, {"CHAT": "on", "LLM_URL": "https://host/own.gguf"})

    def test_no_llm_and_no_chat(self):
        self.assertEqual(self.chat({"llm": "none"})["LLM_URL"], "none")
        off = self.chat({"enabled": False})
        self.assertEqual((off["CHAT"], off["LLM_URL"]), ("off", ""))

    def test_the_environment_wins(self):
        got = self.chat({"llm": OWN}, LLM_URL="https://host/env.gguf")
        self.assertEqual({k: v for k, v in got.items() if v}, {"CHAT": "on", "LLM_URL": "https://host/env.gguf"})
        self.assertIn("in place of the config's", self.said)
        self.assertEqual(self.chat({"enabled": False}, CHAT="on")["CHAT"], "on")
        self.assertEqual(self.chat({"llm": OWN}, CHAT="off")["LLM_URL"], "")

    def test_one_variable_changes_one_value(self):
        got = self.chat({"llm": OWN}, LLM_PARALLEL="1")
        self.assertEqual((got["LLM_PARALLEL"], got["LLM_CTX"]), ("1", "65536"))
        self.assertIn("own-1.gguf", got["LLM_URL"])

    def test_a_bad_block_stops_and_says_what(self):
        for chat, what in [
            ("on", "chat must be"), (False, "chat must be"), ({"llm": False}, "chat.llm must"), ({"enabled": "no"}, "chat.enabled"), ({"llm": "off"}, "chat.llm must"),
            ({"llm": {}}, "urls"), ({"llm": {"urls": []}}, "urls"), ({"llm": {"urls": ["https://a b"]}}, "urls"),
            ({"llm": {"urls": ["file:///etc/passwd"]}}, "urls"), ({"llm": {**OWN, "sha256": [HASH]}}, "sha256"),
            ({"llm": {**OWN, "mmprojUrl": "x"}}, "mmprojUrl"), ({"llm": {**OWN, "ctx": "9"}}, "ctx"),
            ({"llm": {**OWN, "parallel": 0}}, "parallel"), ({"llm": {**OWN, "parallel": 1.5}}, "parallel"), ({"llm": {**OWN, "args": "a\nCHAT\toff"}}, "args"),
        ]:
            with self.subTest(chat):
                self.chat(chat, code=11)
                self.assertIn(what, self.said)

    def test_a_config_that_is_not_json_stops(self):
        (self.volume / "config.json").write_text("<html>")
        self.start(code=11)


class PasswordTest(unittest.TestCase):
    """What start.sh hands the base for ComfyUI's port, with everything before it stubbed."""

    def access(self, chat="on", **env):
        text = (ROOT / "chat" / "start.sh").read_text(encoding="utf-8")
        part = text[text.index("COMFY_ACCESS_ENV=()"):text.index("# ----- The waiting page")]
        names = ("COMFYUI_TOKEN", "OPEN_BUTTON_TOKEN", "COMFYUI_LOGIN_PASSWORD", "COMFYUI_LOGIN_HINT",
                 "WEBUI_ADMIN_PASSWORD")
        clean = {k: v for k, v in os.environ.items() if k not in names}
        done = subprocess.run(
            ["bash", "-c", f'set -u; say() {{ echo "$*" >&2; }}; CHAT={chat}\n' + part +
             '\nprintf "%s\\0" "${COMFY_ACCESS_ENV[@]}"; printf "left:"; env | cut -d= -f1 | tr "\\n" " "'],
            env={**clean, **env}, capture_output=True, text=True, encoding="utf-8")
        self.said = done.stderr
        if done.returncode:
            return None
        given, left = done.stdout.split("left:")
        self.assertFalse(set(left.split()) & set(names[:4]), left)
        return dict(item.split("=", 1) for item in given.split("\0") if item)

    def test_a_secret_that_was_not_found_stops_the_start(self):
        self.assertIsNone(self.access(WEBUI_ADMIN_PASSWORD="{{ RUNPOD_SECRET_chat }}"))
        self.assertIn("was not found", self.said)

    def test_the_chat_password_opens_comfyui(self):
        given = self.access(WEBUI_ADMIN_PASSWORD="a good password")
        self.assertEqual(given["COMFYUI_LOGIN_PASSWORD"], "a good password")
        self.assertEqual(given["COMFYUI_LOGIN_HINT"],
                         "Type the chat's password (WEBUI_ADMIN_PASSWORD in the pod's settings)")

    def test_without_a_password_to_share_the_page_says_why(self):
        given = self.access()
        self.assertEqual(given["COMFYUI_LOGIN_PASSWORD"], "")
        self.assertIn("sets no WEBUI_ADMIN_PASSWORD", given["COMFYUI_LOGIN_HINT"])
        given = self.access(chat="off", WEBUI_ADMIN_PASSWORD="a good password")
        self.assertEqual(given["COMFYUI_LOGIN_PASSWORD"], "")
        self.assertIn("CHAT=off", given["COMFYUI_LOGIN_HINT"])

    def test_a_password_of_comfyuis_own_wins(self):
        given = self.access(WEBUI_ADMIN_PASSWORD="a good password", COMFYUI_LOGIN_PASSWORD="another",
                            COMFYUI_TOKEN="t" * 24)
        self.assertEqual(given, {"COMFYUI_TOKEN": "t" * 24, "COMFYUI_LOGIN_PASSWORD": "another",
                                 "COMFYUI_LOGIN_HINT": ""})


if __name__ == "__main__":
    unittest.main()
