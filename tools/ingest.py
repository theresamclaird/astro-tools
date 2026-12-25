#!/usr/bin/env python3
"""
Ingest new Seestar data into the Astro archive.

    astro-ingest [SOURCE ...] [--dry-run] [--yes] [--no-previews] [--archive PATH] [--site TAG]
                 [--night YYYY-MM-DD]

SOURCE is a Seestar "MyWorks" folder, or any folder containing Seestar output
(the telescope's storage, a copy on another drive, ...). Subfolders are searched.
With no SOURCE, $ASTRO_SOURCE is used, else the first MyWorks folder found on a
mounted drive or network share (macOS /Volumes, Linux /run/media/$USER, /media/$USER,
or a GNOME network mount). The archive likewise defaults to $ASTRO_ARCHIVE, else a
mounted drive named Astro.

What it does
  * Light frames   -> Targets/<target>/raw/<evening-date>_<scope>[-<SITE>][_mosaic]_<filter>/
    per-frame JPGs -> .../previews/            (skip with --no-previews)
  * On-scope stacks-> Targets/<target>/seestar-stacks/
  * Moon/Sun/planet video & photos -> Targets/Moon|Sun|.../raw/<evening-date>_<scope>[-<SITE>]/
  The "evening date" is the date the night started: frames taken before noon
  belong to the previous date. The scope (S50/S30) is read from each frame's
  FITS header, so one folder may mix frames from different scopes.

Sites
  Frames from a second location get a site tag after the scope, e.g.
  2026-11-22_S30-TX_LP, so they are never stacked with home frames. Home frames
  stay untagged. The site comes from the header's SITELAT/SITELONG, matched to
  the nearest entry (within 50 km) in _tools/sites.tsv:
      # tag <TAB> latitude <TAB> longitude      ("-" = home, no tag)
      -	47.7	-122.2
      TX	31.5	-99.4
  A frame whose location matches no entry is not copied (reported as an unknown
  site). Without sites.tsv nothing is tagged, but frames from locations more
  than 50 km apart stop the ingest. --site TAG (or --site home) sets the site
  for every light frame and ignores the header.

Videos from the Seestar app
  The app on a Mac saves a video under a random ID, with no date inside:
  <serial>/MyWorks/Lunar_video/6061CB1C-....mp4. It is filed as
  <evening-date>-Lunar-6061CB1C.mp4.
  * Night: the evening before it was downloaded (or the same evening, if that was
    after 17:00). That is a guess, shown before copying; if you downloaded it later
    than that, give the night with --night.
  * Scope and site: from a light frame of the telescope with the same serial, in
    this ingest or already in the archive. If there is none and sites.tsv exists,
    the video is not copied until you give --site.

Safety
  * Copies only. Never deletes or modifies anything in SOURCE.
  * Never overwrites a different file in the archive (reported as a conflict).
  * Every copied file is read back and compared (SHA-256) with the source,
    then appended to MANIFEST.sha256.
  * Re-running is safe: files already in the archive are skipped.
  * Each target's notes.md gets its "Raw sessions" table refreshed; everything
    else in notes.md (your own notes) is left untouched.

Stacking queue
  Every night that received light frames is added to _tools/stack-queue.tsv
  ("<target folder><TAB><night folder>" per line). `astro-stack --changed`
  stacks the queued targets and removes what it handled; `astro-nightly` runs
  ingest, backup and that stack step in one go.

Exit status: 0 done (or nothing new), 1 failures, unresolved conflicts or frames
from an unknown site,
2 cancelled at the confirmation prompt.

Target names
  Seestar names are mapped to archive folders: Caldwell / star-name aliases
  below, then _tools/targets.tsv (optional, "Seestar name<TAB>folder name" per
  line), then any existing Targets/ folder whose name starts with the catalog
  id (e.g. "NGC 7000" -> NGC7000_North-America-Nebula). Otherwise a new folder
  named after the catalog id is created; you can rename it to add a common name
  (keep the catalog prefix, e.g. NGC7331 -> NGC7331_Deer-Lick-Galaxy).
"""
import argparse, collections, datetime, getpass, glob, hashlib, os, re, shutil, sys


