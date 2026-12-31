"""Tests for tools/moon.py (astro-moon) on small made-up videos of the Moon.

    python3 -m unittest discover tests
"""
import io, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout
import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
try:
    import cv2
    import moon
except (ImportError, SystemExit):
    cv2 = None

R, H, W = 170, 480, 640      # the Moon's radius, the video's size


def disc(phase=1.0):
    """A textured Moon, 0-1, on a 480 x 480 field. phase: how much is lit, from the right."""
    r = np.random.default_rng(3)
    tex = sum(a * cv2.GaussianBlur(r.normal(0, 1, (480, 480)), (0, 0), s) * s for a, s in ((.12, 2), (.15, 5), (.2, 14)))
    y, x = np.mgrid[0:480, 0:480] - 240.
    limb = np.clip(R - np.hypot(x, y) + .5, 0, 1)
    edge = np.sqrt(np.maximum(R ** 2 - y ** 2, 0)) * (1 - 2 * phase)     # the day-night line
    return np.clip(.55 + tex, .25, .95) * limb * np.clip((x - edge) / 12 + .5, 0, 1)


def film(phase=1.0, n=40, turn=0.0, noise=6, seed=1):
    """(frames, the true Moon): drifting, turning, noisy, some frames blurred."""
    r, true, out = np.random.default_rng(seed), disc(phase), []
    for i in range(n):
        m = cv2.getRotationMatrix2D((239.5, 239.5), turn * i / n, 1)
        m[:, 2] += (W - 480) / 2 + 10 * np.sin(i / 9.) + r.uniform(-2, 2), r.uniform(-2, 2) + i * .4 - 8
        f = cv2.warpAffine(true, m, (W, H), flags=cv2.INTER_CUBIC)
        f = cv2.GaussianBlur(f, (0, 0), 2.5 if i % 4 == 3 else .7)
        out.append(np.clip(f * 230 + r.normal(0, noise, f.shape) * (f > .02), 0, 255).astype("u1"))
    return out, true


def write_video(path, frames, fourcc="MJPG", colour=True):
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*fourcc), 30, (W, H), colour)
    assert w.isOpened()
    for f in frames:
        w.write(cv2.merge([f] * 3) if colour and f.ndim == 2 else f)
    w.release()


def likeness(img, true):
    """Correlation of fine detail with the true Moon, after lining it up (position and angle are the first frame's)."""
    a = cv2.resize(img, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA).astype("f4")
    s = a.shape[0]
    b = cv2.copyMakeBorder(true.astype("f4"), 60, 60, 60, 60, cv2.BORDER_CONSTANT)
    y0, x0 = np.unravel_index(np.argmax(cv2.matchTemplate(b, a, cv2.TM_CCOEFF_NORMED)), (b.shape[0] - s + 1,) * 2)
    b = b[y0:y0 + s, x0:x0 + s].copy()
    w = cv2.findTransformECC(b, a, np.eye(2, 3, dtype="f4"), cv2.MOTION_EUCLIDEAN)[1]
    a = cv2.warpAffine(a, w, (s, s), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP)
    hp = lambda i: cv2.GaussianBlur(i, (0, 0), 1) - cv2.GaussianBlur(i, (0, 0), 5)
    m = cv2.erode((b > .3).astype("u1"), np.ones((15, 15))) > 0
    return np.corrcoef(hp(a)[m], hp(b)[m])[0, 1]


