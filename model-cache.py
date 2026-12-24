#!/usr/bin/env python3
"""comfy-model-cache: a copy of the models on the container's disk, for models kept on
an object store (a Runpod global volume, see comfy-storage).

An object store mounted as a folder answers every read over the network, and nothing
stays in the page cache. ComfyUI's loader reads each layer the first time it is used,
in small pieces, so a model loads several times slower from there than from a local
disk, even counting a whole-file copy first. So, on such a store, the files of the
models folder are copied to the container's disk, in large pieces read side by side,
and ComfyUI looks there first (an extra_model_paths.yaml with is_default, ComfyUI's own
mechanism); a file not copied yet still loads from the store.

Commands:
  yaml OUT        Write the extra_model_paths.yaml that puts the copy first.
  adopt FILE REL  Move FILE (a whole download on the container's disk, already copied
                  to the store as REL) into the copy, instead of deleting it.
  run             Keep the copy in step with the store until stopped.
  status          Print what is copied.

Environment (set by comfy-storage and the entrypoint):
  MODELS_DIR                    The models folder on the store.
  WORKSPACE                     ComfyUI's base directory: its models folder, WORKSPACE/models,
                                links to MODELS_DIR.
  COMFY_MODEL_CACHE_DIR         The copy (default /var/tmp/comfy-model-cache).
  COMFY_MODEL_CACHE_RESERVE_GB  Space kept free beside the largest model (default 10).
  COMFY_MODEL_CACHE_SCAN        Seconds between looks at the store (default 300).
  COMFY_SCRATCH_DIR             Downloads on their way to the store: the space they still
                                need is kept free too.

The copy only ever reads the store, with one exception that keeps today's behaviour:
a model file that ComfyUI itself (or a node, or ComfyUI-Manager) saves into the copy,
being the first folder on its list, is copied to the store. The copy deletes only
files it put there itself (its manifest), when their original is gone or changed, or
when the disk needs the room back.
"""
import contextlib
import fcntl
import json
import os
import shutil
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

BLOCK = 16 << 20          # one read; large, front to back, is what an object store serves fast
FLUSH = 256 << 20         # written bytes between flushing them out of the page cache
STREAMS = 2               # files copied at once, so small ones do not wait for a large one
READS = 16                # reads in flight, all files together: one at a time is slow in some regions
SETTLE = 60               # seconds a file unknown to the copy must stay unchanged before it is taken as whole
GB = 1 << 30

# Folders ComfyUI knows that are not in the models folder yet; a package installed
# later may create them. Others found in the models folder are added too.
KNOWN = ("checkpoints", "loras", "vae", "text_encoders", "clip", "diffusion_models", "unet",
         "clip_vision", "style_models", "embeddings", "vae_approx", "controlnet",
         "gligen", "upscale_models", "latent_upscale_models", "hypernetworks", "photomaker",
         "model_patches", "audio_encoders", "background_removal", "frame_interpolation",
         "geometry_estimation", "optical_flow", "detection")

# Folders whose models are folders of files, which a custom node reads from the first path
# only and downloads by itself when a file is not there: a copy with some of them would
# send it for another. They stay out of the copy, and load from the store.
APART = ("tts",)


def say(msg):
    print(f"[model-cache] {msg}", flush=True)


class StoreUnreadable(OSError):
    """The models folder could not be listed whole (not mounted, or an error)."""


