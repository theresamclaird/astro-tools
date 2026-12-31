#!/usr/bin/env python3
"""astro-clean: delete source copies of files that are archived and backed up.

    astro-clean [SOURCE ...] [--dry-run] [--yes] [--archive PATH] [--even-if-app-running]

Once Seestar files are ingested and backed up, the copies they came from (in
incoming/, in the Seestar app's download cache on a Mac, on a telescope) only
take up space. astro-clean deletes a file there only when both hold:

  1. Same file: its SHA-256, computed where the file is, equals the
     MANIFEST.sha256 entry of an archived file with the same name (for an extra
     copy such as name_1.fit, of name.fit; for a video under the Seestar app's
     random ID, which astro-ingest renames, of any archived file).
  2. Backed up: that archived file is older than the start of the last
     complete, verified backup to $ASTRO_NAS.

Everything else is kept and listed with the reason. Folders are kept, except
that emptied folders inside incoming/ are removed.

SOURCE is a folder, or host:path over SSH. Default: <archive>/incoming and each
$ASTRO_FETCH source. Never inside the archive itself (except incoming/).
A Mac source is skipped while the Seestar app is open there (it may be
downloading); use --even-if-app-running to clean anyway.

Asks before deleting unless --yes. Exit status: 0 done (or nothing to do),
1 errors, 2 cancelled at the question.
"""
import argparse
import collections
import hashlib
import os
import re
import shlex
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "dashboard"))
import fetch           # noqa: E402  (Source: local folder or host:path over SSH)
import archive_index   # noqa: E402  (backup logs)

COPY = re.compile(r"^(?P<base>.+)_\d+(?P<ext>\.[A-Za-z]+)$")
APPVIDEO = re.compile(r"^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\.(mp4|avi|mov|ser)$")
JUNK = {".DS_Store", "Thumbs.db"}
GB = 1e9
# Runs at the source: "size<TAB>path" for every file (not macOS ._ files).
# find -exec (not xargs) so an empty folder lists nothing instead of running stat with no arguments.
LIST_ALL = r"""if stat -f %z . >/dev/null 2>&1; then find . -type f ! -name '._*' -exec stat -f '%z	%N' {} +
else find . -type f ! -name '._*' -exec stat -c '%s	%n' {} +; fi"""
# Reads NUL-separated relative paths on stdin and deletes them, printing each one removed (any shell).
DELETE = "xargs -0 rm -f -v --"
APP_RUNNING = "ps -axo comm 2>/dev/null | grep -i -E 'seestar|iscope' | grep -v grep | head -1"


def manifest_index(archive):
    """name -> {sha256: archived path} for every manifest entry."""
    idx = collections.defaultdict(dict)
    with open(os.path.join(archive, "MANIFEST.sha256"), encoding="utf-8", errors="replace") as fh:
        for line in fh:
            h, _, p = line.rstrip("\n").partition("  ")
            if p:
                idx[os.path.basename(p)][h] = p
    return idx


def backed_up_until(archive, nas):
    """Start time of the last complete, verified backup to nas (None if none)."""
    runs = archive_index.parse_backups(archive, nas)["runs"]
    ok = [r for r in runs if r["dest"] == nas and r["status"] == "ok"]
    return ok[0]["start"] if ok else None


def classify(files, sums, idx, archive, until):
    """Sort (rel, size) files into delete / keep-with-reason."""
    delete, keep = [], collections.defaultdict(list)
    for rel, size in files:
        name = os.path.basename(rel)
        if name in JUNK:
            continue                           # Finder/Explorer clutter: neither archived nor worth listing
        h = sums.get(rel)
        if h is None:
            keep["could not be read"].append(rel)
            continue
        entry = idx.get(name, {}).get(h)
        if entry is None:
            m = COPY.match(name)
            if m:
                entry = idx.get(m.group("base") + m.group("ext"), {}).get(h)
        if entry is None and APPVIDEO.match(name):
            entry = next((hs[h] for hs in idx.values() if h in hs), None)
        if entry is None:
            reason = "same name in the archive but different contents" if name in idx else "not in the archive"
            keep[reason].append(rel)
            continue
        try:
            archived_at = os.stat(os.path.join(archive, entry)).st_ctime
        except OSError:
            keep["in the manifest but missing from the archive"].append(rel)
            continue
        if until is None or archived_at > until:
            keep["archived but not yet backed up (run astro-backup)"].append(rel)
            continue
        delete.append((rel, size))
    return delete, keep


