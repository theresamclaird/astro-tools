"""Tests for the dashboard's Explore page (tools/dashboard/explore.py, placing.py) with synthetic skies.

    python3 -m unittest discover tests
"""
import http.client
import io
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "dashboard"))
import archive_index  # noqa: E402
import explore  # noqa: E402

try:
    import numpy as np
    from PIL import Image
    import placing
    import server
except ImportError:          # placing needs the repo's venv (numpy, Pillow)
    placing = None


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def fits(cards, data=b""):
    def text(v):
        return "'%s'" % v if isinstance(v, str) else "T" if v is True else str(v)
    head = "".join(("%-8s= %s" % (k, text(v))).ljust(80) for k, v in cards.items()) + "END".ljust(80)
    head = head.ljust(-(-len(head) // 2880) * 2880).encode()
    return head + data + b"\0" * (-len(data) % 2880)


def light(arc, target, folder, name, ra=10.68, dec=41.27):
    put(os.path.join(arc, "Targets", target, "raw", folder, name), fits({"SIMPLE": True, "RA": ra, "DEC": dec}).ljust(2880 * 4))


class DescribeTest(unittest.TestCase):
    def setUp(self):
        self.arc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.arc)
        put(os.path.join(self.arc, "_tools", "sites.tsv"), b"-\t47.7\t-122.2\nTX\t31.5\t-99.4\n")

    def describe(self, frames=None):
        return explore.describe(self.arc, archive_index.scan(self.arc), frames or explore.Frames())

    def test_frame_times_count_from_noon_and_split_by_filter_and_exposure(self):
        for ts in ("20261011-210000", "20261011-210012", "20261012-013000"):
            light(self.arc, "M31", "2026-10-11_S50_IRCUT", "Light_M 31_10.0s_IRCUT_%s.fit" % ts)
        light(self.arc, "M31", "2026-10-11_S50_IRCUT", "Light_M 31_20.0s_IRCUT_20261012-020000.fit")
        light(self.arc, "M31", "2026-10-12_S30-TX_LP", "Light_M 31_30.0s_LP_20261012-220000.fit")
        d = self.describe()
        self.assertEqual([(e["night"], d["places"][e["place"]]["tag"], e["lp"], e["exp"], e["t"]) for e in d["entries"]],
                         [("2026-10-11", "", False, 10.0, [9 * 3600, 12, 16188]), ("2026-10-11", "", False, 20.0, [14 * 3600]),
                          ("2026-10-12", "TX", True, 30.0, [10 * 3600])])
        self.assertEqual((d["entries"][0]["ra"], d["entries"][0]["dec"]), (10.68, 41.27))

    def test_a_changed_folder_is_read_again(self):
        frames = explore.Frames()
        light(self.arc, "M31", "2026-10-11_S50_IRCUT", "Light_M 31_10.0s_IRCUT_20261011-210000.fit")
        self.assertEqual(len(self.describe(frames)["entries"][0]["t"]), 1)
        light(self.arc, "M31", "2026-10-11_S50_IRCUT", "Light_M 31_10.0s_IRCUT_20261011-210100.fit")
        folder = os.path.join(self.arc, "Targets", "M31", "raw", "2026-10-11_S50_IRCUT")
        os.utime(folder, ns=(1, 1))
        self.assertEqual(len(self.describe(frames)["entries"][0]["t"]), 2)

    def test_a_site_without_coordinates_is_left_out(self):
        light(self.arc, "M31", "2026-10-11_S50-AU_IRCUT", "Light_M 31_10.0s_IRCUT_20261011-210000.fit")
        self.assertEqual(self.describe()["entries"], [])

    def test_versions_put_finished_images_first_and_skip_screenshots_and_star_layers(self):
        t = os.path.join(self.arc, "Targets", "M31")
        light(self.arc, "M31", "2026-10-11_S50_IRCUT", "Light_M 31_10.0s_IRCUT_20261011-210000.fit")
        for f in ("processing/2026-10-18_a/m31_final.png", "processing/2026-10-18_a/m31-sxt-stars.tif",
                  "processing/2026-10-18_a/Screenshot 1.png", "processing/2026-10-18_a/M31_linear.fit",
                  "processing/2026-10-20_b/M31_linear.fit", "processing/2026-10-17_c/x.png", "final/2026-10-17_c/M31.jpg",
                  "seestar-stacks/Stacked_3_M 31_10.0s_IRCUT_20261012-013500.fit"):
            put(os.path.join(t, f), b"x")
        v = self.describe()["targets"][0]["versions"]
        self.assertEqual([(x["kind"], x["date"], [p.split("M31/", 1)[1] for p in x["paths"]]) for x in v], [
            ("Finished image", "2026-10-18", ["processing/2026-10-18_a/m31_final.png"]),
            ("Finished image", "2026-10-17", ["final/2026-10-17_c/M31.jpg"]),
            ("Siril stack", "2026-10-20", ["processing/2026-10-20_b/M31_linear.fit"]),
            ("Seestar stack", "2026-10-11", ["seestar-stacks/Stacked_3_M 31_10.0s_IRCUT_20261012-013500.fit"])])


SCALE = 4 / 3600.0


def field(seed, w=900, h=700, count=90):
    """A made-up star field: (x, y, brightness)."""
    r = np.random.default_rng(seed)
    return np.stack([r.uniform(15, w - 15, count), r.uniform(15, h - 15, count), 10 ** r.uniform(-1.3, 0, count)], 1)


def paint(stars, w=900, h=700, seed=1, sigma=1.6):
    yy, xx = np.mgrid[0:h, 0:w]
    a = np.random.default_rng(seed).normal(0.1, 0.002, (h, w))
    for x, y, f in stars:
        x0, y0 = int(x), int(y)
        s = np.s_[max(0, y0 - 9):y0 + 10, max(0, x0 - 9):x0 + 10]
        a[s] += f * np.exp(-((xx[s] - x) ** 2 + (yy[s] - y) ** 2) / (2 * sigma ** 2))
    return a.astype(np.float32)


def stack(path, a, ra=83.8, dec=-5.4, **more):
    h, w = a.shape
    cards = {"SIMPLE": True, "BITPIX": -32, "NAXIS": 3, "NAXIS1": w, "NAXIS2": h, "NAXIS3": 3, "CTYPE1": "RA---TAN",
             "CTYPE2": "DEC--TAN", "CRPIX1": w / 2 + 0.5, "CRPIX2": h / 2 + 0.5, "CRVAL1": ra, "CRVAL2": dec,
             "CD1_1": -SCALE, "CD1_2": 0.0, "CD2_1": 0.0, "CD2_2": SCALE}
    cards.update(more)
    put(path, fits({k: v for k, v in cards.items() if v is not None}, np.stack([a] * 3).astype(">f4").tobytes()))


def apart(a, b):
    """Largest distance between two lists of sky positions, in arcseconds."""
    return max(math.hypot((p[0] - q[0]) * math.cos(math.radians(q[1])), p[1] - q[1]) for p, q in zip(a, b)) * 3600


@unittest.skipIf(placing is None, "numpy/Pillow not installed")
class PlacingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.ref = os.path.join(self.tmp, "stack.fit")
        self.stars = field(5)
        stack(self.ref, paint(self.stars))
        self.wcs = placing.read_wcs(self.ref)

    def test_wcs_centre_scale_and_direction(self):
        c = self.wcs.sky([[449.5, 349.5], [449.5, 350.5], [450.5, 349.5]])
        self.assertAlmostEqual(c[0][0], 83.8, 6)
        self.assertAlmostEqual(c[0][1], -5.4, 6)
        self.assertAlmostEqual(c[1][1] - c[0][1], SCALE, 6)
        self.assertAlmostEqual((c[0][0] - c[2][0]) * math.cos(math.radians(5.4)), SCALE, 6)     # east is to the left

    def test_scale_and_rotation_cards_mean_the_same_as_a_cd_matrix(self):
        t = 0.3
        cd = {"CD1_1": -SCALE * math.cos(t), "CD1_2": -SCALE * math.sin(t), "CD2_1": -SCALE * math.sin(t), "CD2_2": SCALE * math.cos(t)}
        base = {"CTYPE1": "RA---TAN", "CRPIX1": 1, "CRPIX2": 1, "CRVAL1": 10, "CRVAL2": 40}
        pc = {"CDELT1": -SCALE, "CDELT2": SCALE, "PC1_1": math.cos(t), "PC1_2": math.sin(t), "PC2_1": -math.sin(t), "PC2_2": math.cos(t)}
        at = [[500, 0], [0, 500]]
        self.assertLess(apart(placing.Wcs(dict(base, **cd)).sky(at), placing.Wcs(dict(base, **pc)).sky(at)), 0.01)

    def test_sip_terms_move_pixels_before_the_projection(self):
        base = {"CTYPE1": "RA---TAN-SIP", "CRPIX1": 1, "CRPIX2": 1, "CRVAL1": 10, "CRVAL2": 0,
                "CD1_1": SCALE, "CD1_2": 0, "CD2_1": 0, "CD2_2": SCALE}
        bent = dict(base, A_ORDER=2, B_ORDER=2, A_2_0=1e-5, B_0_2=0)
        self.assertLess(apart(placing.Wcs(bent).sky([[1000, 0]]), placing.Wcs(base).sky([[1010, 0]])), 0.01)

    def picture(self, turn, zoom, mirror, seed=5, name="done.png"):
        """A finished picture of the field: turned, scaled, perhaps mirrored, in 8 bits with a stretch."""
        s = field(seed)
        x, y = (s[:, 0] - 449.5) * (-1 if mirror else 1), s[:, 1] - 349.5
        c, n = math.cos(turn) * zoom, math.sin(turn) * zoom
        w, h = 760, 620
        moved = np.stack([c * x - n * y + (w - 1) / 2, n * x + c * y + (h - 1) / 2, s[:, 2]], 1)
        moved = moved[(moved[:, 0] > 5) & (moved[:, 0] < w - 6) & (moved[:, 1] > 5) & (moved[:, 1] < h - 6)]
        a = np.clip(paint(moved, w, h, seed=9), 0, 1) ** 0.4
        path = os.path.join(self.tmp, name)
        Image.fromarray((a * 255).astype(np.uint8)).convert("RGB").save(path)
        q = placing.corner_pixels(w, h) - [(w - 1) / 2, (h - 1) / 2]
        back = np.stack([(c * q[:, 0] + n * q[:, 1]) / zoom ** 2, (-n * q[:, 0] + c * q[:, 1]) / zoom ** 2], 1)
        if mirror:
            back[:, 0] *= -1
        return path, self.wcs.sky(back + [449.5, 349.5])

    def test_a_finished_picture_is_placed_by_its_stars(self):
        for turn, zoom, mirror in ((0.0, 1.0, False), (2.1, 1.25, False), (-0.7, 0.8, True)):
            with self.subTest(turn=turn, zoom=zoom, mirror=mirror):
                path, truth = self.picture(turn, zoom, mirror)
                got = placing.place(path, [self.ref])
                self.assertIn("corners", got)
                self.assertLess(apart(got["corners"], truth), 6)             # 1.5 pixels of the stack

    def test_a_picture_of_somewhere_else_is_not_placed(self):
        for seed in range(20, 26):
            path, _ = self.picture(0.4, 1.0, False, seed=seed)
            self.assertIn("error", placing.place(path, [self.ref]))

    def test_a_stack_is_placed_by_its_header_and_drawn_with_clear_edges(self):
        got = placing.place(self.ref)
        self.assertEqual(got["box"], (0.0, 0.0, 1.0, 1.0))
        self.assertLess(apart(got["corners"], self.wcs.sky(placing.corner_pixels(900, 700))), 0.1)
        im = Image.open(io.BytesIO(placing.render(self.ref, 360, got["box"])))
        self.assertEqual((im.format, max(im.size)), ("WEBP", 360))
        alpha = np.asarray(im.convert("RGBA"))[..., 3]
        self.assertEqual((alpha[0].max(), alpha[alpha.shape[0] // 2, alpha.shape[1] // 2]), (0, 255))

    def test_a_noisy_edge_strip_is_trimmed(self):
        a = paint(self.stars)
        a[:, :90] += np.random.default_rng(3).normal(0, 0.02, (700, 90))
        stack(self.ref, a)
        x0, y0, x1, y1 = placing.place(self.ref)["box"]
        self.assertAlmostEqual(x0, 0.1, delta=0.03)
        self.assertEqual((y0, x1, y1), (0.0, 1.0, 1.0))

    def test_files_that_cannot_be_placed_say_why(self):
        stack(self.ref, paint(self.stars), CTYPE1=None)
        self.assertIn("not plate-solved", placing.try_place(self.ref)["error"])
        bad = os.path.join(self.tmp, "bad.png")
        put(bad, b"not a picture")
        self.assertIn("could not be read", placing.try_place(bad)["error"])


@unittest.skipIf(placing is None, "numpy/Pillow not installed")
class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.arc = os.path.join(self.tmp, "Astro")
        put(os.path.join(self.arc, "_tools", "sites.tsv"), b"-\t47.7\t-122.2\n")
        light(self.arc, "M42", "2026-12-01_S50_IRCUT", "Light_M 42_10.0s_IRCUT_20261201-220000.fit")
        self.rel = "Targets/M42/seestar-stacks/Stacked_1_M 42_10.0s_IRCUT_20261201-220000.fit"
        stack(os.path.join(self.arc, self.rel), paint(field(5)))
        cache = mock.patch.object(server, "CACHE", os.path.join(self.tmp, "cache"))
        cache.start()
        self.addCleanup(cache.stop)
        state = server.State(self.arc, None, None)
        state.hosts = {"127.0.0.1"}
        handler = type("H", (server.Handler,), {"state": state, "host_ok": lambda self: True})
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def get(self, url, **q):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1])
        self.addCleanup(c.close)
        c.request("GET", url + ("?" + urllib.parse.urlencode(q) if q else ""))
        r = c.getresponse()
        return r.status, r.read()

    def test_place_and_picture_are_made_once_and_kept(self):
        code, body = self.get("/api/explore")
        self.assertEqual((code, json.loads(body)["targets"][0]["versions"][0]["paths"]), (200, [self.rel]))
        code, body = self.get("/api/explore/place", target="M42", path=self.rel)
        self.assertEqual((code, len(json.loads(body)["corners"])), (200, 4))
        code, first = self.get("/api/explore/picture", target="M42", path=self.rel, w=360)
        self.assertEqual((code, first[8:12]), (200, b"WEBP"))
        with mock.patch.object(placing, "render", side_effect=AssertionError("drawn twice")), \
                mock.patch.object(placing, "place", side_effect=AssertionError("placed twice")):
            self.assertEqual(self.get("/api/explore/picture", target="M42", path=self.rel, w=360), (200, first))

    def test_only_the_offered_pictures_are_served(self):
        raw = "Targets/M42/raw/2026-12-01_S50_IRCUT/Light_M 42_10.0s_IRCUT_20261201-220000.fit"
        for target, path in (("M42", raw), ("M42", "../outside.png"), ("M42", ""), ("M31", self.rel)):
            for end in ("place", "picture"):
                self.assertEqual(self.get("/api/explore/" + end, target=target, path=path)[0], 404)


if __name__ == "__main__":
    unittest.main()