class Cache:
    def __init__(self, store: Path, root: Path, reserve: int, link: Path = None,
                 scratch: Path = None):
        root.mkdir(parents=True, exist_ok=True)
        # Resolved, so the paths compare equal to the ones /proc shows for open files.
        self.store, self.root = store, root.resolve()
        self.link = link or store            # the models folder as ComfyUI names it
        self.base_reserve = self.reserve = reserve
        self.scratch = scratch               # downloads on their way to the store
        self.manifest_path = root / ".manifest.json"
        self.lock_path = root / ".lock"
        self.priority_path = root / ".priority"
        self.reads = ThreadPoolExecutor(READS)
        self.seen = {}        # unmanaged file -> (size, mtime, first seen), to tell it is whole

    # ----- manifest: what the copy put here itself -----------------------------------
    @contextlib.contextmanager
    def locked(self):
        with open(self.lock_path, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def manifest(self) -> dict:
        try:
            return json.loads(self.manifest_path.read_text())
        except (OSError, ValueError):
            return {}

    def save(self, m: dict):
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=0, sort_keys=True))
        os.replace(tmp, self.manifest_path)

    def record(self, rel: str, size: int):
        with self.locked():
            m = self.manifest()
            m[rel] = {"size": size, "at": time.time()}
            self.save(m)

    def forget(self, rel: str, delete=True):
        with self.locked():
            m = self.manifest()
            m.pop(rel, None)
            self.save(m)
        if delete:
            with contextlib.suppress(FileNotFoundError):
                (self.root / rel).unlink()

    # ----- the two trees -----------------------------------------------------------
    @staticmethod
    def walk(top: Path, strict=False) -> dict:
        """rel path -> stat, for the files under the subfolders of top (files at the
        top itself, such as the chat's LLM, are not ComfyUI's and are left alone).
        Hidden names (parts being written, this cache's own files) and APART are skipped.
        strict: a folder that cannot be listed raises StoreUnreadable, because a
        partial listing would read as files gone from the store."""
        out = {}
        try:
            subs = [e for e in os.scandir(top) if e.is_dir(follow_symlinks=False)
                    and not e.name.startswith(".") and e.name not in APART]
        except OSError as e:
            if strict:
                raise StoreUnreadable(str(e)) from e
            return out
        stack = [Path(e.path) for e in subs]
        while stack:
            d = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError as e:
                if strict:
                    raise StoreUnreadable(str(e)) from e
                continue
            for e in entries:
                if e.name.startswith("."):
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    with contextlib.suppress(OSError):
                        out[str(Path(e.path).relative_to(top))] = e.stat(follow_symlinks=False)
        return out

    def free(self) -> int:
        st = os.statvfs(self.root)
        return st.f_bavail * st.f_frsize - self.pending()

    def pending(self) -> int:
        """Space the downloads in the scratch folder still need on this disk. A download
        sets its file to the full size first (a sparse file) and fills it in pieces, so
        statvfs does not count what is still to come; the copy must leave it room."""
        if not self.scratch:
            return 0
        try:
            dev = os.stat(self.root).st_dev
        except OSError:
            return 0
        need = 0
        for top, _, files in os.walk(self.scratch):
            for name in files:
                try:
                    st = os.stat(os.path.join(top, name))
                except OSError:
                    continue
                if st.st_dev == dev:
                    need += max(0, st.st_size - st.st_blocks * 512)
        return need

    def priority(self) -> list:
        """The pod's own models (config.json, in its order), as provisioning wrote them."""
        try:
            lines = self.priority_path.read_text().splitlines()
        except OSError:
            return []
        seen, out = set(), []
        for line in lines:
            if line and line not in seen:
                seen.add(line)
                out.append(line)
        return out

    # ----- yaml for ComfyUI --------------------------------------------------------
    def yaml(self, out: Path):
        stored = set()
        with contextlib.suppress(OSError):
            stored = {e.name for e in os.scandir(self.store)
                      if e.is_dir() and not e.name.startswith(".") and "\n" not in e.name and ":" not in e.name}
        lines = ["# Written by comfy-model-cache at each start: the copy of the models on",
                 "# the container's disk comes first; the models folder stays second.",
                 "comfy_model_cache:",
                 f"  base_path: {json.dumps(str(self.root))}",
                 "  is_default: true"]
        for n in sorted((set(KNOWN) | stored) - set(APART)):
            (self.root / n).mkdir(exist_ok=True)
            lines.append(f"  {json.dumps(n)}: {json.dumps(n)}")
        # A folder ComfyUI does not know by itself (one a custom node adds, such as
        # ipadapter) would otherwise get the copy as its only path, since a node adds
        # its default path only when the name is new: list the models folder for it
        # too. For a name ComfyUI knows, this is the path it has already, so nothing changes.
        if stored:
            lines += ["comfy_models_folder:", f"  base_path: {json.dumps(str(self.link))}"]
            lines += [f"  {json.dumps(n)}: {json.dumps(n)}" for n in sorted(stored)]
        tmp = out.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n")
        os.replace(tmp, out)

    # ----- adopt: keep a download instead of deleting it ---------------------------
    def adopt(self, src: Path, rel: str):
        rel = os.path.normpath(rel)
        if rel.startswith("..") or os.path.isabs(rel) or "/" not in rel or rel.split("/")[0] in APART:
            src.unlink(missing_ok=True)
            return
        size = src.stat().st_size
        if self.free() < self.reserve:        # a rename takes no new space
            src.unlink(missing_ok=True)       # no room: the store keeps it, as before
            return
        dest = self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(src, dest)             # same disk as the scratch folder: a rename
        except OSError as e:
            say(f"not kept: {rel} ({e}); it loads from the models folder until copied")
            src.unlink(missing_ok=True)
            return
        self.record(rel, size)

    # ----- copying -----------------------------------------------------------------
    @staticmethod
    def copy_range(src: int, dest: int, at: int, size: int) -> int:
        """Copy `size` bytes at the same place in both files. A read that comes up short
        is asked again from there; a file that ends early is an error."""
        end = at + size
        while at < end:
            b = os.pread(src, end - at, at)
            if not b:
                raise OSError("it ended early")
            while b:
                n = os.pwrite(dest, b, at)
                at, b = at + n, b[n:]
        return size

    @staticmethod
    def flush(fd: int):
        """Out of the page cache: the copy must not crowd ComfyUI's and the LLM's memory
        in the container's limit."""
        os.fdatasync(fd)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)

    def copy(self, rel: str, size: int) -> bool:
        src, dest = self.store / rel, self.root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.parent / f".{dest.name}.{os.getpid()}.{threading.get_ident()}.part"
        pending = deque()
        try:
            with open(src, "rb", buffering=0) as fi, open(part, "wb", buffering=0) as fo:
                before = os.fstat(fi.fileno())
                if before.st_size != size:
                    raise OSError("it changed since it was listed")
                unflushed = 0
                try:
                    # In order, at most READS ahead: the part never has a hole larger
                    # than that, which the free space would not count.
                    for at in range(0, size, BLOCK):
                        if len(pending) == READS:
                            unflushed += pending.popleft().result()
                        if unflushed >= FLUSH:
                            self.flush(fo.fileno())
                            unflushed = 0
                        pending.append(self.reads.submit(
                            self.copy_range, fi.fileno(), fo.fileno(), at, min(BLOCK, size - at)))
                    while pending:
                        pending.popleft().result()
                finally:
                    # The files close next: no read may still be using them.
                    for f in pending:
                        f.cancel()
                    wait(pending)
                self.flush(fo.fileno())
            after = src.stat()
            if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise OSError("it changed while copied")
            os.replace(part, dest)
        except OSError as e:
            part.unlink(missing_ok=True)
            say(f"not copied: {rel} ({e})")
            return False
        self.record(rel, size)
        return True

    @staticmethod
    def open_files() -> set:
        """Files some process here has open or mapped: deleting one frees no space
        until it is closed, so they are not evicted."""
        out = set()
        for pid in filter(str.isdigit, os.listdir("/proc")):
            with contextlib.suppress(OSError):
                for fd in os.listdir(f"/proc/{pid}/fd"):
                    with contextlib.suppress(OSError):
                        out.add(os.readlink(f"/proc/{pid}/fd/{fd}"))
            with contextlib.suppress(OSError):
                with open(f"/proc/{pid}/maps") as f:
                    for line in f:
                        p = line.split(maxsplit=5)
                        if len(p) == 6 and p[5].startswith("/"):
                            out.add(p[5].rstrip("\n").removesuffix(" (deleted)"))
        return out

    def evict(self, need: int, below: tuple, rank) -> bool:
        """Delete copies of lower rank than `below`, least recently used first, until
        `need` bytes are free above the reserve. True when there is room."""
        if self.free() - need >= self.reserve:
            return True
        busy = self.open_files()
        m = self.manifest()
        victims = []
        for rel in m:
            p = self.root / rel
            try:
                st = p.stat()
            except OSError:
                continue
            if str(p) in busy or rank(rel) <= below:
                continue
            victims.append((rank(rel), -max(st.st_atime, m[rel].get("at", 0)), rel))
        # Lowest rank first (the last in the copying order), then least recently used.
        for _, _, rel in sorted(victims, reverse=True):
            say(f"evicted (disk): {rel}")
            self.forget(rel)
            if self.free() - need >= self.reserve:
                return True
        return self.free() - need >= self.reserve

    # ----- one pass ------------------------------------------------------------------
    def step(self, now=None):
        now = now or time.time()
        try:
            store = self.walk(self.store, strict=True)
        except StoreUnreadable as e:
            say(f"models folder not readable, nothing changed this pass ({e})")
            return []
        local = self.walk(self.root)
        m = self.manifest()
        if not store and m:
            # A store that lists empty while copies of it exist is far more likely
            # unmounted than emptied: keep the copies until it shows files again.
            say(f"models folder {self.store} lists empty, nothing changed this pass")
            return []
        # 1. Copies whose original is gone or changed (not one recorded after the
        # listing above, such as a download just adopted).
        for rel, info in list(m.items()):
            if info.get("at", 0) > now:
                continue
            s = store.get(rel)
            if s is None or s.st_size != info.get("size"):
                say(f"dropped: {rel} ({'gone from' if s is None else 'changed in'} the models folder)")
                self.forget(rel)
                local.pop(rel, None)
            elif rel not in local:
                self.forget(rel, delete=False)
        m = self.manifest()
        # 2. Files saved into the copy by ComfyUI or a node: to the store, as before.
        for rel, st in local.items():
            if rel in m:
                continue
            key = (st.st_size, st.st_mtime)
            first = self.seen.get(rel)
            if first is None or first[:2] != key:
                self.seen[rel] = (*key, now)
                continue
            if now - first[2] < SETTLE:
                continue
            self.seen.pop(rel, None)
            s = store.get(rel)
            if s is not None and s.st_size == st.st_size:
                self.record(rel, st.st_size)
            elif self.publish(rel, st):
                # Saved here last, so it replaces a file of the same name in the store.
                say(f"saved to the models folder: {rel}")
                self.record(rel, st.st_size)
        # 3. What to copy, in order: the pod's own models, then the newest.
        m = self.manifest()
        prio = {rel: i for i, rel in enumerate(self.priority())}
        rank = lambda rel: (0, prio[rel]) if rel in prio else (1, -store[rel].st_mtime if rel in store else 0)
        largest = max((s.st_size for s in store.values()), default=0)
        self.reserve = self.base_reserve + largest
        # A file here that the copy did not put here is ComfyUI's (step 2): never overwritten.
        todo = sorted((rel for rel in store if rel not in m and rel not in local), key=rank)
        # The disk may have filled (outputs, downloads): give back the lowest first.
        self.evict(0, (0, -1), rank)
        picked, copied = [], []
        for rel in todo:
            size = store[rel].st_size
            if self.evict(size + sum(store[r].st_size for r in picked), rank(rel), rank):
                picked.append(rel)
        if picked:
            with ThreadPoolExecutor(STREAMS) as ex:
                for rel, ok in zip(picked, ex.map(lambda r: self.copy(r, store[r].st_size), picked)):
                    if ok:
                        copied.append(rel)
                        say(f"copied: {rel} ({store[rel].st_size / GB:.1f} GB)")
        return copied

    def publish(self, rel: str, st) -> bool:
        """Copy a file ComfyUI saved into the copy to the store. False when it changed
        meanwhile (still being written after all): it is looked at again next pass."""
        src, dest = self.root / rel, self.store / rel
        part = dest.parent / f".{dest.name}.part"
        try:
            dest.parent.mkdir(exist_ok=True)       # the subfolder; the store itself must exist
            shutil.copyfile(src, part)
            now = src.stat()
            if (now.st_size, now.st_mtime) != (st.st_size, st.st_mtime) or part.stat().st_size != st.st_size:
                part.unlink(missing_ok=True)
                return False
            os.replace(part, dest)
            return True
        except OSError as e:
            with contextlib.suppress(OSError):
                part.unlink()
            say(f"could not save {rel} to the models folder ({e})")
            return False

    def run(self, scan: int):
        # What a copy cut short by the container's stop left: nothing resumes it.
        for part in self.root.rglob(".*.part"):
            part.unlink(missing_ok=True)
        say(f"copying models from {self.store} to {self.root}")
        while True:
            try:
                while self.step():
                    pass                       # again while copies succeed: the store may have grown
            except Exception as e:             # never take the pod down; try again later
                say(f"pass failed: {e!r}")
            time.sleep(scan)

    def status(self):
        m = self.manifest()
        total = sum(v.get("size", 0) for v in m.values())
        print(f"{len(m)} file(s), {total / GB:.1f} GB in {self.root}; {self.free() / GB:.1f} GB free")
        for rel in sorted(m):
            print(f"  {rel}")


def main(argv):
    store = Path(os.environ.get("MODELS_DIR", "/workspace/models")).resolve()
    root = Path(os.environ.get("COMFY_MODEL_CACHE_DIR", "/var/tmp/comfy-model-cache"))
    base = int(float(os.environ.get("COMFY_MODEL_CACHE_RESERVE_GB", "10")) * GB)
    ws = os.environ.get("WORKSPACE")
    # The path ComfyUI (--base-directory WORKSPACE) gives its models folder.
    link = Path(os.path.abspath(ws), "models") if ws else store
    scratch = os.environ.get("COMFY_SCRATCH_DIR")
    c = Cache(store, root, base, link, Path(scratch) if scratch else None)
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "yaml" and len(argv) == 3:
        c.yaml(Path(argv[2]))
    elif cmd == "adopt" and len(argv) == 4:
        c.reserve = base + max((s.st_size for s in c.walk(store).values()), default=0)
        c.adopt(Path(argv[2]), argv[3])
    elif cmd == "run":
        c.run(int(os.environ.get("COMFY_MODEL_CACHE_SCAN", "300")))
    elif cmd == "status":
        c.status()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
