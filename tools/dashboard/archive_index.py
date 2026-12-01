"""Read the archive folders and describe them for the dashboard.

The folders are the source of truth: nothing here is stored anywhere else, and
nothing in the archive is written. A full scan of ~125k files takes well under
a second once the directory entries are cached, so the dashboard simply rescans.

What is read:
  Targets/<target>/raw/<night>_<scope>[-<SITE>][_mosaic][_<filter>]/   light frames
  Targets/<target>/seestar-stacks/Stacked_<n>_...                     on-device stacks
  Targets/<target>/processing/<date>_<desc>/  (README.txt from astro-stack)
  Targets/<target>/final/<date>_<desc>/
  _tools/sites.tsv, _tools/site-names.tsv (optional), _tools/logs/backup-*.log,
  _tools/verified/*, _tools/stack-queue.tsv, incoming/
"""
import datetime
import os
import re
import shutil
import time

LIGHT = re.compile(r"^Light_(?P<mosaic>mosaic_)?(?P<obj>.+?)_(?P<exp>[\d.]+)s_(?P<filt>[A-Za-z0-9]+)_"
                   r"(?P<d>\d{8})-(?P<t>\d{6})\.(?:fit|fits)$")
STACK = re.compile(r"^Stacked_(?P<n>\d+)_(?P<mosaic>mosaic_)?(?P<obj>.+?)_(?P<exp>[\d.]+)s_(?P<filt>[A-Za-z0-9]+)_"
                   r"(?P<d>\d{8})-(?P<t>\d{6})\.(?P<ext>fit|fits|jpg)$")
SESSION_DIR = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})_(?P<rest>.+)$")
DATED_DIR = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})(?:_(?P<desc>.+))?$")
README_FRAMES = re.compile(r"^frames:\s*(?P<sel>\d+)\s+selected(?:,\s*(?P<stk>\d+)\s+stacked)?")
README_NIGHT = re.compile(r"^\s+(?P<session>\d{4}-\d{2}-\d{2}_\S+)\s+(?P<frames>\d+)")
LOG_HEAD = re.compile(r"^=== (?P<when>\w{3} \w{3} +\d+ \d+:\d+:\d+ [AP]M \w+ \d{4}) backup (?P<src>\S+) -> "
                      r"(?P<dest>.+?)(?: \((?P<mode>[^)]*)\))?$")
LOG_VERIFIED = re.compile(r"^Verified: all (?P<n>\d+) file")
LOG_ARCHIVE = re.compile(r"^Archive: ~(?P<gib>\d+) GiB")
# A check of the whole backup: "verifying all N files ..." (and, in early logs, "verifying N files (the NAS ...")
LOG_VERIFY_ALL = re.compile(r"^=== (?P<hms>\d\d:\d\d:\d\d) verifying (?:all \d+ files|\d+ files \(the NAS)")
LOG_COMPLETE = re.compile(r"^=== (?P<when>.+) BACKUP COMPLETE\s*$")

WEB_IMAGES = {".jpg", ".jpeg", ".png"}
PIL_IMAGES = WEB_IMAGES | {".tif", ".tiff"}
FITS = {".fit", ".fits"}
VIDEOS = {".mp4", ".avi", ".ser", ".mov"}
HOME_NAMES = ("-", "home")


def night(d8, t6):
    """Evening date of a frame timestamp: frames before noon belong to the previous date (as astro-ingest)."""
    dt = datetime.datetime.strptime(d8 + t6, "%Y%m%d%H%M%S")
    if dt.hour < 12:
        dt -= datetime.timedelta(days=1)
    return dt.strftime("%Y-%m-%d")


def pretty_id(folder):
    """'NGC7000_North-America-Nebula' -> ('NGC 7000', 'North America Nebula')."""
    cat, _, common = folder.partition("_")
    m = re.match(r"^([A-Za-z]+)(\d.*)$", cat)
    label = "%s %s" % (m.group(1), m.group(2)) if m else cat
    return label, common.replace("-", " ")


