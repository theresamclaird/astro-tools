#!/usr/bin/env python3
"""astro-process: take a stacked linear image to a stretched 16-bit TIFF with Siril,
choosing every stretch setting from the measured sky level.

  astro-process TARGET [RUN] [--crop X,Y,W,H | --crop deep] [--sensor S] [--filter F]
                [--whiteref W] [--bg-degree N] [--sky TARGET] [--saturation A]
                [--dual-band | --no-dual-band] [--ha NM,WIDTH] [--oiii NM,WIDTH]
                [--desat-cyan A] [--no-sxt] [--dry-run]

  TARGET   target folder or unique prefix (M31)
  RUN      processing/ run folder or unique prefix (default: the newest one that
           holds a *_linear.fit, e.g. 2026-10-18_siril-all)
  --crop   crop rectangle in stack pixels, or "deep": the largest rectangle with
           nearly the lowest noise, which drops the shallow outer panels and seams
           when single-panel and mosaic nights are stacked together
           (default: trim the empty canvas edges)
  --sensor / --filter / --whiteref
           SPCC settings (defaults: the sensor of the scope named in the stack's
           header, "UV/IR Block", "Average Spiral Galaxy"). Must match Siril's
           names exactly.
  --bg-degree  background-extraction polynomial degree (default 2, dual-band 1;
           0 = skip)
  --sky    final sky brightness, 0-1 (default 0.10, dual-band 0.08)
  --saturation  colour saturation amount (default 0.5, dual-band 0.3 on reds only;
           0 = skip)
  --dual-band / --no-dual-band
           force dual-band mode on or off (default: on when the stack's FILTER is LP
           or the run name ends in _LP)
  --ha / --oiii
           dual-band filter passbands, centre and width in nm (defaults 656.3,20 and
           500.7,30)
  --desat-cyan  dual-band only: reduce cyan by this amount, 0-1 (default 0). Tames the
           cyan glare of bright stars, but also mutes real OIII, so leave it off
           for nebulae that have some
  --no-sxt skip StarXTerminator even when rc-astro is installed

Steps, each saved as its own FITS in processing/<run>/auto/ so you can pick up
from any of them in Siril:
  01_crop        crop (given rectangle, or trimmed to the area with data)
  02_bg          background extraction (polynomial; samples placed automatically)
  03_spcc        plate-solve + spectrophotometric colour calibration
  04_offset      black point per channel, just below the sky (removes the grey
                 offset background extraction leaves; without it colour washes out)
  05_stretch1    GHS, luminance: SP just above the sky, D 3, b 6, HP 0.95
  06_stretch2    GHS, luminance: SP above the new sky, LP at the sky, D 2, b 4
  07_stretched   black point so the sky sits at --sky, clipping <= 0.1%
  08_final       saturation; also written as a 16-bit TIFF for Photoshop
  then, if RC Astro's rc-astro is installed, StarXTerminator splits the TIFF
  into <tiff>_starless.tif and <tiff>_stars.tif (see astro-sxt)

Dual-band mode (nights shot through the LP filter) differs in these steps:
  02_bg          plane fitted only to dark patches without excess H-alpha. Siril's
                 automatic samples land on faint nebula and subtract it.
  03_spcc        SPCC in narrowband mode (--filter NAME uses that filter instead)
  04_offset      black point set separately for each channel from the same dark
                 patches, so the dark dust is neutral and faint H-alpha stays red
  05_stretch     one GHS pass, luminance, b 12, HP 0.95, with D solved to put the dark
                 patches at --sky; there is no step 06 or 07. SP is just above the sky for
                 faint nebulae; for bright ones such as M42 it is lower, and each channel
                 is stretched separately, to keep their detail
  08_final       saturation on reds only

The sky level is measured after every step (median of the dimmest half of the
image, which is sky on galaxy fields; the dark patches in dual-band mode), and the values used are written to
auto/README.txt. It's a consistent starting point, not a replacement for judging
the result: open 07 or 08 in Siril and adjust from there.
"""
import argparse, glob, os, re, shutil, subprocess, sys, datetime
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from frame_stats import find_siril, find_dir, die  # noqa: E402
import sxt  # noqa: E402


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


