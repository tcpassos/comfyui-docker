"""Tests for arthouse-fetch-model (chat/fetch-model.py). Run: python3 -m unittest discover tests"""
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "chat" / "fetch-model.py"
FILES = {"/a.gguf": os.urandom(300_001), "/b.gguf": os.urandom(100_000)}


class Host(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(FILES[self.path])))
        self.end_headers()

    def do_GET(self):
        start, end = self.headers["Range"].removeprefix("bytes=").split("-")
        body = FILES[self.path][int(start):int(end) + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FetchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = ThreadingHTTPServer(("127.0.0.1", 0), Host)
        threading.Thread(target=cls.host.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.host.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.host.shutdown()
        cls.host.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "llm"
        self.a, self.b = self.dir / "a.gguf", self.dir / "b.gguf"

    def run_it(self, *args):
        env = {**os.environ, "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                              capture_output=True, text=True, env=env)

    def pairs(self):
        return self.url + "/a.gguf", self.a, self.url + "/b.gguf", self.b

    def test_reserve_then_download(self):
        self.assertEqual(self.run_it("--reserve", 0, *self.pairs()).returncode, 0)
        self.assertEqual(Path(f"{self.a}.part").stat().st_size, 300_001)
        self.assertEqual(Path(f"{self.b}.part").stat().st_size, 100_000)
        for name, dest in (("/a.gguf", self.a), ("/b.gguf", self.b)):
            done = self.run_it(self.url + name, dest, hashlib.sha256(FILES[name]).hexdigest())
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(dest.read_bytes(), FILES[name])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["a.gguf", "b.gguf"])

    def test_reserve_without_room_says_so_and_writes_nothing(self):
        done = self.run_it("--reserve", 10 ** 9, *self.pairs())
        self.assertEqual(done.returncode, 3)
        self.assertIn("not enough space", done.stderr)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_reserve_asks_nothing_for_files_already_there(self):
        self.dir.mkdir()
        self.a.write_bytes(FILES["/a.gguf"])
        self.b.write_bytes(FILES["/b.gguf"])
        self.assertEqual(self.run_it("--reserve", 10 ** 9, *self.pairs()).returncode, 0)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["a.gguf", "b.gguf"])

    def test_disk_filled_by_others_is_reported_as_no_space(self):
        self.dir.mkdir()
        code = ("import errno, runpy, sys, builtins\n"
                "real = builtins.open\n"
                "def full(p, mode='r', *a, **k):\n"
                "    if mode == 'r+b': raise OSError(errno.ENOSPC, 'full')\n"
                "    return real(p, mode, *a, **k)\n"
                "builtins.open = full\n"
                "sys.argv = sys.argv[1:]\n"
                "runpy.run_path(sys.argv[0], run_name='__main__')\n")
        env = {**os.environ, "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}
        done = subprocess.run([sys.executable, "-c", code, str(SCRIPT), self.url + "/a.gguf", str(self.a)],
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_wrong_hash_leaves_nothing(self):
        self.assertNotEqual(self.run_it(self.url + "/a.gguf", self.a, "0" * 64).returncode, 0)
        self.assertEqual(list(self.dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