def parse_session_dir(name):
    """'2026-11-22_S30-TX_LP' -> night, scope, site tag, mosaic, filter."""
    m = SESSION_DIR.match(name)
    if not m:
        return None
    toks = m.group("rest").split("_")
    scope, _, site = toks[0].partition("-")
    rest = toks[1:]
    mosaic = "mosaic" in rest
    rest = [t for t in rest if t != "mosaic"]
    return {"night": m.group("date"), "scope": scope, "site": site.upper(), "mosaic": mosaic,
            "filter": rest[-1] if rest else ""}


def load_sites(archive):
    """{tag: {lat, lon, name}} from _tools/sites.tsv (+ optional _tools/site-names.tsv). '' is home."""
    sites = {}
    path = os.path.join(archive, "_tools", "sites.tsv")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        for line in lines:
            f = line.split()
            if len(f) < 3 or line.lstrip().startswith("#"):
                continue
            tag = "" if f[0] in HOME_NAMES else f[0].upper()
            try:
                sites[tag] = {"lat": float(f[1]), "lon": float(f[2])}
            except ValueError:
                continue
    names, zones, sqms, charts = {}, {}, {}, {}
    path = os.path.join(archive, "_tools", "site-names.tsv")   # tag<TAB>name[<TAB>time zone[<TAB>SQM[<TAB>CSC key]]]
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#") or "\t" not in line:
                continue
            f = line.rstrip("\n").split("\t")
            key = "" if f[0].strip() in HOME_NAMES else f[0].strip().upper()
            names[key] = f[1].strip()
            if len(f) > 2 and f[2].strip():
                zones[key] = f[2].strip()
            if len(f) > 3 and f[3].strip():
                try:
                    sqms[key] = float(f[3])
                except ValueError:
                    pass
            if len(f) > 4 and re.fullmatch(r"[A-Za-z0-9]{2,40}", f[4].strip()):
                charts[key] = f[4].strip()                       # cleardarksky.com chart key, e.g. StrfrntObsTX
    sites.setdefault("", {"lat": None, "lon": None})
    for tag, s in sites.items():
        s["tag"] = tag
        s["name"] = names.get(tag) or ("Home" if tag == "" else tag)
        s["tz"] = zones.get(tag) or local_zone()
        s["sqm"] = sqms.get(tag)                                    # natural sky brightness, mag/arcsec^2
        s["csc"] = charts.get(tag)
    return sites


