#!/usr/bin/env python3
"""astro-dashboard: a local web dashboard for the astro archive.

    astro-dashboard [--port 8765] [--host 127.0.0.1] [--archive PATH] [--open] [--read-only]
                    [--allow-host NAME] [--tailscale-user LOGIN]

Serves http://127.0.0.1:8765/ with what the archive holds: targets, hours per
site, nights, processed images (with side-by-side comparison) and backup state.
Everything is read live from the folders, so it is current right after
astro-ingest or astro-backup. The dashboard itself never writes to the archive.

It can also run astro-ingest, astro-backup, astro-stack and astro-nightly
(one at a time, with a live log), unless --read-only is given. Those requests
need a token that only the dashboard's own page has, and the server answers
only to the address it listens on, so other web pages cannot start them.

Previews of TIFF and FITS files are made on first view and kept in
~/.cache/astro-tools/dashboard/ (safe to delete at any time), as are the
Sky page's weather forecasts and satellite tiles (see weather.py for the
sources; only site coordinates rounded to about 10 km are sent out) and the
Explore page's pictures and their places on the sky. Job logs are
kept in ~/.local/state/astro-tools/dashboard/jobs/.

Listens on 127.0.0.1 only unless --host is given: there is no login. On any
other address the commands are switched off unless --allow-remote-actions.
"""
import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import archive_index  # noqa: E402
import explore        # noqa: E402
import jobs           # noqa: E402
import sky            # noqa: E402
import placing        # noqa: E402
import previews       # noqa: E402
import stacking       # noqa: E402
import weather        # noqa: E402

STATIC = os.path.join(HERE, "static")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                     "astro-tools", "dashboard")
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
                         "astro-tools", "dashboard", "jobs")
