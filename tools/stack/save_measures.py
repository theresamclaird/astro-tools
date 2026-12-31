#!/usr/bin/env python3
"""Save Siril's measurements of every frame in a plate-solved sequence.

  save_measures.py WORK_DIR OUT.tsv

Used by astro-stack before it deletes a batch's debayered frames. Reads
WORK_DIR/pp_light_.seq and the headers of pp_light_*.fit, and writes one line per
frame. A frame is identified by its telescope and start time (DATE-OBS), which Siril
carries over from the raw file, so the lines can be matched to the archive later
(astro-index does that) whatever the files are called by then.
"""
import glob, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "mosaic"))
from frame_stats import read_seq  # noqa: E402
from seestar_split_panels import read_header  # noqa: E402

COLUMNS = ["telescope", "time", "fwhm", "wfwhm", "roundness", "background", "stars", "quality", "solved"]


def main(work, out):
    images, regs = read_seq(os.path.join(work, "pp_light_.seq"))
    if not regs or len(regs) != len(images):
        sys.exit("no usable measurements in the sequence (%d frames, %d measured)" % (len(images), len(regs)))
    files = {}
    for p in glob.glob(os.path.join(glob.escape(work), "pp_light_*.fit")):
        m = re.search(r"_(\d+)\.fit$", p)
        if m:
            files[int(m.group(1))] = p
    n = 0
    with open(out + ".partial", "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for (num, _), r in zip(images, regs):
            if num not in files:
                continue
            h = read_header(files[num])
            if not h.get("DATE-OBS"):
                continue
            fh.write("\t".join([h.get("TELESCOP", ""), h["DATE-OBS"]] + ["%.6g" % r[k] for k in (
                "fwhm", "wfwhm", "roundness", "bkg", "nstars", "quality")] + [str(int(r["solved"]))]) + "\n")
            n += 1
    if not n:
        os.remove(out + ".partial")
        sys.exit("no frame has a start time in its header")
    os.replace(out + ".partial", out)
    print("  saved Siril's measurements of %d frames" % n)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