@unittest.skipUnless(cv2, "needs OpenCV")
class MoonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.night = os.path.join(self.tmp, "Targets", "Moon", "raw", "2026-12-23_S30-TX")
        self.out = os.path.join(self.tmp, "Targets", "Moon", "processing", "2026-12-23_S30-TX")
        os.makedirs(self.night)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_moon(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            moon.main(["--archive", self.tmp] + list(args))
        return out.getvalue()

    def image(self, name):
        im = cv2.imread(os.path.join(self.out, name), cv2.IMREAD_UNCHANGED)
        self.assertEqual(im.dtype, np.uint16)
        return im.astype("f4") / 65535

    def check(self, phase, turn):
        frames, true = film(phase, turn=turn, noise=20)
        write_video(os.path.join(self.night, "a.avi"), frames)
        text = self.run_moon("--keep", "70")
        stack = self.image("a_moon_unsharpened.tif")[:, :, 1]
        s = stack.shape[0] // 2
        f = frames[0].astype("f4") / 255
        x, y, w, h = cv2.boundingRect((f > .15).astype("u1"))
        cy, cx = y + h // 2, x + w // 2
        f = cv2.copyMakeBorder(f, s, s, s, s, cv2.BORDER_CONSTANT)[cy + s // 2:cy + s // 2 + s, cx + s // 2:cx + s // 2 + s]
        one = cv2.resize(f, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        got, single = likeness(stack, true), likeness(one, true)
        self.assertGreater(got, .95, text)
        self.assertLess(1 - got, (1 - single) / 4, text)         # far closer to the truth than one frame
        return text

    def test_full_moon(self):
        text = self.check(1.0, 0)
        self.assertIn("stacking the 28 sharpest", text)
        for f in ("a_moon.tif", "a_moon.jpg", "a_moon.txt"):
            self.assertTrue(os.path.exists(os.path.join(self.out, f)), f)
        self.assertIn("already stacked", self.run_moon("2026-12-23"))

    def test_half_moon_that_turns(self):
        self.check(0.5, 6)

    def test_picks_the_sharp_frames(self):
        frames, _ = film(n=40)
        M = np.array([moon.measure(cv2.merge([f] * 3)) for f in frames], float)
        idx, _ = moon.choose(M, 70, 1500)
        self.assertFalse([i for i in idx if i % 4 == 3])

    def test_leaves_out_bad_frames(self):
        frames, _ = film(n=30)
        frames[5] = np.zeros_like(frames[5])                        # no Moon
        frames[6] = np.roll(frames[6], 200, axis=1)                 # runs off the edge
        frames[7] = (frames[7] * .4).astype("u1")                   # cloud
        M = np.array([moon.measure(cv2.merge([f] * 3)) or [np.nan] * 8 for f in frames], float)
        idx, left = moon.choose(M, 100, 1500)
        self.assertFalse({5, 6, 7} & set(idx.tolist()))
        self.assertEqual(left, {"no Moon": 1, "cut off by the edge": 1, "dimmed or changing": 1})

    def test_raw_recording(self):
        grey, _ = film(n=24, noise=2)
        raw = []
        for f in grey:                                              # a GRBG mosaic of a reddish Moon
            m = f.astype("f4")
            m[0::2, 1::2] *= 1.0
            m[1::2, 0::2] *= .5
            m[0::2, 0::2] *= .8
            m[1::2, 1::2] *= .8
            raw.append(m.astype("u1"))
        path = os.path.join(self.tmp, "raw.avi")
        write_video(path, raw, "FFV1", colour=False)
        v = moon.Video(path)
        self.assertEqual(v.pattern, "GRBG")
        f = next(v.frames())
        c = f[200:280, 280:360].reshape(-1, 3).mean(0)              # B, G, R
        self.assertAlmostEqual(c[2] / c[1], 1 / .8, delta=.05)
        self.assertAlmostEqual(c[0] / c[1], .5 / .8, delta=.05)
        write_video(path, grey)
        self.assertIsNone(moon.Video(path).pattern)

    def test_day_night_line_is_sharpened_and_edge_is_not(self):
        true = cv2.GaussianBlur(cv2.resize(disc(.5), None, fx=2, fy=2), (0, 0), 2) * 230
        done, plain = moon.finish(cv2.merge([true.astype("f4")] * 3), 2, "strong")
        change = np.abs(done - plain)[:, :, 1]
        line, edge = change[300:660, 484:560], change[440:520, 480 + 2 * R - 3:480 + 2 * R + 6]
        self.assertGreater(line.mean(), .01)
        self.assertLess(edge.mean(), .01)

    def test_finding_videos(self):
        for f in ("x.mp4", "2026-12-23-203000-Lunar.mp4", "2026-12-23-203000-Lunar-RAW.avi", "x.jpg"):
            open(os.path.join(self.night, f), "w").close()
        os.makedirs(os.path.join(self.tmp, "Targets", "Moon", "raw", "2026-12-24_S50"))      # no video in it
        vids, out = moon.find(None, self.tmp)
        self.assertEqual([os.path.basename(v) for v in vids], ["2026-12-23-203000-Lunar-RAW.avi", "x.mp4"])
        self.assertEqual(out, self.out)
        self.assertEqual(moon.find(vids[1], self.tmp), ([vids[1]], self.out))
        with self.assertRaises(SystemExit):
            moon.find("2025", self.tmp)


if __name__ == "__main__":
    unittest.main()
