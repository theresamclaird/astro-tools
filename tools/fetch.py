#!/usr/bin/env python3
"""astro-fetch: copy the Seestar files that are not archived yet into incoming/.

    astro-fetch [SOURCE ...] [--dry-run] [--archive PATH] [--dest DIR]

SOURCE is host:path (over SSH, e.g. a Mac running the Seestar app) or a local
folder (a mounted share). Default: $ASTRO_FETCH (space-separated). For the
Seestar app on a Mac, the files the app downloads are in
  Library/Containers/com.zwoseestar.iscope/Data/Documents/LocalCache/Download
(a path relative to the home folder); each telescope has a folder named by
its serial number, holding the usual MyWorks/<target>[_sub]/ layout.

Moon, Sun and planet videos (in the <object>_video folders) are fetched too. The
app keeps those somewhere else, in Data/tmp/<serial>/..., so when SOURCE is the
app's Download folder that folder is searched as well. macOS may empty it at any
time: fetch soon after downloading a video. A video changed in the last two
minutes is left for the next run, because it may still be downloading.

What is copied: FITS files (*.fit, *.fits) that are not in the archive (same
name and size anywhere under Targets/; for videos, the same size, because
astro-ingest renames them) and not already fetched and waiting in
incoming/. Copies such as name_1.fit are skipped when name.fit has the same size.
They land in <archive>/incoming/<host or folder name>/, in the same layout as
at the source, ready for `astro-ingest <that folder>`.

How: files are listed at the source, copied in batches with tar over SSH into a
hidden partial folder, checked (size, then SHA-256 against a checksum computed
at the source), and only then moved into place. A failed batch is retried.
Nothing at the source is ever changed or deleted.

Exit status: 0 copied (or nothing new), 1 a source could not be read or files
failed to copy.
"""
import argparse
import collections
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

FITS = re.compile(r"\.fits?$", re.I)
COPY = re.compile(r"^(?P<base>.+)_\d+(?P<ext>\.fits?)$", re.I)     # name_1.fit: an extra copy
STAMP = re.compile(r"_(\d{8})-(\d{6})(?:_\d+)?\.fits?$", re.I)
VIDEO = re.compile(r"\.(mp4|avi|mov|ser)$", re.I)
# Where the Seestar app on a Mac puts deep-sky files, and where it puts videos
APP_FITS, APP_VIDEOS = "/Data/Documents/LocalCache/Download", "/Data/tmp"
BATCH_FILES, BATCH_BYTES = 300, 4 * 1024 ** 3
TRIES = 3
GB = 1e9
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15",
       "-o", "ServerAliveCountMax=8"]

# Runs at the source (macOS or Linux), in the source folder: "size<TAB>relative path" per FITS file or video.
# Only videos in a *_video folder: the app has clips of its own elsewhere.
# find -exec (not xargs) so an empty folder lists nothing instead of running stat with no arguments.
_FITS_TEST = r"-iname '*.fit' -o -iname '*.fits'"
_VIDEO_TEST = (r"-path '*_video/*' -mmin +2 \( -iname '*.mp4' -o -iname '*.avi' -o -iname '*.mov'"
               r" -o -iname '*.ser' \)")
_LIST = r"""if stat -f %%z . >/dev/null 2>&1
then find . -type f \( %(test)s \) ! -name '._*' -exec stat -f '%%z	%%N' {} +
else find . -type f \( %(test)s \) ! -name '._*' -exec stat -c '%%s	%%n' {} +; fi"""
LIST = _LIST % {"test": _FITS_TEST + " -o " + _VIDEO_TEST}
LIST_VIDEOS = _LIST % {"test": _VIDEO_TEST}
# Reads NUL-separated paths on stdin, writes a tar of them (without macOS metadata).
TAR = "COPYFILE_DISABLE=1 tar $(tar --version 2>/dev/null | grep -q bsdtar && echo --no-mac-metadata --no-xattrs) --null -T - -cf -"
# Reads NUL-separated paths on stdin, prints "sha256  path" for each.
SUMS = "if command -v sha256sum >/dev/null 2>&1; then xargs -0 sha256sum; else xargs -0 shasum -a 256; fi"


class Source:
    """A folder of Seestar files, here or on another machine over SSH."""

    def __init__(self, spec):
        self.spec = spec
        m = re.match(r"^([^/:]+):(.*)$", spec)
        if m and not os.path.exists(spec):
            self.host, path = m.group(1), m.group(2) or "."
            self.path = path[2:] if path.startswith("~/") else path
            self.name = self.host.split(".")[0]
        else:
            self.host, self.path = None, os.path.abspath(os.path.expanduser(spec))
            self.name = os.path.basename(self.path.rstrip("/")) or "local"

    def run(self, script, stdin=None, stdout=subprocess.PIPE):
        """Run a shell snippet in the source folder."""
        body = "cd %s || exit 3\n%s" % (shlex.quote(self.path), script)
        argv = SSH + [self.host, body] if self.host else ["/bin/sh", "-c", body]
        return subprocess.run(argv, input=stdin, stdout=stdout, stderr=subprocess.PIPE)

    def listing(self, script=LIST):
        r = self.run(script)
        if r.returncode == 3:
            raise RuntimeError("folder not found: %s" % self.spec)
        if r.returncode != 0 and not r.stdout:
            err = r.stderr.decode("utf-8", "replace").strip()
            if "Operation not permitted" in err:
                err += ("\n(macOS hides other apps' folders from remote logins: turn on System Settings > General >"
                        " Sharing > Remote Login (i) > Allow full disk access for remote users)")
            raise RuntimeError(err or "could not list %s" % self.spec)
        out = []
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            size, _, rel = line.partition("\t")
            if rel and size.isdigit():
                out.append((os.path.normpath(rel), int(size)))
        return out


