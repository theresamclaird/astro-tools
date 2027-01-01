"""The dashboard's Stack page: choose frames by criteria, see what is left, and stack them.

A selection is a rule, not a list of files: when new nights arrive, the same rule takes them in.

  {"target": "M31_Andromeda-Galaxy", "group": "S30-TX_IRCUT",     scope, site and filter: what one stack can hold
   "exposures": [30.0],        seconds; empty = all, each in a stack of its own
   "alt_min": 45,              degrees above the horizon, or null
   "moon": "any" | "down",
   "fwhm_max": 3.2,            pixels, or null; frames Siril hasn't measured yet are kept
   "from": "2026-12-01", "to": null,                                nights, both included
   "skip": ["2026-12-09"],     nights left out by hand
   "min_frames": 50}           a night with fewer frames of an exposure than this is left out

The page filters the frames it was sent while you drag; what runs is the astro-stack command made here, from
the same criteria after every value was checked. Frame facts come from astro-index's table. Saved selections
are in <archive>/_tools/selections.json, which astro-backup copies.
"""
import datetime
import hashlib
import json
import os
import re
import shlex
import sqlite3
import sys
import threading
import time
import zoneinfo

from jobs import JobError, scope_filter

SELECTIONS = os.path.join("_tools", "selections.json")
NIGHT = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GROUP = re.compile(r"^[A-Za-z0-9]+(-[A-Za-z0-9]+)?(_[A-Za-z0-9]+)?$")
STALE = 60.0                    # seconds before the folders are looked at again


def table():
    """tools/index.py, which needs more of the repo than the dashboard's own folder (the Docker image lacks it)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.dirname(here) not in sys.path:
        sys.path.append(os.path.dirname(here))
    try:
        import index
        return index
    except ImportError:
        return None


# ---------------------------------------------------------------- criteria

def clean(c):
    """The criteria with every value checked, or JobError. Nothing that isn't checked here reaches a command."""
    if not isinstance(c, dict):
        raise JobError("No selection given.")

    def number(key, lo, hi):
        v = c.get(key)
        if v is None or v == "":
            return None
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise JobError("%s must be a number." % key)
        if not lo <= v <= hi:                              # also refuses NaN
            raise JobError("%s must be from %g to %g." % (key, lo, hi))
        return round(v, 2)

    def night(v):
        if not isinstance(v, str) or not NIGHT.match(v):
            raise JobError("Nights are written like 2026-12-31.")
        return v

    target, group = c.get("target"), c.get("group")
    if not isinstance(target, str) or not target:
        raise JobError("No target given.")
    if not isinstance(group, str) or not GROUP.match(group):
        raise JobError("No scope and filter given.")
    if c.get("moon", "any") not in ("any", "down"):
        raise JobError("moon must be any or down.")
    try:
        exposures = sorted({float(e) for e in c.get("exposures") or []})
    except (TypeError, ValueError):
        raise JobError("Exposures must be numbers of seconds.")
    if not all(0 < e <= 3600 for e in exposures):
        raise JobError("Exposures must be numbers of seconds.")
    skip = c.get("skip") or []
    if not isinstance(skip, list):
        raise JobError("skip must be a list of nights.")
    least = number("min_frames", 1, 9000)
    return {"target": target, "group": group, "exposures": exposures, "alt_min": number("alt_min", 0, 90) or None,
            "moon": c.get("moon", "any"), "fwhm_max": number("fwhm_max", 0.1, 100),
            "from": night(c["from"]) if c.get("from") else None, "to": night(c["to"]) if c.get("to") else None,
            "skip": sorted({night(n) for n in skip}), "min_frames": 50 if least is None else int(least)}


def condition(c):
    """The criteria that differ frame by frame, as an astro-index condition ('' when there are none)."""
    out = []
    if c["from"]:
        out.append("night >= '%s'" % c["from"])
    if c["to"]:
        out.append("night <= '%s'" % c["to"])
    if c["skip"]:
        out.append("night not in (%s)" % ", ".join("'%s'" % n for n in c["skip"]))
    if c["alt_min"] is not None:
        out.append("altitude >= %g" % c["alt_min"])
    if c["moon"] == "down":
        out.append("moon_alt < 0")
    if c["fwhm_max"] is not None:
        out.append("(fwhm is null or fwhm <= %g)" % c["fwhm_max"])
    return " and ".join(out)


