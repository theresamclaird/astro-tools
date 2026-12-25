#!/usr/bin/env python3
"""astro-moon: stack a video of the Moon into one sharp, clean image.

  astro-moon [VIDEO | NIGHT] [--keep PCT] [--max-frames N] [--scale 1|2]
             [--sharpen none|light|normal|strong] [--bayer auto|none|PATTERN]
             [--out DIR] [--overwrite] [--dry-run]

  VIDEO    a video file (.mp4, .avi, .mov)
  NIGHT    a night folder of the Moon in the archive, or the start of its name
           (2026-12-23); every video in it is stacked, each on its own.
           Default: the newest night that has a video
  --keep   percentage of the frames to stack, sharpest first (default 35)
  --max-frames  never stack more than this (default 1500)
  --scale  size of the result relative to the video (default 2; the frames' small
           shifts carry a little detail finer than one pixel)
  --sharpen  deconvolution strength (default normal). "strong" can draw a false
           bright line along the Moon's edge
  --bayer  RAW recordings only: colour pattern GRBG, RGGB, BGGR or GBRG, or none.
           auto (default) detects undebayered video and assumes the Seestar's GRBG.
           If the Moon comes out orange or blue, try the others
  --out    where to write (default: the Moon's processing/<night>/ folder, or beside
           a video that isn't in the archive)

What it does:
  1. measures every frame: position, sharpness, brightness; leaves out frames where
     the Moon touches the edge or is dimmed by cloud
  2. keeps the sharpest, and lines each one up with the best (shift and rotation)
  3. lines up small patches separately, which takes out the shimmer of the air
  4. averages them, evening out brightness and colour drift
  5. sharpens, easing off at the Moon's edge

Writes, for each video:
  <name>_moon.tif              finished, 16-bit
  <name>_moon_unsharpened.tif  the plain stack, 16-bit, to sharpen yourself
  <name>_moon.jpg              for viewing and sharing
  <name>_moon.txt              settings and measurements
"""
import argparse, concurrent.futures as cf, glob, os, re, sys, tempfile, time
import numpy as np
try:
    import cv2
except ImportError:
    sys.exit("astro-moon needs OpenCV. Run ./install.sh in the astro-tools folder to add it.")

VIDEO = (".mp4", ".avi", ".mov")
BAYER = {"GRBG": cv2.COLOR_BayerGB2BGR, "RGGB": cv2.COLOR_BayerBG2BGR,     # OpenCV names the second row
         "BGGR": cv2.COLOR_BayerRG2BGR, "GBRG": cv2.COLOR_BayerGR2BGR}
SHARPEN = {"none": None, "light": (0.9, 15), "normal": (1.1, 20), "strong": (1.3, 30)}   # sigma in video px, rounds
TILE = 64            # half the size of the patches lined up separately, and their spacing
MIN_FRAMES = 10


def die(msg):
    sys.exit("astro-moon: " + msg)


# ---------------------------------------------------------------- reading the video

