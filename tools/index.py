#!/usr/bin/env python3
"""astro-index: a table of every light frame in the archive, with totals and goals.

  astro-index [update] [--rebuild]
  astro-index hours [TARGET]
  astro-index find [TARGET] [--where CONDITION] [--files]
  astro-index goal TARGET FILTER HOURS [--site TAG]
  astro-index goals [TARGET]

  update   read what is new in the archive. Every other command does this first, so
           you rarely need it on its own. --rebuild starts again from nothing
  hours    integration time per target, site, filter and exposure, and how much of it
           was without the Moon
  find     frames that meet a condition, counted per night; --files lists the files
  goal     set a goal in hours for one filter (0 removes it). FILTER is LP or IRCUT.
           --site TX or --site home counts only that site; without it, all sites count
  goals    what each goal still needs

CONDITION is an SQL expression on these columns:
  target  night  site ('home' or a tag)  scope  filter  mosaic (0/1)
  exposure (s)  gain  temp (sensor, C)  time (UTC start)  hours
  altitude  moon_alt  sun_alt (degrees)  moon_lit (0-100 %)  moon_sep (degrees from target)
  fwhm (px)  wfwhm  roundness  background  stars     measured by Siril; NULL if not yet
For example:
  astro-index find M42 --where "filter = 'IRCUT' and moon_alt < 0 and altitude > 35"

Where things are
  <archive>/_tools/frames.sqlite  the table. It holds nothing that isn't in the archive
                                  already: delete it at any time and it is made again.
                                  It is not backed up.
  <archive>/_tools/goals.tsv      your goals (target, filter, hours, site)

The first run reads the header of every frame, which takes a while on a hard drive; you
can stop it and carry on later. After that only folders that changed are read.
Altitude and Moon are worked out from each frame's time, site and position. Measurements
come from the files astro-stack keeps beside its batch masters, and from
astro-frame-stats reports. Nothing in raw/ is ever changed.
"""
import argparse, csv, datetime, glob, math, os, re, sqlite3, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "dashboard"))
sys.path.insert(0, os.path.join(HERE, "mosaic"))
import sky  # noqa: E402
from archive_index import LIGHT, load_sites, parse_session_dir  # noqa: E402
from seestar_split_panels import read_header  # noqa: E402

VERSION = 1      # raise when the table changes: an older one is rebuilt
DB, GOALS = os.path.join("_tools", "frames.sqlite"), os.path.join("_tools", "goals.tsv")
SCHEMA = """
create table folders (path text primary key, mtime integer, frames integer);
create table frames (
  path text primary key, folder text, target text, night text, site text, scope text, filter text,
  mosaic integer, exposure real, gain real, temp real, telescope text, time text, ra real, dec real,
  altitude real, moon_alt real, sun_alt real, moon_lit real, moon_sep real,
  fwhm real, wfwhm real, roundness real, background real, stars integer);
create index frames_folder on frames (folder);
create index frames_time on frames (time);
create table sources (path text primary key, stamp text);
create view light as select *, exposure / 3600.0 as hours from frames;
"""
MEASURES = ("fwhm", "wfwhm", "roundness", "background", "stars")


def die(msg):
    sys.exit("astro-index: " + msg)


def number(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- filling the table

def connect(archive, rebuild=False):
    path = os.path.join(archive, DB)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if rebuild and os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path, timeout=60)
    try:
        version = db.execute("pragma user_version").fetchone()[0]
    except sqlite3.DatabaseError:            # damaged: it can always be made again
        db.close()
        os.remove(path)
        db, version = sqlite3.connect(path, timeout=60), 0
    if version != VERSION:
        for kind, name in db.execute("select type, name from sqlite_master where type in ('view', 'table')").fetchall():
            db.execute("drop %s if exists %s" % (kind, name))
        db.executescript(SCHEMA)
        db.execute("pragma user_version = %d" % VERSION)
        db.commit()
    return db