def nights_glob(group):
    """The raw/ folders of one scope, site and filter, mosaics included, as astro-stack --changed picks them."""
    scope, _, filt = group.partition("_")
    return "????-??-??_%s_*%s" % (scope, filt) if filt else "????-??-??_%s" % scope


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")


def arguments(c, name="", available=(), today=None):
    """What to give astro-stack for these criteria. `available`: the exposures these nights hold."""
    args, where = [c["target"], "--nights", nights_glob(c["group"])], condition(c)
    some = [e for e in c["exposures"] if not available or e in available]
    if c["exposures"] and not some:
        raise JobError("These nights have no frames of %s s." % ", ".join("%g" % e for e in c["exposures"]))
    if some and set(some) != set(available):
        args += ["--exposure", ",".join("%g" % e for e in some)]
    else:
        some = []
    if where:
        args += ["--where", where]
    if c["min_frames"] != 50:
        args += ["--min-frames", str(c["min_frames"])]
    if name and slug(name):
        # A digest of the rule keeps a changed selection from replacing the stack the old one made the same day.
        # astro-stack puts the exposure in place of "all" when it makes one stack for each.
        rule = hashlib.sha1(json.dumps({k: v for k, v in c.items() if k != "target"}, sort_keys=True).encode()).hexdigest()[:4]
        what = "%gs" % some[0] if len(some) == 1 else "all"
        args += ["--name", "%s_siril-%s-%s-%s_%s" % (today or time.strftime("%Y-%m-%d"), what, slug(name), rule, c["group"])]
    return args


def command(args):
    """The line to paste in a terminal. A condition has quotes of its own, so it goes in double ones."""
    return "astro-stack " + " ".join('"%s"' % a if "'" in a and not re.search(r'["$`\\!]', a) else shlex.quote(a) for a in args)


# ---------------------------------------------------------------- the frame table

class Table:
    """astro-index's table, brought up to date in the background when this dashboard may write to the archive."""

    def __init__(self, archive):
        self.archive, self.lock = archive, threading.Lock()
        self.at, self.busy, self.error = 0.0, False, ""

    def refresh(self, write):
        """Look for new frames, unless that was done a moment ago. Returns True while it is going on."""
        with self.lock:
            if not write or table() is None or self.busy or time.time() - self.at < STALE:
                return self.busy
            self.busy = True
        worker = threading.Thread(target=self._update, daemon=True)
        worker.start()
        worker.join(0.4)                                   # nothing new takes a moment: then the answer is complete
        return self.busy

    def _update(self):
        index, db = table(), None
        try:
            db = index.connect(self.archive)
            index.update(db, self.archive, quiet=True)
            self.error = ""
        except (OSError, sqlite3.Error, SystemExit) as ex:
            self.error = str(ex)
        finally:
            if db:
                db.close()
            self.at, self.busy = time.time(), False

    def open(self):
        """The table for reading, or JobError saying why there is none."""
        index = table()
        if index is None:
            raise JobError("This dashboard was installed without astro-index, so it can't choose frames.", 503)
        try:
            db = index.read_only(self.archive)
            if db.execute("pragma user_version").fetchone()[0] != index.VERSION:
                db.close()
                raise sqlite3.Error("out of date")
            return db
        except sqlite3.Error:
            raise JobError("There is no table of frames yet. " + (self.error or "Run astro-index on the archive computer to make it."), 503)


def noon(night, zone):
    """Local noon before a night, as seconds since 1970."""
    try:
        tz = zoneinfo.ZoneInfo(zone) if zone else None
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        tz = None
    return datetime.datetime.strptime(night + " 12", "%Y-%m-%d %H").replace(tzinfo=tz).timestamp()


