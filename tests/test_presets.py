"""The tested LLMs: the index that comfyforge reads agrees with the .env files.

    python3 -m unittest discover tests
"""
import json
import re
import unittest
from pathlib import Path

PRESETS = Path(__file__).resolve().parent.parent / "chat" / "presets"

#: Earlier defaults that comfyforge no longer offers, kept for pods that still run them.
RETIRED = ["huihui-qwen3.8-27b-abliterated.env"]


def variables(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


class Presets(unittest.TestCase):
    def setUp(self):
        self.index = json.loads((PRESETS / "index.json").read_text(encoding="utf-8"))

    def test_every_file_is_listed_once(self):
        listed = [p["file"] for p in self.index["presets"]]
        self.assertEqual(sorted(listed + RETIRED), sorted(f.name for f in PRESETS.glob("*.env")))

    def test_the_template_default_is_listed(self):
        self.assertIn(self.index["template_default"], [p["id"] for p in self.index["presets"]])

    def test_every_download_has_its_hash(self):
        for preset in self.index["presets"]:
            with self.subTest(preset["id"]):
                env = variables(PRESETS / preset["file"])
                hashes = env["LLM_SHA256"].split()
                self.assertEqual(len(hashes), len(env["LLM_URL"].split()))
                for value in [*hashes, env["MMPROJ_SHA256"]]:
                    self.assertRegex(value, re.compile(r"^[0-9a-f]{64}$"))

    def test_the_conversations_told_are_the_ones_set(self):
        for preset in self.index["presets"]:
            with self.subTest(preset["id"]):
                told = re.search(r"answers (\d+) conversation", preset["note"], re.I)
                env = variables(PRESETS / preset["file"])
                self.assertEqual(told and told[1], env["LLM_PARALLEL"])


if __name__ == "__main__":
    unittest.main()