def _mount_roots():
    """Where removable drives appear: macOS, then Linux (udisks, then older /media)."""
    user = os.environ.get("USER") or getpass.getuser()
    return ["/Volumes", "/run/media/%s" % user, "/media/%s" % user]


def _find_archive():
    for root in _mount_roots():
        p = os.path.join(root, "Astro")
        if os.path.isfile(os.path.join(p, "MANIFEST.sha256")):
            return p
    return "/Volumes/Astro"


def _find_source():
    """The Seestar's MyWorks folder: over USB it mounts like a drive; over the
    network GNOME mounts its share under /run/user/<uid>/gvfs/."""
    pats = [os.path.join(r, "*", "MyWorks") for r in _mount_roots()]
    pats.append("/run/user/%d/gvfs/*/MyWorks" % os.getuid())
    for pat in pats:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[0]
    return "/Volumes/Seestar/MyWorks"


ARCHIVE_DEFAULT = os.environ.get("ASTRO_ARCHIVE") or _find_archive()
SOURCE_DEFAULT = os.environ.get("ASTRO_SOURCE") or _find_source()

ALIASES = {  # Seestar object name -> catalog id used for folder matching
    "C 12": "NGC 6946", "C 19": "IC 5146", "C 20": "NGC 7000", "C 23": "NGC 891",
    "Sadr": "IC 1318", "Lunar": "Moon", "Solar": "Sun",
}
JUNK_DIRS = {"__pycache__", "_to_delete", ".Spotlight-V100", ".fseventsd", ".Trashes", "cache"}

LIGHT = re.compile(r"^Light_(?P<mosaic>mosaic_)?(?P<obj>.+?)_(?P<exp>[\d.]+s)_(?P<filt>[A-Za-z0-9]+)_"
                   r"(?P<d>\d{8})-(?P<t>\d{6})(?P<thn>_thn)?\.(?P<ext>fit|fits|jpg)$")
STACK = re.compile(r"^Stacked_\d+_(?P<mosaic>mosaic_)?(?P<obj>.+?)_(?P<exp>[\d.]+s)_(?P<filt>[A-Za-z0-9]+)_"
                   r"(?P<d>\d{8})-(?P<t>\d{6})(?P<thn>_thn)?\.(?P<ext>fit|fits|jpg)$")
SOLSYS = re.compile(r"^(?P<d>\d{4}-\d{2}-\d{2})-(?P<t>\d{6})-(?P<obj>Lunar|Solar|[A-Za-z]+)(?P<raw>-RAW)?"
                    r"(?P<thn>_thn)?\.(?P<ext>jpg|png|mp4|avi|avi\.txt|ser)$")
# A video as the Seestar app saves it, in a <object>_video folder
APPVIDEO = re.compile(r"^(?P<id>[0-9A-Fa-f]{8})(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\.(?P<ext>mp4|avi|mov|ser)$")
VIDEO_DIR = re.compile(r"^(?P<obj>.+)_video$")
SERIAL = re.compile(r"^[0-9a-f]{8}$")      # the telescope's folder in the app, and the end of the header's TELESCOP
SESSION = re.compile(r"^\d{4}-\d{2}-\d{2}_(?P<scope>[A-Za-z0-9]+)(?:-(?P<site>[A-Za-z0-9]+))?(?:_|$)")
EVENING_HOUR = 17
DUP = re.compile(r"^(?P<base>(?:Light|Stacked)_.+)_\d+\.(?P<ext>fit|fits|jpg)$")   # name_1.fit copies
GiB = 1024 ** 3
SITE_RADIUS_KM = 50.0


def night(d8, t6):
    dt = datetime.datetime.strptime(d8 + t6, "%Y%m%d%H%M%S")
    if dt.hour < 12:
        dt -= datetime.timedelta(days=1)
    return dt.strftime("%Y-%m-%d")


