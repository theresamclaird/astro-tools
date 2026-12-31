"""Tests for tools/index.py (astro-index) and the measurements astro-stack saves for it.

    python3 -m unittest discover tests
"""
import os, shutil, sqlite3, stat, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX = os.path.join(REPO, "tools", "index.py")
STACK = os.path.join(REPO, "tools", "stack", "astro-stack.sh")
SCOPE = "S30 Pro_bb849c07"

# Like the stand-in in test_stack_changed.py, but it leaves the sequence file and frames
# with headers that the real Siril would: frame 1 is unsolved, the rest get sharper.
FAKE_SIRIL = r'''#!/bin/bash
while [ $# -gt 0 ]; do case "$1" in -s) S="$2"; shift 2;; -d) D="$2"; shift 2;; *) shift;; esac; done
W=$(awk '$1=="cd"{print $2; exit}' "$S")
OUT=$(grep -o -- '-out=[^ ]*' "$S" | tail -1 | cut -d= -f2)
if grep -q 'calibrate light' "$S"; then
  mkdir -p "$W"; i=0
  for f in "$D"/*.fit; do i=$((i+1)); cp "$f" "$W/pp_light_$(printf %05d $i).fit"; done
elif grep -q 'seqplatesolve pp_light' "$S"; then
  n=$(ls "$W"/pp_light_*.fit | wc -l)
  { echo "S 'pp_light_' 1 $n $n 5 -1 5 0 0"
    for i in $(seq 1 "$n"); do echo "I $i 1 10,10"; done
    echo "R1 0 0 0 0 0 0 H 0 0 0 0 0 0 0 0 0"
    for i in $(seq 2 "$n"); do echo "R1 $((9 - i)).5 5 0.9 0 1100 $((100 + i)) H 1 0 0 0 1 0 0 0 1"; done
  } > "$W/pp_light_.seq"
elif grep -q 'seqapplyreg pp_light' "$S"; then
  echo "S 'r_pp_light_' 1 5 5 0 -1 1" > "$W/r_pp_light_.seq"
elif grep -q '^stack ' "$S"; then
  echo master > "$OUT.fit"
fi
'''


