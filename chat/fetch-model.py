#!/usr/bin/env python3
"""Download one file in pieces over parallel connections, then check its size and sha256.

usage: arthouse-fetch-model <url> <dest> [sha256]

A single stream onto a Runpod volume (a network filesystem) writes at a few MB/s;
parallel connections writing in place reach ~180 MB/s. The file is asked for in small
pieces taken from a queue, and a connection that breaks or turns slow is dropped while
its piece goes on from where it stopped: a host can slow an old connection to a
trickle without closing it. A file already at <dest> with the right size (and hash,
when given) is kept. Set HF_TOKEN for a gated repository.

With FETCH_STATUS set to a path, the progress is written there as JSON, for the chat's
waiting page: {"file", "done", "total"} every couple of seconds while downloading, and
{"file", "verifying": true} while the sha256 is checked.

With FETCH_SCRATCH_DIR set (the destination is an object store), the file is put
together there and then copied to <dest> whole.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import queue
import shutil
import sys
import threading
import time
import urllib.request

THREADS = int(os.environ.get("FETCH_THREADS", "12"))
CHUNK = 8 << 20
#: Bytes asked for in one request.
PIECE = 64 << 20
#: A connection under SLOW_RATE bytes a second over SLOW_WINDOW seconds is dropped.
#: Each time, the window doubles for that piece, up to SLOW_WINDOW_MAX, so a link
#: that is slow as a whole is not reconnected over and over.
SLOW_WINDOW = 15.0
SLOW_WINDOW_MAX = 120.0
SLOW_RATE = 256 << 10
_SLOW = "the connection was too slow"
#: Requests in a row that may bring nothing before the download fails.
ATTEMPTS = 3


class _Progress:
    """Bytes written so far, saved to FETCH_STATUS at most every STATUS_EVERY seconds."""

    def __init__(self, path: str, name: str):
        self.path, self.name = path, name
        self.done, self.total, self.last = 0, 0, 0.0
        self.lock = threading.Lock()

    def write(self, **fields) -> None:
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"file": self.name, **fields}, f)
            os.replace(tmp, self.path)
        except OSError:
            pass   # the waiting page is a nicety: never fail a download over it

    def start(self, total: int) -> None:
        with self.lock:
            self.done, self.total, self.last = 0, total, time.monotonic()
            self.write(done=0, total=total)

    def add(self, n: int, force: bool = False) -> None:
        with self.lock:
            self.done += n
            now = time.monotonic()
            if force or now - self.last >= STATUS_EVERY:
                self.last = now
                self.write(done=self.done, total=self.total)

    def verifying(self) -> None:
        with self.lock:
            self.write(verifying=True)


STATUS_EVERY = 2.0
_progress = _Progress("", "")


def _request(url: str, method: str = "GET", headers: dict | None = None):
    headers = dict(headers or {})
    token = os.environ.get("HF_TOKEN", "").strip()
    if token and "huggingface.co" in url:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers=headers),
                                  timeout=30)


def _size(url: str) -> int:
    with _request(url, "HEAD") as r:
        return int(r.headers["Content-Length"])


def _sha256(path: str) -> str:
    _progress.verifying()
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def _download(url: str, part: str, size: int) -> None:
    with open(part, "wb") as f:
        f.truncate(size)
    pieces: queue.SimpleQueue[tuple[int, int]] = queue.SimpleQueue()
    for start in range(0, size, PIECE):
        pieces.put((start, min(size, start + PIECE) - 1))
    errors: list[str] = []
    failed = threading.Event()

    def work() -> None:
        while not failed.is_set():
            try:
                start, end = pieces.get_nowait()
            except queue.Empty:
                return
            empty, window = 0, SLOW_WINDOW
            while start <= end and not failed.is_set():
                pos, why = _fetch_range(url, part, start, end, window)
                if why == _SLOW:
                    window = min(window * 2, SLOW_WINDOW_MAX)
                empty = 0 if pos > start else empty + 1
                if empty >= ATTEMPTS:
                    errors.append(f"bytes {start}-{end}: {why or 'no data'}")
                    failed.set()
                    return
                start = pos

    threads = [threading.Thread(target=work) for _ in range(min(THREADS, pieces.qsize()))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        raise SystemExit("download failed: " + "; ".join(errors))
    _progress.add(0, force=True)


def _fetch_range(url: str, part: str, start: int, end: int,
                 window: float = SLOW_WINDOW) -> tuple[int, str]:
    """Write bytes start..end into `part`. Returns the position reached and, when that
    is short of the end, why; the caller asks again from there."""
    pos = start
    try:
        with _request(url, headers={"Range": f"bytes={start}-{end}"}) as r,                 open(part, "r+b") as f:
            if r.status != 206:
                return pos, f"HTTP {r.status}"
            f.seek(start)
            mark, mark_pos = time.monotonic(), pos
            while pos <= end and (chunk := r.read1(min(CHUNK, end + 1 - pos))):
                f.write(chunk)
                pos += len(chunk)
                _progress.add(len(chunk))
                now = time.monotonic()
                if now - mark >= window:
                    if pos - mark_pos < SLOW_RATE * (now - mark):
                        return pos, _SLOW
                    mark, mark_pos = now, pos
    except OSError as exc:
        return pos, str(exc) or type(exc).__name__
    return pos, "" if pos == end + 1 else "the connection closed early"


#: Exit status when the disk cannot hold the file, so the caller can say so.
NO_SPACE = 3

def _check_space(part: str, size: int) -> None:
    """Fail now, with the numbers, when the disk cannot hold the file: the pieces go into
    a sparse file, so a full disk would otherwise show only partway through."""
    have = 0
    with contextlib.suppress(OSError):
        have = os.stat(part).st_blocks * 512   # what an earlier attempt already wrote
    free = shutil.disk_usage(os.path.dirname(part) or ".").free
    if size - have > free:
        print(f"[fetch] not enough space for {os.path.basename(part)}: it needs "
              f"{(size - have) / 1e9:.1f} GB more and {free / 1e9:.1f} GB are free in "
              f"{os.path.dirname(part) or '.'}",
              file=sys.stderr, flush=True)
        sys.exit(NO_SPACE)


def main() -> None:
    global _progress
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    url, dest = sys.argv[1], sys.argv[2]
    _progress = _Progress(os.environ.get("FETCH_STATUS", ""), os.path.basename(dest))
    want = sys.argv[3].lower() if len(sys.argv) > 3 and sys.argv[3] else None
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    size = _size(url)

    if os.path.exists(dest) and os.path.getsize(dest) == size:
        if not want or _sha256(dest) == want:
            print(f"[fetch] {dest} already present", flush=True)
            return
        print(f"[fetch] {dest} has the wrong sha256, downloading again", flush=True)

    # The pieces land anywhere in the file. An object store (a Runpod global volume)
    # rewrites the whole object for each, so there the file is put together on the
    # scratch disk and copied over in one pass.
    scratch = os.environ.get("FETCH_SCRATCH_DIR", "")
    if scratch:
        os.makedirs(scratch, exist_ok=True)
        part = os.path.join(scratch, os.path.basename(dest) + ".part")
    else:
        part = dest + ".part"
    _check_space(part, size)
    print(f"[fetch] {url} -> {dest} ({size / 1e9:.1f} GB, {THREADS} connections)", flush=True)
    _progress.start(size)
    try:
        _download(url, part, size)
    except BaseException:
        if scratch:   # nothing resumes it, and it takes the LLM's size on the small disk
            with contextlib.suppress(OSError):
                os.remove(part)
        raise
    if want:
        got = _sha256(part)
        if got != want:
            os.remove(part)
            raise SystemExit(f"sha256 mismatch for {dest}: got {got}, want {want}")
    if scratch:
        print(f"[fetch] copying to {dest}", flush=True)
        staged = dest + ".part"
        try:
            shutil.copyfile(part, staged)
        except BaseException as exc:
            with contextlib.suppress(OSError):
                os.remove(staged)
            if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                print(f"[fetch] not enough space for {os.path.basename(dest)} in "
                      f"{os.path.dirname(dest)}", file=sys.stderr, flush=True)
                sys.exit(NO_SPACE)
            raise
        os.remove(part)
        part = staged
    os.replace(part, dest)
    print(f"[fetch] {dest} ready", flush=True)


if __name__ == "__main__":
    main()