def fits_header(path):
    hdr = {}
    try:
        with open(path, "rb") as fh:
            for _ in range(10):  # up to 10 header blocks
                block = fh.read(2880).decode("latin1")
                for i in range(0, len(block), 80):
                    card = block[i:i + 80]
                    if card.startswith("END"):
                        return hdr
                    if "=" in card[:10]:
                        key = card[:8].strip()
                        val = card[10:].split("/")[0].strip().strip("'").strip()
                        hdr[key] = val
    except OSError:
        pass
    return hdr


def scope_from_header(hdr):
    s = (hdr.get("CREATOR", "") + " " + hdr.get("INSTRUME", "") + " " + hdr.get("TELESCOP", "")).upper()
    if "S30" in s:
        return "S30"
    if "S50" in s:
        return "S50"
    return None


def scope_from_path(path):
    p = path.upper()
    if "S30" in p:
        return "S30"
    if "S50" in p:
        return "S50"
    return None


def serial_from_path(path):
    return next((p for p in reversed(path.split(os.sep)) if SERIAL.match(p)), None)


def scope_by_serial(archive, serial):
    """(scope, site tag) of the telescope with this serial, from its newest archived light frames; or None."""
    found = []
    for raw in glob.glob(os.path.join(glob.escape(archive), "Targets", "*", "raw", "*")):
        m = SESSION.match(os.path.basename(raw))
        if m:
            found.append((os.path.basename(raw), raw, m))
    for _, raw, m in sorted(found, key=lambda f: f[0], reverse=True):
        frame = next((f for f in sorted(os.listdir(raw)) if LIGHT.match(f) and f.endswith((".fit", ".fits"))), None)
        if frame and fits_header(os.path.join(raw, frame)).get("TELESCOP", "").endswith("_" + serial):
            return m.group("scope"), (m.group("site") or "").upper()
    return None


def video_night(path):
    """The evening before the video was downloaded (its file date), or that same evening."""
    t = datetime.datetime.fromtimestamp(os.path.getmtime(path))
    return (t - datetime.timedelta(days=1 if t.hour < EVENING_HOUR else 0)).strftime("%Y-%m-%d")


def archived_copy(archive, target, src):
    """An archived video of this target with the same contents, under any name."""
    for f in glob.glob(os.path.join(glob.escape(os.path.join(archive, "Targets", target, "raw")), "*", "*")):
        if f.lower().endswith((".mp4", ".avi", ".mov", ".ser")) and files_equal(src, f):
            return f
    return None


def km_between(a, b):
    import math
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def site_coords(hdr):
    try:
        return float(hdr["SITELAT"]), float(hdr["SITELONG"])
    except (KeyError, ValueError):
        return None


def load_sites(archive):
    """[(tag, (lat, lon))] from _tools/sites.tsv; tag "" is home (untagged)."""
    path = os.path.join(archive, "_tools", "sites.tsv")
    sites = []
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            f = line.split()
            if len(f) < 3:
                continue
            tag = "" if f[0] in ("-", "home") else f[0].upper()
            sites.append((tag, (float(f[1]), float(f[2]))))
    return sites


def site_tag(coords, sites):
    """Tag for the nearest site within SITE_RADIUS_KM, "" for home, None if no site matches."""
    best = None
    for tag, c in sites:
        d = km_between(coords, c)
        if d <= SITE_RADIUS_KM and (best is None or d < best[0]):
            best = (d, tag)
    return best[1] if best else None


class TargetResolver:
    def __init__(self, archive):
        self.tdir = os.path.join(archive, "Targets")
        self.existing = sorted(os.listdir(self.tdir)) if os.path.isdir(self.tdir) else []
        self.user = {}
        tsv = os.path.join(archive, "_tools", "targets.tsv")
        if os.path.isfile(tsv):
            for line in open(tsv, encoding="utf-8"):
                if line.strip() and not line.startswith("#") and "\t" in line:
                    k, v = line.rstrip("\n").split("\t", 1)
                    self.user[k.strip()] = v.strip()
        self.new = set()

    def folder(self, obj):
        if obj in self.user:
            return self.user[obj]
        obj = obj.replace("_", " ").strip()
        if obj in self.user:
            return self.user[obj]
        cat = ALIASES.get(obj, obj)
        key = re.sub(r"[^A-Za-z0-9]+", "", cat)
        for name in self.existing:
            if name == key or name.startswith(key + "_"):
                return name
        self.new.add(key)
        return key


