"""chat/TEMPLATE_README.md is the readme of the Runpod template. Runpod's console refuses
to save template overrides (the pod's variables) when the readme is over its limit, while
the API that publishes the template accepts it.
Run: python3 -m pytest tests/test_template_readme.py"""
import pathlib
import re

CHAT = pathlib.Path(__file__).resolve().parents[1] / "chat"
README = (CHAT / "TEMPLATE_README.md").read_text(encoding="utf-8")
RUNPOD_LIMIT = 15000   # "Max README length is 15000 characters"
ROOM = 1000
GUIDE_URL = "https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md"


def test_fits_runpod_with_room():
    assert len(README) <= RUNPOD_LIMIT - ROOM, (
        f"{len(README)} characters: move details to chat/GUIDE.md")


def test_links_to_the_guide_have_a_heading():
    guide = (CHAT / "GUIDE.md").read_text(encoding="utf-8")
    anchors = {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
               for title in re.findall(r"(?m)^#+ (.+)$", guide)}
    links = re.findall(re.escape(GUIDE_URL) + r"#([\w-]+)", README)
    assert len(links) == README.count("GUIDE.md#") > 0
    assert set(links) <= anchors