CONFIG = os.path.expanduser("~/.config/astro-tools/config")
SETTINGS = os.path.expanduser("~/.config/astro-tools/dashboard.json")   # the dashboard's own settings
SCAN_TTL = 10.0          # seconds a scan is reused before the folders are read again
COPY_SCAN_TTL = 300.0    # --backup-copy: a network share that only changes after a backup
RENDER_SLOTS = threading.BoundedSemaphore(2)   # large TIFF/FITS reads: keep the disk from thrashing
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class State:
    def __init__(self, archive, work, nas):
        self.archive, self.work, self.nas = archive, work, nas
        self.lock = threading.Lock()
        self.data, self.body, self.at = None, None, 0.0
        self.render_locks = {}
        self.jobs = None
        self.actions = False
        self.token = secrets.token_urlsafe(32)
        self.hosts = set()
        self.ts_users = set()
        self.backup_copy = False      # serving the backup copy: read-only, no backup/pipeline status
        self.scan_ttl = SCAN_TTL
        self.refreshing = False
        self.settings_path = SETTINGS
        self.settings = {}
        self.weather = weather.Weather(os.path.join(CACHE, "weather"))
        self.frames = explore.Frames()
        self.table = stacking.Table(archive)

    def load_settings(self):
        try:
            with open(self.settings_path, encoding="utf-8") as fh:
                self.settings = json.load(fh)
        except (OSError, ValueError):
            self.settings = {}

    def save_settings(self):
        os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
        tmp = self.settings_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.settings, fh, indent=2)
        os.replace(tmp, self.settings_path)

    def set_retired(self, dest, retired):
        """Retire (or bring back) a backup destination. The primary (ASTRO_NAS) cannot be retired."""
        if retired and dest == self.nas:
            raise jobs.JobError("%s is the primary backup (ASTRO_NAS) and cannot be retired." % dest)
        known = {d["dest"] for d in self.current()["backups"]["destinations"]}
        if dest not in known:
            raise jobs.JobError("Unknown backup destination.")
        with self.lock:
            cur = [d for d in self.settings.get("retired_destinations", []) if d != dest]
            if retired:
                cur.append(dest)
            self.settings["retired_destinations"] = cur
            self.save_settings()
            self.at = 0.0

    def _scan(self):
        active = self.jobs.backup_active() if self.jobs and not self.backup_copy else False
        data = archive_index.scan(self.archive, self.work, self.nas, active,
                                  tuple(self.settings.get("retired_destinations", [])))
        return data, json.dumps(data, separators=(",", ":")).encode()

    def snapshot(self, force=False):
        """The archive as JSON. With --backup-copy a stale scan is served while a new one runs in the background
        (reading a network share takes seconds); otherwise the folders are read again when the scan is stale."""
        with self.lock:
            stale = self.body is None or time.time() - self.at > self.scan_ttl
            if force or self.body is None or (stale and not self.backup_copy):
                self.data, self.body = self._scan()
                self.at = time.time()
            elif stale and not self.refreshing:
                self.refreshing = True
                threading.Thread(target=self._refresh, daemon=True).start()
            return self.body

    def _refresh(self):
        try:
            data, body = self._scan()
            with self.lock:
                self.data, self.body, self.at = data, body, time.time()
        finally:
            self.refreshing = False

    def current(self):
        self.snapshot()
        return self.data

    def sky(self, q):
        """Night planning for every site with coordinates: the next nights, a plan, and one night's altitude curves.

        Query: date, days, plan=id,id,... (priority order), types=id:lp,id:broadband, lp (moonlight factor),
        threshold (0..1), sqm.<tag> (site darkness; 'home' for the untagged site)."""
        import datetime
        one = lambda k, d="": (q.get(k) or [d])[0]
        num = lambda k, d, lo, hi: min(hi, max(lo, float(one(k)))) if one(k) else d
        date, days = one("date"), one("days", "30")
        data = self.current()
        key = tuple(t["id"] for t in data["targets"])
        if getattr(self, "_coords_key", None) != key:
            self._coords = sky.target_coords(self.archive, data["targets"])
            self._coords_key = key
        sites = [s for s in data["sites"] if s.get("lat") is not None]
        today = datetime.datetime.now().date()
        try:
            sel = datetime.date.fromisoformat(date) if date else None
        except ValueError:
            sel = None
        n = max(1, min(90, int(days) if str(days).isdigit() else 30))
        try:
            lp = num("lp", sky.LP_MOON, 0.0, 1.0)
            threshold = num("threshold", sky.SWITCH, 0.0, 1.0)
        except ValueError:
            lp, threshold = sky.LP_MOON, sky.SWITCH
        known = {t["id"] for t in self._coords}
        inferred = self.target_types(data)
        types = dict(inferred)
        for pair in one("types").split(","):
            k, _, v = pair.partition(":")
            if k in known and v in ("lp", "broadband"):
                types[k] = v
        plan = [i for i in one("plan").split(",") if i in known]
        out = {"targets": [dict(t, type=types.get(t["id"], "broadband"), inferred=inferred.get(t["id"], "broadband"))
                           for t in self._coords], "sites": [], "phases": [],
               "good_alt": sky.GOOD_ALT, "dark_sun": sky.DARK_SUN,
               "planner": {"plan": plan, "lp": lp, "threshold": threshold, "default_sqm": sky.DEFAULT_SQM}}
        for s in sites:
            local_today = datetime.datetime.now(sky.ZoneInfo(s["tz"]))
            start = (local_today - datetime.timedelta(hours=12)).date()     # before noon: still last night
            try:
                sqm = num("sqm." + (s["tag"] or "home"), None, 15.0, 22.5)
            except ValueError:
                sqm = None
            sqm = sqm or s.get("sqm") or sky.DEFAULT_SQM
            nights = [sky.night(s, start + datetime.timedelta(days=i), self._coords, sqm=sqm, lp_moon=lp,
                                plan_ids=plan, types=types, threshold=threshold) for i in range(n)]
            pick = sel or start
            out["sites"].append({"tag": s["tag"], "name": s["name"], "tz": s["tz"], "lat": s["lat"], "lon": s["lon"],
                                 "sqm": sqm, "sqm_file": s.get("sqm"),
                                 "tonight": start.isoformat(), "nights": nights,
                                 "curves": sky.curves(s, pick, self._coords), "curves_date": pick.isoformat()})
        start_utc = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
        out["phases"] = [{"time": t.isoformat(), "name": nm} for t, nm in sky.principal_phases(start_utc, n + 2)]
        return out

    def weather_all(self):
        """Forecast, satellite frames, radar and Clear Sky Chart for every site with coordinates."""
        from concurrent.futures import ThreadPoolExecutor
        sites = [s for s in self.current()["sites"] if s.get("lat") is not None]
        with ThreadPoolExecutor(max_workers=4) as ex:
            got = list(ex.map(self.weather.site, sites))
        return {"sites": {w["tag"]: w for w in got}, "tile_url": "/api/wxtile"}

    @staticmethod
    def target_types(data):
        """'lp' for targets shot mostly through the LP filter, else 'broadband' (from the sessions' filters)."""
        out = {}
        for t in data["targets"]:
            lp = sum(s["seconds"] for s in t["sessions"] if s["filter"].upper() == "LP")
            total = sum(s["seconds"] for s in t["sessions"])
            out[t["id"]] = "lp" if total and lp / total >= 0.5 else "broadband"
        return out

    def invalidate(self, *_):
        with self.lock:
            self.at = 0.0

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
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code, obj):
        self.send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json",
                  {"Cache-Control": "no-store"})

    def host_ok(self):
        """Answer only to the address we listen on (stops DNS-rebinding pages from reading or acting)."""
        return (self.headers.get("Host") or "").lower() in self.state.hosts

    def user_ok(self):
        """With --tailscale-user: only those tailnet logins (Tailscale Serve sets Tailscale-User-Login)."""
        allowed = self.state.ts_users
        return not allowed or (self.headers.get("Tailscale-User-Login") or "").lower() in allowed

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.host_ok():
            return self.send(421, b"wrong host")
        if not self.user_ok():
            return self.send(403, b"not for this tailnet login")
        url = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(url.query)
        path = url.path
        try:
            if path == "/" or path == "/index.html":
                return self.index()
            if path.startswith("/static/"):
                return self.static(path[len("/static/"):])
            if path == "/api/archive":
                body = self.state.snapshot(force="refresh" in q)
                return self.send(200, body, "application/json", {"Cache-Control": "no-store"})
            if path == "/api/image":
                return self.image(q.get("path", [""])[0], q.get("w", ["640"])[0])
            if path == "/api/file":
                return self.file(q.get("path", [""])[0])
            if path == "/api/jobs":
                lst = self.state.jobs.list()
                for j in lst:
                    if j["status"] == "running":
                        j["estimate"] = self.state.jobs.estimate(j, self.state.current()["backups"]["runs"])
                return self.send_json(200, {"enabled": self.state.actions, "jobs": lst})
            if path == "/api/sky":
                return self.send_json(200, self.state.sky(q))
            if path == "/api/weather":
                return self.send_json(200, self.state.weather_all())
            if path == "/api/explore":
                return self.send_json(200, explore.describe(self.state.archive, self.state.current(), self.state.frames))
            if path in ("/api/explore/place", "/api/explore/picture"):
                one = lambda k: q.get(k, [""])[0]
                return self.explore(one("target"), one("path"), one("w") if path.endswith("picture") else None)
            if path in ("/api/stack", "/api/stack/check"):
                return self.stack(path.endswith("check"), q)
            if path == "/api/wxtile":
                return self.wxtile(q)
            if path == "/api/jobs/options":
                opts = self.state.jobs.options(self.state.current())
                opts["enabled"] = self.state.actions
                return self.send_json(200, opts)
            m = re.match(r"^/api/jobs/([\w-]+)(/log|/log\.txt)?$", path)
            if m:
                jid, sub = m.groups()
                if sub == "/log":
                    return self.send_json(200, self.state.jobs.log_chunk(jid, q.get("offset", ["0"])[0]))
                if sub == "/log.txt":
                    p = self.state.jobs._log_path(jid)
                    if not self.state.jobs.get(jid) or not os.path.isfile(p):
                        return self.send(404, b"not found")
                    with open(p, "rb") as fh:
                        return self.send(200, fh.read(), "text/plain; charset=utf-8", {"Cache-Control": "no-store"})
                job = self.state.jobs.get(jid)
                return self.send_json(200, job) if job else self.send(404, b"not found")
            return self.send(404, b"not found")
        except jobs.JobError as ex:
            self.send_json(ex.status, {"error": str(ex)})
        except BrokenPipeError:
            pass
        except Exception as ex:  # keep the server up; report the error to the page
            self.send(500, ("error: %s" % ex).encode())

    def do_POST(self):
        """Start or cancel a job. Needs: our Host, our Origin (if sent), JSON, and the page's token."""
        if not self.host_ok():
            return self.send(421, b"wrong host")
        if not self.user_ok():
            return self.send(403, b"not for this tailnet login")
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).netloc.lower() not in self.state.hosts:
            return self.send_json(403, {"error": "request from another site"})
        if not hmac.compare_digest(self.headers.get("X-Astro-Token", ""), self.state.token):
            return self.send_json(403, {"error": "missing or stale token: reload the page"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send_json(415, {"error": "JSON only"})
        if not self.state.actions:
            return self.send_json(403, {"error": "commands are switched off (--read-only)"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/jobs":
                job = self.state.jobs.start(str(body.get("kind", "")), body.get("params") or {}, self.state.current())
                return self.send_json(201, job)
            m = re.match(r"^/api/jobs/([\w-]+)/cancel$", path)
            if m:
                return self.send_json(200, self.state.jobs.cancel(m.group(1)))
            if path == "/api/selections":
                return self.send_json(200, stacking.save(self.state.archive, body.get("name"), body.get("criteria")))
            if path == "/api/selections/delete":
                stacking.delete(self.state.archive, body.get("id"))
                return self.send_json(200, {})
            if path == "/api/settings/retired":
                self.state.set_retired(str(body.get("dest", "")), bool(body.get("retired")))
                return self.send_json(200, {"retired_destinations": self.state.settings["retired_destinations"]})
            return self.send(404, b"not found")
        except jobs.JobError as ex:
            self.send_json(ex.status, {"error": str(ex)})
        except (ValueError, AttributeError):
            self.send_json(400, {"error": "bad request"})
        except Exception as ex:
            self.send_json(500, {"error": str(ex)})

    def index(self):
        """The page, with the command token only when commands are on (a read-only page never gets it)."""
        with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as fh:
            html = fh.read().replace('content="__ASTRO_TOKEN__"', 'content="%s"' % (self.state.token if self.state.actions else ""))
        mode = "full" if self.state.actions else "copy" if self.state.backup_copy else "read-only"
        html = html.replace('content="__ASTRO_MODE__"', 'content="%s"' % mode)
        self.send(200, html.encode(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})

    def static(self, rel):
        full = os.path.realpath(os.path.join(STATIC, rel))
        if os.path.commonpath([STATIC, full]) != STATIC or not os.path.isfile(full):
            return self.send(404, b"not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            self.send(200, fh.read(), ctype, {"Cache-Control": "max-age=604800" if rel.startswith("explore/") else "no-cache"})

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

    def wxtile(self, q):
        one = lambda k: (q.get(k) or [""])[0]
        try:
            z, y, x = int(one("z")), int(one("y")), int(one("x"))
        except ValueError:
            return self.send(400, b"bad tile")
        try:
            data = self.state.weather.tile(one("layer"), one("time") or None, z, y, x)
        except Exception as e:                                 # GIBS unreachable or no such frame
            missing = getattr(e, "code", None) == 404
            return self.send(404 if missing else 502, ("satellite tile: %s" % e).encode())
        if data is None:
            return self.send(400, b"bad tile")
        return self.send(200, data, "image/png", {"Cache-Control": "private, max-age=86400, immutable"})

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
        body = self.cached(key, ".jpg", lambda: previews.render(full, width))
        self.send(200, body, "image/jpeg", {"Cache-Control": "private, max-age=86400"})

    def cached(self, key, ext, make):
        """The bytes kept in the cache under this key, made first (once, whoever asks) if they aren't there."""
        cpath = os.path.join(CACHE, key[:2], key + ext)
        if not os.path.isfile(cpath):
            with self.state.lock_for(key):
                if not os.path.isfile(cpath):
                    with RENDER_SLOTS:
                        data = make()
                    os.makedirs(os.path.dirname(cpath), exist_ok=True)
                    tmp = cpath + ".tmp%d" % threading.get_ident()
                    with open(tmp, "wb") as fh:
                        fh.write(data)
                    os.replace(tmp, cpath)
        with open(cpath, "rb") as fh:
            return fh.read()

    def stack(self, check, q):
        """The frames of a target for the Stack page, or the count and command for criteria (as JSON in c)."""
        state, one = self.state, lambda k: q.get(k, [""])[0]
        reading = state.table.refresh(state.actions)
        db = None
        try:
            try:
                db = state.table.open()
            except jobs.JobError:
                if reading:                                # the first time: every header is read
                    return self.send_json(200, {"reading": True, "frames": []})
                raise
            if check:
                return self.send_json(200, stacking.check(db, json.loads(one("c") or "null"), one("name")))
            sites = {s["tag"]: s for s in state.current()["sites"]}
            return self.send_json(200, {"reading": reading, "frames": stacking.frames(db, one("target"), sites),
                                        "selections": stacking.load(state.archive)})
        except ValueError:
            return self.send_json(400, {"error": "bad request"})
        except sqlite3.OperationalError as ex:             # being written to, or a condition it can't use
            return self.send_json(503, {"error": "The table of frames is busy: %s" % ex})
        finally:
            if db:
                db.close()

    def explore(self, target, rel, width):
        """Where a target's picture is on the sky (width None), or the picture itself."""
        data = self.state.current()
        t = next((t for t in data["targets"] if t["id"] == target), None)
        full = safe_path(self.state.archive, rel)
        if not t or not full or not any(rel in v["paths"] for v in explore.versions(t)):
            return self.send(404, b"not found")
        refs = [] if placing.is_fits(full) else \
            [f for f in (safe_path(self.state.archive, r) for r in explore.references(self.state.archive, data, t, rel)) if f]
        stamp = lambda f: "%s|%d|%d" % (f, os.stat(f).st_size, int(os.stat(f).st_mtime))
        key = lambda *more: hashlib.sha1("|".join(["explore", str(placing.VERSION), stamp(full)] + list(more)).encode()).hexdigest()
        place = json.loads(self.cached(key(*map(stamp, refs)), ".json", lambda: json.dumps(placing.try_place(full, refs)).encode()))
        if width is None:
            return self.send_json(200, place)
        if "corners" not in place:
            return self.send(404, place["error"].encode())
        try:
            size = 360 if int(width) <= 360 else 1500
        except ValueError:
            size = 360
        body = self.cached(key(str(size)), ".webp", lambda: placing.render(full, size, place.get("box")))
        self.send(200, body, "image/webp", {"Cache-Control": "private, max-age=86400"})


def read_config():
    """ASTRO_* settings: the environment wins, then ~/.config/astro-tools/config."""
    conf = {}
    if os.path.isfile(CONFIG):
        with open(CONFIG, encoding="utf-8") as fh:
            lines = fh.readlines()
        for line in lines:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("ASTRO_ARCHIVE", "ASTRO_WORK", "ASTRO_NAS", "ASTRO_FETCH"):
        if os.environ.get(k):
            conf[k] = os.environ[k]
    return conf


def make_state(archive, work, nas, host, port, actions, fetch_sources=(), allow_hosts=(), ts_users=()):
    st = State(archive, work, nas)
    st.actions = actions
    names = set(LOOPBACK) | {host}
    st.hosts = {("[%s]:%d" if ":" in h else "%s:%d") % (h, port) for h in names}
    for h in allow_hosts:                          # names a proxy forwards for (e.g. tailscale serve, HTTPS on 443)
        h = h.strip().rstrip(".").lower()
        if h:
            st.hosts |= {h, h + ":443"}
    st.ts_users = {u.strip().lower() for u in ts_users if u.strip()}
    st.jobs = jobs.JobManager(REPO, archive, CONFIG, STATE_DIR, nas=nas, on_finish=st.invalidate,
                              fetch_sources=fetch_sources)
    st.load_settings()
    return st


def main(argv=None):
    conf = read_config()
    ap = argparse.ArgumentParser(description="Local web dashboard for the astro archive.")
    ap.add_argument("--archive", default=conf.get("ASTRO_ARCHIVE"), help="archive folder (default $ASTRO_ARCHIVE)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on (default 127.0.0.1; anything else exposes the archive without a login)")
    ap.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    ap.add_argument("--read-only", action="store_true", help="switch off running the astro-tools commands")
    ap.add_argument("--allow-remote-actions", action="store_true",
                    help="allow running commands when listening on a non-loopback --host or with --allow-host")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="also answer to this host name, for a reverse proxy in front (e.g. the machine's tailnet name "
                         "with tailscale serve); switches commands off unless --allow-remote-actions")
    ap.add_argument("--backup-copy", action="store_true",
                    help="the archive is a backup copy (e.g. the NAS's, mounted read-only): read-only, without "
                         "backup and pipeline status, re-read every %d minutes in the background" % (COPY_SCAN_TTL // 60))
    ap.add_argument("--tailscale-user", action="append", default=[], metavar="LOGIN",
                    help="only answer requests that Tailscale Serve marks as from this tailnet login (repeatable)")
    a = ap.parse_args(argv)
    if not a.archive or not os.path.isdir(os.path.join(a.archive, "Targets")):
        sys.exit("Archive not found at %s (no Targets/ folder). Set ASTRO_ARCHIVE or use --archive." % a.archive)
    local = a.host in LOOPBACK and not a.allow_host
    actions = not a.read_only and not a.backup_copy and (local or a.allow_remote_actions)
    Handler.state = make_state(a.archive, conf.get("ASTRO_WORK"), conf.get("ASTRO_NAS"), a.host, a.port, actions,
                               (conf.get("ASTRO_FETCH") or "").split(), a.allow_host, a.tailscale_user)
    if a.backup_copy:
        Handler.state.backup_copy = True
        Handler.state.scan_ttl = COPY_SCAN_TTL
    Handler.state.snapshot()
    httpd = ThreadingHTTPServer((a.host, a.port), Handler)
    httpd.daemon_threads = True
    url = "http://%s:%d/" % ("127.0.0.1" if a.host in ("0.0.0.0", "") else a.host, a.port)
    print("astro-dashboard: %s  (archive %s; commands %s; Ctrl-C to stop)"
          % (url, a.archive, "on" if actions else "off"), flush=True)
    if a.allow_host:
        print("  also answering to %s%s" % (", ".join(a.allow_host),
              "; only for %s" % ", ".join(a.tailscale_user) if a.tailscale_user else ""), flush=True)
    if a.host not in LOOPBACK:
        print("  warning: listening on %s - anyone who can reach this machine can browse the archive" % a.host,
              flush=True)
    if a.open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
