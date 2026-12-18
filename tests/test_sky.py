"""Tests for tools/dashboard/sky.py against known almanac values.

    python3 -m unittest discover tests
"""
import datetime
import os
import shutil
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "dashboard"))
import archive_index  # noqa: E402
import sky  # noqa: E402

UTC = datetime.timezone.utc
SEATTLE = {"lat": 47.61, "lon": -122.33, "tz": "America/Los_Angeles"}
TEXAS = {"lat": 31.55, "lon": -99.38, "tz": "America/Chicago"}


def local_minutes(iso):
    return int(iso[11:13]) * 60 + int(iso[14:16])


class SkyTest(unittest.TestCase):
    def test_sun_at_the_equinox(self):
        j = sky.jd(datetime.datetime(2026, 3, 20, 14, 46, tzinfo=UTC))      # March equinox 2026
        ra, dec = sky.ecl_to_eq(*sky.sun_ecl(j), j)
        self.assertLess(abs(dec), 0.05)
        self.assertLess(min(ra, 360 - ra), 0.1)

    def test_seattle_sunset_and_sunrise(self):
        n = sky.night(SEATTLE, datetime.date(2026, 12, 1), [])
        self.assertLess(abs(local_minutes(n["sunset"]) - (16 * 60 + 19)), 4)     # about 4:19 PM
        self.assertLess(abs(local_minutes(n["sunrise"]) - (7 * 60 + 38)), 4)     # about 7:38 AM
        self.assertTrue(n["sunrise"].startswith("2026-12-02"))
        # astronomical darkness starts roughly 1 h 50 min after sunset at this latitude in December
        self.assertLess(abs(local_minutes(n["dusk"]) - local_minutes(n["sunset"]) - 110), 10)

    def test_moon_phase(self):
        new = sky.moon_phase(sky.jd(datetime.datetime(2026, 12, 9, 6, tzinfo=UTC)))
        full = sky.moon_phase(sky.jd(datetime.datetime(2026, 12, 24, 1, tzinfo=UTC)))
        self.assertLess(new[0], 0.03)
        self.assertGreater(full[0], 0.97)
        q = sky.moon_phase(sky.jd(datetime.datetime(2026, 12, 1, 12, tzinfo=UTC)))
        self.assertFalse(q[1])                                 # after full: waning
        self.assertLess(abs(q[0] - 0.5), 0.12)                 # last quarter is about half lit
        names = [n for _, n in sky.principal_phases(datetime.datetime(2026, 11, 30, tzinfo=UTC), 30)]
        self.assertEqual(names[:4], ["Last quarter", "New Moon", "First quarter", "Full Moon"])

    def test_dark_window_and_target(self):
        m31 = {"id": "M31", "ra": 10.68, "dec": 41.27}
        n = sky.night(TEXAS, datetime.date(2026, 12, 9), [m31])     # new Moon: dark all night
        self.assertEqual(len(n["windows"]), 1)
        self.assertEqual(n["windows"][0][0], n["dusk"])              # the window starts exactly at dusk
        self.assertAlmostEqual(n["moonless_hours"], n["dark_hours"], places=1)
        t = n["targets"][0]
        self.assertAlmostEqual(t["transit_alt"], 90 - abs(31.55 - 41.27), places=1)
        self.assertTrue(19 * 60 < local_minutes(t["transit"]) < 21 * 60)    # crosses around 8 PM
        self.assertGreater(t["hours_moonless"], 5)
        full = sky.night(TEXAS, datetime.date(2026, 12, 23), [m31])  # full Moon: up all night
        self.assertEqual(full["windows"], [])
        self.assertEqual(full["targets"][0]["hours_moonless"], 0)
        self.assertGreater(full["targets"][0]["hours_dark"], 5)

    def test_moonlight_model(self):
        self.assertEqual(sky.moon_sky(10, 40, 95, 30), 0.0)                     # Moon below the horizon
        near, far = sky.moon_sky(10, 15, 40, 30), sky.moon_sky(10, 90, 40, 30)
        self.assertGreater(near, far)                                          # brighter close to the Moon
        self.assertGreater(sky.moon_sky(0, 60, 40, 30), sky.moon_sky(90, 60, 40, 30))   # full brighter than quarter
        self.assertGreater(sky.dark_sky(19.3, 0), sky.dark_sky(21.8, 0) * 5)    # suburban sky is ~10x brighter
        # A full Moon brightens a dark site's sky far more, relative to its own darkness, than a suburban one
        bm = sky.moon_sky(0, 60, 40, 30)
        self.assertLess(sky.dark_sky(21.8, 30) / (sky.dark_sky(21.8, 30) + bm),
                        sky.dark_sky(19.3, 30) / (sky.dark_sky(19.3, 30) + bm))

    def test_equivalent_hours(self):
        m31 = {"id": "M31", "ra": 10.68, "dec": 41.27, "label": "M 31"}
        ngc = {"id": "NGC281", "ra": 13.2, "dec": 56.6, "label": "NGC 281"}
        types = {"M31": "broadband", "NGC281": "lp"}
        site = dict(TEXAS, sqm=21.8)
        new = sky.night(site, datetime.date(2026, 12, 9), [m31, ngc], types=types)
        t = new["targets"][0]
        self.assertAlmostEqual(t["eq_bb"], t["hours_dark"], delta=0.1)          # no Moon: every hour counts
        self.assertGreater(t["quality"], 0.98)
        full = sky.night(site, datetime.date(2026, 12, 23), [m31, ngc], types=types)
        m, n = full["targets"]
        self.assertLess(m["quality"], 0.2)                                     # broadband is ruined by a full Moon
        self.assertGreater(n["eq_lp"], m["eq_bb"] * 3)                         # the LP filter keeps far more
        self.assertEqual((m["type"], n["type"]), ("broadband", "lp"))

    def test_plan_rules(self):
        times = [datetime.datetime(2026, 12, 1, 18, tzinfo=UTC) + datetime.timedelta(minutes=5 * i) for i in range(120)]
        on = lambda a, b, v: [v if a <= i < b else 0.0 for i in range(120)]
        ids = lambda p: [x["id"] for x in p["steps"]]
        effs = {"GAL": on(0, 70, 0.95), "NEB": on(0, 110, 0.9), "WINTER": on(60, 120, 0.9)}
        types = {"GAL": "broadband", "NEB": "lp", "WINTER": "lp"}
        p = sky.plan_night(times, effs, ["NEB", "GAL", "WINTER"], types, 0.8, {"GAL": "Galaxy"})
        self.assertEqual(ids(p), ["GAL", "WINTER"])             # dark sky goes to broadband, whatever its rank; then
        self.assertEqual(p["steps"][0]["end"], p["steps"][1]["start"])     # WINTER's 4 h beat NEB's 3 h ranked higher
        self.assertIn("Galaxy drops below 30", p["why"])
        effs["GAL"] = on(0, 70, 0.5)                            # a bright Moon: 50% of its moonless value
        p = sky.plan_night(times, effs, ["WINTER", "NEB", "GAL"], types, 0.8, {"GAL": "Galaxy"})
        self.assertEqual(ids(p), ["NEB", "WINTER"])             # LP all night: NEB until WINTER is up
        self.assertIsNone(sky.plan_night(times, effs, ["NOPE"], types))
        self.assertEqual(sky.plan_night(times, {"GAL": [0.0] * 120}, ["GAL"], types)["steps"], [])

    def test_plan_follows_the_moon(self):
        # The Moon sets halfway through; a nebula and a galaxy are both up all night
        times = [datetime.datetime(2026, 12, 1, 18, tzinfo=UTC) + datetime.timedelta(minutes=5 * i) for i in range(120)]
        on = lambda a, b, v: [v if a <= i < b else 0.0 for i in range(120)]
        moon = [i < 60 for i in range(120)]
        effs = {"NEB": [0.9] * 120, "GAL": [0.3 if m else 0.97 for m in moon]}
        types = {"NEB": "lp", "GAL": "broadband"}
        p = sky.plan_night(times, effs, ["NEB", "GAL"], types, 0.8, {"GAL": "Galaxy", "NEB": "Nebula"}, moon)
        self.assertEqual([x["id"] for x in p["steps"]], ["NEB", "GAL"])
        self.assertEqual(p["steps"][1]["start"], times[60].isoformat())     # switch as the Moon sets
        self.assertIn("as the Moon sets", p["why"])
        # A Moon that rises halfway: the galaxy first
        effs = {"NEB": [0.9] * 120, "GAL": [0.97 if not m else 0.3 for m in moon[::-1]]}
        p = sky.plan_night(times, effs, ["NEB", "GAL"], types, 0.8, None, moon[::-1])
        self.assertEqual([x["id"] for x in p["steps"]], ["GAL", "NEB"])
        # Never more than three targets, and a short dip does not earn a switch
        effs = {k: [0.9] * 120 for k in "ABCDE"}
        effs["E"] = [1.0 if 30 <= i < 36 else 0.5 for i in range(120)]
        p = sky.plan_night(times, effs, list("ABCDE"), {k: "lp" for k in "ABCDE"})
        self.assertEqual([x["id"] for x in p["steps"]], ["A"])
        self.assertLessEqual(len(sky.plan_night(times, {k: on(24 * j, 24 * j + 24, 0.9) for j, k in enumerate("ABCDE")},
                                                list("ABCDE"), {})["steps"]), 3)

    def test_separation(self):
        self.assertAlmostEqual(sky.separation(10, 20, 10, 20), 0, places=6)
        self.assertAlmostEqual(sky.separation(0, 0, 180, 0), 180, places=6)
        self.assertAlmostEqual(sky.separation(0, 90, 123, 0), 90, places=6)

    def test_target_coords_from_fits(self):
        tmp = tempfile.mkdtemp()
        try:
            def frame(target, name, ra, dec):
                d = os.path.join(tmp, "Targets", target, "raw", "2026-11-28_S30-TX_LP")
                os.makedirs(d, exist_ok=True)
                cards = ["SIMPLE  =                    T", "RA      =             %8.4f / deg" % ra,
                         "DEC     =             %8.4f / deg" % dec, "OBJECT  = 'x'", "END"]
                with open(os.path.join(d, name), "wb") as fh:
                    fh.write("".join(c.ljust(80) for c in cards).ljust(2880).encode("latin1"))
                return {"path": os.path.relpath(d, tmp), "frames": 1}
            targets = [
                {"id": "NGC281", "label": "NGC 281", "common": "", "sessions": [frame("NGC281", "Light_a.fit", 13.64, 56.78)]},
                {"id": "Saturn", "label": "Saturn", "common": "", "sessions": [frame("Saturn", "Light_b.fit", 10.6, 1.6)]},
                {"id": "IC5070_Pelican-Nebula", "label": "IC 5070", "common": "Pelican Nebula", "sessions": []},
            ]
            out = sky.target_coords(tmp, targets)
            self.assertEqual([(t["id"], t["ra"], t["dec"]) for t in out], [("NGC281", 13.64, 56.78)])
        finally:
            shutil.rmtree(tmp)

    def test_site_time_zones(self):
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, "_tools"))
            with open(os.path.join(tmp, "_tools", "sites.tsv"), "w") as fh:
                fh.write("-\t47.73\t-122.17\nTX\t31.55\t-99.38\n")
            with open(os.path.join(tmp, "_tools", "site-names.tsv"), "w") as fh:
                fh.write("# names\n-\tKirkland, WA\tAmerica/Los_Angeles\t19.3\nTX\tTexas\n")
            s = archive_index.load_sites(tmp)
            self.assertEqual(s[""]["tz"], "America/Los_Angeles")
            self.assertEqual((s[""]["sqm"], s["TX"]["sqm"]), (19.3, None))
            self.assertEqual(s["TX"]["name"], "Texas")
            self.assertEqual(s["TX"]["tz"], archive_index.local_zone())       # no zone given: this computer's
            sky.ZoneInfo(archive_index.local_zone())                         # and it is a real zone
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
