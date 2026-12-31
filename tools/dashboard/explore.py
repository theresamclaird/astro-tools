"""What the dashboard's Explore page shows: when every light frame was taken, and the pictures of each target.

Frame times come from the file names (the scope's local clock, as astro-ingest uses them), so nothing is
opened except one frame per night folder, for where the telescope pointed. Folders are read again only
when they change. Nothing is written to the archive.
"""
import datetime
import math
import os
import re
import threading

import sky
from archive_index import LIGHT

DAY = 86400
MOST_VERSIONS = 8
MOST_TRIES = 3
NEARBY = 4.0          # degrees: another target this close may share the picture's stars
# Files beside a finished image that are not one: screenshots, masks, the stars or the starless half on their own
PARTS = re.compile(r"screenshot|screen shot|mask|starless|[-_ ]stars\b", re.I)


class Frames:
    """The light frames of every night folder, kept in memory by the folder's modification time."""

    def __init__(self):
        self.known, self.lock = {}, threading.Lock()

    def folder(self, archive, session):
        path = os.path.join(archive, session["path"])
        try:
            stamp = os.stat(path).st_mtime_ns
        except OSError:
            return []
        with self.lock:
            had = self.known.get(path)
        if had and had[0] == stamp:
            return had[1]
        groups, names = {}, []
        for name in os.listdir(path):
            m = LIGHT.match(name)
            if m:
                names.append(name)
                groups.setdefault((m.group("filt").upper(), float(m.group("exp"))), set()).add(
                    clock(session["night"], m.group("d"), m.group("t")))
        names.sort()
        at = sky.fits_radec(os.path.join(path, names[len(names) // 2])) if names else None
        out = []
        for (filt, exp), times in sorted(groups.items()):
            t = sorted(x for x in times if x is not None)
            if t:
                out.append({"lp": filt == "LP", "exp": exp, "at": at,
                            "t": [t[0]] + [b - a for a, b in zip(t, t[1:])]})
        with self.lock:
            self.known[path] = (stamp, out)
        return out


def clock(night, d8, t6):
    """Seconds since noon of the evening date, or None if the file is in the wrong night's folder."""
    when = datetime.datetime.strptime(d8 + t6, "%Y%m%d%H%M%S")
    s = int((when - datetime.datetime.strptime(night, "%Y-%m-%d")).total_seconds()) - DAY // 2
    return s if 0 <= s < DAY else None


def versions(target):
    """The pictures to offer for a target, best first: finished ones, then the newest Siril stack, then the
    longest Seestar stack. Each is {kind, sites, date, paths}, where paths are the files to try in turn."""
    finished, stacked, seestar = {}, [], []
    for p in target["products"]:
        def add(kind, imgs):
            return {"kind": kind, "sites": p.get("sites") or [], "date": p["date"], "paths": [i["path"] for i in imgs]}
        if p["kind"] == "seestar":
            fits = [i for i in p["images"] if i["kind"] == "fits-seestar"]
            if fits:
                seestar.append((p["seconds"], add("Seestar stack", fits)))
            continue
        done = [i for i in p["images"] if i["kind"] in ("web", "tiff") and not PARTS.search(os.path.basename(i["name"]))]
        if done:
            done.sort(key=lambda i: (i["kind"] != "web", "final" not in i["name"].lower(), -i["mtime"]))
            if p["name"] not in finished or p["kind"] == "final":     # final/<run> is the pick of processing/<run>
                finished[p["name"]] = (p["date"] or "", add("Finished image", done[:MOST_TRIES]))
        linear = [i for i in p["images"] if i["kind"] == "fits"]
        if linear:
            stacked.append((p["date"] or "", add("Siril stack", linear[:1])))
    order = lambda lst: [x[1] for x in sorted(lst, key=lambda x: x[0], reverse=True)]
    return (order(finished.values()) + order(stacked)[:1] + order(seestar)[:1])[:MOST_VERSIONS]


def apart(a, b):
    """Degrees between two places on the sky."""
    ra1, de1, ra2, de2 = map(math.radians, (a["ra"], a["dec"], b["ra"], b["dec"]))
    c = math.sin(de1) * math.sin(de2) + math.cos(de1) * math.cos(de2) * math.cos(ra1 - ra2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def references(archive, data, target, rel):
    """Stacks whose stars can place the picture `rel`: those beside it first, then the longest ones of its
    target, of any target whose nights its runs were made from, and of its neighbours on the sky."""
    own = os.path.dirname(rel)
    try:
        beside = [n for n in os.listdir(os.path.join(archive, own))
                  if n.lower().endswith((".fit", ".fits")) and not PARTS.search(n)]
    except OSError:
        beside = []
    beside.sort(key=lambda n: ("final" not in n.lower(), "_linear" not in n, n))
    out = [os.path.join(own, n) for n in beside[:3]]
    from_nights = {n.get("target") for p in target["products"] for n in p["nights"]}
    at = {c["id"]: c for c in sky.target_coords(archive, data["targets"])}
    here = at.get(target["id"])
    close = {k for k, c in at.items() if here and apart(here, c) < NEARBY}
    family = [target] + [t for t in data["targets"] if t["id"] in (from_nights | close) and t is not target]
    for t in family:
        for kind in ("fits", "fits-seestar"):
            found = [(p.get("seconds") or 0, i["path"]) for p in t["products"] for i in p["images"] if i["kind"] == kind]
            out += [path for _, path in sorted(found, reverse=True)[:2]]
    return [r for r in dict.fromkeys(out) if r != rel]


def describe(archive, data, frames):
    """Everything the page needs except the pictures themselves."""
    places = [{k: s.get(k) for k in ("tag", "name", "lat", "lon", "tz")} for s in data["sites"] if s.get("lat") is not None]
    number = {p["tag"]: i for i, p in enumerate(places)}
    usual = {t["id"]: t for t in sky.target_coords(archive, data["targets"])}
    entries, targets = [], []
    for t in data["targets"]:
        used = False
        for s in t["sessions"]:
            if s["site"] not in number:
                continue
            for g in frames.folder(archive, s):
                at = g["at"] or ((usual[t["id"]]["ra"], usual[t["id"]]["dec"]) if t["id"] in usual else None)
                if at:
                    used = True
                    entries.append({"night": s["night"], "place": number[s["site"]], "target": t["id"],
                                    "scope": s["scope"], "lp": g["lp"], "exp": g["exp"],
                                    "ra": round(at[0], 3), "dec": round(at[1], 3), "t": g["t"]})
        shown = versions(t)
        if used or shown:
            targets.append({"id": t["id"], "label": t["label"], "common": t["common"], "versions": shown})
    entries.sort(key=lambda e: (e["night"], e["place"], e["t"][0]))
    return {"places": places, "entries": entries, "targets": targets}
