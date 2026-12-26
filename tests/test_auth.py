"""Tests for comfy-auth (auth.sh) and for the entrypoint's choice of attention.
Run: python3 -m unittest discover tests"""
import base64
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAMES = ("COMFYUI_AUTH_MODE", "COMFYUI_TOKEN", "OPEN_BUTTON_TOKEN", "OPEN_BUTTON_PORT", "COMFYUI_PORT", "COMFYUI_LOGIN_PASSWORD",
         "COMFYUI_LOGIN_HINT")
CLEAN = {k: v for k, v in os.environ.items() if k not in NAMES}
OWN = "own-token-0123456789-abc"


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.volume = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def settle(self, code=0, **env):
        """Sources auth.sh as the entrypoint does; what it set, and self.said and self.page."""
        page = self.volume / "401.html"
        done = subprocess.run(
            ["bash", "-c", 'set -uo pipefail; source "$1/auth.sh" || exit 1; '
             'comfy_login_page "$1/comfy-auth/login.html" "$2" || exit 2; '
             'printf "\\0%s" "$COMFY_AUTH_DEFAULT" "$COMFY_TOKEN" "$COMFY_TOKEN_FROM" "$COMFY_PASSWORD" '
             '"$COMFY_PASSWORD_FROM" "$COMFY_PAGE_LABEL" "$COMFY_PAGE_ENCODE" '
             '"${COMFYUI_LOGIN_PASSWORD-unset}${COMFYUI_LOGIN_HINT-unset}"',
             "bash", str(ROOT), str(page)],
            env={**CLEAN, "WORKSPACE": str(self.volume), **env}, capture_output=True)
        self.said, *found = done.stdout.decode().split("\0")
        self.assertEqual(done.returncode, code, self.said + done.stderr.decode())
        self.assertEqual(done.stderr, b"")
        if code:
            return None
        self.page = page.read_text(encoding="utf-8")
        self.assertNotIn("__HINT__", self.page)
        self.assertIn(f'data-encode="{found[6]}"', self.page)
        names = ("default", "token", "token_from", "password", "password_from", "label", "encode", "env")
        got = dict(zip(names, found))
        self.assertEqual(got.pop("env"), "unsetunset")
        self.assertNotIn(got["token"], self.said + self.page)
        return got

    def test_a_token_of_the_pods_own_is_kept(self):
        first, second = self.settle(), self.settle()
        self.assertEqual(first, second)
        self.assertEqual(first["token"], first["password"])
        self.assertEqual((first["default"], first["encode"]), ("deny", "plain"))
        self.assertEqual(first["token_from"], str(self.volume / ".comfyui-token"))
        self.assertIn("the pod's log", self.page)

    def test_a_given_token_comes_first(self):
        got = self.settle(COMFYUI_TOKEN=OWN, OPEN_BUTTON_TOKEN="v" * 24, COMFYUI_LOGIN_PASSWORD="a password",
                          COMFYUI_LOGIN_HINT="my words")
        self.assertEqual((got["token"], got["password"], got["password_from"]), (OWN, OWN, "COMFYUI_TOKEN"))
        self.assertIn("COMFYUI_TOKEN", got["label"])
        got = self.settle(OPEN_BUTTON_TOKEN="v" * 24)
        self.assertEqual(got["password_from"], "OPEN_BUTTON_TOKEN")
        self.assertEqual(self.settle(OPEN_BUTTON_TOKEN="short")["encode"], "plain")
        self.assertIn("too short", self.said)

    def test_the_token_of_a_button_that_opens_another_port_is_not_comfyuis(self):
        got = self.settle(OPEN_BUTTON_TOKEN="v" * 24, OPEN_BUTTON_PORT="8188")
        self.assertEqual(got["token_from"], "OPEN_BUTTON_TOKEN")
        got = self.settle(OPEN_BUTTON_TOKEN="v" * 24, OPEN_BUTTON_PORT="8080", COMFYUI_LOGIN_PASSWORD="a password")
        self.assertEqual(got["token_from"], str(self.volume / ".comfyui-token"))
        self.assertEqual(got["password_from"], "COMFYUI_LOGIN_PASSWORD")

    def test_values_that_cannot_be_used_stop_the_start(self):
        for env, words in [
            ({"COMFYUI_TOKEN": "{{ RUNPOD_SECRET_x }}"}, "did not find that secret"),
            ({"COMFYUI_TOKEN": "short"}, "at least 20"), ({"COMFYUI_AUTH_MODE": "no"}, "COMFYUI_AUTH_MODE must be"),
            ({"COMFYUI_LOGIN_PASSWORD": "{{ RUNPOD_SECRET_x }}"}, "was not found"),
            ({"COMFYUI_LOGIN_PASSWORD": "x" * 3100}, "too long"),
        ]:
            with self.subTest(env):
                self.settle(code=1, **env)
                self.assertIn(words, self.said)
        self.assertNotIn("x" * 20, self.said)

    def test_the_sign_in_password(self):
        password = ' "Senha\u0303" & $(id) \\1 /x; \u00e7\u4e2d '
        got = self.settle(COMFYUI_LOGIN_PASSWORD=password)
        self.assertNotEqual(got["token"], got["password"])
        decoded = base64.urlsafe_b64decode(got["password"] + "=" * (-len(got["password"]) % 4)).decode()
        self.assertEqual(decoded, '"Senh\u00e3" & $(id) \\1 /x; \u00e7\u4e2d')
        self.assertRegex(got["password"], r"^[A-Za-z0-9_-]+$")
        self.assertEqual((got["password_from"], got["encode"]), ("COMFYUI_LOGIN_PASSWORD", "password"))
        self.assertIn('data-encode="password"', self.page)
        self.assertNotIn("Senh", self.said)
        self.settle(COMFYUI_LOGIN_PASSWORD="short")
        self.assertIn("is short", self.said)

    def test_a_password_that_cannot_be_read_leaves_the_token(self):
        got = self.settle(COMFYUI_LOGIN_PASSWORD=b"\xff\xfe-not-utf8-at-all", COMFYUI_LOGIN_HINT="my words")
        self.assertEqual(got["token"], got["password"])
        self.assertEqual(got["encode"], "plain")
        self.assertIn("could not read it", self.page)
        self.assertEqual(self.settle(COMFYUI_LOGIN_PASSWORD=" \n ")["encode"], "plain")

    def test_the_hint_is_plain_text(self):
        got = self.settle(COMFYUI_LOGIN_HINT="<b>A & B</b> __ENCODE__ \\1")
        self.assertEqual(got["encode"], "plain")
        self.assertIn('<label for="password">&lt;b&gt;A &amp; B&lt;/b&gt; __ENCODE__ \\1</label>', self.page)
        self.settle(COMFYUI_LOGIN_PASSWORD="a good password", COMFYUI_LOGIN_HINT="my words")
        self.assertIn(">my words</label>", self.page)

    def test_without_a_token(self):
        got = self.settle(COMFYUI_AUTH_MODE="off", COMFYUI_TOKEN=OWN, COMFYUI_LOGIN_PASSWORD="a password")
        self.assertEqual((got["default"], got["token_from"], got["password_from"]), ("allow", "", ""))
        self.assertNotEqual(got["token"], OWN)
        self.assertFalse((self.volume / ".comfyui-token").exists())