def local_zone():
    """This computer's time zone name (e.g. America/Los_Angeles), the default for a site."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz and "/" in tz:
        return tz
    try:
        real = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in real:
            return real.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        with open("/etc/timezone") as fh:
            return fh.read().strip() or "UTC"
    except OSError:
        return "UTC"


def _files(path):
    """[(name, DirEntry)] for regular files directly in path."""
    out = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.is_file(follow_symlinks=False):
                    out.append((e.name, e))
    except OSError:
        pass
    return out


def _dirs(path):
    try:
        with os.scandir(path) as it:
            # skip hidden and NAS housekeeping folders (Synology @eaDir, #recycle, #snapshot)
            return sorted(e.name for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "@", "#")))
    except OSError:
        return []


def _ext(name):
    return os.path.splitext(name)[1].lower()


def scan_session(tdir, target, name, archive):
    info = parse_session_dir(name)
    if info is None:
        return None
    sdir = os.path.join(tdir, "raw", name)
    rel = os.path.relpath(sdir, archive)
    s = dict(info, id=name, path=rel, frames=0, seconds=0.0, exposures={}, bytes=0, files=0,
             previews=0, videos=0, first=None, last=None, newest_change=0.0, objects=[], preview=None)
    objects = set()
    stamps = []

    def account(e):
        st = e.stat(follow_symlinks=False)
        s["bytes"] += st.st_size
        s["files"] += 1
        s["newest_change"] = max(s["newest_change"], st.st_ctime, st.st_mtime)

    for fname, e in _files(sdir):
        account(e)
        m = LIGHT.match(fname)
        if m:
            exp = float(m.group("exp"))
            s["frames"] += 1
            s["seconds"] += exp
            key = ("%g" % exp)
            s["exposures"][key] = s["exposures"].get(key, 0) + 1
            stamps.append(m.group("d") + m.group("t"))
            objects.add(m.group("obj"))
        elif _ext(fname) in VIDEOS:
            s["videos"] += 1
        elif _ext(fname) in WEB_IMAGES and s["preview"] is None:
            s["preview"] = os.path.join(rel, fname)
    previews = []
    for sub in _dirs(sdir):
        for fname, e in _files(os.path.join(sdir, sub)):
            account(e)
            if sub == "previews" and _ext(fname) in WEB_IMAGES:
                s["previews"] += 1
                if fname.endswith("_thn.jpg"):
                    previews.append(fname)
    if previews:
        previews.sort()
        s["preview"] = os.path.join(rel, "previews", previews[len(previews) // 2])
    if stamps:
        stamps.sort()
        fmt = lambda x: "%s-%s-%sT%s:%s:%s" % (x[:4], x[4:6], x[6:8], x[8:10], x[10:12], x[12:14])
        s["first"], s["last"] = fmt(stamps[0]), fmt(stamps[-1])
    s["objects"] = sorted(objects)
    s["hours"] = round(s["seconds"] / 3600.0, 3)
    s["target"] = target
    return s


def parse_readme(path):
    """nights [(session, frames)], selected, stacked from an astro-stack README.txt."""
    out = {"nights": [], "selected": None, "stacked": None, "settings": None}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return out
    section = None
    for line in lines:
        m = README_FRAMES.match(line)
        if m:
            out["selected"] = int(m.group("sel"))
            out["stacked"] = int(m.group("stk")) if m.group("stk") else None
            continue
        if line.startswith("settings:"):
            out["settings"] = line.split(":", 1)[1].strip()
        if re.match(r"^\w+:\s*$", line):
            section = line.split(":")[0]
            continue
        if section == "nights":
            m = README_NIGHT.match(line)
            if m:
                out["nights"].append((m.group("session"), int(m.group("frames"))))
    return out


def _image_files(pdir, rel, deep=True):
    """Viewable images in a product folder: browser images, TIFFs, and stacked FITS (*_linear.fit)."""
    imgs = []
    newest = 0.0
    total = 0
    roots = [pdir] + ([os.path.join(pdir, d) for d in _dirs(pdir)] if deep else [])
    for root in roots:
        for fname, e in _files(root):
            st = e.stat(follow_symlinks=False)
            newest = max(newest, st.st_ctime, st.st_mtime)
            total += st.st_size
            ext = _ext(fname)
            kind = None
            if ext in WEB_IMAGES:
                kind = "web"
            elif ext in (".tif", ".tiff"):
                kind = "tiff"
            elif ext in FITS and fname.endswith("_linear" + ext):
                kind = "fits"
            if kind:
                name = os.path.relpath(os.path.join(root, fname), pdir)
                imgs.append({"name": name, "path": os.path.join(rel, name), "kind": kind,
                             "bytes": st.st_size, "mtime": st.st_mtime})
    return imgs, newest, total


def _rank_image(img):
    """Lower is a better representative image for a product."""
    n = img["name"].lower()
    kind_rank = {"web": 0, "tiff": 1, "fits": 2}[img["kind"]]
    junk = any(w in n for w in ("-sxt", "stars", "starless", "small", "thn", "mask", "copy"))
    final = "final" in n
    return (kind_rank, junk, not final, -img["bytes"] if img["kind"] == "web" else 0, n)


def scan_products(tdir, target, archive, sessions_by_id):
    products = []
    rel_t = os.path.relpath(tdir, archive)

    # On-device stacks: one product per Stacked_ file (fit + jpg pair)
    sdir = os.path.join(tdir, "seestar-stacks")
    stacks = {}
    for fname, e in _files(sdir):
        m = STACK.match(fname)
        if not m:
            continue
        key = fname.rsplit(".", 1)[0]
        st = e.stat(follow_symlinks=False)
        p = stacks.setdefault(key, {
            "kind": "seestar", "id": "seestar/" + key, "name": key, "frames": int(m.group("n")),
            "exposure": float(m.group("exp")), "filter": m.group("filt"), "mosaic": bool(m.group("mosaic")),
            "night": night(m.group("d"), m.group("t")), "images": [], "bytes": 0, "newest_change": 0.0})
        p["bytes"] += st.st_size
        p["newest_change"] = max(p["newest_change"], st.st_ctime, st.st_mtime)
        p["images"].append({"name": fname, "path": os.path.join(rel_t, "seestar-stacks", fname),
                            "kind": "web" if m.group("ext") == "jpg" else "fits-seestar",
                            "bytes": st.st_size, "mtime": st.st_mtime})
    for p in stacks.values():
        p["seconds"] = p["frames"] * p["exposure"]
        p["date"] = p["night"]
        match = [s for s in sessions_by_id.values()
                 if s["target"] == target and s["night"] == p["night"] and s["filter"] == p["filter"]]
        p["nights"] = [{"session": match[0]["id"], "frames": p["frames"], "target": target}] if match else []
        p["sites"] = sorted({match[0]["site"]}) if match else []
        p["images"].sort(key=lambda i: i["kind"] != "web")
        p["image"] = p["images"][0]["path"] if p["images"] and p["images"][0]["kind"] == "web" else None
        p["title"] = "Seestar stack, %d frames" % p["frames"]
        products.append(p)

    # astro-stack runs and other processing folders; finished images
    for kind, sub in (("processing", "processing"), ("final", "final")):
        base = os.path.join(tdir, sub)
        for name in _dirs(base):
            if name == "batch-masters":
                continue
            pdir = os.path.join(base, name)
            rel = os.path.join(rel_t, sub, name)
            m = DATED_DIR.match(name)
            imgs, newest, total = _image_files(pdir, rel)
            p = {"kind": kind, "id": "%s/%s" % (sub, name), "name": name,
                 "date": m.group("date") if m else None, "desc": (m.group("desc") if m else name) or "",
                 "images": sorted(imgs, key=_rank_image), "bytes": total, "newest_change": newest,
                 "readme": None, "nights": [], "frames": None, "seconds": None, "sites": []}
            readme = os.path.join(pdir, "README.txt")
            if os.path.isfile(readme):
                p["readme"] = os.path.join(rel, "README.txt")
                r = parse_readme(readme)
                p["frames"] = r["stacked"] or r["selected"]
                p["selected"] = r["selected"]
                p["settings"] = r["settings"]
                p["nights"] = [{"session": sid, "frames": n} for sid, n in r["nights"]]
            p["image"] = p["images"][0]["path"] if p["images"] else None
            products.append(p)
    return products


def resolve_nights(products, target, sessions_by_target, sessions_by_name):
    """Attach integration time and sites to products from the sessions their README lists.

    A final/<name> with no README borrows the nights of processing/<name> of the same target."""
    proc = {p["name"]: p for p in products if p["kind"] == "processing"}
    for p in products:
        if p["kind"] == "final" and not p["nights"] and p["name"] in proc:
            src = proc[p["name"]]
            p["nights"] = [dict(n) for n in src["nights"]]
            p["frames"], p["selected"] = src.get("frames"), src.get("selected")
            p["from_run"] = src["id"]
        if p["kind"] == "seestar" or not p["nights"]:
            continue
        secs, sites, missing = 0.0, set(), 0
        for n in p["nights"]:
            s = sessions_by_target.get(target, {}).get(n["session"])
            if s is None:
                cands = sessions_by_name.get(n["session"], [])
                s = cands[0] if len(cands) == 1 else None
            if s is None:
                missing += 1
                continue
            n["target"] = s["target"]
            n["site"] = s["site"]
            mean = s["seconds"] / s["frames"] if s["frames"] else 0
            n["seconds"] = n["frames"] * mean
            secs += n["seconds"]
            sites.add(s["site"])
        if p.get("selected") and p.get("frames") and p["selected"] > 0:
            secs *= p["frames"] / p["selected"]      # stacked / selected: frames dropped by the quality filters
        p["seconds"] = secs
        p["sites"] = sorted(sites)
        p["unresolved_nights"] = missing


def _log_date(when):
    when = re.sub(r" [A-Z]{2,5} (\d{4})$", r" \1", when.strip())
    try:
        return datetime.datetime.strptime(when, "%a %b %d %I:%M:%S %p %Y").timestamp()
    except ValueError:
        return None


def clock_after(start, hms):
    """The timestamp of time-of-day hms on the day of start (or the day after, past midnight)."""
    d = datetime.datetime.fromtimestamp(start)
    h, m, sec = (int(x) for x in hms.split(":"))
    t = d.replace(hour=h, minute=m, second=sec, microsecond=0)
    if t.timestamp() < start - 60:
        t += datetime.timedelta(days=1)
    return t.timestamp()


def parse_backup_log(text):
    """Archive size and when a whole-backup check started, from (the start of) a backup log."""
    out = {"archive_gib": None, "verify_all_hms": None}
    for line in text.splitlines():
        m = LOG_ARCHIVE.match(line)
        if m:
            out["archive_gib"] = int(m.group("gib"))
        m = LOG_VERIFY_ALL.match(line)
        if m:
            out["verify_all_hms"] = m.group("hms")
    return out


def verify_rate(runs, dest, samples=5):
    """GiB per second at which dest checked the whole backup, the median of its last few full checks."""
    rates = []
    for r in runs:                                   # newest first
        if r["dest"] == dest and r["status"] == "ok" and r.get("verify_start") and r.get("end") and r.get("archive_gib"):
            secs = r["end"] - r["verify_start"]
            if secs > 30:
                rates.append(r["archive_gib"] / secs)
        if len(rates) >= samples:
            break
    if not rates:
        return None, 0
    rates.sort()
    return rates[len(rates) // 2], len(rates)


def parse_backups(archive, nas_dest=None, backup_active=False, retired=()):
    """Backup runs from _tools/logs/backup-*.log, newest first.

    backup_active: a backup process is running now, so the newest unfinished run is in progress
    (a whole-backup check writes nothing to its log for most of an hour)."""
    runs = []
    ldir = os.path.join(archive, "_tools", "logs")
    for fname, e in _files(ldir):
        if not (fname.startswith("backup-") and fname.endswith(".log")):
            continue
        path = os.path.join(ldir, fname)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        lines = text.splitlines()
        run = {"log": os.path.relpath(path, archive), "dest": None, "mode": None, "start": None,
               "complete": "BACKUP COMPLETE" in text, "verified": None, "errors": 0,
               "log_mtime": e.stat().st_mtime, "end": None, "verify_start": None}
        facts = parse_backup_log(text)
        run["archive_gib"] = facts["archive_gib"]
        for line in lines:
            m = LOG_HEAD.match(line)
            if m and run["start"] is None:
                when = re.sub(r" [A-Z]{2,5} (\d{4})$", r" \1", m.group("when"))
                try:
                    run["start"] = datetime.datetime.strptime(when, "%a %b %d %I:%M:%S %p %Y").timestamp()
                except ValueError:
                    pass
                run["dest"] = m.group("dest").strip()
                run["mode"] = m.group("mode")
            m = LOG_VERIFIED.match(line)
            if m:
                run["verified"] = line.strip()
            m = LOG_COMPLETE.match(line)
            if m:
                run["end"] = _log_date(m.group("when"))
            if "rsync error" in line or "MISMATCH" in line or "FAILED" in line.upper().split(":")[0]:
                run["errors"] += 1
        if run["start"] is None:
            continue
        if facts["verify_all_hms"]:
            run["verify_start"] = clock_after(run["start"], facts["verify_all_hms"])
        runs.append(run)
    runs.sort(key=lambda r: r["start"], reverse=True)
    for i, run in enumerate(runs):
        if run["complete"]:
            run["status"] = "ok" if run["verified"] else "warning"
        elif (i == 0 and backup_active) or time.time() - run["log_mtime"] < 15 * 60:
            run["status"] = "running"
        else:
            run["status"] = "failed"

    vdir = os.path.join(archive, "_tools", "verified")
    full = {}
    for fname, e in _files(vdir):
        try:
            with open(e.path) as fh:
                full[fname] = float(fh.read().strip())
        except (OSError, ValueError):
            pass

    dests = {}
    for r in runs:
        d = dests.setdefault(r["dest"], {"dest": r["dest"], "last_ok": None, "last_run": r, "runs": 0,
                                         "last_full_verify": None})
        d["runs"] += 1
        if r["status"] == "ok" and d["last_ok"] is None:
            d["last_ok"] = r
        if r["mode"] and "full" in r["mode"] and r["status"] == "ok" and d["last_full_verify"] is None:
            d["last_full_verify"] = r["start"]
    for d in dests.values():
        key = re.sub(r"[^A-Za-z0-9]+", "_", d["dest"]).strip("_")
        for k, v in full.items():
            if k.replace("_", "") == key.replace("_", ""):
                d["last_full_verify"] = max(d["last_full_verify"] or 0, v)
        d["primary"] = bool(nas_dest) and d["dest"] == nas_dest
        d["retired"] = d["dest"] in retired and not d["primary"]
    order = sorted(dests.values(), key=lambda d: (d["retired"], not d["primary"], -(d["last_run"]["start"] or 0)))
    return {"runs": runs, "destinations": order}


def scan_incoming(archive):
    out = []
    idir = os.path.join(archive, "incoming")
    for name in _dirs(idir):
        n, size, newest = 0, 0, 0.0
        for root, _, fs in os.walk(os.path.join(idir, name)):
            for f in fs:
                try:
                    st = os.lstat(os.path.join(root, f))
                except OSError:
                    continue
                n += 1
                size += st.st_size
                newest = max(newest, st.st_mtime, st.st_ctime)
        out.append({"name": name, "files": n, "bytes": size, "newest_change": newest})
    return out


def read_queue(archive):
    path = os.path.join(archive, "_tools", "stack-queue.tsv")
    rows = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        for line in lines:
            f = line.rstrip("\n").split("\t")
            if len(f) >= 2 and f[0] and not f[0].startswith("#"):
                rows.append({"target": f[0], "session": f[1]})
    return rows


def disk(path):
    try:
        u = shutil.disk_usage(path)
        return {"path": path, "total": u.total, "used": u.used, "free": u.free}
    except OSError:
        return None


def scan(archive, work=None, nas_dest=None, backup_active=False, retired=()):
    t0 = time.time()
    tdir_root = os.path.join(archive, "Targets")
    sites = load_sites(archive)
    targets = []
    all_sessions = []
    sessions_by_target, sessions_by_name = {}, {}
    raw = {}
    for tname in _dirs(tdir_root):
        tdir = os.path.join(tdir_root, tname)
        sess = []
        for sname in _dirs(os.path.join(tdir, "raw")):
            s = scan_session(tdir, tname, sname, archive)
            if s:
                sess.append(s)
                sessions_by_name.setdefault(sname, []).append(s)
        sessions_by_target[tname] = {s["id"]: s for s in sess}
        raw[tname] = (tdir, sess)
        all_sessions += sess

    for tname, (tdir, sess) in raw.items():
        products = scan_products(tdir, tname, archive, sessions_by_target[tname])
        resolve_nights(products, tname, sessions_by_target, sessions_by_name)
        label, common = pretty_id(tname)
        notes = os.path.join(tdir, "notes.md")
        t = {"id": tname, "label": label, "common": common, "sessions": sorted(sess, key=lambda s: s["id"]),
             "products": sorted(products, key=lambda p: (p.get("date") or "", p["kind"], p["name"])),
             "notes": os.path.relpath(notes, archive) if os.path.isfile(notes) else None}
        targets.append(t)

    for s in all_sessions:
        if s["site"] not in sites:
            sites[s["site"]] = {"tag": s["site"], "name": s["site"], "lat": None, "lon": None}

    backups = parse_backups(archive, nas_dest, backup_active, retired)
    active = [d for d in backups["destinations"] if not d["retired"]]
    primary = next((d for d in active if d["primary"]), None) or (active[0] if active else None)
    covered_until = primary["last_ok"]["start"] if primary and primary["last_ok"] else None
    for s in all_sessions:
        s["backed_up"] = covered_until is not None and s["newest_change"] <= covered_until
    for t in targets:
        for p in t["products"]:
            p["backed_up"] = covered_until is not None and p["newest_change"] <= covered_until

    return {
        "archive": archive,
        "scanned_at": time.time(),
        "scan_seconds": round(time.time() - t0, 3),
        "sites": sorted(sites.values(), key=lambda s: (s["tag"] != "", s["tag"])),
        "targets": targets,
        "backups": backups,
        "backup_primary": primary["dest"] if primary else None,
        "incoming": scan_incoming(archive),
        "stack_queue": read_queue(archive),
        "disks": [d for d in (disk(archive), disk(work) if work else None) if d],
        "work": work,
    }
