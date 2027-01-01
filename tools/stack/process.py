#!/usr/bin/env python3
"""astro-process: take a stacked linear image to a stretched 16-bit TIFF with Siril,
choosing every stretch setting from the measured sky level. Every run is kept as a
numbered attempt, and a new attempt can start from an earlier one.

  astro-process TARGET [RUN] [--crop X,Y,W,H | --crop deep] [--sensor S] [--filter F]
                [--whiteref W] [--bg-degree N] [--sky TARGET] [--saturation A]
                [--dual-band | --no-dual-band] [--ha NM,WIDTH] [--oiii NM,WIDTH]
                [--desat-cyan A] [--no-sxt] [--set STEP.NAME=VALUE]... [--note TEXT]
                [--work DIR] [--dry-run] [--recipe broadband|dual-band|galaxy|nebula]
  astro-process TARGET [RUN] --attempt N [--set STEP.NAME=VALUE]... [--from STEP]
                [--edited STEP=FILE]
  astro-process TARGET --list
  astro-process TARGET [RUN] --settings

  TARGET   target folder or unique prefix (M31)
  RUN      processing/ run folder or unique prefix (default: the newest one that
           holds a *_linear.fit, e.g. 2026-10-18_siril-all; with --attempt, the
           attempt's own)

Recipes:
  --recipe broadband   star fields and anything else through the IR-cut filter (the default)
           dual-band   nebulae through the LP filter (the default for LP stacks; --dual-band
                       and --no-dual-band are short for this and broadband)
           galaxy      a galaxy through the IR-cut filter, however much of the field it fills
           nebula      a nebula through the IR-cut filter, with cleaner hydrogen from the target's
                       LP stack when that helps

Attempts:
  --attempt N  start from attempt N: its settings, with any changes you give. Only the
           steps a change affects are run again. With RUN, apply them to another stack
  --set    change one setting, e.g. --set stretch.D=2.5 (repeat for more). "auto"
           goes back to measuring it. --settings lists them all
  --from   run this step and the ones after it again even if their results are stored
  --edited use your own file as the result of a step, e.g. --edited background=my.fit
           after removing the gradient by hand in Siril, and carry on from there.
           Later attempts that start from this one keep it; "--edited none" drops it
  --note   a few words to remember the attempt by
  --list   list the target's attempts
  --settings  list the settings for this stack, and their defaults
  --work   scratch folder for the stored steps (default $ASTRO_WORK, else
           /data/astro-work). Deleting it is safe: steps are made again when needed

Shortcuts for common settings:
  --crop   (crop.area) crop rectangle in Siril's pixels, or "deep": the largest rectangle
           with nearly the lowest noise, which drops the shallow outer panels and seams
           when single-panel and mosaic nights are stacked together
           (default: trim the empty canvas edges; the galaxy recipe uses "galaxy", which is
           "deep" widened where that would cut into the galaxy)
  --sensor / --filter / --whiteref
           (color.*) SPCC settings (defaults: the sensor of the scope named in the
           stack's header, "UV/IR Block", "Average Spiral Galaxy"). Must match Siril's
           names exactly.
  --bg-degree  (background.degree) polynomial degree (default 2, dual-band 1, galaxy auto;
           0 = skip)
  --sky    (sky.level, dual-band stretch.sky) final sky brightness, 0-1 (default 0.10,
           dual-band 0.08, galaxy 0.05)
  --saturation  (saturation.amount) default 0.5, dual-band 0.3 on reds only, galaxy 0.25;
           0 = skip
  --ha / --oiii
           (color.ha, color.oiii) dual-band filter passbands, centre and width in nm
           (defaults 656.3,20 and 500.7,30)
  --desat-cyan  (saturation.desat_cyan) dual-band only: reduce cyan by this amount, 0-1
           (default 0). Tames the cyan glare of bright stars, but also mutes real OIII,
           so leave it off for nebulae that have some
  --no-sxt (stars.split=no) skip StarXTerminator even when rc-astro is installed

Steps, by the name --set, --from and --edited use. Each is saved as its own FITS in the
scratch folder, so you can open any of them in Siril:
  crop        01_crop       given rectangle, or trimmed to the area with data
  background  02_bg         background extraction (polynomial; samples placed automatically)
  color       03_spcc       plate-solve + spectrophotometric colour calibration
  offset      04_offset     black point per channel, just below the sky (removes the grey
                            offset background extraction leaves; without it colour washes out)
  stretch     05_stretch1   GHS, luminance: SP just above the sky, D 3, b 6, HP 0.95
  stretch2    06_stretch2   GHS, luminance: SP above the new sky, LP at the sky, D 2, b 4
  sky         07_stretched  black point so the sky sits at sky.level, clipping <= 0.1%
  saturation  08_final      saturation; also written as a 16-bit TIFF for Photoshop
  stars       then, if RC Astro's rc-astro is installed, StarXTerminator splits the TIFF
              into <tiff>_starless.tif and <tiff>_stars.tif (see astro-sxt)

Dual-band mode (nights shot through the LP filter) differs in these steps:
  background  plane fitted only to dark patches without excess H-alpha. Siril's
              automatic samples land on faint nebula and subtract it.
  color       SPCC in narrowband mode (--filter NAME uses that filter instead)
  offset      black point set separately for each channel from the same dark
              patches, so the dark dust is neutral and faint H-alpha stays red
  stretch     05_stretch: one GHS pass, luminance, b 12, HP 0.95, with D solved to put the
              dark patches at stretch.sky; there is no stretch2 or sky step. SP is just
              above the sky for faint nebulae; for bright ones such as M42 it is lower, and
              each channel is stretched separately, to keep their detail
  saturation  on reds only

The galaxy recipe differs from broadband in these steps:
  crop        the well-covered area, widened where that would cut into the galaxy
  background  a surface fitted only to sky outside the galaxy and its faint halo. Siril's
              automatic samples land on the halo and subtract part of it
  offset      black point set separately for each channel from the same sky, so it is neutral
  blue        04_blue: moves the disk's average colour toward neutral and widens the differences
              from it, so the arms turn blue. Goes beyond the measured colour; 0 turns it off
  stretch     05_stretch: one GHS pass, b 6, HP 0.95, SP just above the sky. stretch.fade sets how
              far bright areas fade toward white instead of keeping their full colour. D is
              solved to put the sky at stretch.sky (0.10); there is no stretch2
  sky         black point that darkens the sky to sky.level, which keeps the galaxy lifted
  saturation  gentler

The nebula recipe differs from broadband in these steps:
  crop        the well-covered area ("deep")
  background  as in dual-band mode: a plane through dark patches only
  offset      as in dual-band mode: black point per channel from the same dark patches
  hydrogen    04_hydrogen: aligns the target's LP stack (hydrogen.stack: auto = the newest, none,
              or a run) and takes the fine detail of the hydrogen from whichever stack is cleaner.
              Broad colour stays as the IR-cut stack has it, so blue reflection nebulae stay blue.
              Left out when the LP stack is no cleaner, is blurrier, or shows something else.
              hydrogen.amount (1.6) strengthens the hydrogen beyond what was measured; 1 keeps that
  stretch     05_stretch: lifts faint dust strongly and holds down broad brightness separately, so
              a bright core keeps its detail. There is no stretch2 or sky step
  saturation  none by default: stretch.color sets the colour

Each attempt is a folder, processing/<run>/attempt-NNN/, holding the TIFFs, README.txt (the
steps and the values used), attempt.json (the same for programs, with the software versions)
and any file of your own it used. Numbers run across all of the target's stacks.

The sky level is measured after every step (median of the dimmest half of the image, which
is sky on galaxy fields; the dark patches in dual-band mode). Settings left on "auto" are
measured again when an earlier step changes; ones you set stay as you set them. The result
is a consistent starting point, not a replacement for judging it.
"""
import argparse, collections, contextlib, datetime, fcntl, glob, hashlib, json, os, re, shutil
import subprocess, sys, tempfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from frame_stats import find_siril, find_dir  # noqa: E402
import sxt  # noqa: E402


# Part of every stored step's fingerprint: raise it when a change here alters any result
VERSION = 2


def die(msg):
    sys.exit("astro-process: " + msg)


# ---------------------------------------------------------------- FITS I/O

def read_header(f):
    """Read the primary header from an open FITS file: (keywords, raw header bytes)."""
    hdr, raw = {}, b""
    while True:
        block = f.read(2880)
        if len(block) < 2880:
            die("truncated FITS header: " + f.name)
        raw += block
        for i in range(0, 2880, 80):
            card = block[i:i + 80].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                return hdr, raw
            if card[8:10] == "= ":
                hdr[key] = card[10:].split("/")[0].strip().strip("'").strip()


def read_fits(path):
    """Return a float32 array (channels, height, width) from a Siril FITS."""
    with open(path, "rb") as f:
        hdr, _ = read_header(f)
        bitpix = int(hdr["BITPIX"])
        nx, ny = int(hdr["NAXIS1"]), int(hdr["NAXIS2"])
        nc = int(hdr.get("NAXIS3", 1)) if int(hdr["NAXIS"]) >= 3 else 1
        dt = {-32: ">f4", -64: ">f8", 16: ">i2", 8: "u1", 32: ">i4"}[bitpix]
        data = np.fromfile(f, dtype=dt, count=nx * ny * nc).astype(np.float32)
    data = data.reshape(nc, ny, nx)
    bscale, bzero = float(hdr.get("BSCALE", 1)), float(hdr.get("BZERO", 0))
    if bscale != 1 or bzero != 0:
        data = data * bscale + bzero
    if bitpix > 0:  # integer data: normalise to 0-1
        data = data / (65535.0 if bitpix == 16 else 255.0 if bitpix == 8 else 4294967295.0)
    return data


def write_like(src, dst, data):
    """Write data as dst with the header of src, a 32-bit float FITS of the same size."""
    with open(src, "rb") as f:
        hdr, raw = read_header(f)
    if hdr["BITPIX"] != "-32" or float(hdr.get("BSCALE", 1)) != 1 or float(hdr.get("BZERO", 0)) != 0:
        die("expected a 32-bit float FITS: " + src)
    body = data.astype(">f4").tobytes()
    with open(dst, "wb") as f:
        f.write(raw)
        f.write(body)
        f.write(b"\0" * (-len(body) % 2880))


def sky_stats(data):
    """Per-image sky level and noise from a subsample of the dimmest half."""
    sub = data[:, ::4, ::4]
    lum = sub.mean(axis=0).ravel()
    lum = lum[np.isfinite(lum) & (lum != 0)]
    med = np.median(lum)
    low = lum[lum <= med]
    sky = float(np.median(low))
    sigma = float(1.4826 * np.median(np.abs(low - sky))) or 1e-4
    chans = [float(np.median(c[np.isfinite(c) & (c != 0)])) for c in sub.reshape(sub.shape[0], -1)]
    return sky, sigma, chans, lum