class AttentionTest(unittest.TestCase):
    def choose(self, mode, *args, installed=True):
        text = (ROOT / "entrypoint.sh").read_text(encoding="utf-8")
        part = text[text.index("choose_attention() {"):text.index("start_comfyui() {")]
        done = subprocess.run(
            ["bash", "-c", f"set -u; ok() {{ :; }}; warn() {{ :; }}; python3() {{ return {0 if installed else 1}; }}\n"
             f"COMFY_SAGE_ATTENTION={mode}\n{part}\n" 'choose_attention "$@"; echo "${COMFY_ATTENTION_ARGS[@]}"',
             "bash", *args], capture_output=True, text=True)
        self.assertEqual(done.stderr, "")
        return done.stdout.strip()

    def test_the_flag_is_added_only_when_it_works(self):
        self.assertEqual(self.choose("auto", "--lowvram"), "--use-sage-attention")
        self.assertEqual(self.choose("auto", installed=False), "")
        self.assertEqual(self.choose("off"), "")
        self.assertEqual(self.choose("auto", "--use-pytorch-cross-attention"), "")


class HardwareTest(unittest.TestCase):
    """What the boot asks of the machine."""

    def run_part(self, start, end, *args, **env):
        text = (ROOT / "entrypoint.sh").read_text(encoding="utf-8")
        part = text[text.index(start):text.index(end)]
        return subprocess.run(
            ["bash", "-c", "set -u; err() { echo \"$*\" >&2; }; ok() { echo \"$*\"; }; warn() { :; }\n"
             # A machine with 10 GB free and no GPU.
             "df() { printf 'head\\nx x x 10485760 x x\\n'; }; nvidia-smi() { return 1; }; command() { return 1; }\n"
             f"{part}\necho \"sage=${{INSTALL_SAGE:-}}\"", "bash", *args],
            capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "WORKSPACE": "/", **env})

    def gpu(self, *args):
        return self.run_part("runs_on_cpu() {", "# ----- Volume structure", *args)

    def disk(self, **env):
        return self.run_part("check_disk() {", "if [[ -n \"$COMFY_MODELS_OBJECT_STORE\" ]]", **env)

    def test_only_cpu_goes_without_a_gpu(self):
        self.assertEqual(self.gpu().returncode, 1)
        self.assertEqual(self.gpu("--cpu-vae").returncode, 1)
        done = self.gpu("--lowvram", "--cpu")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("sage=false", done.stdout)

    def test_the_container_disk_it_asks_for(self):
        self.assertEqual(self.disk().returncode, 1)
        self.assertEqual(self.disk(COMFY_MIN_CONTAINER_DISK_GB="8").returncode, 0)
        for bad in ("8GB", "-1", "08"):
            done = self.disk(COMFY_MIN_CONTAINER_DISK_GB=bad)
            self.assertEqual(done.returncode, 1)
            self.assertIn("whole number", done.stderr)


if __name__ == "__main__":
    unittest.main()