def choose_stretch(sky, noise, bright, target, b=12, hp=0.95):
    """(D, SP) that take the sky to target without burning out the nebula.

    SP, where the stretch is steepest, goes just above the sky if it can: that lifts
    faint nebula most. But everything well above SP ends up in one narrow band of
    tones, which turns a bright nebula (M42) into a flat shape. So SP moves down, as
    far as 0 if it must, until the bright nebula stays within NEBULA_LIMITS.
    """
    for k in np.arange(4.5, -100, -0.5):
        sp = max(0.0, sky + k * noise)
        d = solve_d(sky, target, b, sp, hp)
        if sp == 0 or (d < 9.9 and all(ghs(min(v, hp - 1e-3), d, b, sp, hp) <= most
                                       for v, (_, most) in zip(bright, NEBULA_LIMITS))):
            break
    return d, sp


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


# ---------------------------------------------------------------- processing steps

def spcc_factors(txt):
    m = re.findall(r"K([012]):\s*([0-9.]+)", txt)
    return ("; factors " + " ".join(v for _, v in m[:3])) if m else ""


def broadband_steps(siril, auto, prev, a, sensor, note, log):
    """Steps 02-07 for the IR-cut filter. Returns the stretched FITS."""
    filt = a.filter or "UV/IR Block"
    # 02 background
    if a.bg_degree > 0:
        out, _ = siril_step(siril, auto, "02_bg", ["load " + q(prev), "subsky %d -samples=20 -tolerance=2.0" % a.bg_degree,
                                                    "save " + q(os.path.join(auto, "02_bg"))], log)
        note("02 background extraction: polynomial degree %d, automatic samples" % a.bg_degree)
        prev = out
    # 03 plate-solve + SPCC
    out, txt = siril_step(siril, auto, "03_spcc", [
        "load " + q(prev), "platesolve",
        "spcc %s %s %s" % (q("-oscsensor=" + sensor), q("-oscfilter=" + filt), q("-whiteref=" + a.whiteref)),
        "save " + q(os.path.join(auto, "03_spcc"))], log)
    note("03 plate-solve + SPCC (%s / %s / %s)%s" % (sensor, filt, a.whiteref, spcc_factors(txt)))
    prev = out

    # 04 offset: per-channel black point just below the sky
    sky, sig, chans, _ = sky_stats(read_fits(prev))
    bp = max(0.0, min(chans) - 5 * sig)
    note("    sky after SPCC: %.5f (noise %.5f; R/G/B %s)" % (sky, sig, " ".join("%.5f" % c for c in chans)))
    if bp > 0:
        out, _ = siril_step(siril, auto, "04_offset", ["load " + q(prev), "linstretch -BP=%.6f" % bp,
                                                       "save " + q(os.path.join(auto, "04_offset"))], log)
        note("04 black point (per channel): %.5f" % bp)
        prev = out
    else:
        note("04 no offset to remove")

    # 05 first stretch
    sky, sig, _, _ = sky_stats(read_fits(prev))
    sp = max(0.0, sky) + max(4 * sig, 0.002)
    out, _ = siril_step(siril, auto, "05_stretch1", ["load " + q(prev),
                        "ght -D=3 -B=6 -SP=%.6f -LP=0 -HP=0.95 -human" % sp,
                        "save " + q(os.path.join(auto, "05_stretch1"))], log)
    note("05 stretch 1: sky %.5f -> GHS D=3 b=6 SP=%.5f LP=0 HP=0.95" % (sky, sp))
    prev = out

    # 06 second stretch
    sky, sig, _, _ = sky_stats(read_fits(prev))
    sp2, lp2 = sky * 1.3, sky
    out, _ = siril_step(siril, auto, "06_stretch2", ["load " + q(prev),
                        "ght -D=2 -B=4 -SP=%.6f -LP=%.6f -HP=0.95 -human" % (sp2, lp2),
                        "save " + q(os.path.join(auto, "06_stretch2"))], log)
    note("06 stretch 2: sky %.5f -> GHS D=2 b=4 SP=%.5f LP=%.5f HP=0.95" % (sky, sp2, lp2))
    prev = out

    # 07 final black point
    data = read_fits(prev)
    sky, sig, _, lum = sky_stats(data)
    del data
    if sky > a.sky:
        bp = (sky - a.sky) / (1 - a.sky)
        limit = float(np.quantile(lum, 0.001))  # never clip more than 0.1%
        if bp > limit:
            note("    (black point limited by clipping: %.5f -> %.5f)" % (bp, limit))
            bp = limit
        out, _ = siril_step(siril, auto, "07_stretched", ["load " + q(prev), "linstretch -BP=%.6f" % bp,
                                                          "save " + q(os.path.join(auto, "07_stretched"))], log)
        note("07 sky %.5f -> black point %.5f (target sky %.2f)" % (sky, bp, a.sky))
        prev = out
    else:
        note("07 sky %.5f already at or below %.2f; no black point" % (sky, a.sky))
        shutil.copyfile(prev, os.path.join(auto, "07_stretched.fit"))
        prev = os.path.join(auto, "07_stretched.fit")

    return prev


