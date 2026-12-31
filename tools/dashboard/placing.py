"""Put a picture in its place on the sky, for the dashboard's Explore page.

  a stack (FITS)     astro-stack and the Seestar both write its position in the header
                     (a TAN projection, with SIP distortion terms from the Seestar)
  a finished image   has lost that, so its stars are matched to a stack of the same target:
                     small triangles of neighbouring stars keep their shape whatever the
                     scale, rotation, crop or mirroring, which pairs up the two star lists

A place is {"corners": [[ra, dec] x 4], ...} for the corners top left, top right, bottom
right, bottom left of the picture as render() draws it. Needs only numpy and Pillow.
"""
import io
import math
import os

import numpy as np
from PIL import Image, UnidentifiedImageError

import previews

VERSION = 1            # raise to place and draw everything again after a change here
MATCH_SIZE = 1500      # longest side, in pixels, at which stars are looked for
ENOUGH = 13            # matched stars needed to believe a match: unrelated fields agree on up to 9 by chance
PLENTY = 30            # and enough to stop looking for a better one


# ---------------------------------------------------------------- positions in FITS headers

class Wcs:
    """Pixel to sky for a TAN header (CDi_j, or CDELT with PCi_j or CROTA2; SIP terms if present)."""

    def __init__(self, hdr):
        if not hdr.get("CTYPE1", "").startswith("RA---TAN"):
            raise ValueError("no position in the header")
        num = lambda k, d=0.0: float(hdr.get(k, d) or d)
        self.crval = num("CRVAL1"), num("CRVAL2")
        self.crpix = np.array([num("CRPIX1"), num("CRPIX2")])
        if "CD1_1" in hdr:
            self.cd = np.array([[num("CD1_1"), num("CD1_2")], [num("CD2_1"), num("CD2_2")]])
        else:
            if "PC1_1" in hdr:
                pc = np.array([[num("PC1_1", 1), num("PC1_2")], [num("PC2_1"), num("PC2_2", 1)]])
            else:
                r = math.radians(num("CROTA2"))
                d1, d2 = num("CDELT1", 1), num("CDELT2", 1)
                pc = np.array([[math.cos(r), -math.sin(r) * d2 / d1], [math.sin(r) * d1 / d2, math.cos(r)]])
            self.cd = np.diag([num("CDELT1"), num("CDELT2")]) @ pc
        if abs(np.linalg.det(self.cd)) < 1e-14:
            raise ValueError("no scale in the header")
        self.sip = []
        for k in "AB":
            order = int(num(k + "_ORDER")) if hdr["CTYPE1"].endswith("-SIP") else 0
            self.sip.append([(p, q, num("%s_%d_%d" % (k, p, q))) for p in range(order + 1)
                             for q in range(order + 1 - p) if "%s_%d_%d" % (k, p, q) in hdr])

    def sky(self, xy):
        """RA, Dec in degrees of pixels counted from 0 in the order the file holds them."""
        u = np.asarray(xy, float) + 1 - self.crpix
        f = [sum((c * u[:, 0] ** p * u[:, 1] ** q for p, q, c in terms), np.zeros(len(u))) for terms in self.sip]
        return from_plane((u + np.stack(f, 1)) @ self.cd.T, *self.crval)


def from_plane(xi_eta, ra0, dec0):
    """Tangent plane (degrees) back to the sky."""
    x, y = np.radians(np.asarray(xi_eta, float)).T
    r0, d0 = math.radians(ra0), math.radians(dec0)
    den = math.cos(d0) - y * math.sin(d0)
    ra = r0 + np.arctan2(x, den)
    dec = np.arctan2(math.sin(d0) + y * math.cos(d0), np.hypot(x, den))
    return np.stack([np.degrees(ra) % 360, np.degrees(dec)], 1)


def header(path):
    with open(path, "rb") as fh:
        return previews.fits_header(fh)


def read_wcs(path):
    """The position a FITS file carries, or None."""
    try:
        return Wcs(header(path)[0])
    except (OSError, ValueError, KeyError):
        return None


# ---------------------------------------------------------------- reading pictures