def sky_at(when, ra, dec, lat, lon):
    """(altitude, Moon altitude, Sun altitude, Moon % lit, Moon distance) at a UTC time."""
    j = sky.jd(when)
    lm, bm, par = sky.moon_ecl(j)
    mra, mdec = sky.ecl_to_eq(lm, bm, j)
    moon = sky.altitude(mra, mdec, j, lat, lon)
    moon -= par * math.cos(math.radians(moon))          # seen from the ground, not the Earth's centre
    sun = sky.altitude(*sky.ecl_to_eq(*sky.sun_ecl(j), j), j, lat, lon)
    return [round(v, 2) for v in (sky.altitude(ra, dec, j, lat, lon), moon, sun, 100 * sky.moon_phase(j)[0],
                                  sky.separation(ra, dec, mra, mdec))]


def frame_row(archive, folder, name, target, session, sites):
    m = LIGHT.match(name)
    try:
        h = read_header(os.path.join(archive, folder, name))
    except OSError:
        h = {}
    exposure = number(h.get("EXPTIME")) or number(m.group("exp"))
    ra, dec = number(h.get("RA")), number(h.get("DEC"))
    here = sites.get(session["site"], {})
    lat, lon = number(h.get("SITELAT")), number(h.get("SITELONG"))
    if lat is None or lon is None:
        lat, lon = here.get("lat"), here.get("lon")
    start, facts = h.get("DATE-OBS") or None, [None] * 5
    try:
        when = datetime.datetime.fromisoformat(start[:19]).replace(tzinfo=datetime.timezone.utc)
        if None not in (ra, dec, lat, lon):
            facts = sky_at(when, ra, dec, lat, lon)
    except (TypeError, ValueError):
        start = None
    return [folder + "/" + name, folder, target, session["night"], session["site"] or "home", session["scope"],
            m.group("filt").upper(), int(session["mosaic"]), exposure, number(h.get("GAIN")),
            number(h.get("CCD-TEMP")), h.get("TELESCOP", ""), start, ra, dec] + facts


def raw_folders(archive):
    """(path from the archive, target, parsed name, mtime) of every night folder."""
    for raw in sorted(glob.glob(os.path.join(glob.escape(archive), "Targets", "*", "raw"))):
        target = os.path.basename(os.path.dirname(raw))
        with os.scandir(raw) as it:
            nights = sorted((e for e in it if e.is_dir()), key=lambda e: e.name)
        for e in nights:
            session = parse_session_dir(e.name)
            if session:
                yield "Targets/%s/raw/%s" % (target, e.name), target, session, e.stat().st_mtime_ns


def update(db, archive, quiet=False):
    """Bring the table in line with the archive. Returns (frames added, frames removed)."""
    sites, added, removed, t0, shown = load_sites(archive), 0, 0, time.time(), time.time()
    known = {p: (m, n) for p, m, n in db.execute("select path, mtime, frames from folders")}
    seen = set()
    for folder, target, session, mtime in raw_folders(archive):
        seen.add(folder)
        if known.get(folder, (None,))[0] == mtime:
            continue
        have = {p.rsplit("/", 1)[1] for (p,) in db.execute("select path from frames where folder = ?", (folder,))}
        now = {n for n in os.listdir(os.path.join(archive, folder)) if LIGHT.match(n)}
        gone, new = have - now, sorted(now - have)
        for i in range(0, len(new), 500):
            part = new[i:i + 500]
            rows = [frame_row(archive, folder, n, target, session, sites) for n in part]
            db.executemany("insert into frames values (%s)" % ",".join("?" * (len(rows[0]) + len(MEASURES))),
                           [r + [None] * len(MEASURES) for r in rows])
            db.commit()                          # so a run that is stopped carries on from here
            added += len(part)
            if not quiet and time.time() - shown > 5:
                shown = time.time()
                print("  %d frames read (%d/s): %s" % (added, added / (shown - t0), folder), file=sys.stderr, flush=True)
        db.executemany("delete from frames where path = ?", [(folder + "/" + n,) for n in gone])
        removed += len(gone)
        db.execute("insert or replace into folders values (?, ?, ?)", (folder, mtime, len(now)))
        db.commit()
    for folder in set(known) - seen:             # moved or deleted
        removed += db.execute("delete from frames where folder = ?", (folder,)).rowcount
        db.execute("delete from folders where path = ?", (folder,))
    db.commit()
    load_measures(db, archive, force=added > 0)
    return added, removed


