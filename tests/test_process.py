"""Tests for tools/stack/process.py (astro-process) with a stand-in siril-cli.

    python3 -m unittest discover tests
"""
import glob, json, os, shutil, subprocess, sys, tempfile, unittest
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
if "--version" in sys.argv:
    print("siril 1.4.4")
    sys.exit()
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
        curve = [P.ghs(v, d, b, sp, hp) for v in grid]
        if "-human" in w:                            # brightness only: every channel by the same factor
            lum = np.tensordot(P.LUMINANCE, img, 1)
            img = np.clip(img * (np.interp(lum, grid, curve) / np.maximum(lum, 1e-9)), 0, 1).astype("f4")
        else:
            img = np.interp(img, grid, curve).astype("f4")
    elif w[0] == "seqapplyreg":                      # the stand-in's stacks are already aligned
        write(sys.argv[sys.argv.index("-d") + 1] + "/r_a_00002.fit", P.read_fits(sys.argv[sys.argv.index("-d") + 1] + "/a_00002.fit"))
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


def galaxy_field(h=1400, w=1100, seed=1, gradient=True, size=1):
    """(image, the galaxy alone): a tilted disk with a wide faint halo, a bright core, stars and a sloping sky."""
    r = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(float)
    u, v = (x - 560) * .8 + (y - 680) * .6, (y - 680) * .8 - (x - 560) * .6
    rad = np.hypot(u / 230, v / 75) / size
    gal = 4e-3 * np.exp(-rad * 1.9) + 4e-4 * np.exp(-rad * .9) + .05 * np.exp(-rad * 14)
    sky = .018 + (gradient * (4e-4 * x / w - 5e-4 * y / h))
    img = np.stack([sky * k + gal * c for k, c in ((1.03, 1.1), (1, 1), (.98, .85))])
    for sx, sy in zip(r.integers(20, w - 20, 150), r.integers(20, h - 20, 150)):
        img[:, sy - 2:sy + 3, sx - 2:sx + 3] += r.uniform(.01, .3)
    return (img + r.normal(0, 5e-5, img.shape)).astype("f4"), gal


