"""Tests for choosing frames in astro-stack: --exposure, --where, and exposures kept apart.

    python3 -m unittest discover tests
"""
import datetime, glob, os, re, shutil, stat, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_index import FAKE_SIRIL, STACK, light  # noqa: E402

# Also note which raw files each batch was given, and every script that was run
RECORD = r'''#!/bin/bash
A=("$@"); while [ $# -gt 0 ]; do case "$1" in -s) S="$2"; shift 2;; -d) D="$2"; shift 2;; *) shift;; esac; done
cat "$S" >> "$RECORD_DIR/scripts"
grep -q 'calibrate light' "$S" && { ls "$D"; echo "--"; } >> "$RECORD_DIR/given"
set -- "${A[@]}"
'''


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        os.makedirs(os.path.join(self.arc, "_tools"))
        self.raw = os.path.join(self.arc, "Targets", "M42", "raw")
        self.proc = os.path.join(self.arc, "Targets", "M42", "processing")
        self.day = datetime.date.today().isoformat()
        f = os.path.join(self.tmp, "bin", "siril-cli")
        os.makedirs(os.path.dirname(f))
        with open(f, "w") as fh:
            fh.write(RECORD + FAKE_SIRIL.split("\n", 1)[1])
        os.chmod(f, os.stat(f).st_mode | stat.S_IEXEC)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def night(self, name, start, n, exp, first=0):
        """n frames from `start` (Texas time), one a minute."""
        t0 = datetime.datetime.fromisoformat(start)
        for i in range(first, first + n):
            t = t0 + datetime.timedelta(minutes=i)
            light(os.path.join(self.raw, name), t.strftime("%Y%m%d-%H%M%S"),
                  (t + datetime.timedelta(hours=6)).isoformat(), name.rsplit("_", 1)[1], exp)

    def stack(self, *args, code=0, target=("M42",)):
        for f in ("given", "scripts"):
            open(os.path.join(self.tmp, f), "w").close()
        p = subprocess.run(["bash", STACK] + list(target) + ["--min-frames", "5"] + list(args),
                           env=dict(os.environ, ASTRO_ARCHIVE=self.arc, ASTRO_WORK=os.path.join(self.tmp, "work"),
                                    RECORD_DIR=self.tmp, PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"]),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(p.returncode, code, p.stdout)
        return p.stdout

    def given(self):
        """The raw files of each batch that was stacked."""
        with open(os.path.join(self.tmp, "given")) as fh:
            return [[f for f in b.split("\n") if f] for b in fh.read().split("--\n") if b.strip()]

    def runs(self):
        return sorted(d.replace(self.day + "_", "") for d in os.listdir(self.proc) if d != "batch-masters")

    def test_exposures_get_their_own_stacks(self):
        self.night("2026-12-30_S30-TX_IRCUT", "2026-12-30T20:00", 8, 10)
        self.night("2026-12-30_S30-TX_IRCUT", "2026-12-30T21:00", 6, 30)
        self.night("2026-12-30_S30-TX_IRCUT", "2026-12-30T22:00", 2, 5)      # a few test shots
        out = self.stack()
        self.assertEqual(self.runs(), ["siril-10s_S30-TX_IRCUT", "siril-30s_S30-TX_IRCUT"], out)
        a, b = self.given()
        self.assertEqual((len(a), len(b)), (8, 6))
        self.assertTrue(all("_10.0s_" in f for f in a) and all("_30.0s_" in f for f in b))
        with open(glob.glob(os.path.join(self.proc, "*siril-30s*", "README.txt"))[0]) as fh:
            readme = fh.read()
        self.assertIn("exposure: 30 s\n", readme)
        self.assertRegex(readme, r"\n  2026-12-30_S30-TX_IRCUT\s+6\n")       # as astro-dashboard reads it
        # a new night of 30 s: the parts already stacked are reused
        self.night("2026-12-31_S30-TX_IRCUT", "2026-12-31T21:00", 7, 30)
        self.stack("--exposure", "30")
        self.assertEqual([len(g) for g in self.given()], [7])
        self.stack()
        self.assertEqual(self.given(), [])

    def test_mixing_is_possible_and_weighted_by_noise(self):
        self.night("2026-12-30_S30-TX_IRCUT", "2026-12-30T20:00", 8, 10)
        self.night("2026-12-31_S30-TX_IRCUT", "2026-12-31T20:00", 6, 30)
        self.stack("--mix-exposures", "--batch-max", "8")
        self.assertEqual(self.runs(), ["siril-all_S30-TX_IRCUT"])
        with open(os.path.join(self.tmp, "scripts")) as fh:
            self.assertIn("rej n -norm=addscale -weight=noise", fh.read())
        self.stack("--exposure", "30,10", "--name", "mine_siril-all_x")
        self.assertIn("mine_siril-10s_x", self.runs())
        self.stack("--exposure", "30", "--name", "whatever")
        self.assertIn("whatever", self.runs())

    def test_one_exposure_is_as_before(self):
        self.night("2026-12-30_S30-TX_LP", "2026-12-30T20:00", 8, 30)
        self.night("2026-12-31_S30-TX_LP", "2026-12-31T20:00", 6, 30)
        self.stack("--batch-max", "8")
        self.assertEqual(self.runs(), ["siril-all_S30-TX_LP"])
        with open(os.path.join(self.tmp, "scripts")) as fh:
            self.assertIn("-weight=nbstack", fh.read())
        notes = [open(f).read() for f in glob.glob(os.path.join(self.proc, "batch-masters", "*.txt"))]
        self.assertTrue(all("#" not in n for n in notes))                     # older masters stay usable

    def test_where(self):
        # Texas, 30 December: the Moon rises about 01:15, and M42 passes 35 degrees about 20:45
        self.night("2026-12-30_S30-TX_LP", "2026-12-30T20:00", 540, 30)
        out = self.stack("--where", "moon_alt < 0 and altitude > 35")
        (files,) = self.given()
        times = [re.search(r"-(\d{4})\d\d\.fit", f).group(1) for f in files]
        first, last = min(t for t in times if t > "1200"), max(t for t in times if t < "1200")
        self.assertTrue("2035" < first < "2055" and "0100" < last < "0130", (first, last))
        (run,) = self.runs()
        self.assertRegex(run, r"^siril-w[0-9a-f]{8}_S30-TX_LP$")
        with open(os.path.join(self.proc, self.day + "_" + run, "README.txt")) as fh:
            self.assertIn("where: moon_alt < 0 and altitude > 35\n", fh.read())
        # the same frames asked for in other words, and in another stack: nothing to redo
        self.stack("--where", "NOT (altitude <= 35 OR moon_alt >= 0)")
        self.assertEqual(self.given(), [])
        # one frame less is another selection; every frame is the whole night
        self.stack("--where", "moon_alt < 0 and altitude > 35 and time <> '2026-12-31T05:00:00'")
        self.assertEqual([len(g) for g in self.given()], [len(files) - 1])
        self.stack()
        self.assertEqual([len(g) for g in self.given()], [540])
        self.stack("--where", "altitude > -90")
        self.assertEqual(self.given(), [])

    def test_where_on_measurements(self):
        self.night("2026-12-30_S30-TX_LP", "2026-12-30T20:00", 8, 30)
        self.assertIn("No frames selected", self.stack("--where", "fwhm < 5", code=3))
        out = self.stack("--dry-run", "--where", "fwhm < 5 or path <> (select max(path) from frames)")
        self.assertIn("WARNING: 1 frame(s) are left out because Siril hasn't measured them", out)
        self.assertNotIn("measured", self.stack("--dry-run", "--where", "fwhm < 5 or fwhm is null"))   # kept, so no warning
        self.stack()                                                          # measures them: 7.5 down to 1.5 px
        self.stack("--where", "fwhm < 6")
        (files,) = self.given()
        self.assertEqual(len(files), 5)
        # that stack measured its frames again, differently; the whole night's figures still count
        self.stack("--where", "fwhm < 6")
        self.assertEqual(self.given(), [])

    def test_changed_stacks_only_the_new_exposure(self):
        self.night("2026-12-30_S30-TX_IRCUT", "2026-12-30T20:00", 8, 10)
        self.night("2026-12-31_S30-TX_IRCUT", "2026-12-31T20:00", 7, 30)
        queue = os.path.join(self.arc, "_tools", "stack-queue.tsv")
        with open(queue, "w") as fh:
            fh.write("M42\t2026-12-31_S30-TX_IRCUT\n")
        self.stack("--changed", target=())
        self.assertEqual(self.runs(), ["siril-30s_S30-TX_IRCUT"])
        self.assertEqual([len(g) for g in self.given()], [7])
        self.assertEqual(os.path.getsize(queue), 0)
        # enough frames in all, but not of any one exposure: dropped, not tried for ever
        for e in (15, 20):
            self.night("2027-01-01_S30-TX_IRCUT", "2027-01-01T20:00", 3, e)
        with open(queue, "w") as fh:
            fh.write("M42\t2027-01-01_S30-TX_IRCUT\n")
        self.assertIn("dropped from the queue", self.stack("--changed", target=()))
        self.assertEqual(os.path.getsize(queue), 0)

    def test_mistakes_are_explained(self):
        self.night("2026-12-30_S30-TX_IRCUT", "2026-12-30T20:00", 8, 10)
        self.night("2026-12-30_S30-TX_LP", "2026-12-30T22:00", 8, 30)
        self.assertIn("use --nights", self.stack(code=1))
        ir = ("--nights", "*_IRCUT")
        self.assertIn("exposures of 10 s", self.stack(*ir, "--exposure", "30", code=3))
        self.assertIn("takes seconds", self.stack(*ir, "--exposure", "long", code=1))
        self.assertIn("can't use that condition", self.stack(*ir, "--where", "colour = 1", code=1))
        self.assertIn("--changed takes no", self.stack("--changed", "--where", "gain = 200", target=(), code=1))
        self.assertEqual(os.path.isdir(self.proc), False)


if __name__ == "__main__":
    unittest.main()