def looks_bayer(f):
    """Is this frame an undebayered RAW image: no colour, but a brightness pattern every 2 pixels?"""
    if np.abs(f[::8, ::8, 0].astype(int) - f[::8, ::8, 2]).max() > 2:
        return False
    g = f[:f.shape[0] // 2 * 2, :f.shape[1] // 2 * 2, 1].astype("f4")
    lit = g > 0.3 * g.max()
    means = [g[y::2, x::2][lit[y::2, x::2]].mean() for y in (0, 1) for x in (0, 1)]
    return max(means) > 1.08 * min(means)


class Video:
    def __init__(self, path, bayer="auto"):
        self.path, self.code, self.pattern = path, None, None
        first = next(self._raw(), None)
        if first is None:
            die("can't read any frame of %s" % path)
        if bayer == "auto":
            bayer = "GRBG" if looks_bayer(first) else "none"
        if bayer != "none":
            self.pattern, self.code = bayer, BAYER[bayer]

    def _raw(self, wanted=None):
        cap = cv2.VideoCapture(self.path)
        i = 0
        while cap.grab():
            if wanted is None or i in wanted:
                ok, f = cap.retrieve()
                if ok:
                    yield f if wanted is None else (i, f)
            i += 1
            if wanted is not None and i > max(wanted):
                break
        cap.release()

    def _colour(self, f):
        return cv2.cvtColor(f[:, :, 1], self.code) if self.code is not None else f

    def frames(self):
        return (self._colour(f) for f in self._raw())

    def pick(self, wanted):
        return ((i, self._colour(f)) for i, f in self._raw(set(wanted)))


# ---------------------------------------------------------------- measuring

def lit_mask(g):
    """The Moon's lit part: the largest bright area. Returns (mask, stats) or None."""
    level = np.percentile(g[g > 16], 90) if (g > 16).any() else 0
    if level < 30:
        return None
    n, lab, st, _ = cv2.connectedComponentsWithStats((g > 0.2 * level).astype("u1"))
    if n < 2:
        return None
    k = 1 + int(np.argmax(st[1:, 4]))
    return (lab == k).astype("u1"), st[k]


def measure(f):
    """[centre x, y, width, height, lit area, sharpness, brightness, touches the edge], in video pixels."""
    g = f[:, :, 1]
    s = cv2.resize(g, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    m = lit_mask(s)
    if m is None or m[1][4] < 400:
        return None
    mask, (x, y, w, h, area) = m
    edge = x == 0 or y == 0 or x + w >= s.shape[1] or y + h >= s.shape[0]
    X, Y, W, H = 4 * x, 4 * y, 4 * w, 4 * h
    d = g[Y:Y + H, X:X + W]
    inside = cv2.erode(np.pad(mask[y:y + h, x:x + w], 1), np.ones((9, 9), "u1"))[1:-1, 1:-1]
    inside = cv2.resize(inside, (d.shape[1], d.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
    if inside.sum() < 1000:
        return None
    lap = cv2.Laplacian(cv2.GaussianBlur(d, (0, 0), 1.2), cv2.CV_32F)[inside]
    mean = float(d[inside].mean())
    return [X + W / 2., Y + H / 2., W, H, 16 * area, lap.var() / mean ** 2 * 1e4, mean, edge]


def choose(M, keep, most):
    """Frame numbers to stack, and why others were left out. M: rows of measure(), NaN where there is no Moon."""
    seen = np.isfinite(M[:, 0])
    if not seen.any():
        die("no Moon found in this video")
    whole = seen & (M[:, 7] == 0)
    if whole.sum() < MIN_FRAMES:
        die("the Moon touches the edge of the picture in nearly every frame")
    area, bright = np.median(M[whole, 4]), np.median(M[whole, 6])
    steady = whole & (abs(M[:, 4] / area - 1) < .05) & (abs(M[:, 6] / bright - 1) < .3)
    n = min(most, max(MIN_FRAMES, int(round(steady.sum() * keep / 100.))))
    idx = np.flatnonzero(steady)
    idx = np.sort(idx[np.argsort(-M[idx, 5])[:n]])
    if len(idx) < MIN_FRAMES:
        die("only %d usable frames" % len(idx))
    return idx, {"no Moon": int((~seen).sum()), "cut off by the edge": int((seen & ~whole).sum()),
                 "dimmed or changing": int((whole & ~steady).sum())}


# ---------------------------------------------------------------- lining up

def detail(g):
    g = g.astype("f4")
    return cv2.GaussianBlur(g, (0, 0), 1.0) - cv2.GaussianBlur(g, (0, 0), 8)


def rigid(ref, img, start):
    """Shift and rotation of img against ref (both quarter size), starting from a nearby frame's; None if it fails."""
    try:
        cc, w = cv2.findTransformECC(ref, img, start.copy(), cv2.MOTION_EUCLIDEAN,
                                     (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-6), None, 5)
    except cv2.error:
        return None
    return w if cc > .9 else None


def full_size(w):
    """The same transform for full-size pixel coordinates."""
    r = w[:, :2]
    return np.float32(np.hstack([r, (4 * w[:, 2] + 1.5 - r @ [1.5, 1.5])[:, None]]))


class Stack:
    def __init__(self, video, idx, M, scale, folder, threads):
        self.scale, self.threads = scale, threads
        self.S = S = int(np.ceil(max(M[idx, 2].max(), M[idx, 3].max()) * 1.12 / 8)) * 8
        self.F = np.lib.format.open_memmap(os.path.join(folder, "frames.npy"), "w+", "u1", (len(idx), S, S, 3))
        at = {int(i): k for k, i in enumerate(idx)}
        got = []
        for i, f in video.pick(idx):
            x, y = int(round(M[i, 0])) - S // 2, int(round(M[i, 1])) - S // 2
            x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + S, f.shape[1]), min(y + S, f.shape[0])
            out = np.zeros((S, S, 3), "u1")
            out[y0 - y:y1 - y, x0 - x:x1 - x] = f[y0:y1, x0:x1]
            self.F[at[i]] = out
            got.append(at[i])
        if len(got) < len(idx):
            die("the video changed while it was being read")
        self.sharp = M[idx, 5]

    def pool(self, fn, items):
        before = cv2.getNumThreads()
        cv2.setNumThreads(1)
        try:
            with cf.ThreadPoolExecutor(self.threads) as ex:
                for r in ex.map(fn, items):
                    yield r
        finally:
            cv2.setNumThreads(before)

    def align(self):
        """Whole-frame shift and rotation, working outward in time from the sharpest frame."""
        n = len(self.F)
        small = [cv2.resize(self.F[k][:, :, 1], None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA).astype("f4")
                 for k in range(n)]
        best = int(np.argmax(self.sharp))
        W = [None] * n
        W[best] = np.eye(2, 3, dtype="f4")
        for order in (range(best + 1, n), range(best - 1, -1, -1)):
            last = W[best]
            for k in order:
                w = rigid(small[best], small[k], last)
                if w is not None:
                    W[k] = last = w
        self.ok = [k for k in range(n) if W[k] is not None]
        if len(self.ok) < MIN_FRAMES:
            die("only %d frames could be lined up" % len(self.ok))
        self.W = {k: full_size(W[k]) for k in self.ok}
        self.turn = np.ptp([np.degrees(np.arctan2(W[k][1, 0], W[k][0, 0])) for k in self.ok])
        top = sorted(self.ok, key=lambda k: -self.sharp[k])[:max(MIN_FRAMES, min(200, len(self.ok) // 4))]
        self.ref = sum(self.pool(lambda k: self.turned(k).astype("f4"), top)) / len(top)
        m = lit_mask(self.ref)
        if m is None:
            die("the first stack shows no Moon")
        self.lit = m[0]
        inside = cv2.erode(self.lit, np.ones((15, 15), "u1")) > 0
        self.level = lambda k: np.array([cv2.warpAffine(self.F[k][:, :, c], self.W[k], (self.S, self.S),
                                         flags=cv2.WARP_INVERSE_MAP)[inside].mean() for c in range(3)], "f4")
        self.level0 = self.level(best)
        self.gain = dict(zip(self.ok, self.pool(lambda k: self.level0 / np.maximum(self.level(k), 1), self.ok)))

    def turned(self, k):
        return cv2.warpAffine(self.F[k][:, :, 1], self.W[k], (self.S, self.S),
                              flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP)

    def patches(self):
        """Centres of the patches with enough Moon in them to line up."""
        at = np.arange(TILE, self.S - TILE + 1, TILE)
        return at, [(int(x), int(y)) for y in at for x in at
                    if self.lit[y - TILE:y + TILE, x - TILE:x + TILE].mean() > .5]

    def shimmer(self, k, ref, at, pts, win):
        """Local shifts of frame k against ref, on the grid of patches."""
        g = detail(self.turned(k))
        num, den = np.zeros((len(at), len(at), 2), "f4"), np.zeros((len(at), len(at)), "f4")
        for x, y in pts:
            box = np.s_[y - TILE:y + TILE, x - TILE:x + TILE]
            (dx, dy), q = cv2.phaseCorrelate(ref[box], g[box], win)
            if q > .05 and abs(dx) < 4 and abs(dy) < 4:
                j, i = (y - TILE) // TILE, (x - TILE) // TILE
                num[j, i], den[j, i] = (dx * q, dy * q), q
        mean = num.sum((0, 1)) / max(den.sum(), 1e-6)      # where there is nothing to go by
        num, den = cv2.GaussianBlur(num, (0, 0), .7), cv2.GaussianBlur(den, (0, 0), .7)
        return (num + .02 * mean) / (den + .02)[..., None]

    def run(self, ref, frames):
        """Average of the frames, each patch lined up with ref, at the output size."""
        U, T = self.scale, self.S * self.scale
        at, pts = self.patches()
        r, win = detail(ref), cv2.createHanningWindow((2 * TILE, 2 * TILE), cv2.CV_32F)
        a = (np.arange(T, dtype="f4") + .5) / U - .5
        X, Y = np.meshgrid(a, a)
        k0 = 1. / (TILE * U)
        grid = np.float32([[k0, 0, ((.5 / U - .5) - TILE) / TILE], [0, k0, ((.5 / U - .5) - TILE) / TILE]])

        def one(k):
            fl = self.shimmer(k, r, at, pts, win)
            f = cv2.warpAffine(fl, grid, (T, T), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                               borderMode=cv2.BORDER_REPLICATE)
            px, py, w = X + f[..., 0], Y + f[..., 1], self.W[k]
            return cv2.remap(self.F[k], w[0, 0] * px + w[0, 1] * py + w[0, 2],
                             w[1, 0] * px + w[1, 1] * py + w[1, 2], cv2.INTER_CUBIC), k, float(np.hypot(*(fl - fl.mean((0, 1))).T).mean())
        acc, moved = np.zeros((T, T, 3), "f4"), []
        for part in range(0, len(frames), 4 * self.threads):        # in parts, so results don't pile up in memory
            for im, k, d in self.pool(one, frames[part:part + 4 * self.threads]):
                acc += im * self.gain[k]
                moved.append(d)
        return acc / len(frames), float(np.mean(moved))

    def result(self):
        """Two passes: a quick stack makes a better reference for the full one."""
        first, _ = self.run(self.ref, self.ok[::max(1, len(self.ok) // 100)])
        ref = cv2.resize(first[:, :, 1], (self.S, self.S), interpolation=cv2.INTER_AREA)
        return self.run(ref, self.ok)


# ---------------------------------------------------------------- finishing

def deconvolve(d, sigma, rounds):
    """Richardson-Lucy deconvolution for a Gaussian blur."""
    e = d.copy()
    for _ in range(rounds):
        e *= cv2.GaussianBlur(d / np.maximum(cv2.GaussianBlur(e, (0, 0), sigma), 1e-5), (0, 0), sigma)
    return e


def finish(stack, scale, sharpen):
    """(finished, unsharpened) images, BGR 0-1."""
    x = np.clip(stack, 0, 255) / 255.
    lum = x @ np.float32([.0722, .7152, .2126])
    found = lit_mask((lum * 255).astype("f4"))
    if found is None:
        die("the stack shows no Moon")
    lit = found[0]
    outline = max(cv2.findContours(lit, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)
    disk = np.zeros_like(lit)
    cv2.drawContours(disk, [outline], -1, 1, -1)
    # Distance in from the Moon's edge, in video pixels. The day-night line is an outline too, but not an edge: the
    # smallest circle around the lit part is the whole Moon at any phase (within about 5%), which tells them apart.
    depth = cv2.distanceTransform(disk, cv2.DIST_L2, 5) / scale
    (cx, cy), r = cv2.minEnclosingCircle(outline)
    yy, xx = np.mgrid[0:disk.shape[0], 0:disk.shape[1]].astype("f4")
    in_circle = (r - np.hypot(xx - cx, yy - cy)) / r
    night_side = np.clip((in_circle - .08) / .05, 0, 1)
    at_edge = lambda start, width: np.maximum(np.clip((depth - start) / width, 0, 1), night_side)

    inner = depth > 30 if (depth > 30).sum() > 1000 else depth > 3
    col = np.clip(x * (x[inner].mean() / np.maximum(x[inner].mean(0), 1e-4)), 0, 1)
    # colour from the video, faded to grey in a thin band at the edge, where lens and air leave orange and blue
    soft = lambda a: cv2.GaussianBlur(a, (0, 0), scale)
    k = at_edge(11, 20)[..., None]
    tint = soft(col) / np.maximum(soft(lum), .02)[..., None] * k + (1 - k)
    plain = np.clip(col * k + lum[..., None] * (1 - k), 0, 1)
    if SHARPEN[sharpen] is None:
        return plain, plain
    sigma, rounds = SHARPEN[sharpen]
    k = at_edge(2, 7)
    e = np.clip(deconvolve(np.clip(lum, 1e-4, 1) ** 2.2, sigma * scale, rounds), 0, 1) ** (1 / 2.2)
    e = e * k + lum * (1 - k)
    e = np.clip(e + .25 * k * (e - cv2.GaussianBlur(e, (0, 0), 6 * scale)), 0, 1)
    return np.clip(e[..., None] * tint, 0, 1), plain


# ---------------------------------------------------------------- finding videos

def videos_in(folder):
    """Videos in a night folder; when a clip has a RAW recording as well as an .mp4, only the RAW one."""
    out = {}
    for f in sorted(os.listdir(folder)):
        stem, ext = os.path.splitext(f)
        if ext.lower() in VIDEO and not f.startswith("._"):
            key = re.sub(r"-RAW$", "", stem, flags=re.I)
            if key not in out or ext.lower() == ".avi":
                out[key] = os.path.join(folder, f)
    return list(out.values())


def find(what, archive):
    """(videos, output folder or None) for a VIDEO or NIGHT argument."""
    if what and os.path.isfile(what):
        d = os.path.dirname(os.path.abspath(what))
        raw = os.path.dirname(d)
        inside = os.path.basename(raw) == "raw" and os.path.realpath(d).startswith(
            os.path.realpath(archive or os.devnull) + os.sep)
        return [what], os.path.join(os.path.dirname(raw), "processing", os.path.basename(d)) if inside else d
    if what and what.lower().endswith(VIDEO):
        die("no such video: " + what)
    if not archive or not os.path.isdir(os.path.join(archive, "Targets")):
        die("archive not found: %s (set ASTRO_ARCHIVE, or give a video file)" % archive)
    nights = [d for d in glob.glob(os.path.join(glob.escape(archive), "Targets", "Moon*", "raw", "*"))
              if os.path.isdir(d) and videos_in(d)]
    if what:
        hits = [d for d in nights if os.path.basename(d).startswith(what)]
        if len(hits) != 1:
            die("%s night of the Moon starting with '%s'%s" % (
                "more than one" if hits else "no", what,
                ": " + ", ".join(sorted(os.path.basename(d) for d in hits or nights)) if nights else ""))
        nights = hits
    if not nights:
        die("no Moon videos in %s/Targets/Moon*/raw" % archive)
    d = max(nights, key=os.path.basename)
    return videos_in(d), os.path.join(os.path.dirname(os.path.dirname(d)), "processing", os.path.basename(d))


# ---------------------------------------------------------------- main

def process(path, out, a):
    t0 = time.time()
    base = os.path.join(out, os.path.splitext(os.path.basename(path))[0] + "_moon")
    print("\n%s\n  -> %s.tif" % (path, base), flush=True)
    if os.path.exists(base + ".tif") and not a.overwrite:
        print("  already stacked (use --overwrite to redo)")
        return
    if a.dry_run:
        return
    notes = ["astro-moon %s" % time.strftime("%F %T"), "video: " + os.path.abspath(path),
             "settings: keep=%g%% max-frames=%d scale=%d sharpen=%s" % (a.keep, a.max_frames, a.scale, a.sharpen)]

    def note(s):
        print("  " + s, flush=True)
        notes.append(s)
    v = Video(path, a.bayer)
    if v.pattern:
        note("RAW recording, colour pattern %s" % v.pattern)
    M = np.array([measure(f) or [np.nan] * 8 for f in v.frames()], float)
    idx, left = choose(M, a.keep, a.max_frames)
    note("%d frames; left out: %s" % (len(M), ", ".join("%d %s" % (n, w) for w, n in left.items() if n) or "none"))
    quarter = np.histogram(idx, 4, (0, len(M)))[0]
    note("stacking the %d sharpest; from each quarter of the video: %s" % (len(idx), " ".join(map(str, quarter))))
    os.makedirs(out, exist_ok=True)
    work = os.environ.get("ASTRO_WORK")
    with tempfile.TemporaryDirectory(prefix="astro-moon-", dir=work if work and os.path.isdir(work) else None) as tmp:
        s = Stack(v, idx, M, a.scale, tmp, max(1, min(12, os.cpu_count() or 1)))
        s.align()
        note("lined up %d frames; the image turned by %.2f degrees" % (len(s.ok), s.turn))
        stack, moved = s.result()
        note("average shimmer taken out: %.2f px" % moved)
        del s.F
    done, plain = finish(stack, a.scale, a.sharpen)
    for name, im, depth in ((".tif", done, 65535), ("_unsharpened.tif", plain, 65535), (".jpg", done, 255)):
        if not cv2.imwrite(base + name, (im * depth + .5).astype("u2" if depth > 255 else "u1"),
                           [cv2.IMWRITE_JPEG_QUALITY, 95] if name == ".jpg" else []):
            die("could not write " + base + name)
    note("%d x %d pixels, %d s" % (done.shape[1], done.shape[0], time.time() - t0))
    with open(base + ".txt", "w") as f:
        f.write("\n".join(notes) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", metavar="VIDEO|NIGHT")
    ap.add_argument("--keep", type=float, default=35)
    ap.add_argument("--max-frames", type=int, default=1500)
    ap.add_argument("--scale", type=int, choices=(1, 2), default=2)
    ap.add_argument("--sharpen", choices=list(SHARPEN), default="normal")
    ap.add_argument("--bayer", choices=["auto", "none"] + list(BAYER), default="auto")
    ap.add_argument("--out")
    ap.add_argument("--archive", default=os.environ.get("ASTRO_ARCHIVE"))
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--dry-run", "-n", action="store_true")
    a = ap.parse_args(argv)
    if not 0 < a.keep <= 100:
        ap.error("--keep is a percentage, 1-100")
    if a.max_frames < MIN_FRAMES:
        ap.error("--max-frames must be at least %d" % MIN_FRAMES)
    videos, out = find(a.what, a.archive)
    for v in videos:
        process(v, a.out or out, a)
    if a.dry_run:
        print("\n(dry run: nothing done)")


if __name__ == "__main__":
    main()
