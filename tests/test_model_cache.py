"""Tests for comfy-model-cache (model-cache.py). Run: python3 -m unittest discover tests"""
import importlib.machinery
import importlib.util
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("model_cache", str(HERE / "model-cache.py"))
_spec = importlib.util.spec_from_loader("model_cache", _loader)
mc = importlib.util.module_from_spec(_spec)
_loader.exec_module(mc)


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.store, self.root = base / "store", base / "cache"
        self.store.mkdir()
        self.c = mc.Cache(self.store, self.root, 0)
        self.root = self.c.root
        self.space = 10 ** 12
        self.c.free = lambda: self.space
        self.c.open_files = lambda: set()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, size, mtime=None, where=None):
        p = (where or self.store) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(os.urandom(size))
        if mtime:
            os.utime(p, (mtime, mtime))
        return p

    def test_pending_counts_what_sparse_downloads_still_need(self):
        scratch = Path(self.tmp.name) / "scratch" / "llm"
        scratch.mkdir(parents=True)
        c = mc.Cache(self.store, self.root, 0, scratch=scratch.parent)
        with open(scratch / ".part", "wb") as f:
            f.truncate(50 * 2 ** 20)          # set to its size, nothing written yet
            f.write(os.urandom(2 ** 20))      # first piece arrived
        self.assertGreaterEqual(c.pending(), 48 * 2 ** 20)
        self.assertLessEqual(c.pending(), 50 * 2 ** 20)
        self.assertEqual(mc.Cache(self.store, self.root, 0).pending(), 0)

    def test_copies_subfolders_only_and_skips_hidden(self):
        self.put("loras/a.safetensors", 100)
        self.put("diffusion_models/sub/b.safetensors", 200)
        self.put("llm.gguf", 300)                       # the chat's LLM, at the top
        self.put("loras/.c.safetensors.part", 50)       # being written
        self.c.step()
        self.assertEqual(sorted(self.c.manifest()), ["diffusion_models/sub/b.safetensors", "loras/a.safetensors"])
        self.assertEqual((self.root / "loras/a.safetensors").read_bytes(),
                         (self.store / "loras/a.safetensors").read_bytes())
        self.assertFalse((self.root / "llm.gguf").exists())

    def small_blocks(self, block=1000, reads=4):
        self.addCleanup(setattr, mc, "BLOCK", mc.BLOCK)
        self.addCleanup(setattr, mc, "READS", mc.READS)
        mc.BLOCK, mc.READS = block, reads

    def test_copies_in_pieces_byte_for_byte(self):
        self.small_blocks()
        self.addCleanup(setattr, mc, "FLUSH", mc.FLUSH)
        mc.FLUSH = 3000
        for size in (0, 1, 999, 1000, 1001, 4000, 25_501):
            self.put(f"loras/{size}.safetensors", size)
        self.c.step()
        for size in (0, 1, 999, 1000, 1001, 4000, 25_501):
            self.assertEqual((self.root / f"loras/{size}.safetensors").read_bytes(),
                             (self.store / f"loras/{size}.safetensors").read_bytes(), size)

    def test_short_reads_are_asked_again(self):
        self.small_blocks()
        self.put("loras/a.safetensors", 10_001)
        real = os.pread
        with unittest.mock.patch.object(mc.os, "pread", lambda fd, n, at: real(fd, max(1, n // 3), at)):
            self.c.step()
        self.assertEqual((self.root / "loras/a.safetensors").read_bytes(),
                         (self.store / "loras/a.safetensors").read_bytes())

    def test_failed_or_early_end_leaves_nothing(self):
        self.small_blocks()
        self.put("loras/a.safetensors", 10_001)
        real = os.pread

        def broken(fd, n, at):
            if at >= 5000:
                raise OSError("network")
            return real(fd, n, at)
        for pread in (broken, lambda fd, n, at: real(fd, n, at) if at < 5000 else b""):
            with unittest.mock.patch.object(mc.os, "pread", pread):
                self.assertEqual(self.c.step(), [])
            self.assertEqual(self.c.manifest(), {})
            self.assertEqual(list((self.root / "loras").iterdir()), [])

    def test_original_rewritten_during_the_copy_is_not_kept(self):
        self.small_blocks()
        a = self.put("loras/a.safetensors", 10_001)
        real, touched = os.pread, []

        def pread(fd, n, at):
            if not touched:
                touched.append(1)
                os.utime(a, (1, 1))
            return real(fd, n, at)
        with unittest.mock.patch.object(mc.os, "pread", pread):
            self.assertEqual(self.c.step(), [])
        self.assertEqual(self.c.manifest(), {})

    def test_order_priority_then_newest(self):
        now = time.time()
        self.put("loras/old.safetensors", 10, now - 1000)
        self.put("loras/new.safetensors", 10, now - 10)
        self.put("vae/pod.safetensors", 10, now - 5000)
        self.root.mkdir(exist_ok=True)
        (self.root / ".priority").write_text("vae/pod.safetensors\n")
        order = []
        real = self.c.copy
        self.c.copy = lambda rel, size: (order.append(rel), real(rel, size))[1]
        mc.STREAMS = 1
        try:
            self.c.step()
        finally:
            mc.STREAMS = 2
        self.assertEqual(order, ["vae/pod.safetensors", "loras/new.safetensors", "loras/old.safetensors"])

    def test_drops_copy_when_original_gone_or_changed(self):
        a = self.put("loras/a.safetensors", 100)
        b = self.put("loras/b.safetensors", 100)
        self.c.step()
        a.unlink()
        b.write_bytes(os.urandom(120))
        self.c.step()                                    # drops both, then copies b again
        self.assertFalse((self.root / "loras/a.safetensors").exists())
        self.assertEqual((self.root / "loras/b.safetensors").stat().st_size, 120)
        self.assertEqual(sorted(self.c.manifest()), ["loras/b.safetensors"])

    def test_file_saved_into_copy_goes_to_store_after_it_settles(self):
        self.root.mkdir(exist_ok=True)
        self.put("loras/mine.safetensors", 64, where=self.root)
        t = time.time()
        self.c.step(now=t)
        self.assertFalse((self.store / "loras/mine.safetensors").exists())    # just seen
        self.c.step(now=t + 30)
        self.assertFalse((self.store / "loras/mine.safetensors").exists())    # not settled
        self.c.step(now=t + mc.SETTLE + 1)
        self.assertEqual((self.store / "loras/mine.safetensors").stat().st_size, 64)
        self.assertIn("loras/mine.safetensors", self.c.manifest())

    def test_never_deletes_files_it_did_not_copy(self):
        self.root.mkdir(exist_ok=True)
        self.put("loras/mine.safetensors", 64, where=self.root)
        self.c.step()                                    # not in the store, not in the manifest
        self.assertTrue((self.root / "loras/mine.safetensors").exists())

    def test_no_room_keeps_reserve_and_evicts_lower_rank_only(self):
        now = time.time()
        self.put("vae/pod.safetensors", 100, now - 5000)
        self.put("loras/x.safetensors", 100, now - 10)
        self.root.mkdir(exist_ok=True)
        (self.root / ".priority").write_text("vae/pod.safetensors\n")
        self.c.base_reserve = 0
        # room for one file beside the reserve (reserve = largest file = 100)
        used = lambda: sum(f.stat().st_size for f in self.root.rglob("*.safetensors"))
        self.c.free = lambda: 250 - used()
        self.c.step()
        self.assertEqual(sorted(self.c.manifest()), ["vae/pod.safetensors"])
        # a newer, lower-rank file does not push out the pod's model
        self.put("loras/y.safetensors", 100, now)
        self.c.step()
        self.assertIn("vae/pod.safetensors", self.c.manifest())

    def test_evicts_when_disk_fills(self):
        self.put("loras/a.safetensors", 100)
        self.c.step()
        self.space = 50                                  # outputs filled the disk
        self.c.step()
        self.assertEqual(self.c.manifest(), {})
        self.assertFalse((self.root / "loras/a.safetensors").exists())

    def test_adopt_moves_download(self):
        self.put("loras/a.safetensors", 100)
        dl = Path(self.tmp.name) / "scratch.bin"
        dl.write_bytes(os.urandom(100))
        self.c.reserve = 0
        self.c.adopt(dl, "loras/a.safetensors")
        self.assertFalse(dl.exists())
        self.assertTrue((self.root / "loras/a.safetensors").exists())
        self.assertIn("loras/a.safetensors", self.c.manifest())
        self.assertEqual(self.c.step(), [])               # nothing left to copy

    def test_adopt_without_room_deletes_download(self):
        dl = Path(self.tmp.name) / "scratch.bin"
        dl.write_bytes(os.urandom(100))
        self.space = 50
        self.c.reserve = 60
        self.c.adopt(dl, "loras/a.safetensors")
        self.assertFalse(dl.exists())
        self.assertEqual(self.c.manifest(), {})

    def test_adopt_refuses_paths_outside(self):
        dl = Path(self.tmp.name) / "scratch.bin"
        dl.write_bytes(b"x")
        self.c.adopt(dl, "../evil")
        self.assertFalse(dl.exists())
        self.assertFalse((self.root.parent / "evil").exists())

    def test_yaml_lists_known_and_found_folders(self):
        (self.store / "my_custom_kind").mkdir()
        out = Path(self.tmp.name) / "x.yaml"
        self.c.yaml(out)
        text = out.read_text()
        self.assertIn("is_default: true", text)
        self.assertIn('"my_custom_kind": "my_custom_kind"', text)
        self.assertIn('"diffusion_models": "diffusion_models"', text)
        self.assertTrue((self.root / "my_custom_kind").is_dir())
        try:
            import yaml
        except ImportError:
            return
        conf = yaml.safe_load(text)["comfy_model_cache"]
        self.assertEqual(conf["base_path"], str(self.root))
        self.assertIs(conf["is_default"], True)

    def test_yaml_lists_store_folders_from_the_models_folder_too(self):
        (self.store / "ipadapter").mkdir()
        link = Path(self.tmp.name) / "ws" / "models"
        c = mc.Cache(self.store, self.root, 0, link)
        out = Path(self.tmp.name) / "x.yaml"
        c.yaml(out)
        try:
            import yaml
        except ImportError:
            self.skipTest("no PyYAML")
        conf = yaml.safe_load(out.read_text())
        self.assertEqual(conf["comfy_models_folder"], {"base_path": str(link), "ipadapter": "ipadapter"})
        self.assertNotIn("is_default", conf["comfy_models_folder"])

    def test_models_that_are_folders_stay_in_the_store(self):
        whole = self.store / "tts" / "VoxCPM" / "VoxCPM2"
        whole.mkdir(parents=True)
        (whole / "model.safetensors").write_bytes(b"x")
        out = Path(self.tmp.name) / "x.yaml"
        self.c.yaml(out)
        self.assertEqual(out.read_text().count('"tts": "tts"'), 1)   # the models folder's
        self.assertFalse((self.root / "tts").exists())
        self.c.step()
        download = Path(self.tmp.name) / "download"
        download.write_bytes(b"x")
        self.c.adopt(download, "tts/VoxCPM/VoxCPM2/model.safetensors")
        self.assertFalse(download.exists() or (self.root / "tts").exists())

    def test_unreadable_or_empty_store_keeps_copies(self):
        self.put("loras/a.safetensors", 100)
        self.c.step()
        real = self.store / "loras"
        os.rename(real, self.store / ".gone")                 # lists empty: as if unmounted
        self.assertEqual(self.c.step(), [])
        self.assertIn("loras/a.safetensors", self.c.manifest())
        os.rename(self.store / ".gone", real)
        orig = mc.Cache.walk
        def failing(top, strict=False):
            if strict:
                raise mc.StoreUnreadable("EIO")
            return orig(top, strict)
        self.c.walk = failing
        self.assertEqual(self.c.step(), [])
        self.assertTrue((self.root / "loras/a.safetensors").exists())

    def test_file_saved_into_copy_is_not_overwritten_and_replaces_store(self):
        self.put("loras/m.safetensors", 100)                  # older version in the store
        self.root.mkdir(exist_ok=True)
        mine = self.put("loras/m.safetensors", 80, where=self.root)
        data = mine.read_bytes()
        t = time.time()
        self.c.step(now=t)
        self.assertEqual(mine.read_bytes(), data)             # not copied over
        self.c.step(now=t + mc.SETTLE + 1)
        self.assertEqual((self.store / "loras/m.safetensors").read_bytes(), data)
        self.assertIn("loras/m.safetensors", self.c.manifest())

    def test_adopted_after_listing_is_not_dropped(self):
        self.put("loras/a.safetensors", 10)
        self.c.step()
        self.c.record("loras/new.safetensors", 5)             # adopted after the pass began
        (self.root / "loras/new.safetensors").write_bytes(b"12345")
        self.c.step(now=time.time() - 5)
        self.assertIn("loras/new.safetensors", self.c.manifest())


if __name__ == "__main__":
    unittest.main()