def fits_pixels(path, longest):
    """(rows x columns x 3 linear floats averaged down to about `longest`, step). Rows stay in file order."""
    hdr, offset = header(path)
    nx, ny = int(hdr["NAXIS1"]), int(hdr["NAXIS2"])
    nc = int(hdr.get("NAXIS3", 1)) if int(hdr["NAXIS"]) >= 3 else 1
    bitpix, bzero, bscale = int(hdr["BITPIX"]), float(hdr.get("BZERO", 0) or 0), float(hdr.get("BSCALE", 1) or 1)
    data = np.memmap(path, dtype=previews.DTYPES[bitpix], mode="r", offset=offset, shape=(nc, ny, nx))
    step = max(1, round(max(nx, ny) / longest))
    h, w = ny // step, nx // step
    out = np.empty((h, w, 3), np.float32)
    for c in range(3):
        plane = data[min(c, nc - 1)]
        for y in range(0, h, 64):                    # in strips: a mosaic can be over a gigabyte
            n = min(64, h - y)
            a = np.asarray(plane[y * step:(y + n) * step, :w * step], np.float32) * bscale + bzero
            out[y:y + n, :, c] = np.nan_to_num(a).reshape(n, step, w, step).mean((1, 3))
    return out, step


def picture_pixels(path, longest):
    """(rows x columns x 3 floats 0..1, (width, height) of the original)."""
    im = Image.open(path)
    full = im.size
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        a = np.asarray(im, np.float32)
        im = Image.fromarray(np.clip(a / (float(np.percentile(a, 99.9)) or 1) * 255, 0, 255).astype(np.uint8))
    im = im.convert("RGB")
    im.thumbnail((longest, longest), Image.LANCZOS)
    return np.asarray(im, np.float32) / 255, full


def covered(a):
    """Where a stack has data: mosaics and rotated nights leave black borders."""
    return a.max(2) > 0