# ---------------------------------------------------------------- Siril's measurements

def measure_sources(archive):
    """Files with measurements. The last one wins: astro-stack's, smallest first (wFWHM is relative to the frames
    measured together, so a whole night's figures must not be replaced by those of a selection from it), then
    astro-frame-stats', oldest first."""
    base = os.path.join(glob.escape(archive), "Targets", "*", "processing")
    out = []
    for kind, pattern in (("stack", ("batch-masters", "*.frames.tsv")), ("stats", ("frame-stats", "*", "frames.csv"))):
        found = [(os.stat(p), p) for p in glob.glob(os.path.join(base, *pattern))]
        found.sort(key=lambda f: (f[0].st_size if kind == "stack" else 0, f[0].st_mtime_ns, f[1]))
        out += [(kind, p, str(st.st_mtime_ns)) for st, p in found]
    return out


def load_measures(db, archive, force=False):
    sources = measure_sources(archive)
    now = {os.path.relpath(p, archive): stamp for _, p, stamp in sources}
    if not force and now == dict(db.execute("select path, stamp from sources")):
        return
    keep = "fwhm = ?, wfwhm = ?, roundness = ?, background = ?, stars = ?"
    db.execute("update frames set fwhm = null, wfwhm = null, roundness = null, background = null, stars = null "
               "where fwhm is not null")
    for kind, path, _ in sources:
        rows = []
        with open(path, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh, delimiter="\t" if kind == "stack" else ","):
                if r.get("solved") != "1" or not number(r.get("fwhm")) or not r.get("time"):
                    continue                     # Siril found no usable stars: leave it unmeasured
                vals = [number(r.get(k)) for k in (MEASURES if kind == "stack" else
                                                   ("fwhm", "wfwhm", "roundness", "bkg", "nstars"))]
                # to the second: the two kinds of file keep different numbers of decimals
                rows.append(vals + [r["time"][:19], r["time"][:19] + "~", r.get("telescope")])
        if kind == "stack":
            db.executemany("update frames set %s where time >= ? and time < ? and telescope = ?" % keep, rows)
        else:                                    # no telescope in it, but its folder names the target and night
            night = os.path.basename(os.path.dirname(path))
            target = os.path.relpath(path, archive).split(os.sep)[1]
            folder = "Targets/%s/raw/%s" % (target, night)
            db.executemany("update frames set %s where time >= ? and time < ? and folder = ?" % keep,
                           [r[:-1] + [folder] for r in rows])
    db.execute("delete from sources")
    db.executemany("insert into sources values (?, ?)", now.items())
    db.commit()


# ---------------------------------------------------------------- goals

def filter_name(s):
    f = re.sub(r"[^A-Z]", "", s.upper())
    if f in ("LP", "IRCUT"):
        return f
    die("filter must be LP or IRCUT (IRCUT is what you get with the LP filter off), not '%s'" % s)


def site_name(s):
    return "home" if s.lower() in ("home", "-") else s.upper()


def read_goals(archive):
    path, out = os.path.join(archive, GOALS), []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                f = line.rstrip("\n").split("\t")
                if line.startswith("#") or len(f) < 3 or not number(f[2]):
                    continue
                out.append((f[0], f[1], number(f[2]), f[3] if len(f) > 3 else ""))
    return out


def write_goals(archive, goals):
    path = os.path.join(archive, GOALS)
    with open(path + ".partial", "w", encoding="utf-8") as fh:
        fh.write("# astro-index goals: target<TAB>filter<TAB>hours[<TAB>site]\n")
        for g in sorted(goals):
            fh.write("%s\t%s\t%g\t%s\n" % g)
    os.replace(path + ".partial", path)