class Plan:
    def __init__(self):
        self.todo, self.already, self.conflicts, self.unknown = [], 0, [], []
        self.thumbs, self.dups, self.new_targets = 0, 0, set()
        self.unknown_site = []     # (src, coords)
        self.spread = None         # (coords a, coords b) when sites.tsv is missing and frames are far apart
        self.no_coords = 0         # light frames without SITELAT/SITELONG (filed as home)
        self.guessed = []          # (src, night) for videos filed by download date
        self.unknown_scope = []    # (src, serial) for videos from a telescope with no light frames yet


def plan(sources, archive, previews, site=None, video_date=None):
    """site: None = from headers; "" = home for everything; "TX" etc. = that tag for everything.
    video_date: the night of videos that carry no date."""
    res = TargetResolver(archive)
    sites = load_sites(archive)
    P = Plan()
    items = {}          # dst(rel) -> src
    videos = []         # (src, object, night, archive file name), filed last: they need the scopes below
    scopes = {}         # telescope serial -> (scope, site tag), from the light frames in this ingest
    seen_coords = []    # distinct locations seen (only used without sites.tsv)

    def frame_info(dirpath, fitname):
        """(scope, site tag or None for unknown site, coords) of one FITS frame."""
        hdr = fits_header(os.path.join(dirpath, fitname))
        info = locate(dirpath, hdr)
        serial = hdr.get("TELESCOP", "").rpartition("_")[2]
        if SERIAL.match(serial) and info[1] is not None:
            scopes[serial] = info[:2]
        return info

    def locate(dirpath, hdr):
        sc = scope_from_header(hdr) or scope_from_path(dirpath) or "Seestar"
        coords = site_coords(hdr)
        if site is not None:
            return sc, site, coords
        if coords is None:
            P.no_coords += 1
            return sc, "", None
        if sites:
            return sc, site_tag(coords, sites), coords
        if not any(km_between(coords, c) <= SITE_RADIUS_KM for c in seen_coords):
            seen_coords.append(coords)
            if len(seen_coords) == 2:
                P.spread = tuple(seen_coords)
        return sc, "", coords

    for src_root in sources:
        for dp, dns, fns in os.walk(src_root):
            dns[:] = [d for d in dns if d not in JUNK_DIRS and not d.startswith(".")]
            here = set(fns)
            info = {}   # frame stem -> (scope, site, coords), so previews follow their frame
            for n in sorted(fns):
                m = LIGHT.match(n)
                if m and m.group("ext") != "jpg" and not n.startswith("._"):
                    info[n.rsplit(".", 1)[0]] = frame_info(dp, n)
            dir_default = next(iter(info.values()), (scope_from_path(dp) or "Seestar", "", None))
            for n in fns:
                if n.startswith("._") or n == ".DS_Store" or n.endswith(".partial"):
                    continue
                src = os.path.join(dp, n)
                m = LIGHT.match(n)
                if m:
                    if m.group("thn") and not previews:
                        continue
                    if m.group("ext") == "jpg" and not previews:
                        continue
                    stem = n.rsplit(".", 1)[0]
                    if m.group("thn"):
                        stem = stem[:-4]
                    sc, tag, coords = info.get(stem, dir_default)
                    if tag is None:
                        if m.group("ext") != "jpg":
                            P.unknown_site.append((src, coords))
                        continue
                    sess = "%s_%s%s%s_%s" % (night(m.group("d"), m.group("t")), sc, "-" + tag if tag else "",
                                             "_mosaic" if m.group("mosaic") else "", m.group("filt").upper())
                    tgt = res.folder(m.group("obj"))
                    sub = "previews/" if m.group("ext") == "jpg" else ""
                    dst = "Targets/%s/raw/%s/%s%s" % (tgt, sess, sub, n)
                else:
                    m = STACK.match(n)
                    v, d = APPVIDEO.match(n), VIDEO_DIR.match(os.path.basename(dp))
                    if v and d:
                        when = video_date or video_night(src)
                        if not video_date:
                            P.guessed.append((src, when))
                        videos.append((src, d.group("obj"), when, "%s-%s-%s.%s" % (
                            when, d.group("obj").replace(" ", "-"), v.group("id").upper(), v.group("ext").lower())))
                        continue
                    if m:
                        if m.group("thn"):
                            P.thumbs += 1
                            continue
                        dst = "Targets/%s/seestar-stacks/%s" % (res.folder(m.group("obj")), n)
                    else:
                        m = SOLSYS.match(n)
                        if m:
                            if m.group("thn"):
                                P.thumbs += 1
                                continue
                            d8 = m.group("d").replace("-", "")
                            videos.append((src, m.group("obj"), night(d8, m.group("t")), n))
                            continue
                        else:
                            d = DUP.match(n)
                            base = d and "%s.%s" % (d.group("base"), d.group("ext"))
                            if base and base in here and files_equal(src, os.path.join(dp, base)):
                                P.dups += 1     # an extra copy of a file that is ingested under its own name
                            else:
                                P.unknown.append(src)
                            continue
                if dst in items:
                    if os.path.getsize(items[dst]) != os.path.getsize(src):
                        P.conflicts.append((src, dst, "two different source files map to the same name"))
                    continue
                items[dst] = src

    for src, obj, when, name in videos:
        serial = serial_from_path(os.path.dirname(src))
        if serial and serial not in scopes:
            scopes[serial] = scope_by_serial(archive, serial)
        sc, tag = scopes.get(serial) or (scope_from_path(os.path.dirname(src)) or "Seestar", None if serial else "")
        if site is not None:
            tag = site
        target = res.folder(obj)
        if archived_copy(archive, target, src):
            P.already += 1
            P.guessed = [g for g in P.guessed if g[0] != src]
            continue
        if tag is None and sites:
            P.unknown_scope.append((src, serial))
            P.guessed = [g for g in P.guessed if g[0] != src]
            continue
        dst = "Targets/%s/raw/%s_%s%s/%s" % (target, when, sc, "-" + tag if tag else "", name)
        if dst in items and not files_equal(items[dst], src):
            P.conflicts.append((src, dst, "two different source files map to the same name"))
            continue
        items[dst] = src

    for dst, src in sorted(items.items()):
        full = os.path.join(archive, dst)
        if os.path.exists(full):
            if os.path.getsize(full) == os.path.getsize(src):
                P.already += 1
            else:
                P.conflicts.append((src, dst, "a different file with this name is already in the archive"))
        else:
            P.todo.append((src, dst))
    P.new_targets = res.new
    return P