def trim(a, longest=700):
    """(left, top, right, bottom), as fractions, without the noisy edge strips that only a few nights reached."""
    k = max(1, max(a.shape[:2]) // longest)
    g = a[: a.shape[0] // k * k: k, : a.shape[1] // k * k: k].mean(2)
    on = g > 0
    box = []
    for img, ok in ((g, on), (g.T, on.T)):
        n = 48
        edges = np.linspace(0, img.shape[1], n + 1).astype(int)
        noise, full = np.full(n, np.inf), np.zeros(n)
        for i in range(n):
            s, m = img[:, edges[i]:edges[i + 1]], ok[:, edges[i]:edges[i + 1]]
            d, both = np.abs(np.diff(s, axis=0)), m[1:] & m[:-1]
            full[i] = m.mean()
            if both.sum() > 50:
                noise[i] = np.median(d[both])
        usual = np.median(noise[n // 4: 3 * n // 4])
        good = (noise <= 1.4 * usual) & (full > 0.6)
        i, j = 0, n
        while i < n * 0.3 and not good[i]:
            i += 1
        while j > n * 0.7 and not good[j - 1]:
            j -= 1
        box.append((i / n, j / n))
    return box[0][0], box[1][0], box[0][1], box[1][1]


# ---------------------------------------------------------------- matching stars

def stars(grey, most):
    """x, y of the brightest star-like spots, brightest first."""
    a = np.nan_to_num(grey.astype(np.float32))
    h, w = a.shape
    b = 32
    if h < 3 * b or w < 3 * b:
        return np.empty((0, 2))
    blocks = np.median(a[: h // b * b, : w // b * b].reshape(h // b, b, w // b, b).swapaxes(1, 2)
                       .reshape(h // b, w // b, -1), 2)
    a = a - np.asarray(Image.fromarray(blocks.astype(np.float32)).resize((w, h), Image.BILINEAR))
    noise = 1.4826 * float(np.median(np.abs(a - np.median(a)))) or 1e-9
    roll = lambda s, dy, dx: np.roll(np.roll(s, dy, 0), dx, 1)
    soft = sum(roll(a, dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9
    peak = soft > 4 * noise
    for dy in range(-4, 5):
        for dx in range(-4, 5):
            if (dy, dx) != (0, 0):
                other = roll(soft, dy, dx)
                peak &= soft >= other if (dy, dx) > (0, 0) else soft > other
    peak[:6] = peak[-6:] = False
    peak[:, :6] = peak[:, -6:] = False
    y, x = np.nonzero(peak)
    if not len(y):
        return np.empty((0, 2))
    r = np.arange(-3, 4)
    cut = np.clip(a[(y[:, None, None] + r[None, :, None]), (x[:, None, None] + r[None, None, :])], 0, None)
    flux = cut.sum((1, 2)) + 1e-9
    spot = np.stack([x + (cut * r[None, None, :]).sum((1, 2)) / flux, y + (cut * r[None, :, None]).sum((1, 2)) / flux], 1)
    return spot[np.argsort(-flux)[:most]]


def triangles(p, near=6):
    """Triangles of neighbouring stars: (corner numbers in a fixed order, the two side ratios)."""
    d = np.hypot(*(p[:, None] - p[None]).transpose(2, 0, 1))
    seen = set()
    for i, row in enumerate(np.argsort(d, 1)[:, :near]):
        k = [int(v) for v in row]
        for a in range(len(k)):
            for b in range(a + 1, len(k)):
                for c in range(b + 1, len(k)):
                    seen.add(tuple(sorted((k[a], k[b], k[c]))))
    t = np.array(sorted(seen))
    side = np.stack([d[t[:, 1], t[:, 2]], d[t[:, 0], t[:, 2]], d[t[:, 0], t[:, 1]]], 1)     # opposite each corner
    order = np.argsort(-side, 1)
    side, t = np.take_along_axis(side, order, 1), np.take_along_axis(t, order, 1)
    keep = side[:, 2] > 8
    return t[keep], np.stack([side[:, 1] / side[:, 0], side[:, 2] / side[:, 0]], 1)[keep]


def pairs(p, q, m, reach):
    """For the 2x3 matrix m taking p to q: which p land on a q, and on which."""
    r = p @ m[:, :2].T + m[:, 2]
    d = np.hypot(*(r[:, None] - q[None]).transpose(2, 0, 1))
    j = d.argmin(1)
    i = np.nonzero((d[np.arange(len(p)), j] < reach) & (d.argmin(0)[j] == np.arange(len(p))))[0]
    return i, j[i]


def similarity(p, q, mirrored):
    """Least-squares scale, turn and shift (and mirror) taking p to q, as a 2x3 matrix."""
    s = -1 if mirrored else 1
    a = np.zeros((2 * len(p), 4))
    a[::2] = np.stack([p[:, 0], -s * p[:, 1], np.ones(len(p)), np.zeros(len(p))], 1)
    a[1::2] = np.stack([s * p[:, 1], p[:, 0], np.zeros(len(p)), np.ones(len(p))], 1)
    u, v, x, y = np.linalg.lstsq(a, q.reshape(-1), rcond=None)[0]
    return np.array([[u, -s * v, x], [v, s * u, y]])


def match(p, q, tries=6000):
    """The 2x3 matrix taking star list p to star list q, and how many stars agree; (None, 0) if they don't match."""
    if min(len(p), len(q)) < ENOUGH:
        return None, 0
    (tp, rp), (tq, rq) = triangles(p), triangles(q)
    if not len(tp) or not len(tq):
        return None, 0
    d = np.abs(rp[:, None] - rq[None]).max(2)
    i, j = np.nonzero(d < 0.012)
    order = np.argsort(d[i, j])[:tries]
    best, most = None, 0
    turn = lambda t: np.sign((t[1][0] - t[0][0]) * (t[2][1] - t[0][1]) - (t[1][1] - t[0][1]) * (t[2][0] - t[0][0]))
    for a, b in zip(i[order], j[order]):
        u, v = p[tp[a]], q[tq[b]]
        flip = turn(u) != turn(v)
        m = similarity(u, v, flip)
        if np.abs(u @ m[:, :2].T + m[:, 2] - v).max() > 2:
            continue
        n = len(pairs(p, q, m, 2.5)[0])
        if n > most:
            best, most, mirrored = m, n, flip
            if most >= 0.5 * min(len(p), len(q)):
                break
    if most < 5:
        return None, 0
    for reach in (4, 3, 2.5):
        i, j = pairs(p, q, best, reach)
        if len(i) < 3:
            return None, 0
        best = similarity(p[i], q[j], mirrored)
    i, j = pairs(p, q, best, 2.5)
    if len(i) >= 20:                                 # enough to take up a slight stretch between two telescopes
        best = np.linalg.lstsq(np.c_[p[i], np.ones(len(i))], q[j], rcond=None)[0].T
    return (best, len(i)) if len(i) >= ENOUGH else (None, 0)


# ---------------------------------------------------------------- the two things the server asks for

def corner_pixels(w, h, box=(0, 0, 1, 1)):
    x0, y0, x1, y1 = box[0] * (w - 1), box[1] * (h - 1), box[2] * (w - 1), box[3] * (h - 1)
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], float)


def is_fits(path):
    return os.path.splitext(path)[1].lower() in previews.FITS_EXT


def rounded(sky):
    return [[round(float(a), 5), round(float(b), 5)] for a, b in sky]


def place(path, references=()):
    """Where a picture is on the sky. `references` are stacks to try for one without a position of its own."""
    if is_fits(path):
        wcs = read_wcs(path)
        if not wcs:
            return {"error": "The stack has no position in its header (it was not plate-solved)."}
        hdr = header(path)[0]
        box = trim(fits_pixels(path, 1400)[0])
        return {"corners": rounded(wcs.sky(corner_pixels(int(hdr["NAXIS1"]), int(hdr["NAXIS2"]), box))), "box": box}
    small, (w, h) = picture_pixels(path, MATCH_SIZE)
    scale = small.shape[1] / w
    lists, best = {}, {}
    for ref in references:
        wcs = read_wcs(ref)
        if not wcs:
            continue
        pixels, step = fits_pixels(ref, MATCH_SIZE)
        for n, m in ((60, 60), (150, 150), (60, 200), (200, 60)):       # a crop shares only some of the brightest
            p = lists.setdefault(n, stars(small.mean(2), n))
            matrix, found = match(p, stars(pixels.mean(2), m))
            if found > best.get("matched", 0):
                at = corner_pixels(w, h) * scale @ matrix[:, :2].T + matrix[:, 2]
                best = {"corners": rounded(wcs.sky(at * step + (step - 1) / 2)), "matched": found}
            if found >= PLENTY:
                return best
    if best:
        return best
    return {"error": "Its stars could not be matched to a stack of the same target."}


def try_place(path, references=()):
    """place(), with a file that cannot be read as a picture reported like one that cannot be placed."""
    try:
        return place(path, references)
    except (ValueError, KeyError, UnidentifiedImageError) as ex:
        return {"error": "The file could not be read: %s" % ex}


def develop(a, on):
    """A quick look at a linear stack: level the background, then lift the faint parts. Not a finished image."""
    h, w, _ = a.shape
    k = max(1, min(h, w) // 250)
    small, ok = a[::k, ::k], on[::k, ::k]
    yy, xx = np.mgrid[0:small.shape[0], 0:small.shape[1]] * k / max(h, w)
    base = np.stack([np.ones_like(xx), xx, yy], -1)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32) / max(h, w)
    out, noise = np.empty_like(a), []
    for c in range(3):
        keep = ok.copy()
        for _ in range(6):                           # a tilted plane through the darker sky
            fit = np.linalg.lstsq(base[keep], small[..., c][keep], rcond=None)[0]
            rest = small[..., c] - base @ fit
            mid = np.median(rest[keep])
            sd = 1.4826 * np.median(np.abs(rest[keep] - mid)) or 1e-9
            now = ok & (rest < mid + 0.8 * sd) & (rest > mid - 3 * sd)
            if now.sum() < 200:
                break
            keep = now
        out[..., c] = a[..., c] - (fit[0] + fit[1] * xs + fit[2] * ys)
        noise.append(sd)
    sd = float(np.mean(noise))
    high = [max(float(np.percentile(out[..., c][on], 99.6)), 1e-9) for c in range(3)]
    out *= (np.mean(high) / np.array(high, np.float32)) ** 0.35
    white = max(float(np.percentile(out[on].max(1), 99.97)), 3 * sd)
    x = np.clip((out + 2.2 * sd) / (white + 2.2 * sd), 0, 1)
    mid = min(max(float(np.median(x[on])), 1e-6), 0.5)
    t = 0.13
    m = mid * (t - 1) / (2 * mid * t - t - mid)
    x = previews.mtf(m, x)
    x = x + 0.35 * (x - x.mean(2, keepdims=True))
    return np.clip((x - 0.045) / 0.955, 0, 1)


def render(path, longest, box=None):
    """The picture as WebP with soft edges, so that neighbours blend on the sky."""
    if is_fits(path):
        a, _ = fits_pixels(path, max(longest, 1000))
        h, w = a.shape[:2]
        x0, y0, x1, y1 = box or (0, 0, 1, 1)
        a = a[round(y0 * h):max(round(y1 * h), 1), round(x0 * w):max(round(x1 * w), 1)]
        on = covered(a)
        a = develop(a, on) if on.sum() > 1000 else a * 0
    else:
        a, _ = picture_pixels(path, longest)
        on = np.ones(a.shape[:2], bool)
    im = Image.fromarray((a * 255 + 0.5).astype(np.uint8), "RGB")
    mask = Image.fromarray((on * 255).astype(np.uint8), "L")
    im.thumbnail((longest, longest), Image.LANCZOS)
    mask = np.asarray(mask.resize(im.size, Image.BOX), np.float32) / 255
    h, w = mask.shape
    soft = max(2.0, 0.02 * min(h, w))
    edge = np.minimum(np.minimum(np.arange(w)[None] + 0.0, w - 1.0 - np.arange(w)[None]),
                      np.minimum(np.arange(h)[:, None] + 0.0, h - 1.0 - np.arange(h)[:, None])) / soft
    edge = np.clip(edge, 0, 1)
    im.putalpha(Image.fromarray(((mask > 0.99) * edge * edge * (3 - 2 * edge) * 255).astype(np.uint8), "L"))
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=82, method=4)
    return buf.getvalue()