def archived_sizes(archive):
    """name -> set of sizes of every FITS file under Targets/. All videos share the name "video"."""
    have = collections.defaultdict(set)
    for root, _, files in os.walk(os.path.join(archive, "Targets")):
        for f in files:
            if FITS.search(f) or VIDEO.search(f):
                try:
                    have["video" if VIDEO.search(f) else f].add(os.path.getsize(os.path.join(root, f)))
                except OSError:
                    pass
    return have


def plan(listing, archived, dest):
    """Which (rel, size) to copy, and counts of what was skipped and why."""
    todo, skip = [], collections.Counter()
    listed = {}
    for rel, size in listing:
        listed.setdefault(os.path.basename(rel), set()).add(size)
    for rel, size in sorted(listing):
        name = os.path.basename(rel)
        if size in archived.get("video" if VIDEO.search(name) else name, ()):
            skip["already archived"] += 1
            continue
        here = os.path.join(dest, rel)
        if os.path.isfile(here) and os.path.getsize(here) == size:
            skip["already fetched, waiting in incoming/"] += 1
            continue
        m = COPY.match(name)
        if m:
            base = m.group("base") + m.group("ext")
            if size in archived.get(base, ()) or size in listed.get(base, ()):
                skip["extra copies (name_1.fit) of the same file"] += 1
                continue
        todo.append((rel, size))
    return todo, skip


def describe(todo):
    """'NGC 281_sub   348 files  5.7 GB  night 2026-11-28' lines."""
    groups = collections.OrderedDict()
    for rel, size in todo:
        folder = os.path.basename(os.path.dirname(rel)) or "."
        m = STAMP.search(rel)
        night = ""
        if m:
            t = time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
            ts = time.mktime(t) - (86400 if t.tm_hour < 12 else 0)
            night = time.strftime("%Y-%m-%d", time.localtime(ts))
        g = groups.setdefault((folder, night), [0, 0])
        g[0] += 1
        g[1] += size
    return ["  %-24s %5d files %7.1f GB%s" % (f, n, b / GB, "  night %s" % night if night else "")
            for (f, night), (n, b) in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0]))]


def batches(todo):
    cur, size = [], 0
    for item in todo:
        if cur and (len(cur) >= BATCH_FILES or size + item[1] > BATCH_BYTES):
            yield cur
            cur, size = [], 0
        cur.append(item)
        size += item[1]
    if cur:
        yield cur


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def copy_batch(src, batch, dest, partial):
    """Copy one batch into partial/, check it, move it into dest/. Returns the list of failed rel paths."""
    shutil.rmtree(partial, ignore_errors=True)
    os.makedirs(partial)
    names = b"".join(rel.encode() + b"\0" for rel, _ in batch)
    argv = SSH + [src.host, "cd %s || exit 3\n%s" % (shlex.quote(src.path), TAR)] if src.host else \
        ["/bin/sh", "-c", "cd %s || exit 3\n%s" % (shlex.quote(src.path), TAR)]
    with tempfile.TemporaryFile() as errf:   # a file, not a pipe: lots of remote stderr can never stall the copy
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf)
        x = subprocess.Popen(["tar", "-xf", "-", "-C", partial], stdin=p.stdout, stderr=subprocess.PIPE)
        p.stdout.close()
        p.stdin.write(names)
        p.stdin.close()
        xerr = x.communicate()[1]
        p.wait()
        errf.seek(0)
        perr = errf.read()
    if p.returncode != 0 or x.returncode != 0:
        msg = (perr or xerr).decode("utf-8", "replace").strip().splitlines()
        print("    copy failed: %s" % (msg[-1] if msg else "exit %s/%s" % (p.returncode, x.returncode)), flush=True)
        return [rel for rel, _ in batch]
    sums = {}
    r = src.run(SUMS, stdin=names)
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        digest, _, rel = line.partition("  ")
        sums[os.path.normpath(rel)] = digest
    failed = []
    for rel, size in batch:
        got = os.path.join(partial, rel)
        if not os.path.isfile(got) or os.path.getsize(got) != size:
            failed.append(rel)
            continue
        if sums.get(rel) != sha256(got):
            print("    checksum mismatch: %s" % rel, flush=True)
            failed.append(rel)
            continue
        final = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(final), exist_ok=True)
        os.replace(got, final)
    shutil.rmtree(partial, ignore_errors=True)
    return failed