def files_equal(a, b):
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(8 * 1024 * 1024), fb.read(8 * 1024 * 1024)
            if x != y:
                return False
            if not x:
                return True


def exposure_s(name):
    m = LIGHT.match(os.path.basename(name))
    return float(m.group("exp").rstrip("s")) if m else 10.0


def copy_verify(src, dst_full):
    os.makedirs(os.path.dirname(dst_full), exist_ok=True)
    tmp = dst_full + ".partial"
    h = hashlib.sha256()
    with open(src, "rb") as fi, open(tmp, "wb") as fo:
        while True:
            b = fi.read(8 * 1024 * 1024)
            if not b:
                break
            h.update(b)
            fo.write(b)
        fo.flush()
        os.fsync(fo.fileno())
    st = os.stat(src)
    os.utime(tmp, (st.st_atime, st.st_mtime))
    h2 = hashlib.sha256()
    with open(tmp, "rb") as fr:
        while True:
            b = fr.read(8 * 1024 * 1024)
            if not b:
                break
            h2.update(b)
    if h.hexdigest() != h2.hexdigest():
        os.remove(tmp)
        raise IOError("checksum mismatch after copy")
    os.replace(tmp, dst_full)
    return h.hexdigest()


QUEUE = os.path.join("_tools", "stack-queue.tsv")