def frames(db, target, sites):
    """Every light frame of a target, by night folder, as columns: seconds after local noon, exposure, altitude,
    Moon altitude and star size. Numbers are as the table has them, so the page and astro-stack agree."""
    out = {}
    rows = db.execute("select folder, night, site, scope, filter, mosaic, time, exposure, altitude, moon_alt, fwhm "
                      "from light where target = ? order by folder, time", (target,))
    for folder, night, site, scope, filt, mosaic, when, exposure, alt, moon, fwhm in rows:
        f = out.get(folder)
        if f is None:
            tag = "" if site == "home" else site
            name = folder.rsplit("/", 1)[1]
            f = out[folder] = {"id": name, "night": night, "group": scope_filter(name), "site": tag, "scope": scope,
                               "filter": filt, "mosaic": bool(mosaic), "t": [], "exp": [], "alt": [], "moon": [], "fwhm": [],
                               "_noon": noon(night, sites.get(tag, {}).get("tz"))}
        try:
            start = datetime.datetime.fromisoformat(when[:19]).replace(tzinfo=datetime.timezone.utc).timestamp()
            f["t"].append(int(start - f["_noon"]))
        except (TypeError, ValueError):
            f["t"].append(None)
        f["exp"].append(exposure)
        f["alt"].append(alt)
        f["moon"].append(moon)
        f["fwhm"].append(fwhm)
    for f in out.values():
        del f["_noon"]
    return sorted(out.values(), key=lambda f: (f["night"], f["id"]))


def exposures(db, c):
    """The exposures, in seconds, in the nights of a selection's scope, site and filter."""
    return sorted({e for folder, e in db.execute("select distinct folder, exposure from light where target = ?", (c["target"],))
                   if e and scope_filter(folder.rsplit("/", 1)[1]) == c["group"]})


def count(db, c):
    """What astro-stack would pick: {frames, seconds, nights, by exposure, unmeasured}."""
    where, got, nights, blank = condition(c) or "1", {}, set(), 0
    for folder, night, e, n, unmeasured in db.execute(
            "select folder, night, exposure, count(*), sum(fwhm is null) from light where target = ? and (%s) "
            "group by folder, exposure" % where, (c["target"],)):
        if scope_filter(folder.rsplit("/", 1)[1]) != c["group"] or n < c["min_frames"] or not e:
            continue
        if c["exposures"] and e not in c["exposures"]:
            continue
        got[e] = got.get(e, 0) + n
        nights.add(night)
        blank += unmeasured
    return {"frames": sum(got.values()), "seconds": sum(e * n for e, n in got.items()), "nights": len(nights),
            "exposures": {"%g" % e: n for e, n in sorted(got.items())}, "unmeasured": blank if c["fwhm_max"] else 0}


def check(db, c, name=""):
    """The count and the command for criteria."""
    c = clean(c)
    out = count(db, c)
    out["command"] = command(arguments(c, name, exposures(db, c))) if out["frames"] else ""
    return out


# ---------------------------------------------------------------- saved selections

LOCK = threading.Lock()


def load(archive):
    """[{id, name, criteria, saved}], oldest first."""
    try:
        with open(os.path.join(archive, SELECTIONS), encoding="utf-8") as fh:
            found = json.load(fh)["selections"]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as ex:
        raise JobError("Can't read %s: %s" % (SELECTIONS, ex), 500)
    return [s for s in found if isinstance(s, dict) and s.get("id") and isinstance(s.get("criteria"), dict)]


def _write(archive, items):
    path = os.path.join(archive, SELECTIONS)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".partial", "w", encoding="utf-8") as fh:
        json.dump({"selections": items}, fh, indent=1)
        fh.write("\n")
    os.replace(path + ".partial", path)


def save(archive, name, criteria):
    """Save criteria under a name; the same name for the same target is replaced."""
    name = " ".join(str(name or "").split())
    if not slug(name) or len(name) > 80:
        raise JobError("Give the selection a name of up to 80 characters, with at least one letter or digit.")
    c = clean(criteria)
    with LOCK:
        items = load(archive)
        now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        same = next((s for s in items if s["criteria"].get("target") == c["target"] and s["name"].lower() == name.lower()), None)
        if same:
            same.update(name=name, criteria=c, saved=now)
        else:
            same = {"id": hashlib.sha1(("%s|%s|%s" % (c["target"], name, now)).encode()).hexdigest()[:10],
                    "name": name, "criteria": c, "saved": now}
            items.append(same)
        _write(archive, items)
    return same


def delete(archive, sid):
    with LOCK:
        items = load(archive)
        left = [s for s in items if s["id"] != sid]
        if len(left) == len(items):
            raise JobError("No such selection.", 404)
        _write(archive, left)
