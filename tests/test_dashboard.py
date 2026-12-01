"""Tests for tools/dashboard (archive scan, path safety, FITS previews) using a synthetic archive.

    python3 -m unittest discover tests
"""
import datetime
import io
import os
import shutil
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "dashboard"))
import archive_index  # noqa: E402
import server  # noqa: E402

try:
    import numpy as np
    from PIL import Image
    import previews
except ImportError:          # previews need the repo's venv (numpy, Pillow)
    previews = None


def touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def log_time(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%a %b %d %I:%M:%S %p PST %Y")


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        a = self.arc
        write(os.path.join(a, "_tools", "sites.tsv"), "-\t47.73\t-122.17\nTX\t31.55\t-99.38\n")
        write(os.path.join(a, "_tools", "site-names.tsv"), "# comment\n-\tKirkland, WA\nTX\tTexas\n")
        t = os.path.join(a, "Targets", "M31_Andromeda-Galaxy")
        home = os.path.join(t, "raw", "2026-10-11_S50_mosaic_IRCUT")
        for ts in ("20261011-210000", "20261011-230000", "20261012-013000"):
            touch(os.path.join(home, "Light_mosaic_M 31_10.0s_IRCUT_%s.fit" % ts), b"x" * 100)
            touch(os.path.join(home, "previews", "Light_mosaic_M 31_10.0s_IRCUT_%s_thn.jpg" % ts))
        tx = os.path.join(t, "raw", "2026-10-12_S30-TX_LP")
        for ts in ("20261012-220000", "20261012-220030"):
            touch(os.path.join(tx, "Light_M 31_30.0s_LP_%s.fit" % ts), b"x" * 100)
        touch(os.path.join(t, "seestar-stacks", "Stacked_3_mosaic_M 31_10.0s_IRCUT_20261012-013500.fit"))
        touch(os.path.join(t, "seestar-stacks", "Stacked_3_mosaic_M 31_10.0s_IRCUT_20261012-013500.jpg"))
        run = os.path.join(t, "processing", "2026-10-20_siril-all")
        write(os.path.join(run, "README.txt"),
              "astro-stack run 2026-10-20_siril-all\nframes: 5 selected, 4 stacked, from 2 batch master(s)\n"
              "settings: v1 debayer16\nnights:\n  2026-10-11_S50_mosaic_IRCUT\t3\n  2026-10-12_S30-TX_LP\t2\nmasters:\n  x.fit\n")
        touch(os.path.join(run, "M31_Andromeda-Galaxy_2026-10-20_siril-all_linear.fit"))
        touch(os.path.join(run, "m31_final-sxt.tif"))
        touch(os.path.join(run, "m31_final.png"))
        touch(os.path.join(run, "m31_scc.fit"))              # intermediate: not listed as an image
        touch(os.path.join(t, "processing", "batch-masters", "a.fit"))
        touch(os.path.join(t, "final", "2026-10-20_siril-all", "M31.tif"))
        touch(os.path.join(t, "final", "2026-09-23_old", "old.jpg"))
        # A target whose images were made from another target's frames
        write(os.path.join(a, "Targets", "IC5070_Pelican-Nebula", "processing", "2026-10-21_siril", "README.txt"),
              "frames: 3 selected\nnights:\n  2026-10-11_S50_mosaic_IRCUT\t3\n")
        os.makedirs(os.path.join(a, "incoming", "Seestar_Fit_x"))
        touch(os.path.join(a, "incoming", "Seestar_Fit_x", "a.fit"), b"12345")
        write(os.path.join(a, "_tools", "stack-queue.tsv"), "M31_Andromeda-Galaxy\t2026-10-12_S30-TX_LP\n")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def backup_log(self, name, start, complete=True, dest="atlas:/x", mode="verifying new files only"):
        text = "=== %s backup %s -> %s (%s)\n=== copy complete\n" % (log_time(start), self.arc, dest, mode)
        if complete:
            text += "Verified: all 5 file(s) copied in this run match the archive.\n=== %s BACKUP COMPLETE\n" % log_time(start + 60)
        write(os.path.join(self.arc, "_tools", "logs", name), text)

    def scan(self):
        return archive_index.scan(self.arc, None, "atlas:/x")

    def target(self, d, tid):
        return next(t for t in d["targets"] if t["id"] == tid)

    def test_sessions_hours_and_sites(self):
        d = self.scan()
        m = self.target(d, "M31_Andromeda-Galaxy")
        self.assertEqual(m["label"], "M 31")
        self.assertEqual(m["common"], "Andromeda Galaxy")
        s = {x["id"]: x for x in m["sessions"]}
        home, tx = s["2026-10-11_S50_mosaic_IRCUT"], s["2026-10-12_S30-TX_LP"]
        self.assertEqual((home["site"], home["scope"], home["mosaic"], home["filter"]), ("", "S50", True, "IRCUT"))
        self.assertEqual((tx["site"], tx["scope"], tx["mosaic"], tx["filter"]), ("TX", "S30", False, "LP"))
        self.assertEqual((home["frames"], home["seconds"]), (3, 30.0))
        self.assertEqual((tx["frames"], tx["seconds"], tx["exposures"]), (2, 60.0, {"30": 2}))
        self.assertEqual(home["previews"], 3)
        self.assertTrue(home["preview"].endswith("_thn.jpg"))
        names = {x["tag"]: x["name"] for x in d["sites"]}
        self.assertEqual(names, {"": "Kirkland, WA", "TX": "Texas"})

    def test_products(self):
        d = self.scan()
        m = self.target(d, "M31_Andromeda-Galaxy")
        p = {x["id"]: x for x in m["products"]}
        self.assertNotIn("processing/batch-masters", p)
        run = p["processing/2026-10-20_siril-all"]
        # 3 x 10 s + 2 x 30 s = 90 s selected; 4 of 5 frames stacked -> 72 s
        self.assertAlmostEqual(run["seconds"], 72.0)
        self.assertEqual(run["sites"], ["", "TX"])
        self.assertEqual(run["image"], "Targets/M31_Andromeda-Galaxy/processing/2026-10-20_siril-all/m31_final.png")
        self.assertEqual({i["name"] for i in run["images"]},
                         {"m31_final.png", "m31_final-sxt.tif", "M31_Andromeda-Galaxy_2026-10-20_siril-all_linear.fit"})
        fin = p["final/2026-10-20_siril-all"]
        self.assertEqual(fin["from_run"], "processing/2026-10-20_siril-all")    # borrows the run's nights
        self.assertAlmostEqual(fin["seconds"], 72.0)
        self.assertIsNone(p["final/2026-09-23_old"]["seconds"])
        st = next(x for x in m["products"] if x["kind"] == "seestar")
        self.assertEqual((st["frames"], st["seconds"], st["night"]), (3, 30.0, "2026-10-11"))
        self.assertTrue(st["image"].endswith(".jpg"))
        self.assertEqual(st["nights"][0]["session"], "2026-10-11_S50_mosaic_IRCUT")
        # images made from another target's light frames still get their integration
        pel = self.target(d, "IC5070_Pelican-Nebula")["products"][0]
        self.assertAlmostEqual(pel["seconds"], 30.0)
        self.assertEqual(pel["nights"][0]["target"], "M31_Andromeda-Galaxy")

    def test_backup_coverage(self):
        d = self.scan()
        self.assertFalse(any(s["backed_up"] for t in d["targets"] for s in t["sessions"]))   # no logs yet
        self.backup_log("backup-1.log", time.time() + 120)               # a backup that started after everything
        self.backup_log("backup-2.log", time.time() - 86400 * 3, dest="/media/usb")
        self.backup_log("backup-3.log", time.time() - 3600, complete=False)   # older, unfinished
        os.utime(os.path.join(self.arc, "_tools", "logs", "backup-3.log"), (time.time() - 3600, time.time() - 3600))
        d = self.scan()
        self.assertTrue(all(s["backed_up"] for t in d["targets"] for s in t["sessions"]))
        dests = {x["dest"]: x for x in d["backups"]["destinations"]}
        self.assertTrue(dests["atlas:/x"]["primary"])
        self.assertEqual(d["backup_primary"], "atlas:/x")
        self.assertEqual({r["status"] for r in d["backups"]["runs"]}, {"ok", "failed"})
        # a session added after the last good backup is not covered
        touch(os.path.join(self.arc, "Targets", "NGC281", "raw", "2026-11-27_S30-TX_LP",
                           "Light_NGC 281_30.0s_LP_20261127-220000.fit"))
        self.backup_log("backup-1.log", time.time() - 60)
        d = self.scan()
        ngc = self.target(d, "NGC281")["sessions"][0]
        self.assertFalse(ngc["backed_up"])

    def full_check_log(self, name, start, gib, verify_after, took, complete=True):
        t = lambda ts: datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
        text = ("=== %s backup %s -> atlas:/x (full verification)\nArchive: ~%d GiB   Free at destination: 1 GiB\n"
                "=== %s copy complete\n=== %s verifying all 10 files (the destination checksums its own disks)\n"
                % (log_time(start), self.arc, gib, t(start + verify_after), t(start + verify_after)))
        if complete:
            text += "Verified: all 10 files in the manifest match the archive.\n=== %s BACKUP COMPLETE\n" % log_time(
                start + verify_after + took)
        write(os.path.join(self.arc, "_tools", "logs", name), text)

    def test_full_check_rate_and_running_status(self):
        day = 86400
        self.full_check_log("backup-a.log", time.time() - 9 * day, 800, 60, 800 / 25 * 60)    # 25 GiB/min
        self.full_check_log("backup-b.log", time.time() - 8 * day, 900, 60, 900 / 30 * 60)    # 30 GiB/min
        self.full_check_log("backup-c.log", time.time() - 7 * day, 1000, 60, 1000 / 10 * 60)  # a slow outlier
        self.full_check_log("backup-d.log", time.time() - 3600, 1100, 30, 0, complete=False)  # running now
        old = time.time() - 3000
        os.utime(os.path.join(self.arc, "_tools", "logs", "backup-d.log"), (old, old))      # silent for 50 min
        runs = archive_index.parse_backups(self.arc, "atlas:/x")["runs"]
        self.assertEqual(runs[0]["status"], "failed")              # no backup process: it did not finish
        runs = archive_index.parse_backups(self.arc, "atlas:/x", backup_active=True)["runs"]
        self.assertEqual(runs[0]["status"], "running")             # a backup process is alive: still going
        self.assertEqual(runs[0]["archive_gib"], 1100)
        rate, n = archive_index.verify_rate(runs, "atlas:/x")
        self.assertEqual(n, 3)
        self.assertAlmostEqual(rate * 60, 25, places=3)            # the median, not the outlier
        self.assertEqual(archive_index.verify_rate(runs, "/elsewhere"), (None, 0))

    def test_retired_destination_is_never_primary(self):
        self.backup_log("backup-1.log", time.time() - 86400 * 30, dest="/media/usb")
        self.backup_log("backup-2.log", time.time() - 86400 * 40)
        d = archive_index.scan(self.arc, None, None, retired=("/media/usb",))
        dests = {x["dest"]: x for x in d["backups"]["destinations"]}
        self.assertTrue(dests["/media/usb"]["retired"])
        self.assertEqual(d["backup_primary"], "atlas:/x")       # newest active one, not the retired one
        self.assertEqual(d["backups"]["destinations"][-1]["dest"], "/media/usb")
        d = archive_index.scan(self.arc, None, "atlas:/x", retired=("atlas:/x",))
        self.assertFalse({x["dest"]: x for x in d["backups"]["destinations"]}["atlas:/x"]["retired"])  # never the primary

    def test_clock_after_midnight(self):
        start = datetime.datetime(2026, 11, 29, 23, 50, 0).timestamp()
        self.assertEqual(archive_index.clock_after(start, "23:55:00") - start, 300)
        self.assertEqual(archive_index.clock_after(start, "00:10:00") - start, 1200)

    def test_incoming_and_queue(self):
        d = self.scan()
        self.assertEqual([(i["name"], i["files"], i["bytes"]) for i in d["incoming"]], [("Seestar_Fit_x", 1, 5)])
        self.assertEqual(d["stack_queue"], [{"target": "M31_Andromeda-Galaxy", "session": "2026-10-12_S30-TX_LP"}])

    def test_nas_housekeeping_folders_are_skipped(self):
        before = [t["id"] for t in self.scan()["targets"]]
        for d in ("Targets/@eaDir/x", "Targets/#recycle/y", "Targets/M31_Andromeda-Galaxy/raw/@eaDir/z"):
            os.makedirs(os.path.join(self.arc, d))
        d = self.scan()
        self.assertEqual([t["id"] for t in d["targets"]], before)
        m31 = next(t for t in d["targets"] if t["id"] == "M31_Andromeda-Galaxy")
        self.assertFalse(any("@eaDir" in s["id"] for s in m31["sessions"]))

    def test_safe_path(self):
        self.assertIsNotNone(server.safe_path(self.arc, "Targets/M31_Andromeda-Galaxy/final/2026-09-23_old/old.jpg"))
        for bad in ("../x", "/etc/passwd", "Targets/../../etc/passwd", "Targets", "", "a\x00b"):
            self.assertIsNone(server.safe_path(self.arc, bad), bad)
        os.symlink("/etc", os.path.join(self.arc, "Targets", "escape"))
        self.assertIsNone(server.safe_path(self.arc, "Targets/escape/passwd"))


@unittest.skipIf(previews is None, "numpy/Pillow not installed (use the repo's .venv)")
class PreviewTest(unittest.TestCase):
    def fits(self, path, data, cards=()):
        nc, ny, nx = data.shape
        hdr = ["SIMPLE  =                    T", "BITPIX  =                  -32", "NAXIS   =                    3",
               "NAXIS1  = %20d" % nx, "NAXIS2  = %20d" % ny, "NAXIS3  = %20d" % nc] + list(cards) + ["END"]
        raw = "".join(c.ljust(80) for c in hdr)
        raw = raw.ljust((len(raw) + 2879) // 2880 * 2880).encode("latin1")
        with open(path, "wb") as fh:
            fh.write(raw + data.astype(">f4").tobytes())

    def test_fits_orientation_and_stretch(self):
        tmp = tempfile.mkdtemp()
        try:
            rng = np.random.default_rng(1)
            data = (0.01 + rng.normal(0, 0.002, (3, 40, 60))).astype(np.float32)   # sky background with noise
            data[:, 0:4, :] = 0.5          # bright first rows (FITS row 0 = bottom of the image)
            for name, cards, bright_at_top in (("siril.fit", ["PROGRAM = 'Siril 1.4.4'"], False),
                                               ("seestar.fit", ["CREATOR = 'ZWO Seestar S30 Pro'"], True)):
                p = os.path.join(tmp, name)
                self.fits(p, data, cards)
                im = Image.open(io.BytesIO(previews.render(p, 60))).convert("L")
                a = np.asarray(im, dtype=float)
                top, bottom = a[:3].mean(), a[-3:].mean()
                self.assertEqual(top > bottom, bright_at_top, name)
                self.assertGreater(a[10:30].mean(), 20, "background should be stretched up from black")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
