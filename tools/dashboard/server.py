#!/usr/bin/env python3
"""astro-dashboard: a local web dashboard for the astro archive.

    astro-dashboard [--port 8765] [--host 127.0.0.1] [--archive PATH] [--open]

Serves http://127.0.0.1:8765/ with what the archive holds: targets, hours per
site, nights, processed images (with side-by-side comparison) and backup state.
Everything is read live from the folders, so it is current right after
astro-ingest or astro-backup. The archive is only read, never written.

Previews of TIFF and FITS files are made on first view and kept in
~/.cache/astro-tools/dashboard/ (safe to delete at any time).

Listens on 127.0.0.1 only unless --host is given: there is no login.
"""
import argparse
import hashlib
import json
import mimetypes
import os
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import archive_index  # noqa: E402
import previews       # noqa: E402

STATIC = os.path.join(HERE, "static")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                     "astro-tools", "dashboard")
SCAN_TTL = 10.0          # seconds a scan is reused before the folders are read again
RENDER_SLOTS = threading.BoundedSemaphore(2)   # large TIFF/FITS reads: keep the disk from thrashing


class State:
    def __init__(self, archive, work, nas):
        self.archive, self.work, self.nas = archive, work, nas
        self.lock = threading.Lock()
        self.data, self.body, self.at = None, None, 0.0
        self.render_locks = {}

    def snapshot(self, force=False):
        with self.lock:
            if force or self.body is None or time.time() - self.at > SCAN_TTL:
                self.data = archive_index.scan(self.archive, self.work, self.nas)
                self.body = json.dumps(self.data, separators=(",", ":")).encode()
                self.at = time.time()
            return self.body

    def lock_for(self, key):
        with self.lock:
            return self.render_locks.setdefault(key, threading.Lock())


def safe_path(archive, rel):
    """Absolute path of rel inside the archive, or None if it escapes it or is not a regular file."""
    if not rel or "\x00" in rel:
        return None
    root = os.path.realpath(archive)
    full = os.path.realpath(os.path.join(root, rel))
    if os.path.commonpath([root, full]) != root or not os.path.isfile(full):
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    server_version = "astro-dashboard"
    state = None

    def log_message(self, fmt, *args):
        if os.environ.get("ASTRO_DASHBOARD_VERBOSE"):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(url.query)
        path = url.path
        try:
            if path == "/" or path == "/index.html":
                return self.static("index.html")
            if path.startswith("/static/"):
                return self.static(path[len("/static/"):])
            if path == "/api/archive":
                body = self.state.snapshot(force="refresh" in q)
                return self.send(200, body, "application/json", {"Cache-Control": "no-store"})
            if path == "/api/image":
                return self.image(q.get("path", [""])[0], q.get("w", ["640"])[0])
            if path == "/api/file":
                return self.file(q.get("path", [""])[0])
            return self.send(404, b"not found")
        except BrokenPipeError:
            pass
        except Exception as ex:  # keep the server up; report the error to the page
            self.send(500, ("error: %s" % ex).encode())

    def static(self, rel):
        full = os.path.realpath(os.path.join(STATIC, rel))
        if os.path.commonpath([STATIC, full]) != STATIC or not os.path.isfile(full):
            return self.send(404, b"not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            self.send(200, fh.read(), ctype, {"Cache-Control": "no-cache"})

    def file(self, rel):
        """The original file, for the browser-viewable kinds only (JPG/PNG, README, notes)."""
        full = safe_path(self.state.archive, rel)
        ext = os.path.splitext(rel)[1].lower()
        types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                 ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
                 ".log": "text/plain; charset=utf-8"}
        if not full or ext not in types:
            return self.send(404, b"not found")
        with open(full, "rb") as fh:
            self.send(200, fh.read(), types[ext], {"Cache-Control": "private, max-age=3600"})

    def image(self, rel, w):
        full = safe_path(self.state.archive, rel)
        if not full or not previews.can_render(full):
            return self.send(404, b"not found")
        try:
            width = max(64, min(4096, int(w)))
        except ValueError:
            width = 640
        st = os.stat(full)
        key = hashlib.sha1(("%s|%d|%d|%d|%d" % (full, st.st_size, int(st.st_mtime), width,
                                                previews.VERSION)).encode()).hexdigest()
        cpath = os.path.join(CACHE, key[:2], key + ".jpg")
        if not os.path.isfile(cpath):
            with self.state.lock_for(key):
                if not os.path.isfile(cpath):
                    with RENDER_SLOTS:
                        data = previews.render(full, width)
                    os.makedirs(os.path.dirname(cpath), exist_ok=True)
                    tmp = cpath + ".tmp%d" % threading.get_ident()
                    with open(tmp, "wb") as fh:
                        fh.write(data)
                    os.replace(tmp, cpath)
        with open(cpath, "rb") as fh:
            self.send(200, fh.read(), "image/jpeg", {"Cache-Control": "private, max-age=86400"})


def read_config():
    """ASTRO_* settings: the environment wins, then ~/.config/astro-tools/config."""
    conf = {}
    path = os.path.expanduser("~/.config/astro-tools/config")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        for line in lines:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("ASTRO_ARCHIVE", "ASTRO_WORK", "ASTRO_NAS"):
        if os.environ.get(k):
            conf[k] = os.environ[k]
    return conf


def main(argv=None):
    conf = read_config()
    ap = argparse.ArgumentParser(description="Local web dashboard for the astro archive.")
    ap.add_argument("--archive", default=conf.get("ASTRO_ARCHIVE"), help="archive folder (default $ASTRO_ARCHIVE)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on (default 127.0.0.1; anything else exposes the archive without a login)")
    ap.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    a = ap.parse_args(argv)
    if not a.archive or not os.path.isdir(os.path.join(a.archive, "Targets")):
        sys.exit("Archive not found at %s (no Targets/ folder). Set ASTRO_ARCHIVE or use --archive." % a.archive)
    Handler.state = State(a.archive, conf.get("ASTRO_WORK"), conf.get("ASTRO_NAS"))
    Handler.state.snapshot()
    httpd = ThreadingHTTPServer((a.host, a.port), Handler)
    httpd.daemon_threads = True
    url = "http://%s:%d/" % ("127.0.0.1" if a.host in ("0.0.0.0", "") else a.host, a.port)
    print("astro-dashboard: %s  (archive %s; Ctrl-C to stop)" % (url, a.archive), flush=True)
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        print("  warning: listening on %s - anyone who can reach this machine can browse the archive" % a.host)
    if a.open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
