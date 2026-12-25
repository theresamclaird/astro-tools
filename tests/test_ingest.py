"""Tests for tools/ingest.py using a synthetic archive and fake Seestar output.

    python3 -m unittest discover tests
"""
import datetime, os, re, shutil, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INGEST = os.path.join(REPO, "tools", "ingest.py")


def fake_fits(path, creator, filt="IRCUT", obj="M 31", size=20000, site=None, serial=None):
    cards = ["SIMPLE  =                    T", "BITPIX  =                   16", "NAXIS   =                    0",
             "CREATOR = '%s'" % creator, "FILTER  = '%s'" % filt, "OBJECT  = '%s'" % obj]
    if serial:
        cards.append("TELESCOP= '%s_%s'" % (creator.split("Seestar ")[-1], serial))
    if site:
        cards += ["SITELONG=             %8.4f / longitude" % site[1], "SITELAT =             %8.4f / latitude" % site[0]]
    cards.append("END")
    hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode("latin1")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(hdr + os.urandom(size))


def touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        for t in ("M31_Andromeda-Galaxy", "NGC6946_Fireworks-Galaxy", "Moon"):
            os.makedirs(os.path.join(self.arc, "Targets", t))
        touch(os.path.join(self.arc, "MANIFEST.sha256"), b"")
        with open(os.path.join(self.arc, "Targets", "M31_Andromeda-Galaxy", "notes.md"), "w") as fh:
            fh.write("# M31\n\n## Raw sessions\n\nold table\n\n## Notes\n\n- keep me\n")
        s50 = os.path.join(self.tmp, "src", "MyWorks")
        self.src = s50
        for d, t in (("20261011", "201500"), ("20261012", "013000")):   # one night, both sides of midnight
            n = "Light_mosaic_M 31_10.0s_IRCUT_%s-%s" % (d, t)
            fake_fits(os.path.join(s50, "M 31_mosaic_sub", n + ".fit"), "ZWO Seestar S50 Pro")
            touch(os.path.join(s50, "M 31_mosaic_sub", n + ".jpg"))
            touch(os.path.join(s50, "M 31_mosaic_sub", n + "_thn.jpg"))
        fake_fits(os.path.join(s50, "C 12_sub", "Light_C 12_10.0s_IRCUT_20261011-210000.fit"), "ZWO Seestar S50 Pro")
        fake_fits(os.path.join(s50, "NGC 7331_sub", "Light_NGC 7331_10.0s_LP_20261011-220000.fit"),
                  "ZWO Seestar S30", filt="LP")
        touch(os.path.join(s50, "M 31_mosaic", "Stacked_2_mosaic_M 31_10.0s_IRCUT_20261012-013000.fit"))
        touch(os.path.join(s50, "M 31_mosaic", "Stacked_2_mosaic_M 31_10.0s_IRCUT_20261012-013000_thn.jpg"))
        touch(os.path.join(s50, "Lunar_video", "2026-10-11-203000-Lunar.mp4"))
        touch(os.path.join(s50, "random.txt"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_ingest(self, *args):
        p = subprocess.run([sys.executable, INGEST, self.src, "--archive", self.arc] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        return p.returncode, p.stdout

    def exists(self, rel):
        return os.path.exists(os.path.join(self.arc, rel))

    def test_dry_run_changes_nothing(self):
        rc, out = self.run_ingest("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("Dry run", out)
        self.assertFalse(self.exists("Targets/M31_Andromeda-Galaxy/raw"))

    def test_ingest_layout_manifest_notes_and_rerun(self):
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        night = "Targets/M31_Andromeda-Galaxy/raw/2026-10-11_S50_mosaic_IRCUT/"
        self.assertTrue(self.exists(night + "Light_mosaic_M 31_10.0s_IRCUT_20261011-201500.fit"))
        self.assertTrue(self.exists(night + "Light_mosaic_M 31_10.0s_IRCUT_20261012-013000.fit"))  # after midnight
        self.assertTrue(self.exists(night + "previews/Light_mosaic_M 31_10.0s_IRCUT_20261012-013000_thn.jpg"))
        self.assertTrue(self.exists("Targets/NGC6946_Fireworks-Galaxy/raw/2026-10-11_S50_IRCUT/"
                                    "Light_C 12_10.0s_IRCUT_20261011-210000.fit"))           # Caldwell alias
        self.assertTrue(self.exists("Targets/NGC7331/raw/2026-10-11_S30_LP/"
                                    "Light_NGC 7331_10.0s_LP_20261011-220000.fit"))          # new target, S30 from header
        self.assertTrue(self.exists("Targets/M31_Andromeda-Galaxy/seestar-stacks/"
                                    "Stacked_2_mosaic_M 31_10.0s_IRCUT_20261012-013000.fit"))
        self.assertFalse(self.exists("Targets/M31_Andromeda-Galaxy/seestar-stacks/"
                                     "Stacked_2_mosaic_M 31_10.0s_IRCUT_20261012-013000_thn.jpg"))
        self.assertTrue(self.exists("Targets/Moon/raw/2026-10-11_Seestar/2026-10-11-203000-Lunar.mp4"))
        self.assertIn("random.txt", out)                                                    # reported, not copied

        # manifest entries verify
        import hashlib
        lines = open(os.path.join(self.arc, "MANIFEST.sha256")).read().splitlines()
        self.assertEqual(len(lines), 10)
        for line in lines:
            digest, rel = line[:64], line[66:]
            with open(os.path.join(self.arc, rel), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), digest, rel)

        # notes.md: table refreshed, user notes kept
        notes = open(os.path.join(self.arc, "Targets/M31_Andromeda-Galaxy/notes.md")).read()
        self.assertIn("`2026-10-11_S50_mosaic_IRCUT` | 2 |", notes)
        self.assertNotIn("old table", notes)
        self.assertIn("- keep me", notes)

        # re-run copies nothing
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("Nothing new to ingest", out)

    def queue(self):
        p = os.path.join(self.arc, "_tools", "stack-queue.tsv")
        if not os.path.exists(p):
            return None
        with open(p) as fh:
            return fh.read().splitlines()

    def test_stack_queue(self):
        rc, out = self.run_ingest("--dry-run")
        self.assertIsNone(self.queue())                     # dry run queues nothing
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        # one line per night that got light frames; seestar-stacks and Moon video aren't queued
        self.assertEqual(self.queue(), ["M31_Andromeda-Galaxy\t2026-10-11_S50_mosaic_IRCUT",
                                        "NGC6946_Fireworks-Galaxy\t2026-10-11_S50_IRCUT",
                                        "NGC7331\t2026-10-11_S30_LP"])
        self.assertIn("Queued for `astro-stack --changed`", out)
        # a later frame for an already-queued night isn't queued twice
        fake_fits(os.path.join(self.src, "M 31_mosaic_sub", "Light_mosaic_M 31_10.0s_IRCUT_20261012-020000.fit"),
                  "ZWO Seestar S50 Pro")
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.queue()), 3)

    def test_cancel_exits_2(self):
        p = subprocess.run([sys.executable, INGEST, self.src, "--archive", self.arc], input="n\n",
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertFalse(self.exists("Targets/M31_Andromeda-Galaxy/raw"))

    def test_conflict_is_not_overwritten(self):
        dst = os.path.join(self.arc, "Targets/NGC6946_Fireworks-Galaxy/raw/2026-10-11_S50_IRCUT/"
                                     "Light_C 12_10.0s_IRCUT_20261011-210000.fit")
        touch(dst, b"different")
        rc, out = self.run_ingest("--yes")
        self.assertIn("CONFLICTS", out)
        self.assertEqual(open(dst, "rb").read(), b"different")



HOME, TX = (47.73, -122.17), (31.55, -99.38)


class SiteTest(unittest.TestCase):
    """A Starfront-style download: one flat folder mixing a rental S30 Pro night and
    home S50 Pro frames (plus the app's name_1.fit duplicate copies)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        os.makedirs(os.path.join(self.arc, "Targets", "IC1318_Sadr-Region"))
        touch(os.path.join(self.arc, "MANIFEST.sha256"), b"")
        self.src = os.path.join(self.tmp, "Seestar_Fit_2026-11-23_19-38-52")
        # sorted first: the S30 frames (this used to decide the scope for the whole folder)
        for t in ("023209", "023221", "023232"):
            fake_fits(os.path.join(self.src, "Light_IC 443_10.0s_LP_20261123-%s.fit" % t),
                      "ZWO Seestar S30 Pro", filt="LP", obj="IC 443", site=TX)
        for t in ("195156", "195211"):
            n = os.path.join(self.src, "Light_mosaic_Sadr_10.0s_IRCUT_20260920-%s" % t)
            fake_fits(n + ".fit", "ZWO Seestar S50 Pro", obj="Sadr", site=HOME)
            shutil.copyfile(n + ".fit", n + "_1.fit")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def sites(self, text):
        touch(os.path.join(self.arc, "_tools", "sites.tsv"), text.encode())

    def run_ingest(self, *args):
        p = subprocess.run([sys.executable, INGEST, self.src, "--archive", self.arc] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        return p.returncode, p.stdout

    def exists(self, rel):
        return os.path.exists(os.path.join(self.arc, rel))

    def test_site_tag_and_per_file_scope(self):
        self.sites("# tag\tlat\tlon\n-\t47.7\t-122.2\nTX\t31.5\t-99.4\n")
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.exists("Targets/IC443/raw/2026-11-22_S30-TX_LP/Light_IC 443_10.0s_LP_20261123-023209.fit"))
        self.assertTrue(self.exists("Targets/IC1318_Sadr-Region/raw/2026-09-20_S50_mosaic_IRCUT/"
                                    "Light_mosaic_Sadr_10.0s_IRCUT_20260920-195156.fit"))   # home: untagged, still S50
        self.assertIn("skipping 2 duplicate copies", out)
        self.assertNotIn("Not recognized", out)
        self.assertEqual(len(open(os.path.join(self.arc, "MANIFEST.sha256")).read().splitlines()), 5)
        q = open(os.path.join(self.arc, "_tools", "stack-queue.tsv")).read().splitlines()
        self.assertIn("IC443\t2026-11-22_S30-TX_LP", q)

    def test_unknown_site_is_not_copied(self):
        self.sites("-\t47.7\t-122.2\n")
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNKNOWN SITE", out)
        self.assertIn("31.55, -99.38", out)
        self.assertFalse(self.exists("Targets/IC443"))
        self.assertTrue(self.exists("Targets/IC1318_Sadr-Region/raw/2026-09-20_S50_mosaic_IRCUT"))

    def test_two_locations_without_sites_file_stop(self):
        rc, out = self.run_ingest("--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("more than one location", out)

    def test_site_option_overrides_headers(self):
        os.remove(os.path.join(self.src, "Light_mosaic_Sadr_10.0s_IRCUT_20260920-195156.fit"))
        os.remove(os.path.join(self.src, "Light_mosaic_Sadr_10.0s_IRCUT_20260920-195211.fit"))
        rc, out = self.run_ingest("--yes", "--site", "tx")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.exists("Targets/IC443/raw/2026-11-22_S30-TX_LP"))
        # with the originals gone, the _1 copies are no longer duplicates, so they are left alone
        self.assertIn("Not recognized", out)

    # ---- videos the app saves under a random ID

    VIDEO = "6061CB1C-7312-4497-A3A0-C4FBE8B43D1B.mp4"
    SITES = b"-\t47.7\t-122.2\nTX\t31.5\t-99.4\n"

    def app_video(self, when=(2026, 12, 24, 8, 53), data=b"moon"):
        """A video as astro-fetch leaves it in incoming/; from now on that is the source."""
        self.src = os.path.join(self.tmp, "incoming")
        path = os.path.join(self.src, "hermes", "bb849c07", "MyWorks", "Lunar_video", self.VIDEO)
        touch(path, data)
        t = datetime.datetime(*when).timestamp()
        os.utime(path, (t, t))

    def archived_frame(self, session="2026-12-21_S30-TX_LP", serial="bb849c07"):
        fake_fits(os.path.join(self.arc, "Targets", "IC434", "raw", session,
                               "Light_IC 434_30.0s_LP_20261221-200704.fit"), "ZWO Seestar S30 Pro", serial=serial)

    def test_app_video_gets_night_scope_and_site(self):
        touch(os.path.join(self.arc, "_tools", "sites.tsv"), self.SITES)
        self.archived_frame("2026-12-20_S50_LP", serial="aaaaaaaa")
        self.archived_frame()
        self.app_video()
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.exists("Targets/Moon/raw/2026-12-23_S30-TX/2026-12-23-Lunar-6061CB1C.mp4"), out)
        self.assertIn("NIGHT GUESSED", out)
        # again, and downloaded again under another ID on another day: already archived
        rc, out = self.run_ingest("--yes")
        self.assertIn("already in archive: 1", out)
        self.VIDEO = "7" + self.VIDEO[1:]
        self.app_video(when=(2026, 12, 28, 9, 0))
        rc, out = self.run_ingest("--yes")
        self.assertEqual((rc, "Nothing new" in out, "GUESSED" in out), (0, True, False), out)

    def test_app_video_night_option_and_evening(self):
        self.app_video(when=(2026, 12, 24, 20, 0))
        rc, out = self.run_ingest("--dry-run")
        self.assertIn("2026-12-24_Seestar", out)                # downloaded in the evening: that same night
        rc, out = self.run_ingest("--yes", "--night", "2026-12-22", "--site", "TX")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("GUESSED", out)
        self.assertTrue(self.exists("Targets/Moon/raw/2026-12-22_Seestar-TX/2026-12-22-Lunar-6061CB1C.mp4"), out)
        self.assertEqual(self.run_ingest("--night", "yesterday")[0], 2)

    def test_app_video_from_unknown_telescope_waits(self):
        touch(os.path.join(self.arc, "_tools", "sites.tsv"), self.SITES)
        self.app_video()
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNKNOWN TELESCOPE", out)
        self.assertFalse(self.exists("Targets/Moon/raw"))
        # a light frame from the same telescope, in the same ingest, settles it
        fake_fits(os.path.join(self.src, "hermes", "bb849c07", "MyWorks", "IC 434_sub",
                               "Light_IC 434_30.0s_LP_20261223-200704.fit"), "ZWO Seestar S30 Pro",
                  filt="LP", site=(31.55, -99.38), serial="bb849c07")
        rc, out = self.run_ingest("--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.exists("Targets/Moon/raw/2026-12-23_S30-TX/2026-12-23-Lunar-6061CB1C.mp4"), out)

    def test_integration_time_from_exposure(self):
        fake_fits(os.path.join(self.src, "Light_IC 443_30.0s_LP_20261123-030000.fit"),
                  "ZWO Seestar S30 Pro", filt="LP", obj="IC 443", site=TX)
        self.sites("-\t47.7\t-122.2\nTX\t31.5\t-99.4\n")
        rc, out = self.run_ingest("--dry-run")
        self.assertIn("IC443/raw/2026-11-22_S30-TX_LP  (4 light frames, 0.0 h)", out)
        self.assertNotIn("at 10 s", out)


if __name__ == "__main__":
    unittest.main()
