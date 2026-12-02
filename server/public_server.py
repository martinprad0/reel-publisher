#!/usr/bin/env python3
"""The public place for upload copies and cover images: a public HTTPS URL on a small server (e.g. https://ig.example.com).

Instagram takes a video or a cover only from a URL it fetches itself. The uploader copies a file
here under a random name (scp), gives Meta https://ig.example.com/<name>, and deletes it once
the container is processed, so each file is public for a few minutes only.

    GET/HEAD /<name>     the file, with Range requests; anything else is 404
    no listing, no folders, no hidden names; nothing is ever written

It listens on 127.0.0.1 only; the Cloudflare tunnel is its only way in. Standard library only.

    public_server.py --root ~/ig_public --port 8091
"""

import argparse
import mimetypes
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

NAME = re.compile(r"^/([A-Za-z0-9_-]{16,64}\.(?:mp4|jpg))$")
CHUNK = 1 << 20


class Handler(BaseHTTPRequestHandler):
    root = None
    server_version = "ig-public"
    sys_version = ""

    def log_request(self, code="-", size="-"):
        if str(code) not in ("200", "206"):       # a sent file is logged when it ends, with its bytes
            super().log_request(code, size)

    def do_HEAD(self):
        self.send(body=False)

    def do_GET(self):
        self.send(body=True)

    def send(self, body):
        m = NAME.match(self.path.split("?", 1)[0])
        path = self.root / m.group(1) if m else None
        if not path or not path.is_file() or path.is_symlink():
            self.send_error(404)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        r = re.match(r"^bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if r and (r.group(1) or r.group(2)):
            if r.group(1):
                start = int(r.group(1))
                end = min(int(r.group(2)), size - 1) if r.group(2) else size - 1
            else:                                 # bytes=-N: the last N bytes
                start = max(0, size - int(r.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not body:
            self.log_message('"%s" HEAD', self.requestline)
            return
        t0, want, left, how = time.monotonic(), end - start + 1, end - start + 1, "done"
        with open(path, "rb") as f:
            f.seek(start)
            try:
                while left > 0:
                    data = f.read(min(CHUNK, left))
                    if not data:
                        break
                    self.wfile.write(data)
                    left -= len(data)
            except (BrokenPipeError, ConnectionResetError):
                how = "CUT OFF"
        dt = time.monotonic() - t0
        self.log_message('"%s" %s: %d of %d bytes in %.1f s (%.1f MB/s) %s', self.requestline,
                         self.headers.get("User-Agent", "-"), want - left, want, dt,
                         (want - left) / 1e6 / max(dt, 1e-3), how)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path.home() / "ig_public")
    ap.add_argument("--port", type=int, default=8091)
    a = ap.parse_args()
    Handler.root = a.root.resolve()
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