def local_sums(root, rels):
    out = {}
    for rel in rels:
        h = hashlib.sha256()
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                for b in iter(lambda: fh.read(1 << 22), b""):
                    h.update(b)
        except OSError:
            continue
        out[rel] = h.hexdigest()
    return out


def remote_sums(src, rels):
    out = {}
    names = b"".join(r.encode() + b"\0" for r in rels)
    r = src.run(fetch.SUMS.replace("xargs -0", "xargs -0 -n 50 -P 4"), stdin=names)
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        digest, _, rel = line.partition("  ")
        out[os.path.normpath(rel)] = digest
    return out


def clean_source(spec, archive, idx, until, dry_run, ask, even_if_app_running):
    src = fetch.Source(spec)
    print("=== %s  %s" % (time.strftime("%H:%M:%S"), spec), flush=True)
    if not src.host:
        real, arc = os.path.realpath(src.path), os.path.realpath(archive)
        inc = os.path.join(arc, "incoming")
        if (real == arc or real.startswith(arc + os.sep)) and not (real == inc or real.startswith(inc + os.sep)):
            print("Refusing: %s is inside the archive (only incoming/ may be cleaned)." % spec, flush=True)
            return None
        if not os.path.isdir(src.path):
            print("Nothing there (%s is not a folder)." % spec, flush=True)
            return {"deleted": 0}
    else:
        app = src.run(APP_RUNNING).stdout.decode().strip()
        if app and not even_if_app_running:
            print("Skipped: the Seestar app is open on %s (it may be downloading). Quit it and run again." % src.host,
                  flush=True)
            return {"deleted": 0, "skipped": True}
    r = src.run(LIST_ALL)
    if r.returncode == 3 or (r.returncode != 0 and not r.stdout):
        print("Could not read %s: %s" % (spec, r.stderr.decode("utf-8", "replace").strip()[-300:]), flush=True)
        return None
    files = []
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        size, _, rel = line.partition("\t")
        if rel and size.isdigit():
            files.append((os.path.normpath(rel), int(size)))
    if not files:
        print("Nothing there.", flush=True)
        return {"deleted": 0}
    rels = [rel for rel, _ in files if os.path.basename(rel) not in JUNK]
    if not rels:
        print("Nothing there.", flush=True)
        return {"deleted": 0}
    print("Checking %d file(s), %.1f GB, against the archive..." % (len(files), sum(s for _, s in files) / GB),
          flush=True)
    sums = remote_sums(src, rels) if src.host else local_sums(src.path, rels)
    delete, keep = classify(files, sums, idx, archive, until)
    size = sum(s for _, s in delete)
    for reason, rs in keep.items():
        print("Keeping %d: %s" % (len(rs), reason), flush=True)
        for rel in rs[:10]:
            print("    " + rel, flush=True)
        if len(rs) > 10:
            print("    ... and %d more" % (len(rs) - 10), flush=True)
    if not delete:
        print("Nothing to delete at %s." % spec, flush=True)
        return {"deleted": 0, "kept": sum(len(v) for v in keep.values())}
    print("%s %d file(s), %.1f GB: archived (same SHA-256) and backed up." %
          ("Would delete" if dry_run else "Deleting", len(delete), size / GB), flush=True)
    if dry_run:
        return {"deleted": 0, "would_delete": len(delete), "would_bytes": size}
    if ask:
        try:
            if input("Delete these %d file(s) at %s? [y/N] " % (len(delete), spec)).strip().lower() not in ("y", "yes"):
                print("Cancelled; nothing deleted.")
                return {"deleted": 0, "cancelled": True}
        except EOFError:
            print("\nCancelled (no answer); nothing deleted. Use --yes to skip the question.")
            return {"deleted": 0, "cancelled": True}
    for rel, _ in delete:          # never anything but a plain relative path under the source
        if os.path.isabs(rel) or rel.split(os.sep)[0] == ".." or "/../" in rel:
            raise SystemExit("refusing odd path: %r" % rel)
    if src.host:
        names = b"".join(rel.encode() + b"\0" for rel, _ in delete)
        n = sum(1 for line in src.run(DELETE, stdin=names).stdout.decode("utf-8", "replace").splitlines() if line.strip())
    else:
        n = 0
        for rel, _ in delete:
            try:
                os.remove(os.path.join(src.path, rel))
                n += 1
            except OSError as ex:
                print("    could not delete %s: %s" % (rel, ex), flush=True)
        # Only inside incoming/: drop clutter, then the folders this emptied (the source folder itself stays).
        # Elsewhere (a telescope, an app cache) the folder layout belongs to the device or app and is kept.
        inc = os.path.join(os.path.realpath(archive), "incoming")
        real = os.path.realpath(src.path)
        walk = os.walk(src.path, topdown=False) if real == inc or real.startswith(inc + os.sep) else []
        for root, dirs, fs in walk:
            if all(f in JUNK for f in fs) and root != src.path:
                for f in fs:
                    try:
                        os.remove(os.path.join(root, f))
                    except OSError:
                        pass
                try:
                    os.rmdir(root)
                except OSError:
                    pass
    print("Deleted %d file(s), %.1f GB, at %s." % (n, size / GB, spec), flush=True)
    return {"deleted": n, "bytes": size, "failed": len(delete) - n}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Delete source copies of files that are archived and backed up.")
    ap.add_argument("sources", nargs="*", help="folders or host:path (default: incoming/ and $ASTRO_FETCH)")
    ap.add_argument("--dry-run", "-n", action="store_true", help="show what would be deleted, delete nothing")
    ap.add_argument("--yes", "-y", action="store_true", help="don't ask before deleting")
    ap.add_argument("--archive", default=os.environ.get("ASTRO_ARCHIVE"), help="the archive (default $ASTRO_ARCHIVE)")
    ap.add_argument("--nas", default=os.environ.get("ASTRO_NAS"), help="the backup that must cover a file ($ASTRO_NAS)")
    ap.add_argument("--even-if-app-running", action="store_true", help="clean a Mac source even with the Seestar app open")
    a = ap.parse_args(argv)
    if not a.archive or not os.path.isfile(os.path.join(a.archive, "MANIFEST.sha256")):
        sys.exit("Archive not found at %s (no MANIFEST.sha256). Is the drive mounted?" % a.archive)
    if not a.nas:
        sys.exit("No backup destination: set ASTRO_NAS (only files backed up there are deleted).")
    sources = a.sources or [os.path.join(a.archive, "incoming")] + os.environ.get("ASTRO_FETCH", "").split()
    until = backed_up_until(a.archive, a.nas)
    print("Last verified backup to %s: %s" % (a.nas, time.strftime("%Y-%m-%d %H:%M", time.localtime(until))
                                              if until else "none - nothing can be deleted"), flush=True)
    idx = manifest_index(a.archive)
    results = [clean_source(s, a.archive, idx, until, a.dry_run, not a.yes and not a.dry_run, a.even_if_app_running)
               for s in sources]
    if a.dry_run:
        print("\nDry run: nothing was deleted.")
    if any(r and r.get("cancelled") for r in results):
        return 2
    return 1 if any(r is None or r.get("failed") for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