def light(folder, local, utc, filt="LP", exp=30, scope=SCOPE, site=(31.547, -99.3821), radec=(83.82, -5.39)):
    os.makedirs(folder, exist_ok=True)
    cards = ["SIMPLE  =                    T", "BITPIX  =                   16", "NAXIS   =                    0",
             "EXPTIME = %20s / Exposure time in seconds" % ("%d." % exp), "GAIN    = 200", "CCD-TEMP= 12.5",
             "DATE-OBS= '%s'" % utc, "FILTER  = '%s'" % filt, "TELESCOP= '%s'" % scope]
    if radec:
        cards += ["RA      = %f / degrees" % radec[0], "DEC     = %f" % radec[1]]
    if site:
        cards += ["SITELAT = %f" % site[0], "SITELONG= %f" % site[1]]
    path = os.path.join(folder, "Light_M 42_%d.0s_%s_%s.fit" % (exp, filt, local))
    with open(path, "wb") as fh:
        fh.write("".join(c.ljust(80) for c in cards + ["END"]).ljust(2880).encode())
    return path


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        os.makedirs(os.path.join(self.arc, "_tools"))
        open(os.path.join(self.arc, "MANIFEST.sha256"), "w").close()
        self.raw = os.path.join(self.arc, "Targets", "M42", "raw")
        self.lp, self.ir = (os.path.join(self.raw, "2026-12-30_S30-TX_" + f) for f in ("LP", "IRCUT"))
        # Texas, 30-31 December 2026: M42 is highest about 23:30; the Moon rises about 01:15 (UTC-6)
        for i in range(6):
            light(self.ir, "20261230-2330%02d" % i, "2026-12-31T05:30:%02d.123456" % i, "IRCUT", 10)
            light(self.lp, "20261231-0300%02d" % i, "2026-12-31T09:00:%02d.654321" % i)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_cmd(self, cmd, **env):
        p = subprocess.run(cmd, env=dict(os.environ, ASTRO_ARCHIVE=self.arc, **env), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, universal_newlines=True)
        return p.returncode, p.stdout

    def index(self, *args, ok=True):
        rc, out = self.run_cmd([sys.executable, INDEX] + list(args))
        self.assertEqual(rc == 0, ok, out)
        return out

    def rows(self, sql):
        db = sqlite3.connect(os.path.join(self.arc, "_tools", "frames.sqlite"))
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def test_reads_headers_and_works_out_the_sky(self):
        self.assertIn("12 frames added", self.index())
        ir, lp = self.rows("select site, scope, filter, exposure, gain, temp, altitude, moon_alt, sun_alt, moon_lit, moon_sep "
                           "from light where path like '%00.fit' order by filter")
        self.assertEqual(ir[:6], ("TX", "S30", "IRCUT", 10, 200, 12.5))
        for got, want, within in zip(ir[6:] + lp[6:], (53, -22, -72, 46, 107, 29, 19, -58, 44, 109), (1.5,) * 10):
            self.assertAlmostEqual(got, want, delta=within)
        out = self.index("hours", "m 42")
        self.assertRegex(out, r"M42 +TX +IRCUT +10 s +6 ")
        self.assertIn("12 frames", out)

    def test_only_changes_are_read(self):
        self.index()
        self.assertIn("0 frames added, 0 removed", self.index())
        light(self.lp, "20261231-030100", "2026-12-31T09:01:00.0")
        os.remove(os.path.join(self.ir, sorted(os.listdir(self.ir))[0]))
        self.assertIn("1 frames added, 1 removed", self.index())
        os.rename(os.path.join(self.arc, "Targets", "M42"), os.path.join(self.arc, "Targets", "M42_Orion-Nebula"))
        self.assertIn("The index holds 12 frames", self.index())
        self.assertEqual(self.rows("select distinct target from light"), [("M42_Orion-Nebula",)])

    def test_an_old_or_damaged_table_is_made_again(self):
        self.index()
        path = os.path.join(self.arc, "_tools", "frames.sqlite")
        with open(path, "wb") as fh:
            fh.write(b"not a database" * 100)
        self.assertIn("12 frames added", self.index())
        db = sqlite3.connect(path)
        db.execute("pragma user_version = 999")
        db.commit()
        db.close()
        self.assertIn("12 frames added", self.index())
        self.assertIn("12 frames added", self.index("--rebuild"))

    def test_frames_with_missing_facts(self):
        folder = os.path.join(self.raw, "2026-10-01_S50_LP")
        light(folder, "20261001-220000", "2026-10-02T05:00:00", site=None)
        light(folder, "20261001-220010", "", site=None, radec=None)
        open(os.path.join(folder, "Light_M 42_20.0s_LP_20261001-220020.fit"), "w").close()       # empty file
        self.index()
        self.assertEqual(self.rows("select site, exposure, altitude is null from light where night = '2026-10-01' order by path"),
                         [("home", 20, 1), ("home", 30, 1), ("home", 30, 1)])
        self.assertIn("?", self.index("hours"))
        with open(os.path.join(self.arc, "_tools", "sites.tsv"), "w") as fh:
            fh.write("-\t47.7\t-122.2\n")
        self.index("--rebuild")                     # the site file fills in what the header lacks
        self.assertEqual(self.rows("select count(*) from light where night = '2026-10-01' and altitude is not null"), [(1,)])

    def test_find(self):
        out = self.index("find", "M42", "--where", "moon_alt < 0 and altitude > 35")
        self.assertIn("IRCUT", out)
        self.assertNotIn(" LP ", out)
        self.assertIn("6 frames", out)
        files = self.index("find", "--where", "filter = 'LP'", "--files").splitlines()
        self.assertEqual(len(files), 6)
        self.assertTrue(all(os.path.isfile(f) for f in files))
        self.assertIn("can't use that condition", self.index("find", "--where", "colour = 'red'", ok=False))
        self.index("find", "--where", "1) ; delete from frames; --", ok=False)
        self.assertEqual(self.rows("select count(*) from light"), [(12,)])
        self.assertIn("hasn't measured them", self.index("find", "--where", "fwhm < 3"))

    def test_goals(self):
        self.assertIn("No goals", self.index("goals"))
        for i in range(120):                        # an hour of 30 s frames at home as well
            light(os.path.join(self.raw, "2026-12-29_S50_LP"), "20261229-%02d%02d00" % (20 + i // 60, i % 60),
                  "2026-12-30T%02d:%02d:00" % (4 + i // 60, i % 60), scope="S50 Pro_aaaaaaaa", site=(47.7, -122.2))
        out = self.index("goal", "m42", "lp", "10")
        self.assertRegex(out, r"M42 +any +LP +1\.\d +10 +8\.9")
        out = self.index("goal", "M42", "LP", "4", "--site", "home")
        self.assertRegex(out, r"M42 +home +LP +1\.0 +4 +3\.0 +25%")
        self.index("goal", "M42", "ir-cut", "0.01")
        self.assertRegex(self.index("goals", "M42"), r"IRCUT .* done +100%")
        self.index("goal", "M42", "LP", "0")
        out = self.index("goals")
        self.assertNotIn("any   LP", out)
        self.assertIn("home", out)
        self.assertIn("filter must be", self.index("goal", "M42", "none", "3", ok=False))
        self.assertIn("no unique target", self.index("goal", "M99", "LP", "3", ok=False))
        self.index("--rebuild")
        self.assertIn("home", self.index("goals"))  # goals are not in the table

    def stack(self, **env):
        bin_ = os.path.join(self.tmp, "bin")
        os.makedirs(bin_, exist_ok=True)
        f = os.path.join(bin_, "siril-cli")
        with open(f, "w") as fh:
            fh.write(FAKE_SIRIL)
        os.chmod(f, os.stat(f).st_mode | stat.S_IEXEC)
        return self.run_cmd(["bash", STACK, "M42", "--nights", "*_LP", "--min-frames", "2"],
                            ASTRO_WORK=os.path.join(self.tmp, "work"), PATH=bin_ + os.pathsep + os.environ["PATH"])

    def test_measurements_from_a_stack(self):
        # another telescope took a frame of M42 in the same second: it must not get these measurements
        light(os.path.join(self.raw, "2026-12-30_S50_LX"), "20261231-030003", "2026-12-31T09:00:03", "LX", scope="S50 Pro_aaaaaaaa")
        self.index()
        rc, out = self.stack()
        self.assertEqual(rc, 0, out)
        self.assertIn("saved Siril's measurements of 6 frames", out)
        self.assertIn("5 of them measured", self.index())           # the unsolved one isn't
        self.assertEqual(self.rows("select substr(time, 18, 2), fwhm, stars, background from light where fwhm is not null order by time"),
                         [("01", 7.5, 102, 1100), ("02", 6.5, 103, 1100), ("03", 5.5, 104, 1100),
                          ("04", 4.5, 105, 1100), ("05", 3.5, 106, 1100)])
        self.assertIn("2 frames", self.index("find", "M42", "--where", "fwhm < 5"))
        # still there after a rebuild and a new target name, and the stored master is still reused
        os.rename(os.path.join(self.arc, "Targets", "M42"), os.path.join(self.arc, "Targets", "M42_Orion"))
        self.assertIn("5 of them measured", self.index("--rebuild"))
        os.rename(os.path.join(self.arc, "Targets", "M42_Orion"), os.path.join(self.arc, "Targets", "M42"))
        self.assertIn("reuse stored master", self.stack()[1])

    def test_measurements_from_a_frame_stats_report(self):
        d = os.path.join(self.arc, "Targets", "M42", "processing", "frame-stats", "2026-12-30_S30-TX_LP")
        os.makedirs(d)
        with open(os.path.join(d, "frames.csv"), "w") as fh:
            fh.write("frame,file,time,panel,ra,dec,solved,fwhm,wfwhm,roundness,bkg,nstars,quality\n"
                     "1,pp_light_00001.fit,2026-12-31T09:00:00,1,,,0,0,0,0,0,0,0\n"
                     "2,pp_light_00002.fit,2026-12-31T09:00:02,1,,,1,3.1,3.3,0.9,1200,250,0\n")
        self.index()
        self.assertEqual(self.rows("select path like '%030002.fit', fwhm, background, stars from light where fwhm is not null"),
                         [(1, 3.1, 1200, 250)])


if __name__ == "__main__":
    unittest.main()