def auto_crop(data):
    """Largest-ish rectangle without empty (zero) canvas: trim the worst edge until clean."""
    empty = (data == 0).all(axis=0) | ~np.isfinite(data).all(axis=0)
    y0, y1, x0, x1 = 0, empty.shape[0], 0, empty.shape[1]
    step = max(4, min(empty.shape) // 400)
    while y1 - y0 > 100 and x1 - x0 > 100:
        box = empty[y0:y1, x0:x1]
        if box.mean() < 1e-5:
            break
        edges = {"top": box[:step].mean(), "bottom": box[-step:].mean(),
                 "left": box[:, :step].mean(), "right": box[:, -step:].mean()}
        worst = max(edges, key=edges.get)
        if edges[worst] == 0:
            break  # what is left is inside the image (gaps along a mosaic seam)
        if worst == "top": y0 += step
        elif worst == "bottom": y1 -= step
        elif worst == "left": x0 += step
        else: x1 -= step
    # a small margin past the hard edge, where few frames overlapped
    m = int(0.01 * min(y1 - y0, x1 - x0))
    return x0 + m, y0 + m, (x1 - x0) - 2 * m, (y1 - y0) - 2 * m


def deep_crop(data, block=32, limit=1.7):
    """Largest rectangle whose noise is close to the lowest in the stack.

    When single-panel and mosaic nights share a stack, the outer panels have far
    fewer frames; one stretch can't suit both depths.
    """
    lum = data.mean(axis=0)
    ny, nx = lum.shape[0] // block, lum.shape[1] // block
    lum = lum[:ny * block, :nx * block]
    empty = (data[:, :ny * block, :nx * block] == 0).all(axis=0)

    def blocks(a):
        return a.reshape(ny, block, nx, -1).swapaxes(1, 2).reshape(ny, nx, -1)
    # differences 2 px apart cancel the sky and nebula; the median ignores stars
    noise = np.median(blocks(np.abs(np.roll(lum, -2, axis=1) - lum)), axis=2)
    has_gap = blocks(empty).any(axis=2)
    if has_gap.all():
        die("--crop deep: no fully covered area found; pass --crop X,Y,W,H")
    good = (noise <= limit * np.percentile(noise[~has_gap], 5)) & ~has_gap
    # Bright stars and nebula are noisier too. Only noisy areas that reach the edge of
    # the canvas are shallow panels; fill in the rest.
    outside = np.zeros((ny + 2, nx + 2), bool)
    outside[0, :] = outside[-1, :] = outside[:, 0] = outside[:, -1] = True
    bad = np.pad(~good, 1, constant_values=True)
    while True:
        grown = outside.copy()
        grown[1:] |= outside[:-1]
        grown[:-1] |= outside[1:]
        grown[:, 1:] |= outside[:, :-1]
        grown[:, :-1] |= outside[:, 1:]
        grown &= bad
        if (grown == outside).all():
            break
        outside = grown
    ok = ~outside[1:-1, 1:-1]
    # largest rectangle of ok blocks, row by row over a histogram of column heights
    best, heights = (0, 0, 0, 0, 0), [0] * nx
    for r in range(ny):
        heights = [h + 1 if ok[r, c] else 0 for c, h in enumerate(heights)]
        stack = []
        for c, h in enumerate(heights + [0]):
            start = c
            while stack and stack[-1][1] >= h:
                start, sh = stack.pop()
                if sh * (c - start) > best[0]:
                    best = (sh * (c - start), start, r - sh + 1, c - start, sh)
            stack.append((start, h))
    _, x, y, w, h = best
    if w < 6 or h < 6:
        die("--crop deep: no large even area found; pass --crop X,Y,W,H")
    # one block of margin, where the frames' edges are ragged
    return (x + 1) * block, (y + 1) * block, (w - 2) * block, (h - 2) * block


# ---------------------------------------------------------------- dual-band

# Siril's SPCC sensor names by scope. "Pro" models have different sensors from the
# plain ones, and Siril has no "S30 Pro" entry, only its sensor.
SENSORS = [("S30 PRO", "Sony IMX585"), ("S50 PRO", "ZWO Seestar S50 Pro"),
           ("S30", "ZWO Seestar S30"), ("S50", "ZWO Seestar S50")]


def sensor_for(hdr):
    """SPCC sensor name for the scope in a stack's header, or None."""
    scope = " ".join(hdr.get(k, "") for k in ("CREATOR", "INSTRUME", "TELESCOP")).upper()
    return next((name for key, name in SENSORS if key in scope), None)


def is_dual_band(hdr, run):
    return hdr.get("FILTER", "").upper() == "LP" or run.upper().endswith("_LP")


def passband(s):
    try:
        wl, bw = (float(v) for v in s.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("expected NM,WIDTH, e.g. 656.3,20")
    if not (300 <= wl <= 1100 and 1 <= bw <= 40):  # Siril accepts widths of 1-40 nm
        raise argparse.ArgumentTypeError("centre must be 300-1100 nm and width 1-40 nm")
    return wl, bw


def box_medians(data, pts, size):
    """Median of each channel in a size x size box around each (x, y)."""
    h = size // 2
    return np.array([np.median(data[:, y - h:y + h, x - h:x + h].reshape(data.shape[0], -1), axis=1)
                     for x, y in pts])


def dark_patches(data, size=60, step=110):
    """(x, y) of patches that are dark and have no excess H-alpha: the sky, or the
    darkest dust when nebula fills the field."""
    _, h, w = data.shape
    pts = [(x, y) for y in range(size, h - size, step) for x in range(size, w - size, step)
           if (data[:, y - size // 2:y + size // 2, x - size // 2:x + size // 2] != 0).all()]
    if len(pts) < 40:
        die("dual-band: the image is too small or too patchy to find dark sky")
    med = box_medians(data, pts, size)
    lum, ha = med.mean(axis=1), med[:, 0] - med[:, 1:].mean(axis=1)
    darkest = lum <= np.percentile(lum, 10)
    keep = (lum <= np.percentile(lum, 25)) & (ha <= np.percentile(ha[darkest], 75))
    return [p for p, k in zip(pts, keep) if k]


def fit_background(data, pts, degree, size=60):
    """Polynomial surface per channel through the patches, with its mean removed."""
    _, h, w = data.shape
    terms = [(i, j) for i in range(degree + 1) for j in range(degree + 1 - i)]
    if len(pts) < 3 * len(terms):
        die("only %d dark patches: too few for --bg-degree %d (use a lower one, or 0)" % (len(pts), degree))
    px, py = (np.array([p[i] for p in pts], float) / n * 2 - 1 for i, n in ((0, w), (1, h)))
    a = np.stack([px ** i * py ** j for i, j in terms], axis=1)
    coef = np.linalg.lstsq(a, box_medians(data, pts, size), rcond=None)[0]
    gx, gy = np.arange(w) / w * 2 - 1, np.arange(h) / h * 2 - 1
    out = np.empty_like(data)
    for c in range(data.shape[0]):
        s = sum(k * np.outer(gy ** j, gx ** i) for k, (i, j) in zip(coef[:, c], terms))
        out[c] = s - s.mean()
    return out


def pixel_noise(data):
    """Noise of the luminance, from differences between pixels 4 apart."""
    lum = data[:, ::4, ::4].mean(axis=0)
    d = np.diff(lum, axis=1)
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / 2 ** 0.5) or 1e-6


def ghs(x, d, b, sp, hp):
    """Siril's generalised hyperbolic stretch of one value (b > 0, LP 0, SP >= 0, x < HP)."""
    k = np.expm1(d) * b
    q0 = (1 + k * sp) ** (-1 / b)
    top = 1 + k * (hp - sp)
    q1 = 2 - top ** (-1 / b) + k / b * (1 - hp) * top ** (-(1 + b) / b)
    y = (1 + k * (sp - x)) ** (-1 / b) if x < sp else 2 - (1 + k * (x - sp)) ** (-1 / b)
    return (y - q0) / (q1 - q0)


def solve_d(sky, target, b, sp, hp):
    """Stretch factor D (Siril allows 0-10) that takes sky to target."""
    lo, hi = 0.0, 10.0
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if ghs(sky, mid, b, sp, hp) < target else (lo, mid)
    return (lo + hi) / 2


# Brightest the stretch may put the top 1% and the top 0.1% of the nebula
NEBULA_LIMITS = ((99, 0.52), (99.9, 0.80))


def nebula_levels(data, block=16):
    """Luminance that the brightest 1% and 0.1% of the field reach, ignoring stars (block medians)."""
    lum = np.tensordot(np.float32([0.2126, 0.7152, 0.0722]), data, 1)
    ny, nx = lum.shape[0] // block, lum.shape[1] // block
    b = lum[:ny * block, :nx * block].reshape(ny, block, nx, block).swapaxes(1, 2).reshape(ny, nx, -1)
    return [float(v) for v in np.percentile(np.median(b, axis=2), [q for q, _ in NEBULA_LIMITS])]


def choose_stretch(sky, noise, bright, target, b=12, hp=0.95, start=4.5, limits=NEBULA_LIMITS):
    """(D, SP) that take the sky to target without burning out the nebula.

    SP, where the stretch is steepest, goes just above the sky if it can: that lifts
    faint nebula most. But everything well above SP ends up in one narrow band of
    tones, which turns a bright nebula (M42) into a flat shape. So SP moves down, as
    far as 0 if it must, until the bright nebula stays within the limits.
    """
    for k in np.arange(start, -100, -0.5):
        sp = max(0.0, sky + k * noise)
        d = solve_d(sky, target, b, sp, hp)
        if sp == 0 or (d < 9.9 and all(ghs(min(v, hp - 1e-3), d, b, sp, hp) <= most
                                       for v, (_, most) in zip(bright, limits))):
            break
    return d, sp


# ---------------------------------------------------------------- galaxies

SKY_BLOCK = 32
# Fitted to two hand-made M31 images (October and December 2026), which one rule matches to within
# 0.03 from the faint halo to the core: black point 8 noise units below the sky, SP 3 above it, b 6
GALAXY_SP = 3.0
# A plane is good enough when it leaves broad unevenness below this much of a single pixel's noise.
# The eye sees wide, smooth unevenness far below the noise: 0.35 showed on a Texas M31
PLANE_ENOUGH = 0.3
GALAXY_LIMITS = ((99, 1.0), (99.9, 0.88))


def grow(mask, n=1):
    for _ in range(n):
        m = mask.copy()
        m[1:] |= mask[:-1]
        m[:-1] |= mask[1:]
        m[:, 1:] |= mask[:, :-1]
        m[:, :-1] |= mask[:, 1:]
        mask = m
    return mask


def box_mean(a, r):
    """Mean of the (2r + 1) square around each value."""
    for axis in (0, 1):
        c = np.cumsum(np.pad(a, [(r + 1, r) if i == axis else (0, 0) for i in (0, 1)], mode="edge"), axis)
        n = 2 * r + 1
        a = (np.take(c, range(n, c.shape[axis]), axis) - np.take(c, range(c.shape[axis] - n), axis)) / n
    return a


def sky_blocks(data, block=SKY_BLOCK):
    """(median of each channel in each block, blocks that touch empty canvas). Medians ignore stars."""
    nc, h, w = data.shape
    ny, nx = h // block, w // block
    a = data[:, :ny * block:2, :nx * block:2].reshape(nc, ny, block // 2, nx, block // 2).swapaxes(2, 3).reshape(nc, ny, nx, -1)
    return np.median(a, axis=3), (a == 0).all(axis=0).any(axis=2)


def surface(shape, degree, ny=None, nx=None):
    """Terms of a polynomial at block centres; at pixels of blocks when ny, nx (in blocks) are given."""
    h, w = shape
    gy, gx = np.arange(h), np.arange(w)
    gy, gx = ((g + 0.5) / n * 2 - 1 for g, n in ((gy, (ny or h) * (SKY_BLOCK if ny else 1)), (gx, (nx or w) * (SKY_BLOCK if nx else 1))))
    return [(gy ** j, gx ** i) for i in range(degree + 1) for j in range(degree + 1 - i)]


def sky_around_galaxy(med, gap, degree, margin):
    """(blocks that are sky, blocks of the galaxy). Starting from the darker half of the field, fits the
    sky, marks what stands out from it, and fits again without that, until nothing changes. The galaxy is
    the widest bright area; `margin` (a fraction of its size) keeps clear of the halo too faint to see."""
    lum, ok = med.mean(axis=0), ~gap
    if ok.sum() < 200:
        die("galaxy: the image is too small or too patchy to find the sky")
    terms = np.stack([np.outer(y, x) for y, x in surface(lum.shape, degree)], axis=-1)
    soft = box_mean(np.where(ok, lum, np.median(lum[ok])), 1)
    steps = np.diff(soft, axis=1)[ok[:, 1:] & ok[:, :-1]]
    noise = 1.4826 * np.median(np.abs(steps - np.median(steps))) or 1e-9
    sky, galaxy, out = ok & (lum <= np.percentile(lum[ok], 50)), np.zeros_like(ok), None
    for i in range(30):
        rest = soft - terms @ np.linalg.lstsq(terms[sky], lum[sky], rcond=None)[0]
        level = np.median(rest[sky])
        bright = ok & (rest - level > 4 * max(noise, 1.4826 * np.median(np.abs(rest[sky] - level))))
        peak = np.where(ok, box_mean(rest, 3), -np.inf)
        found = bright & (peak == peak.max())
        while True:                                  # the whole bright area the peak is in
            more = grow(found) & bright
            if (more == found).all():
                break
            found = more
        now = grow(found, int(np.ceil(margin * found.sum() ** 0.5))) | grow(bright, 2) | ~ok
        if i >= 12 and out is not None:              # going back and forth: settle on leaving out more
            now |= out
        if (~now).sum() < max(60, 0.05 * ok.sum()):
            break
        galaxy = found
        if out is not None and (now == out).all():
            break
        out, sky = now, ~now
    return sky, galaxy


def galaxy_crop(data):
    """The well-covered area (deep_crop), widened where that would cut into the galaxy."""
    ax, ay, aw, ah = auto_crop(data)
    try:
        x, y, w, h = deep_crop(data)
    except SystemExit:                               # nothing stands out as deep: keep all that has data
        return ax, ay, aw, ah
    _, galaxy = sky_around_galaxy(*sky_blocks(data[:, ay:ay + ah, ax:ax + aw]), 1, 0.15)
    if galaxy.any():
        rows, cols = np.nonzero(galaxy.any(axis=1))[0], np.nonzero(galaxy.any(axis=0))[0]
        room = int(np.ceil(0.25 * galaxy.sum() ** 0.5))
        x0, x1 = (ax + SKY_BLOCK * int(v) for v in (cols[0] - room, cols[-1] + 1 + room))
        y0, y1 = (ay + SKY_BLOCK * int(v) for v in (rows[0] - room, rows[-1] + 1 + room))
        x1, y1 = max(x + w, min(x1, ax + aw)), max(y + h, min(y1, ay + ah))
        x, y = min(x, max(x0, ax)), min(y, max(y0, ay))
        w, h = x1 - x, y1 - y
    return x, y, w, h


def enlarge(a, h, w, top=0, block=SKY_BLOCK):
    """Values at block centres, spread smoothly over h x w pixels starting `top` rows down."""
    def near(n, size, first):
        t = np.clip((np.arange(first, first + n) + 0.5) / block - 0.5, 0, size - 1)
        i = np.minimum(t.astype(int), max(size - 2, 0))
        return i, np.minimum(i + 1, size - 1), (t - i).astype(np.float32)
    i, j, u = near(h, a.shape[0], top)
    k, m, v = near(w, a.shape[1], 0)
    a = a.astype(np.float32)
    rows = a[i] * (1 - u)[:, None] + a[j] * u[:, None]
    return rows[:, k] * (1 - v) + rows[:, m] * v


def arm_colour(med, gap, noise, amount):
    """Gain per block for red, green and blue that brings out the blue of a galaxy's arms.

    A galaxy is bluer in its arms than in its core, but seldom blue outright. This moves the average
    colour of the disk toward neutral and widens the differences from it. It works on block medians,
    so it follows the galaxy and not its stars, and fades out where the galaxy is lost in the noise.
    Returns (gains, sky level of each channel, the disk's red, green and blue relative to green), or
    None when there is no disk to measure: the galaxy is small, or a bright red star outshines it."""
    sky, galaxy = sky_around_galaxy(med, gap, 1, GALAXY["background"]["margin"].default)
    if galaxy.sum() < 30:
        return None
    level = [float(np.median(m[sky])) for m in med]
    light = np.stack([box_mean(box_mean(m - v, 1), 1) for m, v in zip(med, level)])
    total = light.mean(axis=0)
    low, high = np.percentile(total[galaxy], (25, 75))
    disk = galaxy & (total > low) & (total < high)
    weight = np.clip((total / noise - 1) / 4, 0, 1)
    weight = weight * weight * (3 - 2 * weight) * box_mean(box_mean(grow(galaxy, 3).astype(float), 2), 2)
    gains, ratios = [], []
    for c in light:
        ratio = np.clip(c / np.maximum(light[1], 1e-9), 0.3, 3)
        ratios.append(float(np.median(ratio[disk])))
        new = (1 + 0.5 * amount) * (np.log(ratio) - 0.6 * amount * np.log(ratios[-1]))
        gains.append(weight * (new - np.log(ratio)))
    if ratios[0] > 1.45 or ratios[2] < 0.65:         # redder than any disk: the glow of a bright star
        return None
    return np.stack(gains), level, ratios


def sky_surface(med, sky, degree):
    """Polynomial coefficients of the sky, per channel, and the evenness of what is left."""
    terms = np.stack([np.outer(y, x) for y, x in surface(sky.shape, degree)], axis=-1)
    coef = [np.linalg.lstsq(terms[sky], m[sky], rcond=None)[0] for m in med]
    return coef, box_mean(med.mean(axis=0) - terms @ np.mean(coef, axis=0), 2)


# ---------------------------------------------------------------- nebulae

def small(a, block):
    """Median of each block: the image without its stars."""
    ny, nx = a.shape[0] // block, a.shape[1] // block
    return np.median(a[:ny * block, :nx * block].reshape(ny, block, nx, block).swapaxes(1, 2).reshape(ny, nx, -1), axis=2)


def broad(a, block=4, r=12, eps=0.02):
    """Broad brightness without stars, following strong edges (a guided filter), so that holding it
    down doesn't leave halos along them."""
    s = small(a, block)
    m = box_mean(s, r)
    v = np.maximum(box_mean(s * s, r) - m * m, 0)
    k = v / (v + eps)
    return enlarge(box_mean(k, r) * s + box_mean(m - k * m, r), a.shape[0], a.shape[1], 0, block)


def channel_noise(c):
    """Noise of one channel, from pixels 2 rows and columns apart."""
    d = (c[2:, 2:] - c[:-2, :-2])[::3, ::3]
    d = d[d != 0]
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / 2 ** 0.5) if d.size else 0.0


def star_width(c, noise):
    """Typical width (FWHM, pixels) of the stars in a channel, or None when it has too few."""
    mid = c[3:-3, 3:-3]
    peak = (mid > 60 * noise) & (mid < 0.5)
    for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1)):
        peak &= mid >= c[3 + dy:c.shape[0] - 3 + dy, 3 + dx:c.shape[1] - 3 + dx]
    y, x = np.nonzero(peak)
    y, x = y + 3, x + 3
    floor = np.min([c[y + dy, x + dx] for dy in (-3, 3) for dx in (-3, 3)], axis=0)
    top = c[y, x] - floor
    sharp = top > 0.5 * c[y, x]                       # a star, not a bump in the nebula
    if sharp.sum() < 20:
        return None
    side = np.mean([c[y + dy, x + dx] for dy, dx in ((0, 2), (2, 0), (0, -2), (-2, 0))], axis=0) - floor
    ratio = float(np.median(np.clip(side[sharp] / top[sharp], 0.001, 0.99)))
    return 2.355 * (2 / -np.log(ratio)) ** 0.5


def hydrogen(x):
    """Red beyond what the other channels explain."""
    return x[0] - (x[1] + x[2]) / 2


HYDROGEN_GAIN = 1.15          # the LP stack must make the hydrogen at least this much cleaner
HYDROGEN_BLUR = 1.25          # and its stars may be at most this much wider


def blend_hydrogen(a, lp, amount):
    """Take the fine detail of the hydrogen from a and lp, each weighted by how clean it is.

    a (IR-cut) and lp are aligned, with their sky at 0; pixels lp doesn't cover are NaN. Returns
    (new red channel or None, facts, why not). lp can't see starlight reflected by dust, so broad
    colour always stays as a has it: otherwise blue nebulae turn purple."""
    have = np.isfinite(lp).all(axis=0) & (a != 0).all(axis=0)
    if have.mean() < 0.2:
        return None, {}, "it covers too little of this field"
    lp = np.where(have, lp, 0)
    noise = [channel_noise(c) for c in a]
    ha, hl = hydrogen(a), hydrogen(lp)
    ea, el = channel_noise(np.where(have, ha, 0)), channel_noise(hl)
    facts = {}
    if min(ea, el) <= 0:
        return None, facts, "its noise can't be measured"
    block = 16
    ba, bl, whole = small(ha, block), small(hl, block), small(have.astype(np.float32), block) == 1
    m = whole & (bl > 3 * el) & (bl < 60 * el)
    if m.sum() < 30:
        return None, facts, "it shows too little hydrogen"
    # Compare local structure: two unrelated or misaligned nebulae both have a bright middle
    maps = [np.arcsinh(v / e) for v, e in ((ba, ea), (bl, el))]
    ground = np.maximum(box_mean(whole.astype(float), 3), 1e-3)
    maps = [v - box_mean(v * whole, 3) / ground for v in maps]
    facts["agreement"] = agree = float(np.corrcoef(*(v[m] for v in maps))[0, 1])
    scale = float(np.median(ba[m & (ba > 0)] / bl[m & (ba > 0)])) if (m & (ba > 0)).sum() >= 30 else 0
    if not agree >= 0.2 or scale <= 0:
        return None, facts, "the two stacks don't show the same hydrogen (agreement %.2f)" % agree
    wa, wl = star_width(a[1], noise[1]), star_width(lp[1], channel_noise(lp[1]))
    if wa and wl:
        facts.update(stars=wa, lp_stars=wl)
        if wl > HYDROGEN_BLUR * wa:
            return None, facts, "it is blurrier (stars %.1f px wide, against %.1f)" % (wl, wa)
    share = ea ** 2 / (ea ** 2 + (scale * el) ** 2)
    gain = 1 / (1 - share) ** 0.5
    facts.update(scale=scale, share=share, gain=gain)
    if gain < HYDROGEN_GAIN:
        return None, facts, "it is too noisy to make a difference (hydrogen x%.2f cleaner)" % gain

    # where lp may be used: not on stars or their glow, nor where the nebula is bright enough anyway
    shape = ha.shape
    glow = a[1] - enlarge(small(a[1], 32), *shape, 0, 32)
    clear = have.astype(np.float32)
    for level, r in ((8, 3), (300, 10), (2000, 24), (8000, 48)):
        clear[box_mean((glow > level * noise[1]).astype(np.float32), r) > 1e-4] = 0
    bright = enlarge(box_mean(ba, 1), *shape, 0, block) / ea
    clear = box_mean(clear * np.clip(1.5 - bright / 60, 0, 1), 2) * have

    def spread(v, r=24):
        return box_mean(box_mean(v, r), r)
    cover = spread(clear)
    diff = scale * hl - ha
    fine = diff - spread(diff * clear) / np.maximum(cover, 0.02)
    use = clear * np.clip((cover - 0.25) / 0.25, 0, 1)
    red = a[0] + share * use * fine
    if amount > 1:
        faint = box_mean(scale * hl, 2)
        extra = np.clip(faint / (scale * el) / 1.5 - 0.5, 0, 1) * np.maximum(faint, 0)
        near = box_mean(use, 6)                       # carry it across small stars, or each leaves a grey dot
        filled = box_mean(extra * use, 6) / np.maximum(near, 0.05)
        red += (amount - 1) * have * (use * extra + (1 - use) * filled * np.clip((near - 0.1) / 0.3, 0, 1))
    facts["used"] = float((use > 0.5).mean())
    return red.astype(np.float32), facts, ""


def nebula_stretch(x, s):
    """Brightness range of a nebula into a picture. x: the image in units of its noise, sky at 0.

    Brightness goes through a curve that is straight near the noise and logarithmic above. Its broad
    part then sets how bright each area ends up, and detail is added back on top, so the core can be
    held down without losing what is in it."""
    lum = np.tensordot(LUMINANCE, x, 1)
    curve = np.arcsinh(np.maximum(lum, -3) / (2 * s["soft"])) / 8.1
    base = broad(curve)
    # in a faint nebula, don't lift the noise to the brightness of a core
    top = max(float(np.percentile(base[::8, ::8], 99.98)), float(np.arcsinh(150 / (2 * s["soft"])) / 8.1))
    level = np.clip(base / top, 0, 1.1)
    detail = (curve - base) * s["core"] / top * (1 + (s["detail"] - 1) * np.clip((level - 0.15) / 0.2, 0, 1))
    y = s["sky"] + (1 - s["sky"]) * (s["core"] * level ** s["contrast"] + detail)
    y = np.clip(np.where(y > 0.75, 0.75 + 0.25 * np.tanh((y - 0.75) / 0.25), y), 0, 1).astype(np.float32)
    ratio = np.clip(x / np.maximum(lum, 0.5), 0.05, 4)
    fade = 0.15 + s["fade"] * level ** 1.5 * (1 - 0.6 * np.clip((level - 0.72) / 0.25, 0, 1))
    out = y * ratio ** (np.clip(lum / 8, 0, 1) * s["color"] * (1 - np.minimum(fade, 1)))   # no colour from noise
    out *= y / np.maximum(np.tensordot(LUMINANCE, out, 1), 1e-6)
    most = out.max(axis=0)                            # too strong for the screen: toward white, same brightness
    out = np.where(most > 1, y + (out - y) * np.clip((1 - y) / np.maximum(most - y, 1e-6), 0, 1), out)
    return np.clip(out, 0, 1).astype(np.float32), top


# ---------------------------------------------------------------- Siril

def siril_step(siril, workdir, name, lines, log):
    script = os.path.join(workdir, name + ".ssf")
    with open(script, "w") as f:
        f.write("requires 1.4.0\nset32bits\nsetext fit\n" + "\n".join(lines) + "\nclose\n")
    cmd = siril + ["-d", workdir, "-s", script]
    with open(log, "a") as lf:
        lf.write("\n=== %s %s\n" % (datetime.datetime.now().strftime("%F %T"), name))
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        lf.write(p.stdout)
    out = os.path.join(workdir, name + ".fit")
    if p.returncode != 0 or not os.path.isfile(out):
        tail = "\n".join(p.stdout.strip().splitlines()[-15:])
        die("Siril step %s failed; last lines:\n%s\nFull log: %s" % (name, tail, log))
    return out, p.stdout


def q(s):
    return '"%s"' % s


# ---------------------------------------------------------------- settings

def number(lo, hi, kind=float):
    def parse(s):
        try:
            v = kind(s)
        except ValueError:
            v = None
        if v is None or not lo <= v <= hi:
            raise ValueError("expected a %snumber from %g to %g" % ("whole " if kind is int else "", lo, hi))
        return v
    return parse


def choice(*options):
    def parse(s):
        if s not in options:
            raise ValueError("expected " + " or ".join(options))
        return s
    return parse


def or_auto(parse):
    return lambda s: s if s == "auto" else parse(s)


def numbers(n, lo, hi, kind=float):
    def parse(s):
        parts = s.split(",")
        if len(parts) != n:
            raise ValueError("expected %d numbers with commas between" % n)
        return [number(lo, hi, kind)(p) for p in parts]
    return parse


def area(s):
    if s in ("auto", "deep"):
        return s
    x, y, w, h = numbers(4, 0, 10 ** 6, int)(s)
    if not (w and h):
        raise ValueError("the width and height can't be 0")
    return [x, y, w, h]


def galaxy_area(s):
    return s if s == "galaxy" else area(s)


def band(s):
    try:
        return list(passband(s))
    except argparse.ArgumentTypeError as e:
        raise ValueError(str(e))


def name_text(s):
    if not s or '"' in s:
        raise ValueError("expected a name")
    return s


Setting = collections.namedtuple("Setting", "default parse help")
S = Setting
UNIT, D_RANGE, B_RANGE = number(0, 1), number(0, 10), number(-5, 15)
CROP = {"area": S("auto", area, "auto, deep, or X,Y,W,H in Siril's pixels")}
STARS = {"split": S("yes", choice("yes", "no"), "split off the stars with StarXTerminator")}
BROADBAND = {
    "crop": CROP,
    "background": {"degree": S(2, number(0, 4, int), "polynomial degree; 0 skips the step"),
                   "samples": S(20, number(1, 100, int), "samples per line"),
                   "tolerance": S(2.0, number(0, 100), "how far above the sky a sample may be; lower avoids a galaxy's halo")},
    "color": {"sensor": S("auto", name_text, "Siril's name for the sensor; auto takes it from the scope"),
              "filter": S("UV/IR Block", name_text, "Siril's name for the filter"),
              "whiteref": S("Average Spiral Galaxy", name_text, "Siril's name for the white reference")},
    "offset": {"blackpoint": S("auto", or_auto(UNIT), "black point, all channels; 0 skips the step")},
    "stretch": {"D": S(3.0, D_RANGE, "strength; 0 skips the step"), "b": S(6.0, B_RANGE, "focus"),
                "SP": S("auto", or_auto(UNIT), "where the stretch is steepest"), "HP": S(0.95, UNIT, "highlight protection")},
    "stretch2": {"D": S(2.0, D_RANGE, "strength; 0 skips the step"), "b": S(4.0, B_RANGE, "focus"),
                 "SP": S("auto", or_auto(UNIT), "where the stretch is steepest"),
                 "LP": S("auto", or_auto(UNIT), "shadow protection"), "HP": S(0.95, UNIT, "highlight protection")},
    "sky": {"level": S(0.10, UNIT, "final sky brightness")},
    "saturation": {"amount": S(0.5, UNIT, "0 skips it")},
    "stars": STARS,
}
DUAL = {
    "crop": CROP,
    "background": {"degree": S(1, number(0, 4, int), "polynomial degree; 0 skips the step")},
    "color": {"sensor": BROADBAND["color"]["sensor"],
              "filter": S("auto", name_text, "Siril's name for the filter; auto uses ha and oiii"),
              "whiteref": S("Average Spiral Galaxy", name_text, "white reference, used only with a named filter"),
              "ha": S([656.3, 20.0], band, "H-alpha passband: centre,width in nm"),
              "oiii": S([500.7, 30.0], band, "OIII passband: centre,width in nm")},
    "offset": {"blackpoint": S("auto", or_auto(numbers(3, 0, 1)), "black points R,G,B")},
    "stretch": {"sky": S(0.08, UNIT, "brightness of the dark patches after the stretch"),
                "D": S("auto", or_auto(D_RANGE), "strength; auto solves it for stretch.sky"),
                "b": S(12.0, number(0.1, 15), "focus"),
                "SP": S("auto", or_auto(UNIT), "where the stretch is steepest"), "HP": S(0.95, UNIT, "highlight protection"),
                "channels": S("auto", choice("auto", "luminance", "each"), "stretch the luminance, or each channel")},
    "saturation": {"amount": S(0.3, UNIT, "reds only; 0 skips it"), "desat_cyan": S(0.0, UNIT, "how much to mute cyan")},
    "stars": STARS,
}
GALAXY = {
    "crop": {"area": S("galaxy", galaxy_area, "galaxy (deep, but never cutting into the galaxy), auto, deep, or X,Y,W,H")},
    "background": {"degree": S("auto", or_auto(number(0, 4, int)), "polynomial degree; auto picks 1 or 2; 0 skips the step"),
                   "margin": S(0.15, number(0, 2), "how far past the visible galaxy to stay clear, as a fraction of its size")},
    "color": BROADBAND["color"],
    "offset": {"blackpoint": S("auto", or_auto(numbers(3, 0, 1)), "black points R,G,B")},
    "blue": {"amount": S(1.0, number(0, 3), "how much to bring out the blue of the arms; 0 keeps the measured colour")},
    "stretch": {"sky": S(0.10, UNIT, "sky brightness the stretch aims for; higher lifts the galaxy more"),
                "D": S("auto", or_auto(D_RANGE), "strength; auto solves it for stretch.sky"),
                "b": S(6.0, number(0.1, 15), "focus"),
                "SP": S("auto", or_auto(UNIT), "where the stretch is steepest"), "HP": S(0.95, UNIT, "highlight protection"),
                "fade": S(0.5, UNIT, "how far bright areas fade toward white; 0 keeps their full colour")},
    "sky": {"level": S(0.05, UNIT, "final sky brightness, darkened after the stretch so the galaxy stays lifted")},
    "saturation": {"amount": S(0.25, UNIT, "0 skips it")},
    "stars": STARS,
}
NEBULA = {
    "crop": {"area": S("deep", area, CROP["area"].help)},
    "background": DUAL["background"],
    "color": BROADBAND["color"],
    "offset": DUAL["offset"],
    "hydrogen": {"stack": S("auto", name_text, "LP stack to take hydrogen from, if it helps: auto (the newest), none, or a run"),
                 "amount": S(1.6, number(1, 3), "strength of the hydrogen; 1 keeps it as measured")},
    "stretch": {"sky": S(0.05, UNIT, "sky brightness"),
                "core": S(0.66, UNIT, "brightness of the brightest part of the nebula"),
                "contrast": S(1.4, number(0.5, 3), "lower lifts the outer clouds more"),
                "detail": S(2.0, number(0, 5), "strength of fine structure in the nebula"),
                "soft": S(6.0, number(1, 50), "where the lift of faint parts eases off, in units of noise"),
                "color": S(1.2, number(0, 3), "strength of colour; 1 keeps the measured colour"),
                "fade": S(0.3, UNIT, "how far bright areas fade toward white")},
    "saturation": {"amount": S(0.0, UNIT, "extra saturation at the end; 0 skips it")},
    "stars": STARS,
}
TABLES = {"broadband": BROADBAND, "dual-band": DUAL, "galaxy": GALAXY, "nebula": NEBULA}


def defaults(mode):
    return {step: {k: v.default for k, v in names.items()} for step, names in TABLES[mode].items()}


def change(settings, mode, text):
    """Apply one STEP.NAME=VALUE. Returns "step.name"."""
    name, eq, value = text.partition("=")
    step, _, key = name.strip().partition(".")
    table = TABLES[mode]
    if not eq or key not in table.get(step, {}):
        die("--set %s: %s. In %s mode the settings are:\n  %s" % (
            text, "no such setting" if eq else "expected STEP.NAME=VALUE", mode,
            "\n  ".join(" ".join("%s.%s" % (s, k) for k in names) for s, names in table.items())))
    value = value.strip()
    if value == "default":
        settings[step][key] = table[step][key].default
    else:
        try:
            settings[step][key] = table[step][key].parse(value)
        except ValueError as e:
            die("--set %s: %s" % (text, e))
    return "%s.%s" % (step, key)


def show(v):
    return ",".join("%g" % x for x in v) if isinstance(v, list) else "%g" % v if isinstance(v, (int, float)) else v


def differences(new, old):
    """["stretch.D 3 -> 2.5", ...]"""
    return ["%s.%s %s -> %s" % (step, k, show(old.get(step, {}).get(k, "(new)")), show(v))
            for step in new for k, v in new[step].items() if old.get(step, {}).get(k) != v]


# ---------------------------------------------------------------- the steps
#
# A step takes the path of the image so far and its own settings, and returns the path of
# the new image: work.siril() runs Siril commands on it, work.note() adds to README.txt, and
# work.values keeps what was measured. Returning the path it was given means "nothing to do".

def crop_step(work, prev, s):
    data = read_fits(prev)
    fixed = isinstance(s["area"], list)
    x, y, w, h = s["area"] if fixed else {"auto": auto_crop, "deep": deep_crop, "galaxy": galaxy_crop}[s["area"]](data)
    work.note("01 crop: x=%d y=%d w=%d h=%d (from %dx%d)" % (x, y, w, h, data.shape[2], data.shape[1]))
    # Siril's crop y can count from the top or the bottom of the array depending on the
    # file's row order. A rectangle you give is in Siril's own coordinates; for a measured
    # one, take the direction that returns the pixels that were measured.
    want = None if fixed else data[:, y:y + h, x:x + w][:, ::8, ::8]
    for yy in ([y] if fixed else [data.shape[1] - y - h, y]):
        out, _ = work.siril(prev, ["crop %d %d %d %d" % (x, yy, w, h)])
        got = read_fits(out)[:, ::8, ::8]
        if want is None or (got.shape == want.shape and np.allclose(got, want, atol=1e-6)):
            break
    else:
        die("Siril's crop didn't return the measured area; pass --crop X,Y,W,H")
    work.values["area"] = [x, yy, w, h]
    empty = float((got == 0).all(axis=0).mean())
    if empty > 0.001:
        work.note("    note: %.1f%% of the crop is still empty canvas; pass --crop X,Y,W,H" % (100 * empty))
    return out


def background_step(work, prev, s):
    if s["degree"] == 0:
        work.note("02 background extraction skipped")
        return prev
    out, _ = work.siril(prev, ["subsky %d -samples=%d -tolerance=%s" % (s["degree"], s["samples"], s["tolerance"])])
    work.note("02 background extraction: polynomial degree %d, automatic samples" % s["degree"])
    return out


def color_step(work, prev, s):
    sensor = work.sensor if s["sensor"] == "auto" else s["sensor"]
    out, txt = work.siril(prev, ["platesolve", "spcc %s %s %s" % (
        q("-oscsensor=" + sensor), q("-oscfilter=" + s["filter"]), q("-whiteref=" + s["whiteref"]))])
    work.note("03 plate-solve + SPCC (%s / %s / %s)%s" % (sensor, s["filter"], s["whiteref"], spcc_factors(txt)))
    return out


def spcc_factors(txt):
    m = re.findall(r"K([012]):\s*([0-9.]+)", txt)
    return ("; factors " + " ".join(v for _, v in m[:3])) if m else ""


def offset_step(work, prev, s):
    """Per-channel black point just below the sky."""
    sky, sig, chans, _ = sky_stats(read_fits(prev))
    bp = max(0.0, min(chans) - 5 * sig) if s["blackpoint"] == "auto" else s["blackpoint"]
    work.note("    sky after SPCC: %.5f (noise %.5f; R/G/B %s)" % (sky, sig, " ".join("%.5f" % c for c in chans)))
    work.values["blackpoint"] = bp
    if bp == 0:
        work.note("04 no offset to remove")
        return prev
    out, _ = work.siril(prev, ["linstretch -BP=%.6f" % bp])
    work.note("04 black point (per channel): %.5f" % bp)
    return out


def stretch_step(work, prev, s):
    if s["D"] == 0:
        work.note("05 stretch 1 skipped")
        return prev
    sky, sig, _, _ = sky_stats(read_fits(prev))
    sp = max(0.0, sky) + max(4 * sig, 0.002) if s["SP"] == "auto" else s["SP"]
    out, _ = work.siril(prev, ["ght -D=%g -B=%g -SP=%.6f -LP=0 -HP=%g -human" % (s["D"], s["b"], sp, s["HP"])])
    work.values.update(sky=sky, SP=sp)
    work.note("05 stretch 1: sky %.5f -> GHS D=%g b=%g SP=%.5f LP=0 HP=%g" % (sky, s["D"], s["b"], sp, s["HP"]))
    return out


def stretch2_step(work, prev, s):
    if s["D"] == 0:
        work.note("06 stretch 2 skipped")
        return prev
    sky, _, _, _ = sky_stats(read_fits(prev))
    sp = sky * 1.3 if s["SP"] == "auto" else s["SP"]
    lp = min(sky, sp) if s["LP"] == "auto" else s["LP"]
    out, _ = work.siril(prev, ["ght -D=%g -B=%g -SP=%.6f -LP=%.6f -HP=%g -human" % (s["D"], s["b"], sp, lp, s["HP"])])
    work.values.update(sky=sky, SP=sp, LP=lp)
    work.note("06 stretch 2: sky %.5f -> GHS D=%g b=%g SP=%.5f LP=%.5f HP=%g" % (sky, s["D"], s["b"], sp, lp, s["HP"]))
    return out


def sky_step(work, prev, s):
    """Final black point."""
    sky, _, _, lum = sky_stats(read_fits(prev))
    work.values["sky"] = sky
    if sky <= s["level"]:
        work.note("07 sky %.5f already at or below %.2f; no black point" % (sky, s["level"]))
        return prev
    bp = (sky - s["level"]) / (1 - s["level"]) if s["level"] < 1 else 0.0
    limit = float(np.quantile(lum, 0.001))  # never clip more than 0.1%
    if bp > limit:
        work.note("    (black point limited by clipping: %.5f -> %.5f)" % (bp, limit))
        bp = limit
    out, _ = work.siril(prev, ["linstretch -BP=%.6f" % bp])
    work.values["blackpoint"] = bp
    work.note("07 sky %.5f -> black point %.5f (target sky %.2f)" % (sky, bp, s["level"]))
    return out


def dual_background_step(work, prev, s):
    data = read_fits(prev)
    if data.shape[0] != 3:
        die("dual-band mode needs a colour stack")
    pts = work.dark_patches(data)
    if s["degree"] == 0:
        work.note("02 background extraction skipped")
        return prev
    bg = fit_background(data, pts, s["degree"])
    out = work.path(".fit")
    write_like(prev, out, data - bg)
    work.note("02 background: degree %d through %d dark patches; removed (peak to peak) R/G/B %s"
              % (s["degree"], len(pts), " ".join("%.6f" % np.ptp(c) for c in bg)))
    return out


def dual_color_commands(s, sensor):
    """(Siril commands, what they use) for the colour calibration of an LP stack."""
    args = [q("-oscsensor=" + sensor)]
    if s["filter"] != "auto":
        args += [q("-oscfilter=" + s["filter"]), q("-whiteref=" + s["whiteref"])]
        desc = s["filter"]
    else:
        args.append("-narrowband")
        for ch, (wl, bw) in (("r", s["ha"]), ("g", s["oiii"]), ("b", s["oiii"])):
            args.append("-%swl=%g -%sbw=%g" % (ch, wl, ch, bw))
        desc = "narrowband, Ha %g/%g nm, OIII %g/%g nm" % tuple(s["ha"] + s["oiii"])
    return ["platesolve -force", "spcc " + " ".join(args)], desc


def dual_color_step(work, prev, s):
    sensor = work.sensor if s["sensor"] == "auto" else s["sensor"]
    lines, desc = dual_color_commands(s, sensor)
    out, txt = work.siril(prev, lines)
    work.note("03 plate-solve + SPCC (%s; %s)%s" % (sensor, desc, spcc_factors(txt)))
    return out


def dual_offset_step(work, prev, s):
    """Black point per channel, the same distance below the dark patches in each."""
    data = read_fits(prev)
    if s["blackpoint"] == "auto":
        dark = np.median(box_medians(data, work.dark_patches(data), 24), axis=0)
        sig = pixel_noise(data)
        low = [float(np.quantile(c[::4, ::4][c[::4, ::4] != 0], 0.001)) for c in data]
        gap = max([8 * sig] + [d - v for d, v in zip(dark, low)])  # clip at most 0.1%
        bps = [max(0.0, float(d) - gap) for d in dark]
        work.note("    dark patches after SPCC: R/G/B %s (noise %.6f)" % (" ".join("%.6f" % d for d in dark), sig))
    else:
        bps = s["blackpoint"]
    work.values["blackpoint"] = bps
    out, _ = work.siril(prev, ["linstretch -BP=%.7f -clipmode=clip %s" % (bp, ch) for bp, ch in zip(bps, "RGB") if bp > 0])
    work.note("04 black points R/G/B: %s" % " ".join("%.6f" % bp for bp in bps))
    return out


def dual_stretch_step(work, prev, s):
    """One stretch, set by the measured sky and the brightness of the nebula."""
    data = read_fits(prev)
    pts = work.dark_patches(data)
    sky = float(np.median(box_medians(data, pts, 24)))
    b, hp, noise, bright = s["b"], s["HP"], pixel_noise(data), nebula_levels(data)
    del data
    d, sp = choose_stretch(sky, noise, bright, s["sky"], b, hp)
    if s["SP"] != "auto":
        sp = s["SP"]
        d = solve_d(sky, s["sky"], b, sp, hp)
    elif sp < sky + 4.4 * noise:
        work.note("    bright nebula: a gentler stretch, to keep its detail (SP lowered from %.6f to %.6f)"
                  % (sky + 4.5 * noise, sp))
    if s["D"] != "auto":
        d = s["D"]
    each = sp < sky if s["channels"] == "auto" else s["channels"] == "each"
    # Stretching the luminance keeps faint H-alpha red, but burns out the red of a very
    # bright nebula; stretching each channel turns it pink instead and keeps its detail.
    out, _ = work.siril(prev, ["ght -D=%.3f -B=%g -SP=%.6f -LP=0 -HP=%.2f %s"
                               % (d, b, sp, hp, "-independent" if each else "-human")])
    got = np.median(box_medians(read_fits(out), pts, 24), axis=0)
    work.values.update(sky=sky, D=d, SP=sp, channels="each" if each else "luminance", sky_after=got.tolist())
    work.note("05 stretch: sky %.6f -> GHS D=%.2f b=%g SP=%.6f LP=0 HP=%.2f, %s; dark patches now R/G/B %s (target %.2f)"
              % (sky, d, b, sp, hp, "each channel" if each else "luminance", " ".join("%.3f" % v for v in got), s["sky"]))
    return out


def galaxy_background_step(work, prev, s):
    """A surface through the sky around the galaxy, leaving the galaxy and its halo out."""
    data = read_fits(prev)
    if data.shape[0] != 3:
        die("the galaxy recipe needs a colour stack")
    med, gap = sky_blocks(data)
    tries = {d: sky_around_galaxy(med, gap, d or 1, s["margin"]) for d in ((1, 2) if s["degree"] == "auto" else (s["degree"],))}
    fits = {d: sky_surface(med, sky, d) for d, (sky, _) in tries.items()}
    degree = s["degree"]
    if degree == "auto":                             # a curve only if a plane leaves unevenness you could see
        both = tries[1][0] & tries[2][0]
        flat, curved = (float(np.std(fits[d][1][both])) for d in (1, 2))
        degree = 2 if flat > 1.25 * curved and flat > PLANE_ENOUGH * pixel_noise(data) else 1
    sky, galaxy = tries[degree]
    work.set_sky(sky)
    work.values.update(degree=degree, sky_share=float(sky.mean()), galaxy_share=float(galaxy.mean()))
    if sky.mean() < 0.15:
        work.note("    note: only %.0f%% of the field is clear sky; check the background by eye" % (100 * sky.mean()))
    if degree == 0:
        work.note("02 background extraction skipped")
        return prev
    ny, nx = sky.shape
    span = []
    for c, coef in zip(data, fits[degree][0]):
        bg = sum(k * np.outer(y, x) for k, (y, x) in zip(coef, surface(c.shape, degree, ny, nx))).astype(np.float32)
        level = float(np.median(med[len(span)][sky]))
        empty = c == 0
        c -= bg - level
        c[empty] = 0
        span.append(np.ptp(bg))
    out = work.path(".fit")
    write_like(prev, out, data)
    work.note("02 background: degree %d through the sky around the galaxy (%.0f%% of the field); removed (peak to peak) R/G/B %s"
              % (degree, 100 * sky.mean(), " ".join("%.6f" % v for v in span)))
    return out


def galaxy_offset_step(work, prev, s):
    """Black point per channel, the same distance below the sky in each, so the sky is neutral."""
    data = read_fits(prev)
    if s["blackpoint"] == "auto":
        sky = work.sky_levels(data)
        sig = pixel_noise(data)
        low = [float(np.quantile(c[::4, ::4][c[::4, ::4] != 0], 0.001)) for c in data]
        # clip at most 0.1%, unless a noisy edge strip would hold the black point far down
        gap = min(max([8 * sig] + [v - q01 for v, q01 in zip(sky, low)]), 12 * sig)
        bps = [max(0.0, v - gap) for v in sky]
        work.note("    sky after SPCC: R/G/B %s (noise %.6f)" % (" ".join("%.6f" % v for v in sky), sig))
    else:
        bps = s["blackpoint"]
    work.values["blackpoint"] = bps
    if not any(bps):
        work.note("04 no offset to remove")
        return prev
    out, _ = work.siril(prev, ["linstretch -BP=%.7f -clipmode=clip %s" % (bp, ch) for bp, ch in zip(bps, "RGB") if bp > 0])
    work.note("04 black points R/G/B: %s" % " ".join("%.6f" % bp for bp in bps))
    return out


LUMINANCE = np.array([0.2126, 0.7152, 0.0722], np.float32)


def galaxy_blue_step(work, prev, s):
    """Bring out the blue of the arms, leaving brightness and the stars outside the galaxy alone."""
    if s["amount"] == 0:
        work.note("04 colour left as measured")
        return prev
    data = read_fits(prev)
    found = arm_colour(*sky_blocks(data), pixel_noise(data), s["amount"])
    if found is None:
        work.note("04 colour left as measured: found no disk large enough to tell arms from core")
        return prev
    gains, level, ratios = found
    level = np.array(level, np.float32)[:, None, None]
    for top in range(0, data.shape[1], 512):
        part = data[:, top:top + 512]
        light = part - level
        gain = np.stack([np.exp(enlarge(g, part.shape[1], part.shape[2], top)) for g in gains])
        new = np.where(light > 0, light * gain, light)
        before, after = (np.tensordot(LUMINANCE, v, 1) for v in (light, new))
        new *= np.where((before > 0) & (after > 0), before / np.maximum(after, 1e-9), 1)
        part[...] = np.where(part == 0, 0, np.clip(new + level, 0, 1))
    out = work.path(".fit")
    write_like(prev, out, data)
    work.values.update(disk_red=ratios[0], disk_blue=ratios[2])
    work.note("04 blue: disk measured at R/G %.2f, B/G %.2f; moved toward neutral and its colour differences widened (amount %g)"
              % (ratios[0], ratios[2], s["amount"]))
    return out


def galaxy_stretch_step(work, prev, s):
    """One stretch that lifts the faint outer disk and halo while keeping the core below white."""
    data = read_fits(prev)
    sky = float(np.median(work.sky_levels(data)))
    b, hp, noise = s["b"], s["HP"], pixel_noise(data)
    d, sp = choose_stretch(sky, noise, nebula_levels(data), s["sky"], b, hp, GALAXY_SP, GALAXY_LIMITS)
    del data
    if s["SP"] != "auto":
        sp = s["SP"]
        d = solve_d(sky, s["sky"], b, sp, hp)
    if s["D"] != "auto":
        d = s["D"]
    # Stretching the luminance keeps every colour, so the brightest parts end up the most strongly
    # coloured and a core looks burnt. Stretching each channel fades them toward white. Mix the two.
    ght = "ght -D=%.3f -B=%g -SP=%.6f -LP=0 -HP=%.2f " % (d, b, sp, hp)
    commands, mixed = [], None
    for share, how in ((1 - s["fade"], "-human"), (s["fade"], "-independent")):
        if share == 0:
            continue
        out, _ = work.siril(prev, [ght + how])
        commands += work.commands
        if share < 1:
            image = read_fits(out) * np.float32(share)
            mixed = image if mixed is None else mixed + image
    if mixed is not None:
        write_like(prev, out, mixed)
        commands.append("(mixed %g to %g)" % (1 - s["fade"], s["fade"]))
    work.commands = commands
    got = work.sky_levels(read_fits(out))
    work.values.update(sky=sky, D=d, SP=sp, sky_after=got)
    work.note("05 stretch: sky %.6f -> GHS D=%.2f b=%g SP=%.6f LP=0 HP=%.2f, fade %g; sky now R/G/B %s (target %.2f)"
              % (sky, d, b, sp, hp, s["fade"], " ".join("%.3f" % v for v in got), s["sky"]))
    return out


def galaxy_sky_step(work, prev, s):
    """Darken the sky after the stretch. Asking the stretch for a darker sky would dim the galaxy as well."""
    data = read_fits(prev)
    sky = float(np.median(work.sky_levels(data)))
    bp = max(0.0, (sky - s["level"]) / (1 - s["level"])) if s["level"] < 1 else 0.0
    limit = float(np.quantile(data[:, ::4, ::4].min(axis=0), 0.03))  # never clip more than 3% of pixels
    if bp > limit:
        work.note("    (black point limited by clipping: %.5f -> %.5f)" % (bp, limit))
        bp = max(0.0, limit)
    work.values.update(sky=sky, blackpoint=bp)
    if bp < 0.002:
        work.note("07 sky %.3f: no black point needed for %.2f" % (sky, s["level"]))
        return prev
    out, _ = work.siril(prev, ["linstretch -BP=%.6f -clipmode=clip" % bp])
    got = work.sky_levels(read_fits(out))
    work.values["sky_after"] = got
    work.note("07 sky %.3f -> black point %.3f; sky now R/G/B %s (target %.2f)" % (sky, bp, " ".join("%.3f" % v for v in got), s["level"]))
    return out


def nebula_hydrogen_step(work, prev, s):
    """Cleaner hydrogen from the target's LP stack, if it has one and that helps."""
    if not work.lp:
        work.note("04 hydrogen: %s" % ("LP stack not used" if s["stack"] == "none" else "no LP stack of this target"))
        return prev
    run, path, sensor = work.lp
    commands = []
    tmp = tempfile.mkdtemp(prefix="align-", dir=work.dir)
    try:
        # If this fails (the star catalogue is online), stop: "left out" would be stored as the answer
        lines, _ = dual_color_commands(defaults("dual-band")["color"], sensor)
        siril_step(work.siril_cmd, tmp, "a_00002", ["load " + q(path)] + lines + ["save " + q(os.path.join(tmp, "a_00002"))], work.log)
        shutil.copyfile(prev, os.path.join(tmp, "a_00001.fit"))
        align = ["setref a_ 1", "register a_ -2pass -transf=homography", "seqapplyreg a_ -framing=current -interp=lanczos4"]
        commands = lines + align
        try:
            aligned, _ = siril_step(work.siril_cmd, tmp, "r_a_00002", align, work.log)
        except SystemExit:
            if s["stack"] != "auto":
                raise
            work.note("04 hydrogen: %s not used: it could not be aligned with this stack (see the log)" % run)
            return prev
        lp = read_fits(aligned)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    data = read_fits(prev)
    if lp.shape != data.shape:
        die("hydrogen: the aligned LP stack has another size than this one")
    pts = work.dark_patches(data)
    sky = np.median(box_medians(data, pts, 24), axis=0)
    gone = (lp == 0).any(axis=0)
    both = [p for p in pts if not gone[p[1] - 30:p[1] + 30, p[0] - 30:p[0] + 30].any()]
    red, facts, why = None, {}, "it covers too few of the dark patches"
    if len(both) >= 9:
        lp -= fit_background(lp, both, 1)
        lp -= np.median(box_medians(lp, both, 24), axis=0)[:, None, None].astype(np.float32)
        lp[:, gone] = np.nan
        empty = data == 0
        light = data - sky[:, None, None].astype(np.float32)
        light[empty] = 0
        red, facts, why = blend_hydrogen(light, lp, s["amount"])
    work.values.update(facts, stack=run, blended=red is not None)
    if red is None:
        work.note("04 hydrogen: %s not used: %s" % (run, why))
        return prev
    data[0] = np.where(empty[0], 0, np.clip(red + sky[0], 0, 1))
    out = work.path(".fit")
    write_like(prev, out, data)
    work.commands = commands
    work.note("04 hydrogen: fine detail from %s (weight %.2f, x%.1f cleaner, agreement %.2f), in %.0f%% of the field; amount %g"
              % (run, facts["share"], facts["gain"], facts["agreement"], 100 * facts["used"], s["amount"]))
    return out


def nebula_stretch_step(work, prev, s):
    """Faint dust lifted, a bright core held down."""
    data = read_fits(prev)
    if data.shape[0] != 3:
        die("the nebula recipe needs a colour stack")
    pts, noise, empty = work.dark_patches(data), pixel_noise(data), (data == 0).all(axis=0)
    sky = np.median(box_medians(data, pts, 24), axis=0)
    image, top = nebula_stretch((data - sky[:, None, None].astype(np.float32)) / np.float32(noise), s)
    image[:, empty] = 0
    out = work.path(".fit")
    write_like(prev, out, image)
    got = np.median(box_medians(image, pts, 24), axis=0)
    work.values.update(sky=sky.tolist(), noise=noise, top=top, sky_after=got.tolist())
    work.note("05 stretch: nebula curve, core %g, contrast %g, detail %g, soft %g, color %g, fade %g; dark patches now R/G/B %s (target %.2f)"
              % (s["core"], s["contrast"], s["detail"], s["soft"], s["color"], s["fade"], " ".join("%.3f" % v for v in got), s["sky"]))
    return out


def saturation_step(work, prev, s):
    """Saturation, and the TIFF."""
    lines, cyan = [], s.get("desat_cyan", 0)
    if cyan > 0:  # hue ranges: 3 = cyan, 2 = yellow to cyan, 0 = pink to orange
        lines += ["satu %.3f 0 3" % -cyan, "satu %.3f 0 2" % (-cyan / 2)]
    if s["amount"] > 0:
        lines.append("satu %.3f 1.0%s" % (s["amount"], " 0" if "desat_cyan" in s else ""))
    out, _ = work.siril(prev, lines, tiff=True)
    sky, _, chans, _ = sky_stats(read_fits(out))
    work.values["sky"] = sky
    work.note("08 saturation %.2f; final sky %.4f (R/G/B %s)" % (s["amount"], sky, " ".join("%.4f" % c for c in chans)))
    return out


# step name, file name, function. "stars" isn't here: it works on the finished TIFF, in the attempt's folder.
STEPS = {
    "broadband": [("crop", "01_crop", crop_step), ("background", "02_bg", background_step), ("color", "03_spcc", color_step),
                  ("offset", "04_offset", offset_step), ("stretch", "05_stretch1", stretch_step),
                  ("stretch2", "06_stretch2", stretch2_step), ("sky", "07_stretched", sky_step),
                  ("saturation", "08_final", saturation_step)],
    "dual-band": [("crop", "01_crop", crop_step), ("background", "02_bg", dual_background_step),
                  ("color", "03_spcc", dual_color_step), ("offset", "04_offset", dual_offset_step),
                  ("stretch", "05_stretch", dual_stretch_step), ("saturation", "08_final", saturation_step)],
    "galaxy": [("crop", "01_crop", crop_step), ("background", "02_bg", galaxy_background_step), ("color", "03_spcc", color_step),
               ("offset", "04_offset", galaxy_offset_step), ("blue", "04_blue", galaxy_blue_step),
               ("stretch", "05_stretch", galaxy_stretch_step), ("sky", "07_stretched", galaxy_sky_step),
               ("saturation", "08_final", saturation_step)],
    "nebula": [("crop", "01_crop", crop_step), ("background", "02_bg", dual_background_step), ("color", "03_spcc", color_step),
               ("offset", "04_offset", dual_offset_step), ("hydrogen", "04_hydrogen", nebula_hydrogen_step),
               ("stretch", "05_stretch", nebula_stretch_step), ("saturation", "08_final", saturation_step)],
}


# ---------------------------------------------------------------- running and storing steps

def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12]


def file_digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def plan(mode, settings, sensor, start, siril_version, edited=None, lp=None):
    """[{step, file, run, key}]: every step with the fingerprint of all that leads to its result.

    `start` identifies the stack. `edited` = (step, sha256) puts your own file in place of that step's
    result: the steps up to it then don't matter, and aren't in the plan. `lp` identifies the LP stack."""
    key, out = digest(VERSION, "stack", start), []
    names = [n for n, _, _ in STEPS[mode]]
    for step, fname, run in STEPS[mode]:
        if edited and names.index(step) < names.index(edited[0]):
            continue
        if edited and step == edited[0]:
            key, run = digest(VERSION, "edited", edited[1]), None
        else:
            used = dict(settings[step])
            if used.get("sensor") == "auto":
                used["sensor"] = sensor
            if step == "hydrogen":
                used["stack"] = lp
            key = digest(VERSION, mode, step, used, siril_version, key)
        out.append({"step": step, "file": "%s_%s" % (fname, key), "run": run, "key": key})
    return out


class Work:
    """The stored steps of one stack, and the step being made."""

    def __init__(self, folder, siril, sensor):
        self.dir, self.siril_cmd, self.sensor = folder, siril, sensor
        self.log = os.path.join(folder, "astro-process.log")
        self.patches, self.sky, self.name = None, None, None
        self.lp = None                    # (run, path, sensor) of the LP stack the nebula recipe may use

    # what steps use
    def path(self, ext):
        return os.path.join(self.dir, "part_" + self.name + ext)

    def note(self, text):
        print(text, flush=True)
        self.notes.append(text)

    def siril(self, prev, lines, tiff=False):
        target = os.path.join(self.dir, "part_" + self.name)
        self.commands = list(lines)
        return siril_step(self.siril_cmd, self.dir, "part_" + self.name,
                          ["load " + q(prev)] + lines + ["save " + q(target)] + (["savetif " + q(target)] if tiff else []), self.log)

    def dark_patches(self, data):
        """Found once per chain, before the background is removed, then used by every later step."""
        if self.patches is None:
            self.patches = [[int(x), int(y)] for x, y in dark_patches(data)]
        return self.patches

    def set_sky(self, mask):
        """Remember which blocks are sky (a bit for each), for the steps after the background."""
        self.sky = {"shape": list(mask.shape), "bits": np.packbits(mask).tobytes().hex()}

    def sky_levels(self, data):
        """Median of each channel in the sky around the galaxy."""
        med, gap = sky_blocks(data)
        if self.sky is None or self.sky["shape"] != list(gap.shape):
            self.set_sky(sky_around_galaxy(med, gap, 1, GALAXY["background"]["margin"].default)[0])
        n = gap.size
        mask = np.unpackbits(np.frombuffer(bytes.fromhex(self.sky["bits"]), np.uint8))[:n].astype(bool).reshape(gap.shape)
        return [float(np.median(m[mask])) for m in med]

    # storing
    def record(self, p):
        """What is stored about a step, or None."""
        try:
            with open(os.path.join(self.dir, p["file"] + ".json")) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def stored(self, steps, force=None):
        """How many steps can be skipped: up to the last one whose image is still there."""
        n = 0
        for i, p in enumerate(steps):
            if p["step"] == force:
                break
            r = self.record(p)
            if not r:
                break
            if all(os.path.isfile(os.path.join(self.dir, f)) for f in r["files"]):
                n = i + 1
        return n

    def make(self, p, prev, settings):
        self.name, self.notes, self.values, self.commands = p["file"], [], {}, []
        out = p["run"](self, prev, settings[p["step"]])
        if out == prev:
            files = [os.path.basename(prev)]
        else:
            files = [p["file"] + ext for ext in (".fit", ".tif") if os.path.isfile(self.path(ext))]
            for f in files:
                os.replace(os.path.join(self.dir, "part_" + f), os.path.join(self.dir, f))
        return self.store(p, files)

    def store(self, p, files):
        r = {"files": files, "notes": self.notes, "values": self.values, "commands": self.commands,
             "patches": self.patches, "sky": self.sky}
        tmp = os.path.join(self.dir, "part_" + p["file"] + ".json")
        with open(tmp, "w") as f:
            json.dump(r, f, default=float)          # measured values can be numpy numbers
        os.replace(tmp, os.path.join(self.dir, p["file"] + ".json"))
        return self.record(p)

    def store_edited(self, p, path, name):
        """Your own file, as the result of a step."""
        self.name, self.values, self.commands, self.patches, self.sky = p["file"], {}, [], None, None
        self.notes = ["%s your own file: %s" % (p["file"][:2], name)]
        shutil.copyfile(path, self.path(".fit"))
        os.replace(self.path(".fit"), os.path.join(self.dir, p["file"] + ".fit"))
        print(self.notes[0])
        return self.store(p, [p["file"] + ".fit"])

    def clear_parts(self):
        for f in glob.glob(os.path.join(glob.escape(self.dir), "part_*")):
            os.remove(f)

    @contextlib.contextmanager
    def locked(self):
        # one at a time for a target, as attempts are numbered across its stacks
        with open(os.path.join(os.path.dirname(self.dir), ".lock"), "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                die("another astro-process is working on this target")
            self.clear_parts()
            try:
                yield
            finally:
                self.clear_parts()


# ---------------------------------------------------------------- attempts

def read_attempts(proc):
    """Every attempt of a target, by number: {number: {..., "run", "dir"}}."""
    out = {}
    for path in glob.glob(os.path.join(glob.escape(proc), "*", "attempt-[0-9]*", "attempt.json")):
        try:
            with open(path) as f:
                t = json.load(f)
        except (OSError, ValueError):
            print("warning: can't read " + path, file=sys.stderr)
            continue
        t["dir"] = os.path.dirname(path)
        t["run"] = os.path.basename(os.path.dirname(t["dir"]))
        out[int(t["number"])] = t
    return out


def next_number(proc):
    """One more than the highest attempt folder of the target, whatever is in it."""
    return 1 + max([int(os.path.basename(d)[8:]) for d in glob.glob(os.path.join(glob.escape(proc), "*", "attempt-*"))
                    if os.path.basename(d)[8:].isdigit()] or [0])


def list_attempts(tname, attempts):
    if not attempts:
        print("%s has no attempts yet" % tname)
    run = None
    for n, t in sorted(attempts.items(), key=lambda x: (x[1]["run"], x[0])):
        if t["run"] != run:
            print("%s%s  (%s)" % ("\n" if run else "", t["run"], t["mode"]))
            run = t["run"]
        about = "; ".join(t["changes"]) or "defaults"
        print("  %3d  %s  %s%s%s" % (n, t["made"][:16].replace("T", " "), "from %d: " % t["from"] if t.get("from") else "",
                                     about, "  [%s]" % t["note"] if t.get("note") else ""))


def readme(t):
    L = ["astro-process attempt %d: %s %s (%s)" % (t["number"], t["target"], t["run"], t["made"][:19].replace("T", " ")),
         "input: " + t["stack"]["file"], "mode: " + t["mode"]]
    if t["note"]:
        L.append("note: " + t["note"])
    if t["from"]:
        L.append("started from attempt %d" % t["from"])
    L += ["changed%s: %s" % (" from it" if t["from"] else " from the defaults", "; ".join(t["changes"]) or "nothing")]
    L.append("made with: " + ", ".join("%s %s" % kv for kv in t["versions"].items() if kv[1]))
    L.append("")
    for p in t["steps"]:
        L += p["notes"]
    L += ["", "TIFF (16-bit) for Photoshop: " + t["tiff"]] + t["stars"]
    L += ["", "To start from this one: astro-process %s --attempt %d --set STEP.NAME=VALUE" % (t["target"].split("_")[0], t["number"])]
    return "\n".join(L) + "\n"


def write_attempt(folder, t):
    for name, text in (("README.txt", readme(t)), ("attempt.json", json.dumps(t, indent=1) + "\n")):
        tmp = os.path.join(folder, "." + name + ".new")
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, os.path.join(folder, name))


def version_of(cmd):
    """First line a program prints for --version, or ""."""
    try:
        p = subprocess.run(cmd + ["--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=60)
        m = re.search(r"\d+\.\d+\S*", p.stdout) if p.returncode == 0 else None
        return m.group(0) if m else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def checkout_version():
    try:
        p = subprocess.run(["git", "-C", HERE, "describe", "--always", "--dirty"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True)
        return p.stdout.strip()
    except OSError:
        return ""


def read_text(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- main

def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target")
    ap.add_argument("run", nargs="?")
    ap.add_argument("--crop")
    ap.add_argument("--sensor")
    ap.add_argument("--filter")
    ap.add_argument("--whiteref")
    ap.add_argument("--bg-degree")
    ap.add_argument("--sky")
    ap.add_argument("--saturation")
    ap.add_argument("--recipe", choices=sorted(TABLES))
    ap.add_argument("--dual-band", dest="recipe", action="store_const", const="dual-band")
    ap.add_argument("--no-dual-band", dest="recipe", action="store_const", const="broadband")
    ap.add_argument("--ha")
    ap.add_argument("--oiii")
    ap.add_argument("--desat-cyan")
    ap.add_argument("--no-sxt", action="store_true")
    ap.add_argument("--attempt", type=int)
    ap.add_argument("--set", dest="sets", action="append", default=[], metavar="STEP.NAME=VALUE")
    ap.add_argument("--from", dest="start")
    ap.add_argument("--edited", metavar="STEP=FILE")
    ap.add_argument("--note", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--settings", action="store_true")
    ap.add_argument("--archive", default=os.environ.get("ASTRO_ARCHIVE") or "/Volumes/Astro")
    ap.add_argument("--work", default=os.environ.get("ASTRO_WORK") or "/data/astro-work")
    ap.add_argument("--dry-run", "-n", action="store_true")
    return ap.parse_args()


def shortcuts(a, mode):
    """The options that stand for a setting, as STEP.NAME=VALUE."""
    names = [("crop", "crop.area"), ("bg_degree", "background.degree"), ("sensor", "color.sensor"),
             ("filter", "color.filter"), ("whiteref", "color.whiteref"), ("saturation", "saturation.amount"),
             ("sky", "stretch.sky" if mode in ("dual-band", "nebula") else "sky.level")]
    if mode == "dual-band":
        names += [("ha", "color.ha"), ("oiii", "color.oiii"), ("desat_cyan", "saturation.desat_cyan")]
    return ["%s=%s" % (name, getattr(a, opt)) for opt, name in names if getattr(a, opt) is not None] + \
        (["stars.split=no"] if a.no_sxt else [])


def find_lp(proc, run, wanted):
    """(run, path, sensor) of the LP stack to take hydrogen from, or None. auto: the newest, of the same scope if it has one."""
    if wanted == "none":
        return None
    runs = [find_dir(proc, wanted, "run")] if wanted != "auto" else sorted(d for d in os.listdir(proc) if d != run)
    found = []
    for d in runs:
        for path in sorted(glob.glob(os.path.join(glob.escape(os.path.join(proc, d)), "*_linear.fit")))[:1]:
            with open(path, "rb") as f:
                hdr, _ = read_header(f)
            if is_dual_band(hdr, d) and hdr.get("NAXIS3") == "3":
                found.append((d, path, sensor_for(hdr) or "ZWO Seestar S50 Pro"))
    if wanted != "auto" and not found:
        die("hydrogen.stack: %s is not a colour stack shot through the LP filter" % runs[0])
    scope = [x for x in found if x[0].split("_")[-2:-1] == run.split("_")[-2:-1]]
    return (scope or found or [None])[-1]


def find_edited(a, mode, base, same_stack):
    """(step, path, name) of the file that stands in for a step, or None."""
    if a.edited and a.edited != "none":
        step, eq, path = a.edited.partition("=")
        names = [n for n, _, _ in STEPS[mode]][:-1]
        if not eq or step not in names:
            die("--edited: expected STEP=FILE, where STEP is one of " + " ".join(names))
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(path):
            die("--edited: no such file: " + path)
        try:
            with open(path, "rb") as f:
                hdr, _ = read_header(f)
            ok = hdr.get("SIMPLE") == "T" and int(hdr["NAXIS"]) == 3 and int(hdr["NAXIS3"]) == 3
        except (KeyError, ValueError, SystemExit):
            ok = False
        if not ok:
            die("--edited: %s isn't a colour FITS image; save it from Siril as 32-bit FITS" % path)
        return step, path, os.path.basename(path)
    if base and base.get("edited") and a.edited != "none":
        e = base["edited"]
        if not same_stack:
            die("attempt %d uses your own file for the %s step, which belongs to its stack; add --edited none"
                % (base["number"], e["step"]))
        path = os.path.join(base["dir"], e["file"])
        if not os.path.isfile(path):
            die("attempt %d's own file is gone: %s\nAdd --edited none to go back to the automatic step" % (base["number"], path))
        return e["step"], path, e["name"]
    return None


def main():
    a = parse_args()
    tdir = os.path.join(a.archive, "Targets", find_dir(os.path.join(a.archive, "Targets"), a.target, "target"))
    tname, proc = os.path.basename(tdir), os.path.join(tdir, "processing")
    attempts = read_attempts(proc)
    if a.list:
        return list_attempts(tname, attempts)

    # which stack, and where the settings start from
    base = None
    if a.attempt is not None:
        base = attempts.get(a.attempt)
        if not base:
            die("%s has no attempt %d%s" % (tname, a.attempt, ": it has " + ", ".join(map(str, sorted(attempts))) if attempts else " (none yet)"))
    if a.run:
        run = find_dir(proc, a.run, "run")
    elif base:
        run = base["run"]
    else:
        runs = sorted(d for d in (os.listdir(proc) if os.path.isdir(proc) else []) if glob.glob(os.path.join(glob.escape(proc), d, "*_linear.fit")))
        if not runs:
            die("no processing/<run>/*_linear.fit under " + proc + " (run astro-stack first)")
        run = runs[-1]
    rdir = os.path.join(proc, run)
    lin = sorted(glob.glob(os.path.join(glob.escape(rdir), "*_linear.fit")))
    if not lin:
        die("no *_linear.fit in " + rdir)
    lin = lin[0]
    with open(lin, "rb") as f:
        hdr, _ = read_header(f)
    mode = a.recipe or (base["mode"] if base else "dual-band" if is_dual_band(hdr, run) else "broadband")
    if base and base["mode"] != mode:
        die("attempt %d used the %s recipe; leave out --attempt to start with %s" % (base["number"], base["mode"], mode))
    found = sensor_for(hdr)
    sensor = found or "ZWO Seestar S50 Pro"

    # settings
    settings = defaults(mode)
    for step, names in (base["settings"] if base else {}).items():
        for k, v in names.items():
            if k in settings.get(step, {}):
                settings[step][k] = v
    before = base["settings"] if base else json.loads(json.dumps(settings))
    changed = [change(settings, mode, c) for c in shortcuts(a, mode) + a.sets]
    if mode in ("galaxy", "nebula") and is_dual_band(hdr, run) and settings["color"]["filter"] == BROADBAND["color"]["filter"].default:
        die("this stack was shot through the LP filter; the %s recipe is for IR-cut stacks.\n"
            "To use it anyway, name the filter for the colour calibration with --filter" % mode)
    if a.settings:
        print("Settings for %s %s (%s%s)" % (tname, run, mode, ", attempt %d" % base["number"] if base else ""))
        for step, names in TABLES[mode].items():
            for k, v in names.items():
                now = settings[step][k]
                print("  %-22s %-22s %s%s" % ("%s.%s" % (step, k), show(now), v.help,
                                              "" if now == v.default else " (default %s)" % show(v.default)))
        return
    names = [n for n, _, _ in STEPS[mode]]
    if a.start and a.start not in names:
        die("--from: expected one of " + " ".join(names))
    edited = find_edited(a, mode, base, base is not None and base["run"] == run)
    if edited:
        gone = names[:names.index(edited[0]) + 1]
        dead = [c for c in changed if c.split(".")[0] in gone] + (["--from " + a.start] if a.start in gone else [])
        if dead:
            die("%s has no effect: your own file stands in for the %s step and everything before it.\n"
                "Add --edited none to go back to the automatic steps" % (", ".join(dead), edited[0]))

    # the plan
    try:
        siril = find_siril()
    except SystemExit:
        if not a.dry_run:
            raise
        siril = None
    st = os.stat(lin)
    lp = find_lp(proc, run, settings["hydrogen"]["stack"]) if mode == "nebula" else None
    lp_stat = os.stat(lp[1]) if lp else None
    siril_version = version_of(siril) if siril else ""
    steps = plan(mode, settings, sensor, [os.path.basename(lin), st.st_size, st.st_mtime_ns], siril_version,
                 (edited[0], file_digest(edited[1])) if edited else None,
                 [os.path.basename(lp[1]), lp_stat.st_size, lp_stat.st_mtime_ns] if lp else None)
    key = digest(steps[-1]["key"], settings["stars"])
    folder = os.path.join(a.work, "process", tname, run)
    work = Work(folder, siril, sensor)
    work.lp = lp
    done = work.stored(steps, a.start)
    changes = differences(settings, before)
    if edited and a.edited:
        changes.append("%s: own file %s" % (edited[0], edited[2]))
    elif a.edited == "none" and base and base.get("edited"):
        changes.append("%s: automatic again" % base["edited"]["step"])
    if base and base["run"] != run:
        changes.insert(0, "stack %s -> %s" % (base["run"], run))

    print("Target: %s   run: %s\nInput:  %s" % (tname, run, lin))
    print("Mode:   %s   sensor: %s%s" % (mode, sensor if settings["color"]["sensor"] == "auto" else settings["color"]["sensor"],
          "" if found or settings["color"]["sensor"] != "auto" else " (scope not in the header: assumed; set --sensor if wrong)"))
    if base or changes:
        print("Start:  %s%s" % ("attempt %d" % base["number"] if base else "defaults", "; " + "; ".join(changes) if changes else ""))
    print("Steps:  %s%s" % ("reuse %s; " % " ".join(p["step"] for p in steps[:done]) if done else "",
                            "run " + " ".join(p["step"] for p in steps[done:]) if done < len(steps) else "nothing to run"))
    same = next((t for n, t in sorted(attempts.items()) if t["key"] == key and os.path.isfile(os.path.join(t["dir"], t["tiff"]))), None)
    if same and not a.start:
        print("That is attempt %d: %s\nChange a setting with --set, or use --from STEP to run it again." % (
            same["number"], os.path.join(same["dir"], same["tiff"])))
        return
    if a.dry_run:
        print("Stored: %s\n(dry run: nothing done)" % folder)
        return

    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        die("can't use the scratch folder %s (%s); set ASTRO_WORK or --work" % (folder, e.strerror))
    need, free = (len(steps) - done + 1) * st.st_size, shutil.disk_usage(folder).free
    if need > free:
        die("the steps to run need about %.1f GB in %s, which has %.1f GB free" % (need / 1e9, folder, free / 1e9))

    # run what isn't stored
    with work.locked():
        prev, records = lin, []
        for i, p in enumerate(steps):
            if i < done:
                r = work.record(p)
                work.patches, work.sky = r["patches"], r.get("sky")
                print("\n".join(r["notes"]) + "   [stored]")
            elif p["run"] is None:
                r = work.store_edited(p, edited[1], edited[2])
            else:
                r = work.make(p, prev, settings)
            prev = os.path.join(folder, r["files"][0])
            records.append({"step": p["step"], "settings": settings[p["step"]] if p["run"] else None, "values": r["values"],
                            "commands": r["commands"], "notes": r["notes"], "key": p["key"], "reused": i < done})
        rc = sxt.find_rc_astro() if settings["stars"]["split"] == "yes" else None
        t = {"number": 0, "target": tname, "run": run, "made": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
             "note": a.note, "from": base["number"] if base else None, "changes": changes, "mode": mode, "key": key,
             "stack": {"file": os.path.basename(lin), "bytes": st.st_size, "modified": st.st_mtime_ns,
                       "about": read_text(os.path.join(rdir, "README.txt"))},
             "settings": settings, "edited": None, "steps": records,
             "versions": {"astro-tools": checkout_version(), "siril": siril_version, "rc-astro": version_of([rc]) if rc else ""},
             "tiff": "", "stars": []}
        # put it together out of sight, so that a numbered folder is always complete
        tmp = os.path.join(rdir, ".attempt-new")
        shutil.rmtree(tmp, ignore_errors=True)
        os.mkdir(tmp)
        try:
            n = t["number"] = next_number(proc)
            t["tiff"] = "%s_%s_attempt-%03d.tif" % (tname.split("_")[0], run, n)
            shutil.copyfile(os.path.splitext(prev)[0] + ".tif", os.path.join(tmp, t["tiff"]))
            if edited:
                t["edited"] = {"step": edited[0], "file": "%s_edited.fit" % edited[0], "name": edited[2]}
                shutil.copyfile(edited[1], os.path.join(tmp, t["edited"]["file"]))
            write_attempt(tmp, t)
            out = os.path.join(rdir, "attempt-%03d" % n)
            os.rename(tmp, out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print("\nAttempt %d: %s" % (n, os.path.join(out, t["tiff"])), flush=True)

    # stars
    if rc:
        print("StarXTerminator...", flush=True)
        try:
            starless, stars = sxt.split(os.path.join(out, t["tiff"]), rc, overwrite=True, log=work.log)
            t["stars"] = ["StarXTerminator (unscreened stars): %s" % os.path.basename(starless),
                          "                                    %s" % os.path.basename(stars)]
        except RuntimeError as e:
            t["stars"] = ["StarXTerminator FAILED (the TIFF is fine; retry with astro-sxt): %s" % e]
    elif settings["stars"]["split"] == "yes":
        t["stars"] = ["(rc-astro not found: StarXTerminator skipped; split the TIFF in Photoshop or with astro-sxt)"]
    for line in t["stars"]:
        print(line)
    write_attempt(out, t)
    size = sum(e.stat().st_size for e in os.scandir(folder) if e.is_file())
    print("Steps and settings: %s/README.txt\nStored steps: %s (%.1f GB, safe to delete)   Log: %s" % (out, folder, size / 1e9, work.log))


if __name__ == "__main__":
    main()
