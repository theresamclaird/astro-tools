"""Tests for tools/stack/process.py (astro-process) with a stand-in siril-cli.

    python3 -m unittest discover tests
"""
import os, shutil, subprocess, sys, tempfile, unittest
import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = os.path.join(REPO, "tools", "stack")
PROCESS = os.path.join(STACK, "process.py")
sys.path.insert(0, STACK)
import process as P  # noqa: E402

# Mimics the Siril commands astro-process uses, closely enough to follow the sky level.
# Like Siril on a Seestar stack, crop counts y from the top and the file from the bottom.
FAKE = r'''#!%s
import shlex, sys
sys.path.insert(0, %r)
import numpy as np, process as P
script = open(sys.argv[sys.argv.index("-s") + 1]).read()
open(%r, "a").write(script)
img = src = None
def write(path, d):
    cards = ["SIMPLE  = T", "BITPIX  = -32", "NAXIS   = 3", "NAXIS1  = %%d" %% d.shape[2],
             "NAXIS2  = %%d" %% d.shape[1], "NAXIS3  = 3", "END"]
    raw = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
    body = d.astype(">f4").tobytes()
    open(path, "wb").write(raw + body + b"\0" * (-len(body) %% 2880))
for line in script.splitlines():
    w = shlex.split(line)
    o = dict(x[1:].split("=", 1) for x in w[1:] if x.startswith("-") and "=" in x)
    if w[0] == "load":
        img = P.read_fits(w[1])
    elif w[0] == "crop":
        x, y, cw, ch = map(int, w[1:])
        y = img.shape[1] - y - ch
        img = img[:, y:y + ch, x:x + cw]
    elif w[0] == "spcc":
        print("log: K0: 0.593\nlog: K1: 0.958\nlog: K2: 1.000")
    elif w[0] == "linstretch":
        bp = float(o["BP"])
        for c in (["RGB".index(w[-1])] if w[-1] in "RGB" else range(3)):
            img[c] = np.clip((img[c] - bp) / (1 - bp), 0, 1)
    elif w[0] == "ght":
        d, b, sp, hp = (float(o[k]) for k in ("D", "B", "SP", "HP"))
        grid = np.linspace(0, hp, 20001) ** 1.0
        grid = np.unique(np.concatenate([grid, np.linspace(0, 0.01, 5001)]))
        img = np.interp(img, grid, [P.ghs(v, d, b, sp, hp) for v in grid]).astype("f4")
    elif w[0] == "save":
        write(w[1] + ".fit", img)
    elif w[0] == "savetif":
        open(w[1] + ".tif", "w").write("tiff")
'''


def field(h=1400, w=1000, seed=1):
    """A linear dual-band field: dark sky, a slight gradient, and a red nebula over most of it."""
    r = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w] / float(h)
    sky = 0.019 + 2e-5 * x
    ha = 8e-4 * np.exp(-((x - 0.45) ** 2 + (y - 0.6) ** 2) / 0.03) + 5e-5 * (y > 0.3)
    img = np.stack([sky + ha + 3e-4, sky + 0.05 * ha, sky + 0.05 * ha + 2e-5])
    return (img + r.normal(0, 3e-5, img.shape)).astype("f4")


def write_fits(path, d, **keys):
    cards = ["SIMPLE  = T", "BITPIX  = -32", "NAXIS   = 3", "NAXIS1  = %d" % d.shape[2],
             "NAXIS2  = %d" % d.shape[1], "NAXIS3  = 3"]
    cards += ["%-8s= '%s'" % kv for kv in keys.items()] + ["END"]
    body = d.astype(">f4").tobytes()
    with open(path, "wb") as f:
        f.write("".join(c.ljust(80) for c in cards).ljust(2880).encode() + body + b"\0" * (-len(body) % 2880))


class ProcessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.calls = os.path.join(self.tmp, "calls")
        cli = os.path.join(self.tmp, "bin", "siril-cli")
        os.makedirs(os.path.dirname(cli))
        with open(cli, "w") as f:
            f.write(FAKE % (sys.executable, STACK, self.calls))
        os.chmod(cli, 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_process(self, run, data, *args, **keys):
        self.dir = os.path.join(self.tmp, "Targets", "IC434", "processing", run)
        os.makedirs(self.dir)
        write_fits(os.path.join(self.dir, "x_linear.fit"), data, **keys)
        env = dict(os.environ, ASTRO_ARCHIVE=self.tmp,
                   PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"])
        return subprocess.run([sys.executable, PROCESS, "IC434", run, "--no-sxt"] + list(args), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def script(self):
        with open(self.calls) as f:
            return f.read()

    def result(self, name):
        return P.read_fits(os.path.join(self.dir, "auto", name + ".fit"))

    def test_dual_band_from_header(self):
        r = self.run_process("2026-12-23_siril-all_S30-TX", field(), CREATOR="ZWO Seestar S30 Pro", FILTER="LP")
        self.assertEqual(r.returncode, 0, r.stdout)
        s = self.script()
        self.assertIn('spcc "-oscsensor=Sony IMX585" -narrowband -rwl=656.3 -rbw=20 '
                      '-gwl=500.7 -gbw=30 -bwl=500.7 -bbw=30', s)
        self.assertNotIn("subsky", s)
        self.assertIn(" -human", s)
        out = self.result("05_stretch")
        dark = np.median(out[:, 60:200, 60:900].reshape(3, -1), axis=1)
        np.testing.assert_allclose(dark, 0.08, atol=0.015)              # neutral, at the target
        self.assertGreater(np.median(out[0, 800:880, 410:490]), 0.3)    # the nebula is up, and red
        self.assertGreater(np.median(out[0, 800:880, 410:490]), 2 * np.median(out[1, 800:880, 410:490]))

    def test_faint_nebula_gets_the_strongest_stretch(self):
        """Values measured on IC 434: SP stays just above the sky."""
        d, sp = P.choose_stretch(1.918e-4, 2.4e-5, (9.3e-4, 3.64e-3), .08)
        self.assertAlmostEqual(sp, 1.918e-4 + 4.5 * 2.4e-5)
        self.assertAlmostEqual(P.ghs(1.918e-4, d, 12, sp, .95), .08, places=4)

    def test_bright_nebula_keeps_its_detail(self):
        """Values measured on M42, where SP above the sky needed more than Siril's largest D."""
        sky, bright = 1.314e-4, (7.19e-3, 6.97e-2)
        d, sp = P.choose_stretch(sky, 1.7e-5, bright, .08)
        self.assertLess(d, 9)
        y = [P.ghs(v, d, 12, sp, .95) for v in (sky,) + bright + (.4,)]
        self.assertAlmostEqual(y[0], .08, places=4)
        self.assertLessEqual(y[1], .52)
        self.assertLessEqual(y[2], .80)
        self.assertGreater(y[3] - y[2], .1)                              # room left for the core
        self.assertEqual(P.choose_stretch(sky, 1.7e-5, (.3, .9), .08)[1], 0)   # as low as it goes

    def test_bright_nebula_end_to_end(self):
        img = field()
        y, x = np.mgrid[0:1400, 0:1000]
        img += (np.float32([.06, .03, .03])[:, None, None]
                * np.exp(-((x - 500) ** 2 + (y - 840) ** 2) / 9000.)).astype("f4")
        r = self.run_process("m42_LP", img)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("bright nebula: a gentler stretch", r.stdout)
        self.assertIn(" -independent", self.script())
        lum = self.result("05_stretch").mean(axis=0)
        self.assertLess(np.median(lum[830:850, 490:510]), .85)
        self.assertAlmostEqual(np.median(lum[60:200, 60:900]), .08, delta=.015)

    def test_faint_nebula_survives_background_step(self):
        img = field()
        r = self.run_process("a_LP", img)
        self.assertEqual(r.returncode, 0, r.stdout)

        def glow(a):
            return np.median(a[0, 1100:1300, 700:900]) - np.median(a[0, 60:200, 700:900])
        self.assertAlmostEqual(glow(self.result("02_bg")) / glow(img), 1, delta=0.2)

    def test_run_name_and_overrides(self):
        r = self.run_process("a_LP", field(), "--dry-run")
        self.assertIn("dual-band", r.stdout)
        self.assertIn("assumed", r.stdout)
        r = self.run_process("b_LP", field(), "--no-dual-band", "--dry-run")
        self.assertIn("broadband", r.stdout)
        r = self.run_process("c_LP", field(), "--filter", "ZWO Duo-Band", "--desat-cyan", "0.6")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('"-oscfilter=ZWO Duo-Band"', self.script())
        self.assertNotIn("-narrowband", self.script())
        self.assertIn("satu -0.600 0 3", self.script())

    def test_broadband_commands_unchanged(self):
        r = self.run_process("2026-10-18_siril-all", field(), TELESCOP="S50 Pro_abc", FILTER="IRCUT")
        self.assertEqual(r.returncode, 0, r.stdout)
        s = self.script()
        self.assertIn("subsky 2 -samples=20 -tolerance=2.0", s)
        self.assertIn('spcc "-oscsensor=ZWO Seestar S50 Pro" "-oscfilter=UV/IR Block" '
                      '"-whiteref=Average Spiral Galaxy"', s)
        self.assertIn("ght -D=3 -B=6", s)
        self.assertIn("satu 0.500 1.0\n", s)

    def test_sensors(self):
        for scope, want in (("ZWO Seestar S30 Pro", "Sony IMX585"), ("S30_1", "ZWO Seestar S30"),
                            ("S50 Pro_1", "ZWO Seestar S50 Pro"), ("S50_1", "ZWO Seestar S50"), ("", None)):
            self.assertEqual(P.sensor_for({"TELESCOP": scope}), want)

    def test_deep_crop_in_mosaic(self):
        r = np.random.default_rng(2)
        img = (0.019 + r.normal(0, 2e-4, (3, 2600, 2000))).astype("f4")
        img[:, 296:1704, 396:1404] = 0            # seam gap around the deep single-panel area
        img[:, 300:1700, 400:1400] = field()
        img[:, :30] = 0
        x, y, w, h = P.deep_crop(img)
        self.assertTrue(400 <= x < 480 and 300 <= y < 380 and 1320 < x + w <= 1400 and 1620 < y + h <= 1700,
                        (x, y, w, h))
        # end to end: the crop is off-centre, so a wrong row direction would be noticed
        res = self.run_process("m_LP", img, "--crop", "deep")
        self.assertEqual(res.returncode, 0, res.stdout)
        np.testing.assert_array_equal(self.result("01_crop"), img[:, y:y + h, x:x + w])

    def test_auto_crop_ignores_interior_gaps(self):
        img = np.ones((3, 2600, 2000), "f4")
        img[:, 296:300, 400:1400] = 0
        img[:, :50] = 0
        x, y, w, h = P.auto_crop(img)
        self.assertLess(y, 100)
        self.assertGreater(h, 2400)


if __name__ == "__main__":
    unittest.main()