def nebula_field(h=1400, w=1000, seed=1, noise=3e-5, lp=False):
    """A bright nebula with a far brighter core and fine hydrogen filaments, and a blue one beside it. Through the
    LP filter the hydrogen is three times as strong and the blue one is nearly gone."""
    r, s = np.random.default_rng(seed), np.random.default_rng(99)
    y, x = np.mgrid[0:h, 0:w].astype(float)
    far = np.hypot(x - 450, y - 600)
    glow = 1.5e-3 * np.exp(-far / 130) + .12 * np.exp(-(far / 22) ** 2)
    threads = (1 + .5 * np.sin(x / 9 + y / 23) * np.sin(y / 11 - x / 31))
    blue = 4e-4 * np.exp(-(np.hypot(x - 500, y - 1130) / 90) ** 2)
    k, b = (3, .1) if lp else (1, 1)
    img = np.stack([.018 + k * glow * threads + .5 * b * blue, .018 + .35 * k * glow + .8 * b * blue, .018 + .4 * k * glow + 1.4 * b * blue])
    for sx, sy, v in zip(s.integers(20, w - 20, 200), s.integers(20, h - 20, 200), s.uniform(.01, .3, 200)):
        img[:, sy - 4:sy + 5, sx - 4:sx + 5] += v * np.exp(-((y - sy) ** 2 + (x - sx) ** 2)[sy - 4:sy + 5, sx - 4:sx + 5] / 2.5)
    return (img + r.normal(0, noise, img.shape)).astype("f4")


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
        return self.again(run, "--no-sxt", *args)

    def again(self, *args):
        """astro-process IC434 ARGS, on the stacks already there."""
        env = dict(os.environ, ASTRO_ARCHIVE=self.tmp, ASTRO_WORK=os.path.join(self.tmp, "work"),
                   PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"])
        env.pop("RC_ASTRO", None)
        return subprocess.run([sys.executable, PROCESS, "IC434"] + list(args), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def stored(self, name):
        """The newest stored image of a step."""
        run = os.path.basename(self.dir)
        return max(glob.glob(os.path.join(self.tmp, "work", "process", "IC434", run, name + "_*.fit")), key=os.path.getmtime)

    def attempt(self, n, run=None):
        with open(os.path.join(self.tmp, "Targets", "IC434", "processing", run or os.path.basename(self.dir),
                               "attempt-%03d" % n, "attempt.json")) as f:
            return json.load(f)

    def script(self):
        with open(self.calls) as f:
            return f.read()

    def result(self, name):
        return P.read_fits(self.stored(name))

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

    # ---------------- galaxy recipe

    def test_galaxy_background_leaves_the_halo_alone(self):
        img, gal = galaxy_field()
        r = self.run_process("a_IRCUT", img, "--recipe", "galaxy")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("subsky", self.script())
        out = self.result("02_bg").mean(axis=0)
        x, y, w, h = P.galaxy_crop(img)
        gal = gal[y:y + h, x:x + w]
        sky = np.median(out[gal < 2e-5])
        for low, high in ((1e-4, 2e-4), (3e-4, 6e-4)):                   # faint halo, outer disk
            zone = (gal > low) & (gal < high)
            self.assertAlmostEqual(np.median(out[zone]) - sky, np.median(gal[zone]), delta=.12 * np.median(gal[zone]) + 1e-5)
        corners = [np.median(out[a, b]) for a in (slice(0, 150), slice(-150, None)) for b in (slice(0, 150), slice(-150, None))]
        self.assertLess(np.ptp(corners), 6e-5)                           # the slope was 9e-4

    def test_galaxy_stretch(self):
        img, gal = galaxy_field()
        r = self.run_process("a_IRCUT", img, "--recipe", "galaxy")
        out = self.result("05_stretch")
        x, y, w, h = P.galaxy_crop(img)
        gal = gal[y:y + h, x:x + w]
        sky = np.median(out[:, gal < 1e-5], axis=1)
        np.testing.assert_allclose(sky, .10, atol=.012)                  # neutral, at the target
        halo, core = np.median(out[1][(gal > 1.5e-4) & (gal < 3e-4)]), out[1][gal > .03].mean()
        self.assertGreater(halo, .14)
        self.assertLess(core, .97)                                   # not burnt out
        self.assertEqual(self.script().count("\nght "), 2)                 # the luminance, and each channel
        t = self.attempt(1)
        self.assertEqual((t["mode"], t["steps"][1]["values"]["degree"]), ("galaxy", 1))
        dark = self.result("07_stretched")                               # then the sky is darkened, and the halo still shows
        np.testing.assert_allclose(np.median(dark[:, gal < 1e-5], axis=1), .05, atol=.012)
        self.assertGreater(np.median(dark[1][(gal > 1.5e-4) & (gal < 3e-4)]) - .05, .9 * (halo - .10))
        r = self.again("--attempt", "1", "--sky", "0.1")
        self.assertIn("reuse crop background color offset blue stretch; run sky saturation", r.stdout)
        self.assertIn("no black point needed", r.stdout)

    def test_galaxy_crop_drops_shallow_panels_but_not_the_galaxy(self):
        img, gal = galaxy_field(size=.4)
        r = np.random.default_rng(8)
        img[:, 1250:] += r.normal(0, 4e-4, img[:, 1250:].shape).astype("f4")           # a shallow panel
        x, y, w, h = P.galaxy_crop(img)
        self.assertLess(y + h, 1290)
        self.assertGreater(h, 1000)
        img[:, :, 660:] += r.normal(0, 4e-4, img[:, :, 660:].shape).astype("f4")       # now it reaches into the galaxy
        dx, _, dw, _ = P.deep_crop(img)
        x, y, w, h = P.galaxy_crop(img)
        edge = np.nonzero((gal > 3e-4).any(axis=0))[0][-1]
        self.assertLess(dx + dw, edge)
        self.assertGreater(x + w, edge)

    def test_galaxy_background_curves_when_a_plane_is_not_enough(self):
        img, gal = galaxy_field()
        x = np.linspace(-1, 1, img.shape[2])
        img += (1e-4 * x * x).astype("f4")                               # broad, and twice one pixel's noise at the edge
        r = self.run_process("a_IRCUT", img, "--recipe", "galaxy")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.attempt(1)["steps"][1]["values"]["degree"], 2)

    def arms(self, blue=1.15):
        """A galaxy whose outer disk is bluer than its warm core, as (image, galaxy alone)."""
        img, gal = galaxy_field(gradient=False)
        g = gal.astype("f4")
        mix = np.clip((3.5e-3 - g) / 3e-3, 0, 1)                         # 0 in the core, 1 in the arms
        for c, (core, arm) in enumerate(((1.25, 1.1), (1, 1), (.75, .75 * blue))):
            img[c] += g * ((core + (arm - core) * mix) - (1.1, 1, .85)[c])
        return img, gal

    def test_galaxy_arms_turn_bluer_and_the_core_fades(self):
        img, gal = self.arms()
        self.run_process("a_IRCUT", img, "--recipe", "galaxy", "--crop", "auto", "--set", "blue.amount=0", "--set", "stretch.fade=0")
        plain = self.result("08_final")
        r = self.again("--attempt", "1", "--set", "blue.amount=default", "--set", "stretch.fade=default")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("reuse crop background color offset; run blue stretch sky saturation", r.stdout)
        out = self.result("08_final")
        x, y, w, h = P.auto_crop(img)
        gal = gal[y:y + h, x:x + w]

        def ratio(a, zone):
            sky = np.median(a[:, gal < 1e-5], axis=1)
            v = np.median(a[:, zone], axis=1) - sky
            return v[2] / v[0]
        arm, core = (gal > 2.5e-4) & (gal < 6e-4), (gal > 3e-3) & (gal < 9e-3)
        self.assertGreater(ratio(out, arm), ratio(plain, arm) + .03)
        self.assertGreater(ratio(out, core), ratio(plain, core) + .1)     # paler, not more orange
        np.testing.assert_allclose(np.median(out[:, gal < 1e-5], axis=1), .05, atol=.012)          # sky still neutral

    def test_blue_keeps_brightness_and_stars_outside_the_galaxy(self):
        img, gal = self.arms()
        self.run_process("a_IRCUT", img, "--recipe", "galaxy", "--crop", "auto")
        a, b = self.result("04_offset"), self.result("04_blue")
        x, y, w, h = P.auto_crop(img)
        gal = gal[y:y + h, x:x + w]
        lum = lambda v: np.tensordot(P.LUMINANCE, v, 1)
        inside = gal > 2e-4
        self.assertLess(np.abs(lum(b) - lum(a))[inside].max(), .02 * lum(a)[inside].max())
        self.assertAlmostEqual(np.median(lum(b)[inside]) / np.median(lum(a)[inside]), 1, delta=.01)
        np.testing.assert_allclose(b[:, :60, -60:], a[:, :60, -60:], atol=2e-5)

    def test_a_bright_star_is_not_taken_for_a_disk(self):
        img, gal = galaxy_field(gradient=False)
        img -= (gal * np.array([1.1, 1, .85])[:, None, None]).astype("f4")
        img += (gal * np.array([1.7, 1, .6])[:, None, None]).astype("f4")
        r = self.run_process("a_IRCUT", img, "--recipe", "galaxy")
        self.assertIn("colour left as measured", r.stdout)

    def test_old_galaxy_attempts_say_which_settings_are_new(self):
        self.run_process("a_IRCUT", galaxy_field()[0], "--recipe", "galaxy")
        path = os.path.join(self.dir, "attempt-001", "attempt.json")
        t = self.attempt(1)
        del t["settings"]["blue"], t["settings"]["stretch"]["fade"]
        with open(path, "w") as f:
            json.dump(t, f)
        r = self.again("--attempt", "1", "--sky", "0.07", "--dry-run")
        self.assertIn("blue.amount (new) -> 1", r.stdout)
        self.assertIn("stretch.fade (new) -> 0.5", r.stdout)

    def test_galaxy_recipe_carries_over_and_resumes(self):
        self.run_process("a_IRCUT", galaxy_field()[0], "--recipe", "galaxy")
        first = self.attempt(1)
        r = self.again("--attempt", "1", "--set", "saturation.amount=0.4")
        self.assertIn("reuse crop background color offset blue stretch sky; run saturation", r.stdout)
        shutil.rmtree(os.path.join(self.tmp, "work"))
        r = self.again("--attempt", "1", "--from", "offset")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.attempt(3)["steps"][4]["values"], first["steps"][4]["values"])
        r = self.again("--attempt", "1", "--recipe", "broadband")
        self.assertIn("used the galaxy recipe", r.stdout)

    def test_galaxy_with_an_edited_step(self):
        """With your own background, the sky is found in that file."""
        self.run_process("a_IRCUT", galaxy_field()[0], "--recipe", "galaxy")
        mine = os.path.join(self.tmp, "mine.fit")
        shutil.copyfile(self.stored("03_spcc"), mine)
        r = self.again("--attempt", "1", "--edited", "color=" + mine)
        self.assertEqual(r.returncode, 0, r.stdout)
        one, two = (next(p for p in self.attempt(n)["steps"] if p["step"] == "stretch")["values"] for n in (1, 2))
        self.assertAlmostEqual(one["D"], two["D"], delta=.1)

    def test_galaxy_recipe_refuses_lp_stacks(self):
        r = self.run_process("a_LP", galaxy_field()[0], "--recipe", "galaxy")
        self.assertEqual(r.returncode, 1)
        self.assertIn("LP filter", r.stdout)

    def test_small_galaxy_and_no_galaxy(self):
        img, gal = galaxy_field(seed=2)
        plain = img - gal.astype("f4") * np.float32([1.1, 1, .85])[:, None, None]
        plain[:, 600:640, 500:530] += 1e-3
        r = self.run_process("a_IRCUT", plain, "--recipe", "galaxy")
        self.assertEqual(r.returncode, 0, r.stdout)
        sky = np.median(self.result("05_stretch")[:, 100:400].reshape(3, -1), axis=1)
        np.testing.assert_allclose(sky, .10, atol=.015)

    # ---------------- nebulae

    def nebula(self, lp, *args):
        """Run the recipe on the synthetic nebula, with lp (or None) as the LP stack of the target."""
        if lp is not None:
            d = os.path.join(self.tmp, "Targets", "IC434", "processing", "2026-01-01_S30_LP")
            os.makedirs(d)
            write_fits(os.path.join(d, "x_linear.fit"), lp, FILTER="LP")
        return self.run_process("2026-01-02_S30_IRCUT", nebula_field(), "--recipe", "nebula", "--crop", "0,0,1000,1400", *args)

    def test_nebula_core_keeps_its_detail_and_the_dust_shows(self):
        r = self.nebula(None)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("no LP stack of this target", r.stdout)
        lum = np.tensordot(P.LUMINANCE, self.result("08_final"), 1)
        y, x = np.mgrid[0:1400, 0:1000]
        ring = lambda a, b: np.median(lum[(np.hypot(x - 450, y - 600) >= a) & (np.hypot(x - 450, y - 600) < b)])
        sky, dust, body, core = np.median(lum[:150]), ring(220, 260), ring(90, 120), ring(0, 6)
        self.assertAlmostEqual(sky, .05, delta=.02)
        self.assertGreater(dust, sky + .02)
        self.assertGreater(body, dust + .04)
        self.assertGreater(core, body + .1)
        self.assertLess(core, .97)                                   # not burnt out
        self.assertGreater(ring(0, 6), ring(22, 28) + .02)          # the core isn't one flat patch

    def test_good_lp_cleans_the_hydrogen_and_keeps_the_blue(self):
        r = self.nebula(nebula_field(seed=2, lp=True), "--set", "hydrogen.amount=1")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("fine detail from 2026-01-01_S30_LP", r.stdout)
        a, b = self.result("04_offset"), self.result("04_hydrogen")
        np.testing.assert_array_equal(a[1:], b[1:])
        truth = nebula_field(noise=0)
        zone = (slice(None), slice(640, 760), slice(520, 640))
        rough = lambda v: P.channel_noise(P.hydrogen((v - truth)[zone]))     # (robust, so stars don't count)
        self.assertLess(rough(b), .75 * rough(a))
        blue = (0, slice(1090, 1170), slice(460, 540))              # its red isn't replaced by hydrogen
        self.assertAlmostEqual(np.median(b[blue]), np.median(a[blue]), delta=1.5e-5)

    def test_hydrogen_is_strengthened_by_default(self):
        a, lp = nebula_field() - np.float32(.018), nebula_field(seed=2, lp=True) - np.float32(.018)
        self.assertEqual(P.defaults("nebula")["hydrogen"]["amount"], 1.6)
        plain, strong = (P.blend_hydrogen(a, lp, v)[0] for v in (1, 1.6))
        y, x = np.mgrid[0:1400, 0:1000]
        ring = np.abs(np.hypot(x - 450, y - 600) - 150) < 25
        self.assertGreater(np.median(strong[ring]), 1.15 * np.median(plain[ring]))
        self.assertAlmostEqual(np.median(strong[:150]), np.median(plain[:150]), delta=1e-5)     # not the sky

    def test_lp_that_would_not_help_is_left_out(self):
        good = nebula_field(seed=2, lp=True)
        a = nebula_field() - np.float32(.018)
        soft = np.stack([P.box_mean(P.box_mean(c, 2), 2) for c in good]) + np.random.default_rng(3).normal(0, 3e-5, good.shape)
        for lp, why in ((nebula_field(seed=2, lp=True, noise=1e-3), ""), (soft, "blurrier"),
                        (np.roll(good, 60, axis=2), "same hydrogen"), (good * 0 + np.float32(.018), "")):
            red, _, said = P.blend_hydrogen(a, (lp - .018).astype("f4"), 1)
            self.assertIsNone(red)
            self.assertIn(why, said)
            self.assertTrue(said)

    def test_lp_stack_can_be_turned_off_and_a_new_one_is_noticed(self):
        self.nebula(nebula_field(seed=2, lp=True), "--set", "hydrogen.stack=none")
        np.testing.assert_array_equal(self.attempt(1)["steps"][4]["values"].get("blended", False), False)
        r = self.again("--attempt", "1", "--set", "hydrogen.stack=auto", "--dry-run")
        self.assertIn("reuse crop background color offset; run hydrogen stretch saturation", r.stdout)
        self.assertEqual(self.again("--attempt", "1", "--set", "hydrogen.stack=auto").returncode, 0)
        os.utime(os.path.join(self.tmp, "Targets", "IC434", "processing", "2026-01-01_S30_LP", "x_linear.fit"), (1, 1))
        r = self.again("--attempt", "2", "--dry-run")
        self.assertIn("run hydrogen stretch saturation", r.stdout)

    def test_nebula_recipe_refuses_lp_stacks(self):
        r = self.run_process("a_LP", nebula_field(lp=True), "--recipe", "nebula")
        self.assertEqual(r.returncode, 1)
        self.assertIn("the nebula recipe is for IR-cut stacks", r.stdout)

    # ---------------- attempts

    def reset_calls(self):
        open(self.calls, "w").close()

    def test_a_change_reruns_only_that_step_and_the_ones_after(self):
        r = self.run_process("a_LP", field())
        self.assertEqual(r.returncode, 0, r.stdout)
        self.reset_calls()
        r = self.again("--attempt", "1", "--set", "stretch.sky=0.12", "--note", "lighter")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("reuse crop background color offset; run stretch saturation", r.stdout)
        self.assertNotIn("spcc", self.script())
        self.assertIn("ght", self.script())
        one, two = self.attempt(1), self.attempt(2)
        self.assertEqual((two["from"], two["changes"], two["note"]), (1, ["stretch.sky 0.08 -> 0.12"], "lighter"))
        self.assertEqual(two["versions"]["siril"], "1.4.4")
        self.assertEqual([p["reused"] for p in two["steps"]], [True] * 4 + [False] * 2)
        self.assertEqual(two["steps"][3]["values"], one["steps"][3]["values"])
        for n, t in ((1, one), (2, two)):                                # both are kept
            self.assertTrue(os.path.isfile(os.path.join(self.dir, "attempt-%03d" % n, t["tiff"])))
        self.assertIn("from 1: stretch.sky 0.08 -> 0.12  [lighter]", self.again("--list").stdout)

    def test_a_resumed_run_gives_the_same_pixels_as_a_full_one(self):
        self.run_process("a_LP", field())
        self.again("--attempt", "1", "--set", "stretch.sky=0.12")
        resumed = self.result("08_final")
        shutil.rmtree(os.path.join(self.tmp, "work"))                    # scratch is safe to delete
        r = self.again("--attempt", "2", "--from", "crop")
        self.assertIn("run crop background color offset stretch saturation", r.stdout)
        np.testing.assert_array_equal(self.result("08_final"), resumed)

    def test_the_same_settings_are_not_run_twice(self):
        self.run_process("a_LP", field())
        self.reset_calls()
        r = self.again("--no-sxt")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("That is attempt 1", r.stdout)
        self.assertEqual(self.script(), "")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "attempt-002")))
        r = self.again("--attempt", "1", "--from", "stretch")            # unless asked to
        self.assertIn("run stretch saturation", r.stdout)
        self.assertEqual(self.attempt(2)["changes"], [])

    def test_a_changed_stack_is_not_mistaken_for_the_old_one(self):
        self.run_process("a_LP", field())
        write_fits(os.path.join(self.dir, "x_linear.fit"), field(seed=4))
        self.assertIn("run crop background color", self.again("--no-sxt").stdout)

    def test_your_own_file_in_place_of_a_step(self):
        self.run_process("a_LP", field())
        mine = os.path.join(self.tmp, "mine.fit")
        write_fits(mine, P.read_fits(self.stored("02_bg")) + 1e-4)
        r = self.again("--attempt", "1", "--edited", "background=" + mine)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("run background color offset stretch saturation", r.stdout)
        os.remove(mine)                                                  # a copy was kept with the attempt
        shutil.rmtree(os.path.join(self.tmp, "work"))
        r = self.again("--attempt", "2", "--set", "saturation.amount=0")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.attempt(3)["edited"], {"step": "background", "file": "background_edited.fit", "name": "mine.fit"})
        r = self.again("--attempt", "3", "--set", "background.degree=2")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("background.degree has no effect", r.stdout)
        r = self.again("--attempt", "3", "--edited", "none", "--set", "background.degree=0")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIsNone(self.attempt(4)["edited"])
        bad = os.path.join(self.tmp, "bad.fit")
        open(bad, "w").write("no")
        self.assertIn("isn't a colour FITS", self.again("--edited", "crop=" + bad).stdout)

    def test_settings_carry_over_to_another_stack(self):
        self.run_process("a_LP", field())
        self.again("--attempt", "1", "--set", "stretch.sky=0.12")
        first = self.attempt(2)
        self.run_process("b_LP", field(seed=3), "--dry-run")
        r = self.again("b_LP", "--attempt", "2")
        self.assertEqual(r.returncode, 0, r.stdout)
        new = self.attempt(3, "b_LP")                                    # numbers run across stacks
        self.assertEqual(new["settings"], first["settings"])
        self.assertEqual(new["changes"], ["stack a_LP -> b_LP"])
        self.assertNotEqual(new["steps"][3]["values"], first["steps"][3]["values"])      # automatic ones are measured again
        self.assertIn("run: a_LP", self.again("--attempt", "1", "--dry-run").stdout)      # an attempt knows its stack

    def test_a_set_value_stays_and_auto_measures_again(self):
        self.run_process("a_LP", field(), "--set", "stretch.D=5", "--set", "offset.blackpoint=0.018,0.018,0.018")
        t = self.attempt(1)
        self.assertEqual(t["steps"][4]["values"]["D"], 5)
        self.assertEqual(t["steps"][3]["values"]["blackpoint"], [0.018] * 3)
        self.again("--attempt", "1", "--set", "stretch.D=auto")
        self.assertNotEqual(self.attempt(2)["steps"][4]["values"]["D"], 5)

    def test_mistakes_are_explained(self):
        self.run_process("a_LP", field(), "--dry-run")
        for args, want in ((["--set", "stretch.Q=1"], "no such setting"), (["--set", "stretch.sky=7"], "expected a number from 0 to 1"),
                           (["--set", "stretch.sky"], "expected STEP.NAME=VALUE"), (["--from", "colour"], "--from: expected one of"),
                           (["--attempt", "9"], "has no attempt 9"), (["--crop", "1,2,3"], "expected 4 numbers")):
            r = self.again(*args)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn(want, r.stdout)
        self.assertIn("stretch.sky", self.again("--settings").stdout)

    def test_a_failed_step_leaves_no_attempt_and_is_run_again(self):
        self.run_process("a_LP", field(), "--dry-run")
        cli = os.path.join(self.tmp, "bin", "siril-cli")
        good = open(cli).read()
        with open(cli, "w") as f:
            f.write(good.replace('    elif w[0] == "ght":', '    elif w[0] == "ght":\n        write(out, img[:, :9]); sys.exit(1)')
                    .replace("img = src = None", "img = src = None\nout = sys.argv[sys.argv.index('-s') + 1][:-4] + '.fit'"))
        r = self.again("--no-sxt")
        self.assertIn("Siril step", r.stdout)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(glob.glob(os.path.join(self.dir, "*attempt*")), [])
        with open(cli, "w") as f:
            f.write(good)
        r = self.again("--no-sxt")
        self.assertIn("reuse crop background color offset; run stretch saturation", r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_stars_are_split_in_the_attempt_folder(self):
        rc = os.path.join(self.tmp, "bin", "rc-astro")
        with open(os.path.join(self.tmp, "x"), "w"):
            pass
        os.makedirs(os.path.dirname(rc), exist_ok=True)
        with open(rc, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = sxt ] || exit 2\ntouch \"$4/a.tif\" \"$4/a_stars.tif\"\n")
        os.chmod(rc, 0o755)
        self.run_process("a_LP", field(), "--dry-run")
        r = self.again()
        self.assertEqual(r.returncode, 0, r.stdout)
        files = os.listdir(os.path.join(self.dir, "attempt-001"))
        self.assertIn("IC434_a_LP_attempt-001_starless.tif", files)
        self.assertIn("IC434_a_LP_attempt-001_stars.tif", files)
        self.assertEqual(len(self.attempt(1)["stars"]), 2)


if __name__ == "__main__":
    unittest.main()