# ---------------------------------------------------------------- answers

def resolve(archive, name):
    """Target folder for a name or unique prefix ('M42', 'm 31')."""
    top = os.path.join(archive, "Targets")
    names = sorted(d for d in os.listdir(top) if os.path.isdir(os.path.join(top, d)))
    want = name.replace(" ", "").lower()
    exact = [n for n in names if n.lower() == want or n.lower().split("_")[0] == want]
    hits = exact or [n for n in names if n.lower().startswith(want)]
    if len(hits) != 1:
        die("no unique target matching '%s'%s" % (name, ": " + ", ".join(hits) if hits else ""))
    return hits[0]


def table(head, rows, right=()):
    rows = [[str(c) for c in r] for r in rows]
    width = [max(len(r[i]) for r in [head] + rows) for i in range(len(head))]
    for r in [head] + rows:
        print("  ".join(c.rjust(w) if i in right else c.ljust(w)
                        for i, (c, w) in enumerate(zip(r, width))).rstrip())


def show_hours(db, target):
    rows = db.execute("""select target, site, filter, exposure, count(*), sum(hours), sum(moon_alt is not null),
        sum(case when moon_alt < 0 then hours else 0 end), avg(altitude), sum(fwhm is not null) from light
        where ? is null or target = ? group by 1, 2, 3, 4 order by 1, 2, 3, 4""", (target, target)).fetchall()
    if not rows:
        print("No light frames%s." % (" of " + target if target else ""))
        return
    out = [[t, s, f, "%g s" % (e or 0), n, "%.1f" % (h or 0), "%.1f" % dark if known else "?",
            "%.0f" % alt if alt is not None else "?", "%d%%" % (100 * meas // n)]
           for t, s, f, e, n, h, known, dark, alt, meas in rows]
    table(["target", "site", "filter", "exposure", "frames", "hours", "no Moon", "mean alt", "measured"], out,
          right=(3, 4, 5, 6, 7, 8))
    print("\n%.1f hours in %d frames. These are frames captured; stacking leaves some out."
          % (sum(r[5] or 0 for r in rows), sum(r[4] for r in rows)))


def show_goals(db, archive, target):
    goals = [g for g in read_goals(archive) if not target or g[0] == target]
    if not goals:
        print('No goals%s. Set one with, for example: astro-index goal M42 IRCUT 12' % (" for " + target if target else ""))
        return
    out = []
    for t, f, want, site in sorted(goals):
        have, dark = db.execute("""select coalesce(sum(hours), 0), coalesce(sum(case when moon_alt < 0 then hours end), 0)
            from light where target = ? and filter = ? and (? = '' or site = ?)""", (t, f, site, site)).fetchone()
        left = want - have
        out.append([t, site or "any", f, "%.1f" % have, "%g" % want, "%.1f" % left if left > .05 else "done",
                    "%d%%" % min(100, 100 * have / want), "%.1f" % dark])
    table(["target", "site", "filter", "hours", "goal", "to go", "", "no Moon"], out, right=(3, 4, 5, 6, 7))


def read_only(archive):
    """The table, opened so that a condition can't change anything."""
    return sqlite3.connect("file:%s?mode=ro" % os.path.join(archive, DB).replace("%", "%25").replace("?", "%3f")
                           .replace("#", "%23"), uri=True)


def bad_condition(ex):
    die("can't use that condition: %s\nSee astro-index --help for the columns." % ex)


def uses_measures(where):
    return any(re.search(r"\b%s\b" % m, where or "", re.I) for m in MEASURES)


def matching(archive, target, where):
    """For astro-stack: (paths of the target's frames that meet the condition, paths of its frames without
    measurements when the condition needs them, else None)."""
    db = read_only(archive)
    try:
        ok = {p for (p,) in db.execute("select path from light where target = ? and (%s)" % where, (target,))}
    except (sqlite3.Error, sqlite3.Warning) as ex:
        bad_condition(ex)
    return ok, {p for (p,) in db.execute("select path from light where target = ? and fwhm is null", (target,))} \
        if uses_measures(where) else None


def find(archive, target, where, files):
    db = read_only(archive)
    cond, args = "(%s)" % (where or "1"), []
    if target:
        cond, args = cond + " and target = ?", [target]
    try:
        if files:
            for (p,) in db.execute("select path from light where %s order by path" % cond, args):
                print(os.path.join(archive, p))
            return
        rows = db.execute("""select target, night, site, filter, count(*), sum(hours), avg(altitude), avg(fwhm)
            from light where %s group by folder order by 1, 2, 3, 4""" % cond, args).fetchall()
        blank = db.execute("select count(*) from light where fwhm is null" + (" and target = ?" if target else ""),
                           args).fetchone()[0] if uses_measures(where) else 0
    except (sqlite3.Error, sqlite3.Warning) as ex:
        bad_condition(ex)
    if rows:
        table(["target", "night", "site", "filter", "frames", "hours", "mean alt", "mean fwhm"],
              [[t, n, s, f, c, "%.2f" % (h or 0), "%.0f" % a if a is not None else "?", "%.2f" % w if w else "-"]
               for t, n, s, f, c, h, a, w in rows], right=(4, 5, 6, 7))
    print("%s%d frames, %.1f hours" % ("\n" if rows else "", sum(r[4] for r in rows), sum(r[5] or 0 for r in rows)))
    if blank:
        print("%d frames were left out of the comparison because Siril hasn't measured them yet." % blank)


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(prog="astro-index", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--archive", default=os.environ.get("ASTRO_ARCHIVE") or "/Volumes/Astro")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("update", parents=[common])
    p.add_argument("--rebuild", action="store_true")
    p = sub.add_parser("hours", parents=[common])
    p.add_argument("target", nargs="?")
    p = sub.add_parser("find", parents=[common])
    p.add_argument("target", nargs="?")
    p.add_argument("--where")
    p.add_argument("--files", action="store_true")
    p = sub.add_parser("goal", parents=[common])
    p.add_argument("target")
    p.add_argument("filter")
    p.add_argument("hours", type=float)
    p.add_argument("--site", default="")
    p = sub.add_parser("goals", parents=[common])
    p.add_argument("target", nargs="?")
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("--") and argv[0] != "--help":
        argv.insert(0, "update")
    a = ap.parse_args(argv)
    if not os.path.isdir(os.path.join(a.archive, "Targets")):
        die("archive not found: %s (set ASTRO_ARCHIVE or use --archive)" % a.archive)
    target = resolve(a.archive, a.target) if getattr(a, "target", None) else None

    if a.cmd == "goal":
        if not 0 <= a.hours < 10000:
            die("hours must be 0 or more")
        f, site = filter_name(a.filter), site_name(a.site) if a.site else ""
        goals = [g for g in read_goals(a.archive) if (g[0], g[1], g[3]) != (target, f, site)]
        if a.hours:
            goals.append((target, f, a.hours, site))
        os.makedirs(os.path.join(a.archive, "_tools"), exist_ok=True)
        write_goals(a.archive, goals)
    db = connect(a.archive, getattr(a, "rebuild", False))
    try:
        added, removed = update(db, a.archive)
    except KeyboardInterrupt:
        sys.exit("\nStopped. What was read is kept; run it again to carry on.")
    if a.cmd == "update":
        n, h, m = db.execute("select count(*), coalesce(sum(hours), 0), coalesce(sum(fwhm is not null), 0) from light").fetchone()
        print("%d frames added, %d removed. The index holds %d frames (%.1f hours), %d of them measured by Siril."
              % (added, removed, n, h, m))
    elif a.cmd == "hours":
        show_hours(db, target)
    elif a.cmd in ("goal", "goals"):
        show_goals(db, a.archive, target)
    else:
        db.close()
        find(a.archive, target, a.where, a.files)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:              # e.g. astro-index find --files | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
