#!/usr/bin/env python3
"""Download one file with parallel HTTP ranges, then check its size and sha256.

usage: easel-fetch-model <url> <dest> [sha256]

A single stream onto a Runpod volume (a network filesystem) writes at a few MB/s;
parallel ranges written in place reach ~180 MB/s. A file already at <dest> with the
right size (and hash, when given) is kept. Set HF_TOKEN for a gated repository.
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import urllib.request

THREADS = int(os.environ.get("FETCH_THREADS", "12"))
CHUNK = 8 << 20


def _request(url: str, method: str = "GET", headers: dict | None = None):
    headers = dict(headers or {})
    token = os.environ.get("HF_TOKEN", "").strip()
    if token and "huggingface.co" in url:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers=headers),
                                  timeout=60)


def _size(url: str) -> int:
    with _request(url, "HEAD") as r:
        return int(r.headers["Content-Length"])


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def _download(url: str, part: str, size: int) -> None:
    with open(part, "wb") as f:
        f.truncate(size)
    step = (size + THREADS - 1) // THREADS
    errors: list[str] = []

    def work(i: int) -> None:
        start = i * step
        end = min(size, start + step) - 1
        if start > end:
            return
        for attempt in range(3):
            pos = start
            try:
                with _request(url, headers={"Range": f"bytes={start}-{end}"}) as r, \
                        open(part, "r+b") as f:
                    f.seek(start)
                    while chunk := r.read(CHUNK):
                        f.write(chunk)
                        pos += len(chunk)
                if pos == end + 1:
                    return
            except OSError as exc:
                if attempt == 2:
                    errors.append(f"range {i}: {exc}")
        else:
            errors.append(f"range {i}: incomplete")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        raise SystemExit("download failed: " + "; ".join(errors))


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    url, dest = sys.argv[1], sys.argv[2]
    want = sys.argv[3].lower() if len(sys.argv) > 3 and sys.argv[3] else None
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    size = _size(url)

    if os.path.exists(dest) and os.path.getsize(dest) == size:
        if not want or _sha256(dest) == want:
            print(f"[fetch] {dest} already present", flush=True)
            return
        print(f"[fetch] {dest} has the wrong sha256, downloading again", flush=True)

    part = dest + ".part"
    print(f"[fetch] {url} -> {dest} ({size / 1e9:.1f} GB, {THREADS} ranges)", flush=True)
    _download(url, part, size)
    if want:
        got = _sha256(part)
        if got != want:
            os.remove(part)
            raise SystemExit(f"sha256 mismatch for {dest}: got {got}, want {want}")
    os.replace(part, dest)
    print(f"[fetch] {dest} ready", flush=True)


if __name__ == "__main__":
    main()