def queue_for_stacking(archive, sessions):
    """Append (target, night) pairs to the stacking queue, skipping ones already queued."""
    path = os.path.join(archive, QUEUE)
    have = set()
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            have = {line.rstrip("\n") for line in fh if line.strip()}
    add = ["%s\t%s" % ts for ts in sorted(sessions) if "%s\t%s" % ts not in have]
    if add:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in add))
    return add


NOTES_TEMPLATE = "# {title}\n\n## Raw sessions\n\n## Notes\n\n- \n"


def refresh_notes(archive, target):
    tdir = os.path.join(archive, "Targets", target)
    raw = os.path.join(tdir, "raw")
    rows, tot_n, tot_b = [], 0, 0
    if os.path.isdir(raw):
        for sess in sorted(os.listdir(raw)):
            p = os.path.join(raw, sess)
            if not os.path.isdir(p):
                continue
            fits = [f for f in os.listdir(p) if f.lower().endswith((".fit", ".fits")) and not f.startswith("._")]
            if fits:
                n = len(fits)
                b = sum(os.path.getsize(os.path.join(p, f)) for f in fits)
                hours = sum(exposure_s(f) for f in fits) / 3600   # sessions can mix exposures
                rows.append("| `%s` | %d | %.1f h | %.1f GiB |" % (sess, n, hours, b / GiB))
                tot_n += n
                tot_b += b
            else:
                rows.append("| `%s` | video/photos | | |" % sess)
    # total integration (assumes per-file exposure from filenames)
    total_h = 0.0
    if os.path.isdir(raw):
        for sess in os.listdir(raw):
            p = os.path.join(raw, sess)
            if os.path.isdir(p):
                for f in os.listdir(p):
                    m = LIGHT.match(f)
                    if m and m.group("ext") != "jpg":
                        total_h += float(m.group("exp").rstrip("s")) / 3600
    table = ["## Raw sessions", "",
             "| Session (evening start) | Light frames | Integration | Size |", "|---|---|---|---|"] + rows
    if tot_n:
        table += ["", "**Total:** %d frames, %.1f h, %.1f GiB" % (tot_n, total_h, tot_b / GiB)]
    block = "\n".join(table) + "\n"

    path = os.path.join(tdir, "notes.md")
    if os.path.isfile(path):
        text = open(path, encoding="utf-8").read()
    else:
        title = target.replace("_", " — ", 1).replace("-", " ")
        text = NOTES_TEMPLATE.format(title=title)
    m = re.search(r"^## Raw sessions\s*$", text, re.M)
    if m:
        nxt = re.search(r"^## ", text[m.end():], re.M)
        end = m.end() + nxt.start() if nxt else len(text)
        text = text[:m.start()] + block + "\n" + text[end:]
    else:
        text = text.rstrip("\n") + "\n\n" + block
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    ap = argparse.ArgumentParser(prog="astro-ingest", description="Ingest Seestar data into the Astro archive.")
    ap.add_argument("sources", nargs="*", help="Seestar MyWorks folder(s) (default: $ASTRO_SOURCE, %s)" % SOURCE_DEFAULT)
    ap.add_argument("--archive", default=ARCHIVE_DEFAULT)
    ap.add_argument("--dry-run", action="store_true", help="show what would be copied, change nothing")
    ap.add_argument("--yes", "-y", action="store_true", help="don't ask for confirmation")
    ap.add_argument("--no-previews", action="store_true", help="skip the per-frame JPG previews")
    ap.add_argument("--site", help="site tag for every light frame and video, ignoring the headers"
                                   " (e.g. TX; 'home' = untagged)")
    ap.add_argument("--night", help="evening date (YYYY-MM-DD) of videos that carry no date of their own")
    a = ap.parse_args()
    site = None
    if a.site is not None:
        site = "" if a.site.strip().lower() in ("home", "-", "") else re.sub(r"[^A-Za-z0-9]", "", a.site).upper()

    if a.night:
        try:
            a.night = datetime.datetime.strptime(a.night, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            ap.error("--night must be a date such as 2026-12-23")

    if not a.sources:
        a.sources = [SOURCE_DEFAULT]

    if not os.path.isfile(os.path.join(a.archive, "MANIFEST.sha256")):
        sys.exit("Archive not found at %s (no MANIFEST.sha256). Is the Astro drive mounted?" % a.archive)
    for s in a.sources:
        if not os.path.isdir(s):
            sys.exit("Source folder not found: %s (is the Seestar connected and mounted?)" % s)

    print("Scanning %s ..." % ", ".join(a.sources))
    P = plan(a.sources, a.archive, not a.no_previews, site, a.night)
    todo, already, conflicts, unknown, thumbs, new_targets = P.todo, P.already, P.conflicts, P.unknown, P.thumbs, P.new_targets

    if P.spread:
        (la1, lo1), (la2, lo2) = P.spread
        sys.exit("These frames come from more than one location (%.2f, %.2f and %.2f, %.2f, %.0f km apart),\n"
                 "and %s has no _tools/sites.tsv to tell them apart. Add one, e.g.\n"
                 "    -\t<home lat>\t<home lon>\n    TX\t<lat>\t<lon>\n"
                 "or ingest each location separately with --site." % (la1, lo1, la2, lo2,
                 km_between(*P.spread), a.archive))

    by = collections.OrderedDict()
    for src, dst in todo:
        parts = dst.split("/")
        key = "/".join(parts[1:4]) if parts[2] == "raw" else "/".join(parts[1:3])
        c = by.setdefault(key, [0, 0, 0, 0.0])
        c[0] += 1
        c[1] += os.path.getsize(src)
        if dst.lower().endswith((".fit", ".fits")) and parts[2] == "raw":
            c[2] += 1
            c[3] += exposure_s(dst)
    total = sum(os.path.getsize(s) for s, _ in todo)
    print("\nNew files to add: %d (%.1f GiB)   already in archive: %d" % (len(todo), total / GiB, already))
    for k, (n, b, nf, secs) in by.items():
        extra = "  (%d light frames, %.1f h)" % (nf, secs / 3600) if nf else ""
        print("  %6d  %7.2f GiB  %s%s" % (n, b / GiB, k, extra))
    for t in sorted(new_targets):
        print("  NEW TARGET FOLDER: Targets/%s  (rename later to add a common name, keeping the '%s' prefix)" % (t, t))
    if thumbs:
        print("  (skipping %d Seestar thumbnails)" % thumbs)
    if P.dups:
        print("  (skipping %d duplicate copies such as name_1.fit, identical to a file of the same name without _1)" % P.dups)
    if P.no_coords and site is None and load_sites(a.archive):
        print("  (%d light frame(s) have no site coordinates in the header; filed as home)" % P.no_coords)
    if P.guessed:
        print("\nNIGHT GUESSED from the download time (videos from the app carry no date):")
        for src, when in P.guessed:
            t = datetime.datetime.fromtimestamp(os.path.getmtime(src))
            print("    %s  %s, downloaded %s" % (when, os.path.basename(src), t.strftime("%Y-%m-%d %H:%M")))
        print("  If that's wrong, answer no and run again with --night YYYY-MM-DD.")
    if P.unknown_scope:
        print("\nUNKNOWN TELESCOPE (not copied): %d video(s):" % len(P.unknown_scope))
        for src, serial in P.unknown_scope:
            print("    %s  %s" % (serial, src))
        print("  No light frames from it are archived, so its site isn't known. Give it with --site (or --site home).")
    if P.unknown_site:
        locs = collections.Counter("%.2f, %.2f" % c for _, c in P.unknown_site)
        print("\nUNKNOWN SITE (not copied): %d light frame(s) from a location not in _tools/sites.tsv:" % len(P.unknown_site))
        for loc, n in locs.most_common():
            print("    %6d frame(s) at %s" % (n, loc))
        print("  Add the site to _tools/sites.tsv (tag, latitude, longitude) or use --site, then re-run.")
    if unknown:
        print("\nNot recognized as Seestar output (left alone): %d file(s)" % len(unknown))
        for u in unknown[:15]:
            print("   ", u)
        if len(unknown) > 15:
            print("    ...")
    if conflicts:
        print("\nCONFLICTS (not copied):")
        for s, d, why in conflicts:
            print("   %s\n     -> %s: %s" % (s, d, why))
    if not todo:
        print("\nNothing new to ingest.")
        return 0 if not (conflicts or P.unknown_site or P.unknown_scope) else 1
    if a.dry_run:
        print("\nDry run: nothing was copied.")
        return 0
    free = shutil.disk_usage(a.archive).free
    if free < total * 1.05:
        sys.exit("Not enough free space on the archive (%.1f GiB free)." % (free / GiB))
    if not a.yes:
        try:
            if input("\nCopy these into %s? [y/N] " % a.archive).strip().lower() not in ("y", "yes"):
                print("Cancelled; nothing copied.")
                return 2
        except EOFError:
            print("\nCancelled (no answer); nothing copied. Use --yes to skip the question.")
            return 2

    manifest = os.path.join(a.archive, "MANIFEST.sha256")
    failed, done, done_b = [], 0, 0
    touched = set()
    sessions = set()   # (target, night) pairs that received light frames
    start = last_report = datetime.datetime.now()
    streak = 0  # consecutive failures; a long run means the source has gone away
    with open(manifest, "a", encoding="utf-8") as mf:
        for src, dst in todo:
            try:
                digest = copy_verify(src, os.path.join(a.archive, dst))
                mf.write("%s  %s\n" % (digest, dst))
                mf.flush()
                done += 1
                done_b += os.path.getsize(src)
                parts = dst.split("/")
                touched.add(parts[1])
                if parts[2] == "raw" and len(parts) == 5 and dst.lower().endswith((".fit", ".fits")):
                    sessions.add((parts[1], parts[3]))
                streak = 0
            except Exception as e:  # keep going; report at the end
                failed.append((src, str(e)))
                streak += 1
                if streak >= 20:
                    print("\n20 files in a row failed; the source seems to be disconnected. Stopping.", flush=True)
                    break
            now = datetime.datetime.now()
            if (now - last_report).total_seconds() >= 30 or done == len(todo):
                last_report = now
                el = (now - start).total_seconds()
                print("  %s  %d / %d  (%.1f GiB, %.0f MB/s%s)" % (now.strftime("%H:%M:%S"),
                      done, len(todo), done_b / GiB, done_b / 1e6 / max(el, 1),
                      ", %d failed so far" % len(failed) if failed else ""), flush=True)
    for t in sorted(touched):
        try:
            refresh_notes(a.archive, t)
        except Exception as e:
            print("  could not update notes.md for %s: %s" % (t, e))

    print("\nCopied and verified %d file(s), %.1f GiB." % (done, done_b / GiB))
    if touched:
        print("Updated notes.md for: %s" % ", ".join(sorted(touched)))
    if sessions:
        try:
            queue_for_stacking(a.archive, sessions)
            print("Queued for `astro-stack --changed`: %s" % ", ".join("%s/%s" % ts for ts in sorted(sessions)))
        except OSError as e:
            print("  could not update the stacking queue (%s): %s" % (QUEUE, e))
    if failed:
        print("\nFAILED (%d) - re-run to retry:" % len(failed))
        for s, e in failed:
            print("   %s: %s" % (s, e))
        return 1
    print("Source files were not touched. Back up with:  astro-backup")
    if P.unknown_site or P.unknown_scope:
        print("(%d file(s) from an unknown site or telescope were left out; see above.)"
              % (len(P.unknown_site) + len(P.unknown_scope)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
