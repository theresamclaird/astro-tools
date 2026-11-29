"""JPEG previews of archive images for the dashboard.

  JPG / PNG / TIFF  -> Pillow, scaled down
  FITS (stacks)     -> read with numpy (only every n-th row and column, so a 2 GB
                       linear stack costs a fraction of a full read), then
                       auto-stretched per channel the way Siril/PixInsight's
                       screen-transfer function does, so a linear image is visible.
"""
import io
import math
import os

import numpy as np
from PIL import Image

VERSION = 2       # bump to invalidate cached previews after a change here
Image.MAX_IMAGE_PIXELS = 400_000_000   # stacked mosaics are big, and these files are our own

PIL_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
FITS_EXT = {".fit", ".fits"}
DTYPES = {8: ">u1", 16: ">i2", 32: ">i4", -32: ">f4", -64: ">f8"}


def can_render(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in PIL_EXT or ext in FITS_EXT


def render(path, width):
    ext = os.path.splitext(path)[1].lower()
    img = fits_image(path, width) if ext in FITS_EXT else pil_image(path, width)
    if img.width > width:
        img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85, optimize=True, progressive=True)
    return buf.getvalue()


def pil_image(path, width):
    im = Image.open(path)
    im.draft("RGB", (width, width))       # JPEG: decode at a reduced scale
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        a = np.asarray(im, dtype=np.float32)
        hi = float(np.percentile(a, 99.9)) or 1.0
        im = Image.fromarray(np.clip(a / hi * 255, 0, 255).astype(np.uint8))
    if im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    im.thumbnail((width, width * 4), Image.LANCZOS)
    return im


def fits_header(fh):
    hdr, size = {}, 0
    while True:
        block = fh.read(2880)
        if len(block) < 2880:
            raise ValueError("truncated FITS header")
        size += 2880
        for i in range(0, 2880, 80):
            card = block[i:i + 80].decode("latin1")
            key = card[:8].strip()
            if key == "END":
                return hdr, size
            if card[8:10] == "= ":
                val = card[10:].split("/", 1)[0].strip()
                if val.startswith("'"):
                    val = card[10:].strip().split("'")[1].strip()
                hdr[key] = val


def fits_image(path, width):
    with open(path, "rb") as fh:
        hdr, offset = fits_header(fh)
    bitpix = int(hdr["BITPIX"])
    naxis = int(hdr.get("NAXIS", 0))
    if naxis < 2:
        raise ValueError("no image data")
    nx, ny = int(hdr["NAXIS1"]), int(hdr["NAXIS2"])
    nc = int(hdr.get("NAXIS3", 1)) if naxis >= 3 else 1
    bzero, bscale = float(hdr.get("BZERO", 0) or 0), float(hdr.get("BSCALE", 1) or 1)
    data = np.memmap(path, dtype=DTYPES[bitpix], mode="r", offset=offset, shape=(nc, ny, nx))
    step = max(1, math.ceil(nx / width))
    chans = []
    for c in range(min(nc, 3)):
        a = np.asarray(data[c, ::step, ::step], dtype=np.float32)
        if bscale != 1 or bzero:
            a = a * bscale + bzero
        chans.append(a)
    if bitpix > 0:                 # integers -> 0..1 using the type's range after BZERO
        full = 65535.0 if bitpix == 16 else float(2 ** bitpix - 1)
        chans = [a / full for a in chans]
    rgb = np.stack([stretch(a) for a in chans], axis=-1) if len(chans) == 3 else stretch(chans[0])
    if not top_down(hdr):          # FITS rows normally run bottom-up (Siril); the Seestar writes them top-down
        rgb = np.flipud(rgb)
    mode = "RGB" if rgb.ndim == 3 else "L"
    return Image.fromarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8), mode)


def top_down(hdr):
    order = hdr.get("ROWORDER", "").upper()
    if order:
        return order == "TOP-DOWN"
    return "ZWO" in (hdr.get("CREATOR", "") + hdr.get("PRODUCER", "")).upper()


def mtf(m, x):
    """Midtones transfer function."""
    return ((m - 1) * x) / ((2 * m - 1) * x - m)


def stretch(a, target_bg=0.25, shadows_clip=-2.8):
    """Screen-transfer auto-stretch of a linear channel (values ~0..1)."""
    a = np.nan_to_num(a, nan=0.0, posinf=0.0, neginf=0.0)
    lo, hi = float(a.min()), float(a.max())
    if hi > 1.0 or lo < 0.0:          # unnormalised float data
        a = (a - lo) / ((hi - lo) or 1.0)
    sample = a[:: max(1, a.shape[0] // 512), :: max(1, a.shape[1] // 512)]
    sample = sample[sample > 0] if np.any(sample > 0) else sample.ravel()   # mosaic borders are 0
    med = float(np.median(sample))
    mad = float(np.median(np.abs(sample - med))) * 1.4826
    c0 = min(max(med + shadows_clip * mad, 0.0), 1.0)
    m = mtf(target_bg, med - c0) if med > c0 else 0.5
    x = np.clip((a - c0) / (1 - c0 or 1.0), 0, 1)
    return mtf(m, x)