def app_videos(spec):
    """The folder holding the Seestar app's videos, when spec is its Download folder; else None."""
    base = spec.rstrip("/")
    return base[:-len(APP_FITS)] + APP_VIDEOS if base.endswith(APP_FITS) else None


def fetch(spec, archive, dest_root, dry_run, archived, videos_for=None):
    """videos_for: the source this one belongs to; then only videos are fetched, into that source's folder."""
    src = Source(spec)
    dest = os.path.join(dest_root, Source(videos_for).name if videos_for else src.name)
    print("=== %s  %s" % (time.strftime("%H:%M:%S"), spec), flush=True)
    try:
        listing = src.listing(LIST_VIDEOS if videos_for else LIST)
    except (RuntimeError, OSError) as ex:
        if videos_for and str(ex).startswith("folder not found"):
            print("No videos there.", flush=True)
            return {"copied": 0, "failed": 0, "bytes": 0}
        print("Could not read %s: %s" % (spec, ex), flush=True)
        return None
    todo, skip = plan(listing, archived, dest)
    total = sum(s for _, s in todo)
    print("%d %s there; skipped: %s" % (len(listing), "video(s)" if videos_for else "file(s)",
                                                 ", ".join("%d %s" % (v, k) for k, v in skip.items()) or
                                                    "none"), flush=True)
    if not todo:
        print("Nothing new at %s." % spec, flush=True)
        return {"copied": 0, "failed": 0, "bytes": 0}
    print("%s %d new file(s), %.1f GB, into %s:" % ("Would copy" if dry_run else "Copying", len(todo), total / GB, dest),
          flush=True)
    for line in describe(todo):
        print(line, flush=True)
    if dry_run:
        return {"copied": 0, "failed": 0, "bytes": 0, "would_copy": len(todo), "would_bytes": total}
    partial = os.path.join(dest, ".fetch-partial")
    done, done_b, failed, t0 = 0, 0, [], time.time()
    for batch in batches(todo):
        bad = [r for r, _ in batch]
        for attempt in range(1, TRIES + 1):
            retry = [(r, s) for r, s in batch if r in set(bad)]
            bad = copy_batch(src, retry, dest, partial)
            if not bad:
                break
            if attempt < TRIES:
                print("    retrying %d file(s) (attempt %d/%d)" % (len(bad), attempt + 1, TRIES), flush=True)
                time.sleep(5 * attempt)
        ok = [(r, s) for r, s in batch if r not in set(bad)]
        done += len(ok)
        done_b += sum(s for _, s in ok)
        failed += bad
        rate = done_b / max(1e-6, time.time() - t0) / 1e6
        print("  %s  %d/%d files, %.1f/%.1f GB  (%.0f MB/s)" % (time.strftime("%H:%M:%S"), done, len(todo),
                                                               done_b / GB, total / GB, rate), flush=True)
    shutil.rmtree(partial, ignore_errors=True)
    print("Fetched and verified %d file(s), %.1f GB, into %s." % (done, done_b / GB, dest), flush=True)
    if failed:
        print("FAILED (%d), not copied - run astro-fetch again to retry:" % len(failed), flush=True)
        for rel in failed[:20]:
            print("  " + rel, flush=True)
    return {"copied": done, "failed": len(failed), "bytes": done_b}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Copy Seestar files that are not archived yet into incoming/.")
    ap.add_argument("sources", nargs="*", help="host:path or folder (default $ASTRO_FETCH)")
    ap.add_argument("--dry-run", "-n", action="store_true", help="show what would be copied, copy nothing")
    ap.add_argument("--archive", default=os.environ.get("ASTRO_ARCHIVE"), help="the archive (default $ASTRO_ARCHIVE)")
    ap.add_argument("--dest", help="where to put the files (default <archive>/incoming)")
    a = ap.parse_args(argv)
    sources = a.sources or os.environ.get("ASTRO_FETCH", "").split()
    if not sources:
        sys.exit("Nothing to fetch from: give a SOURCE or set ASTRO_FETCH in ~/.config/astro-tools/config.")
    if not a.archive or not os.path.isfile(os.path.join(a.archive, "MANIFEST.sha256")):
        sys.exit("Archive not found at %s (no MANIFEST.sha256). Is the drive mounted?" % a.archive)
    dest_root = a.dest or os.path.join(a.archive, "incoming")
    archived = archived_sizes(a.archive)
    results = []
    for s in sources:
        results.append(fetch(s, a.archive, dest_root, a.dry_run, archived))
        if app_videos(s) and results[-1] is not None:
            results.append(fetch(app_videos(s), a.archive, dest_root, a.dry_run, archived, videos_for=s))
    copied = sum(r["copied"] for r in results if r)
    if a.dry_run:
        print("\nDry run: nothing was copied.")
    elif copied:
        print("\nNext: astro-ingest %s" % dest_root)
    return 1 if any(r is None or r["failed"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