def dual_band_steps(siril, auto, prev, a, sensor, note, log):
    """Steps 02-05 for the dual-band (LP) filter. Returns the stretched FITS."""
    data = read_fits(prev)
    if data.shape[0] != 3:
        die("dual-band mode needs a colour stack")
    pts = dark_patches(data)
    # 02 background
    if a.bg_degree > 0:
        bg = fit_background(data, pts, a.bg_degree)
        out = os.path.join(auto, "02_bg.fit")
        write_like(prev, out, data - bg)
        note("02 background: degree %d through %d dark patches; removed (peak to peak) R/G/B %s"
             % (a.bg_degree, len(pts), " ".join("%.6f" % np.ptp(c) for c in bg)))
        prev = out
        del bg
    del data

    # 03 plate-solve + SPCC
    args = [q("-oscsensor=" + sensor)]
    if a.filter:
        args += [q("-oscfilter=" + a.filter), q("-whiteref=" + a.whiteref)]
        desc = a.filter
    else:
        args.append("-narrowband")
        for ch, (wl, bw) in (("r", a.ha), ("g", a.oiii), ("b", a.oiii)):
            args.append("-%swl=%g -%sbw=%g" % (ch, wl, ch, bw))
        desc = "narrowband, Ha %g/%g nm, OIII %g/%g nm" % (a.ha + a.oiii)
    out, txt = siril_step(siril, auto, "03_spcc", [
        "load " + q(prev), "platesolve -force", "spcc " + " ".join(args),
        "save " + q(os.path.join(auto, "03_spcc"))], log)
    note("03 plate-solve + SPCC (%s; %s)%s" % (sensor, desc, spcc_factors(txt)))
    prev = out

    # 04 black point per channel, the same distance below the dark patches in each
    data = read_fits(prev)
    dark = np.median(box_medians(data, pts, 24), axis=0)
    sig = pixel_noise(data)
    low = [float(np.quantile(c[::4, ::4][c[::4, ::4] != 0], 0.001)) for c in data]
    gap = max([8 * sig] + [d - v for d, v in zip(dark, low)])  # clip at most 0.1%
    bps = [max(0.0, float(d) - gap) for d in dark]
    note("    dark patches after SPCC: R/G/B %s (noise %.6f)" % (" ".join("%.6f" % d for d in dark), sig))
    out, _ = siril_step(siril, auto, "04_offset", ["load " + q(prev)] + [
        "linstretch -BP=%.7f -clipmode=clip %s" % (bp, ch) for bp, ch in zip(bps, "RGB") if bp > 0] + [
        "save " + q(os.path.join(auto, "04_offset"))], log)
    note("04 black points R/G/B: %s" % " ".join("%.6f" % bp for bp in bps))
    prev = out

    # 05 one stretch, set by the measured sky and the brightness of the nebula
    data = read_fits(prev)
    sky = float(np.median(box_medians(data, pts, 24)))
    b, hp, noise, bright = 12, 0.95, pixel_noise(data), nebula_levels(data)
    del data
    d, sp = choose_stretch(sky, noise, bright, a.sky, b, hp)
    very_bright = sp < sky
    if sp < sky + 4.4 * noise:
        note("    bright nebula: a gentler stretch, to keep its detail (SP lowered from %.6f to %.6f)"
             % (sky + 4.5 * noise, sp))
    out, _ = siril_step(siril, auto, "05_stretch", ["load " + q(prev),
                        # Stretching the luminance keeps faint H-alpha red, but burns out the red of a very
                        # bright nebula; stretching each channel turns it pink instead and keeps its detail.
                        "ght -D=%.3f -B=%d -SP=%.6f -LP=0 -HP=%.2f %s"
                        % (d, b, sp, hp, "-independent" if very_bright else "-human"),
                        "save " + q(os.path.join(auto, "05_stretch"))], log)
    got = np.median(box_medians(read_fits(out), pts, 24), axis=0)
    note("05 stretch: sky %.6f -> GHS D=%.2f b=%d SP=%.6f LP=0 HP=%.2f, %s; dark patches now R/G/B %s (target %.2f)"
         % (sky, d, b, sp, hp, "each channel" if very_bright else "luminance",
            " ".join("%.3f" % v for v in got), a.sky))
    return out


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target")
    ap.add_argument("run", nargs="?")
    ap.add_argument("--crop")
    ap.add_argument("--sensor")
    ap.add_argument("--filter")
    ap.add_argument("--whiteref", default="Average Spiral Galaxy")
    ap.add_argument("--bg-degree", type=int)
    ap.add_argument("--sky", type=float)
    ap.add_argument("--saturation", type=float)
    ap.add_argument("--dual-band", dest="dual", action="store_true", default=None)
    ap.add_argument("--no-dual-band", dest="dual", action="store_false")
    ap.add_argument("--ha", type=passband, default=(656.3, 20.0))
    ap.add_argument("--oiii", type=passband, default=(500.7, 30.0))
    ap.add_argument("--desat-cyan", type=float, default=0.0)
    ap.add_argument("--archive", default=os.environ.get("ASTRO_ARCHIVE") or "/Volumes/Astro")
    ap.add_argument("--no-sxt", dest="sxt", action="store_false")
    ap.add_argument("--dry-run", "-n", action="store_true")
    a = ap.parse_args()

    tdir = os.path.join(a.archive, "Targets", find_dir(os.path.join(a.archive, "Targets"), a.target, "target"))
    proc = os.path.join(tdir, "processing")
    if a.run:
        run = find_dir(proc, a.run, "run")
    else:
        runs = sorted(d for d in os.listdir(proc) if glob.glob(os.path.join(proc, d, "*_linear.fit")))
        if not runs:
            die("no processing/<run>/*_linear.fit under " + proc + " (run astro-stack first)")
        run = runs[-1]
    rdir = os.path.join(proc, run)
    lin = sorted(glob.glob(os.path.join(rdir, "*_linear.fit")))
    if not lin:
        die("no *_linear.fit in " + rdir)
    lin = lin[0]
    auto = os.path.join(rdir, "auto")
    log = os.path.join(auto, "astro-process.log")
    tname = os.path.basename(tdir)
    with open(lin, "rb") as f:
        hdr, _ = read_header(f)
    dual = is_dual_band(hdr, run) if a.dual is None else a.dual
    found = sensor_for(hdr)
    sensor = a.sensor or found or "ZWO Seestar S50 Pro"
    for name, broad, narrow in (("bg_degree", 2, 1), ("sky", 0.10, 0.08), ("saturation", 0.5, 0.3)):
        if getattr(a, name) is None:
            setattr(a, name, narrow if dual else broad)
    print("Target: %s   run: %s\nInput:  %s\nOutput: %s/" % (tname, run, lin, auto))
    print("Mode:   %s   sensor: %s%s" % ("dual-band" if dual else "broadband", sensor,
          "" if a.sensor or found else " (scope not in the header: assumed; set --sensor if wrong)"))
    if a.dry_run:
        print("(dry run: nothing done)")
        return
    siril = find_siril()
    os.makedirs(auto, exist_ok=True)
    notes = ["astro-process %s %s (%s)" % (tname, run, datetime.datetime.now().strftime("%F %T")),
             "input: " + lin, "mode: " + ("dual-band" if dual else "broadband"), ""]

    def note(s):
        print(s)
        notes.append(s)

    # 01 crop
    data = read_fits(lin)
    if a.crop == "deep":
        x, y, w, h = deep_crop(data)
        a.crop = None
    elif a.crop:
        x, y, w, h = (int(v) for v in a.crop.split(","))
    else:
        x, y, w, h = auto_crop(data)
    note("01 crop: x=%d y=%d w=%d h=%d (from %dx%d)" % (x, y, w, h, data.shape[2], data.shape[1]))
    # Siril's crop y can count from the top or the bottom of the array depending on the
    # file's row order. A --crop rectangle is in Siril's own coordinates; for a measured
    # one, take the direction that returns the pixels that were measured.
    want = None if a.crop else data[:, y:y + h, x:x + w][:, ::8, ::8]
    for yy in ([y] if a.crop else [data.shape[1] - y - h, y]):
        out, _ = siril_step(siril, auto, "01_crop", ["load " + q(lin), "crop %d %d %d %d" % (x, yy, w, h),
                                                      "save " + q(os.path.join(auto, "01_crop"))], log)
        got = read_fits(out)[:, ::8, ::8]
        if want is None or (got.shape == want.shape and np.allclose(got, want, atol=1e-6)):
            break
    else:
        die("Siril's crop didn't return the measured area; pass --crop X,Y,W,H")
    empty = float((got == 0).all(axis=0).mean())
    if empty > 0.001:
        note("    note: %.1f%% of the crop is still empty canvas; pass --crop X,Y,W,H" % (100 * empty))
    del data
    prev = out
    if dual:
        prev = dual_band_steps(siril, auto, prev, a, sensor, note, log)
    else:
        prev = broadband_steps(siril, auto, prev, a, sensor, note, log)

    # 08 saturation + TIFF
    tif = os.path.join(auto, "%s_%s_auto" % (tname.split("_")[0], run))
    lines = ["load " + q(prev)]
    if dual and a.desat_cyan > 0:  # hue ranges: 3 = cyan, 2 = yellow to cyan, 0 = pink to orange
        lines += ["satu %.3f 0 3" % -a.desat_cyan, "satu %.3f 0 2" % (-a.desat_cyan / 2)]
    if a.saturation > 0:
        lines.append("satu %.3f 1.0%s" % (a.saturation, " 0" if dual else ""))
    lines += ["save " + q(os.path.join(auto, "08_final")), "savetif " + q(tif)]
    siril_step(siril, auto, "08_final", lines, log)
    sky, _, chans, _ = sky_stats(read_fits(os.path.join(auto, "08_final.fit")))
    note("08 saturation %.2f; final sky %.4f (R/G/B %s)" % (a.saturation, sky, " ".join("%.4f" % c for c in chans)))
    note("")
    note("TIFF (16-bit) for Photoshop: %s.tif" % tif)
    rc = sxt.find_rc_astro() if a.sxt else None
    if rc:
        print("StarXTerminator...", flush=True)
        try:
            starless, stars = sxt.split(tif + ".tif", rc, overwrite=True, log=log)
            note("StarXTerminator (unscreened stars): %s" % starless)
            note("                                    %s" % stars)
        except RuntimeError as e:
            note("StarXTerminator FAILED (the TIFF is fine; retry with astro-sxt): %s" % e)
    elif a.sxt:
        note("(rc-astro not found: StarXTerminator skipped; split the TIFF in Photoshop or with astro-sxt)")
    with open(os.path.join(auto, "README.txt"), "w") as f:
        f.write("\n".join(notes) + "\n")
    print("Steps and settings: %s/README.txt   Log: %s" % (auto, log))


if __name__ == "__main__":
    main()
