"""Tests for tools/dashboard/weather.py with a fake network.

    python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "dashboard"))
import archive_index  # noqa: E402
import weather  # noqa: E402

TEXAS = {"tag": "TX", "lat": 31.5469, "lon": -99.3819, "tz": "America/Chicago", "csc": "StrfrntObsTX"}
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 50
NOW = 1796137200.0          # 2026-12-01 15:00 UTC


def domain(times):
    return ("<Domains><DimensionDomain><ows:Identifier>time</ows:Identifier><Domain>%s</Domain>"
            "</DimensionDomain></Domains>" % times).encode()


class FakeNet:
    def __init__(self):
        self.calls = []
        self.missing = set()          # tile times that 404
        self.down = False

    def __call__(self, url, timeout=20):
        self.calls.append(url)
        if self.down:
            raise urllib.error.URLError("no network")
        if "open-meteo" in url:
            t0 = 1796083200
            h = {"time": [t0 + 3600 * i for i in range(48)]}
            for k in weather.HOURLY:
                h[k] = [10] * 48
            return json.dumps({"hourly": h, "hourly_units": {"temperature_2m": "°F"}, "elevation": 443}).encode()
        if "/all/" in url:
            return domain("2026-12-01T11:00:00Z/2026-12-01T14:20:00Z/PT10M,2026-12-01T14:40:00Z/2026-12-01T14:50:00Z/PT10M")
        if "api.weather.gov" in url:
            return json.dumps({"properties": {"radarStation": "KSJT"}}).encode()
        if url.endswith(".png"):
            if any(t in url for t in self.missing):
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return PNG
        raise AssertionError(url)


class WeatherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.net = FakeNet()
        self.now = [NOW]
        self.w = weather.Weather(self.tmp, fetch=self.net, now=lambda: self.now[0])

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_forecast_rounds_coordinates_and_caches(self):
        f = self.w.forecast(TEXAS)
        self.assertIsNone(f["error"])
        self.assertEqual(len(f["hourly"]["time"]), 48)
        self.assertTrue(f["hourly"]["local"][0].endswith("-06:00"))           # site-local times
        self.assertIn("latitude=31.5&longitude=-99.4", self.net.calls[0])      # about 10 km, not the exact site
        self.w.forecast(TEXAS)
        self.assertEqual(len(self.net.calls), 1)                               # cached
        self.now[0] += weather.FORECAST_TTL + 1
        self.net.down = True
        stale = weather.Weather(self.tmp, fetch=self.net, now=lambda: self.now[0]).forecast(TEXAS)   # from disk
        self.assertTrue(stale["stale"])
        self.assertEqual(len(stale["hourly"]["time"]), 48)
        self.assertIn("no network", stale["error"])

    def test_domain_and_loop_frames(self):
        times = weather.parse_domain(domain("2026-12-01T11:00:00Z/2026-12-01T14:20:00Z/PT10M,"
                                            "2026-12-01T14:40:00Z/2026-12-01T14:50:00Z/PT10M").decode())
        self.assertEqual(len(times), 21 + 2)
        frames = weather.loop_frames(times)
        self.assertEqual(frames[-1], "2026-12-01T14:50:00Z")
        self.assertIn("2026-12-01T14:20:00Z", frames)                          # 14:30 is missing: nearest taken
        self.assertEqual(frames, sorted(frames))
        self.assertLessEqual(len(frames), weather.LOOP_HOURS * 60 // weather.LOOP_STEP + 1)
        self.assertEqual(weather.parse_domain("<x/>"), [])

    def test_satellite_choice(self):
        pick = lambda lat, lon: weather.satellite_for(lat, lon)[0]
        self.assertEqual(pick(31.5, -99.4), "GOES-East")       # Rockwood
        self.assertEqual(pick(47.7, -122.2), "GOES-West")      # Kirkland
        self.assertEqual(pick(19.8, -155.5), "GOES-West")      # Hawaii
        self.assertEqual(pick(-31.3, 149.1), "Himawari")       # Siding Spring
        self.assertEqual(pick(-30.2, -70.7), "GOES-East")      # Chile
        self.assertIsNone(pick(51.5, 0.0))                     # Europe: no satellite in GIBS

    def test_site_drops_frames_not_up_yet(self):
        self.net.missing = {"2026-12-01T14:50:00Z"}
        s = self.w.site(TEXAS)
        geo = s["satellite"]["layers"]["geocolor"]
        self.assertEqual(geo["frames"][-1], "2026-12-01T14:20:00Z")   # 14:50 not up yet; 14:30 never listed
        self.assertNotIn("2026-12-01T14:50:00Z", geo["frames"])
        self.assertEqual(s["radar"]["station"], "KSJT")
        self.assertTrue(s["radar"]["loop"].endswith("/KSJT_loop.gif"))
        self.assertEqual(s["chart"]["page"], "https://www.cleardarksky.com/c/StrfrntObsTXkey.html")

    def test_radar_outside_the_us(self):
        def net(url, timeout=20):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        w = weather.Weather(self.tmp, fetch=net, now=lambda: NOW)
        self.assertIsNone(w.radar({"lat": -31.3, "lon": 149.1}))

    def test_tiles_are_checked_and_cached(self):
        self.assertIsNone(self.w.tile("../../etc/passwd", None, 1, 0, 0))
        self.assertIsNone(self.w.tile("GOES-East_ABI_GeoColor", "2026-12-01T14:50:00Z", 8, 0, 0))   # beyond its zoom
        self.assertIsNone(self.w.tile("GOES-East_ABI_GeoColor", "2026-12-01T14:50:00Z", 6, 64, 0))  # off the map
        self.assertIsNone(self.w.tile("GOES-East_ABI_GeoColor", "now/../x", 6, 26, 14))
        self.assertIsNone(self.w.tile("GOES-East_ABI_GeoColor", None, 6, 26, 14))                  # needs a time
        self.assertEqual(self.w.tile("GOES-East_ABI_GeoColor", "2026-12-01T14:50:00Z", 6, 26, 14), PNG)
        self.assertEqual(self.w.tile("Reference_Labels", None, 6, 26, 14), PNG)
        n = len(self.net.calls)
        self.w.tile("GOES-East_ABI_GeoColor", "2026-12-01T14:50:00Z", 6, 26, 14)
        self.assertEqual(len(self.net.calls), n)                                # from disk
        self.assertIn("/GOES-East_ABI_GeoColor/default/2026-12-01T14:50:00Z/GoogleMapsCompatible_Level7/6/26/14.png",
                      self.net.calls[0])
        self.net.missing = {"2026-12-01T14:40:00Z"}
        with self.assertRaises(urllib.error.HTTPError):
            self.w.tile("GOES-East_ABI_GeoColor", "2026-12-01T14:40:00Z", 6, 26, 14)

    def test_clear_sky_chart_column(self):
        os.makedirs(os.path.join(self.tmp, "_tools"))
        with open(os.path.join(self.tmp, "_tools", "sites.tsv"), "w") as fh:
            fh.write("-\t47.73\t-122.17\nTX\t31.55\t-99.38\n")
        with open(os.path.join(self.tmp, "_tools", "site-names.tsv"), "w") as fh:
            fh.write("-\tKirkland, WA\tAmerica/Los_Angeles\t19.3\nTX\tRockwood\tAmerica/Chicago\t21.8\tStrfrntObsTX\n")
        s = archive_index.load_sites(self.tmp)
        self.assertEqual((s[""]["csc"], s["TX"]["csc"]), (None, "StrfrntObsTX"))


if __name__ == "__main__":
    unittest.main()
