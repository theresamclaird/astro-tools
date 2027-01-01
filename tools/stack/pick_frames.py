#!/usr/bin/env python3
"""Choose the frames astro-stack stacks: by night, exposure and any astro-index condition.

  pick_frames.py --archive DIR --target DIR --nights GLOB --min-frames N --out DIR
                 [--exposure S[,S...]] [--where CONDITION]

Prints tab-separated lines for astro-stack:
  NOTE   text                              something to tell the user
  KEY    scope_filter                      e.g. S30-TX_LP; one per selection, or this stops
  EXP    seconds  frames                   an exposure in the selection, shortest first
  OTHER  seconds                           an exposure in these nights that was not asked for
  NIGHT  name  id  frames  KiB  seconds    a selected night (seconds = integration time)
and writes OUT/<name>.list, the selected files of each night, each ended by a NUL.

A night's id is its name when every frame in it is selected, else name#digest, where the
digest stands for exactly the files selected. astro-stack stores and reuses batch masters
by these ids, so a selection made again, however it is worded, is recognized, and one
that differs by a single frame is not taken for the same.

Exits with 3 when nothing is selected.
"""
import argparse, collections, fnmatch, hashlib, os, re, sys

EXPOSURE = re.compile(r"_([0-9.]+)s_[A-Za-z0-9]+_\d{8}-\d{6}\.fit$")
NIGHT = re.compile(r"^\d{4}-\d{2}-\d{2}_")


def exposure(name):
    m = EXPOSURE.search(name)
    try:
        return float(m.group(1)) if m else 10.0       # as astro-stack has always assumed
    except ValueError:
        return 10.0


def out(*fields):
    print("\t".join(str(f) for f in fields))


def matching(archive, target, where):
    """(files that meet the condition, files not measured by Siril or None), as paths from the archive."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import index
    index.update(index.connect(archive), archive)
    return index.matching(archive, target, where)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--nights", required=True)
    ap.add_argument("--min-frames", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--exposure", default="")
    ap.add_argument("--where", default="")
    a = ap.parse_args()
    try:
        wanted = {float(e.strip().rstrip("s")) for e in a.exposure.split(",") if e.strip()}
    except ValueError:
        sys.exit("--exposure takes seconds, e.g. 30 or 10,30 (not '%s')" % a.exposure)
    raw, target = os.path.join(a.target, "raw"), os.path.basename(a.target)

    nights = {}
    for name in sorted(os.listdir(raw)):
        if fnmatch.fnmatchcase(name, a.nights) and not name.startswith(".") and os.path.isdir(os.path.join(raw, name)):
            nights[name] = sorted(f for f in os.listdir(os.path.join(raw, name))
                                  if f.endswith(".fit") and not f.startswith("."))
    chosen = {n: list(files) for n, files in nights.items()}
    if a.where:
        ok, unmeasured = matching(a.archive, target, a.where)
        path = lambda n, f: "Targets/%s/raw/%s/%s" % (target, n, f)
        if unmeasured:
            blank = sum(path(n, f) in unmeasured and path(n, f) not in ok for n, files in nights.items() for f in files
                        if not wanted or exposure(f) in wanted)
            if blank:
                out("NOTE", "WARNING: %d frame(s) are left out because Siril hasn't measured them yet. Stack these nights "
                            "once without that condition (or run astro-frame-stats) to measure them." % blank)
        chosen = {n: [f for f in files if path(n, f) in ok] for n, files in chosen.items()}

    # Each exposure counts on its own: a few test shots of another length are left out of a night.
    seen, picked = collections.Counter(), {}
    for n, files in chosen.items():
        by = collections.defaultdict(list)
        for f in files:
            by[exposure(f)].append(f)
        keep = []
        for e, fs in sorted(by.items()):
            label = "%-34s %6d frames%s" % (n, len(fs), " of %g s" % e if len(by) > 1 or wanted else "")
            if len(fs) < a.min_frames:
                if not wanted or e in wanted:
                    out("NOTE", "  skip  %s (fewer than %d)" % (label, a.min_frames))
                continue
            seen[e] += len(fs)
            if not wanted or e in wanted:
                keep += fs
        if not files and nights[n]:
            out("NOTE", "  skip  %-34s %6d frames meet the condition" % (n, 0))
        if keep:
            picked[n] = sorted(keep)
    if not picked:
        print("No frames selected." + (" These nights have exposures of %s s." % ", ".join("%g" % e for e in sorted(seen))
                                       if wanted and seen else ""), file=sys.stderr)
        sys.exit(3)

    keys = {}
    for n in picked:
        keys.setdefault(re.sub(r"_mosaic", "", NIGHT.sub("", n), count=1), n)
    if len(keys) > 1:
        sys.exit("Mixed scope/filter: %s. They record different light, so stack each on its own: use --nights, e.g. "
                 "--nights '*_%s'." % (", ".join("%s is %s" % (n, k) for k, n in keys.items()), sorted(keys)[0]))
    out("KEY", next(iter(keys)))
    for e in sorted(seen):
        if not wanted or e in wanted:
            out("EXP", "%g" % e, seen[e])
        else:
            out("OTHER", "%g" % e)
    for n, files in picked.items():
        ident = n
        if files != nights[n]:
            ident += "#" + hashlib.sha1("\n".join(files).encode()).hexdigest()[:8]
        folder = os.path.join(raw, n)
        size = sum(os.path.getsize(os.path.join(folder, f)) for f in files)
        with open(os.path.join(a.out, n + ".list"), "wb") as fh:
            fh.write(b"".join(os.fsencode(os.path.join(folder, f)) + b"\0" for f in files))
        out("NIGHT", n, ident, len(files), size // 1024, "%d" % round(sum(exposure(f) for f in files)))


if __name__ == "__main__":
    main()
