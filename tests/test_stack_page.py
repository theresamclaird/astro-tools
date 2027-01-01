"""The dashboard's Stack page: criteria, the command they make, counting, saved selections and the API."""
import http.client
import json
import os
import shlex
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tools", "dashboard"), os.path.join(ROOT, "tools")]
import index           # noqa: E402
import server          # noqa: E402
import stacking        # noqa: E402
from jobs import JobError  # noqa: E402

TARGET = "M31"


def light(archive, session, n, exposure, clock, count):
    """Frames with just the headers the table reads."""
    folder = os.path.join(archive, "Targets", TARGET, "raw", session)
    os.makedirs(folder, exist_ok=True)
    for i in range(count):
        cards = ["SIMPLE  = T", "RA      = 10.68", "DEC     = 41.27", "EXPTIME = %s" % exposure,
                 "DATE-OBS= '2026-12-%02dT%02d:%02d:%02d'" % (n, clock + i // 60, i % 60, 0), "END"]
        name = "Light_M 31_%.1fs_IRCUT_202612%02d-%02d%02d%02d.fit" % (exposure, n, clock + i // 60, i % 60, int(exposure) % 60)
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write("".join(c.ljust(80) for c in cards).ljust(2880).encode())


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.archive = cls.tmp.name
        os.makedirs(os.path.join(cls.archive, "_tools"))
        with open(os.path.join(cls.archive, "_tools", "sites.tsv"), "w") as fh:
            fh.write("-\t40\t-100\nTX\t31\t-99\n")
        light(cls.archive, "2026-12-02_S30-TX_IRCUT", 3, 30.0, 1, 120)
        light(cls.archive, "2026-12-03_S30-TX_mosaic_IRCUT", 4, 30.0, 1, 90)
        light(cls.archive, "2026-12-03_S30-TX_mosaic_IRCUT", 4, 60.0, 3, 60)
        light(cls.archive, "2026-12-04_S30-TX_IRCUT", 5, 30.0, 1, 20)          # a small night
        light(cls.archive, "2026-12-02_S50_IRCUT", 3, 10.0, 4, 70)
        db = index.connect(cls.archive)
        index.update(db, cls.archive, quiet=True)
        db.execute("update frames set fwhm = 2.5 where night = '2026-12-02' and site = 'TX'")
        db.execute("update frames set fwhm = 4.0 where path in (select path from frames where night = '2026-12-02' "
                   "and site = 'TX' order by path limit 30)")
        db.commit()
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rule(self, **more):
        return dict({"target": TARGET, "group": "S30-TX_IRCUT"}, **more)


class Criteria(Base):
    def test_bad_values_are_refused(self):
        for more in ({"alt_min": "45; drop"}, {"alt_min": float("nan")}, {"alt_min": 91}, {"fwhm_max": 0}, {"moon": "1=1"},
                     {"group": "S30-TX_*"}, {"group": "x' or 1"}, {"skip": ["2026-12-03' or '1"]}, {"skip": "2026-12-03"},
                     {"from": "yesterday"}, {"from": ["2026-12-03"]}, {"exposures": ["a"]}, {"exposures": [-1]}, {"min_frames": 0}):
            with self.subTest(more), self.assertRaises(JobError):
                stacking.clean(self.rule(**more))
        for c in (None, [], {"group": "S50_LP"}):
            with self.assertRaises(JobError):
                stacking.clean(c)

    def test_command(self):
        c = stacking.clean(self.rule(alt_min=45, moon="down", fwhm_max=3.2, skip=["2026-12-03"], exposures=[30]))
        args = stacking.arguments(c, "Texas, above 45°", [30.0, 60.0], today="2027-01-01")
        self.assertEqual(args[:5], [TARGET, "--nights", "????-??-??_S30-TX_*IRCUT", "--exposure", "30"])
        self.assertEqual(args[6], "night not in ('2026-12-03') and altitude >= 45 and moon_alt < 0 and (fwhm is null or fwhm <= 3.2)")
        self.assertRegex(args[8], r"^2027-01-01_siril-30s-texas-above-45-[0-9a-f]{4}_S30-TX_IRCUT$")
        self.assertEqual(shlex.split(stacking.command(args)), ["astro-stack"] + args)
        other = stacking.clean(self.rule(alt_min=40, moon="down", fwhm_max=3.2, skip=["2026-12-03"], exposures=[30]))
        self.assertNotEqual(stacking.arguments(other, "Texas, above 45°", [30.0], today="2027-01-01")[-1], args[8])

    def test_no_criteria_no_options(self):
        c = stacking.clean(self.rule(exposures=[30, 60], alt_min=0))
        self.assertEqual(stacking.arguments(c, "", [30.0, 60.0]), [TARGET, "--nights", "????-??-??_S30-TX_*IRCUT"])

    def test_count(self):
        db = index.read_only(self.archive)
        self.addCleanup(db.close)
        count = lambda **more: stacking.count(db, stacking.clean(self.rule(**more)))
        got = count()
        self.assertEqual((got["frames"], got["nights"], got["exposures"]), (270, 2, {"30": 210, "60": 60}))
        self.assertEqual(got["seconds"], 210 * 30 + 60 * 60)
        self.assertEqual(count(min_frames=10)["frames"], 290)
        self.assertEqual(count(skip=["2026-12-03"])["frames"], 120)
        self.assertEqual(count(**{"from": "2026-12-03"})["frames"], 150)
        self.assertEqual(count(exposures=[60])["frames"], 60)
        soft = count(fwhm_max=3)
        self.assertEqual((soft["frames"], soft["unmeasured"]), (240, 150))      # frames without a measurement stay

    def test_frames(self):
        db = index.read_only(self.archive)
        self.addCleanup(db.close)
        got = {f["id"]: f for f in stacking.frames(db, TARGET, {"TX": {"tz": "America/Chicago"}})}
        f = got["2026-12-02_S30-TX_IRCUT"]
        self.assertEqual((f["group"], f["site"], len(f["t"])), ("S30-TX_IRCUT", "TX", 120))
        self.assertEqual(f["t"][0], 7 * 3600)                                   # 01:00 UTC is 19:00 in Texas
        self.assertEqual(got["2026-12-03_S30-TX_mosaic_IRCUT"]["group"], "S30-TX_IRCUT")


class Api(Base):
    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()
        self.addCleanup(self.cache.cleanup)
        for name, value in (("CACHE", self.cache.name), ("SETTINGS", os.path.join(self.cache.name, "s.json"))):
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)

    def serve(self, actions=True):
        state = server.State(self.archive, None, None)
        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        srv.daemon_threads = True
        port = srv.server_address[1]
        server.Handler.state = srv.state = state
        state.actions, state.hosts = actions, {"127.0.0.1:%d" % port, "127.0.0.1"}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port, self.state = port, state

    def call(self, method, path, body=None, token=True):
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(con.close)
        head = {"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % self.port}
        if token:
            head["X-Astro-Token"] = self.state.token
        con.request(method, path, json.dumps(body) if body is not None else None, head)
        r = con.getresponse()
        return r.status, json.loads(r.read() or b"null")

    def test_save_replace_delete(self):
        self.serve()
        path = os.path.join(self.archive, stacking.SELECTIONS)
        self.assertEqual(self.call("POST", "/api/selections", {"name": "x", "criteria": self.rule()}, token=False)[0], 403)
        self.assertFalse(os.path.exists(path))
        code, one = self.call("POST", "/api/selections", {"name": "High", "criteria": self.rule(alt_min=45)})
        self.assertEqual(code, 200)
        code, two = self.call("POST", "/api/selections", {"name": "high", "criteria": self.rule(alt_min=50)})
        self.assertEqual(two["id"], one["id"])
        code, got = self.call("GET", "/api/stack?target=" + TARGET)
        self.assertEqual([(s["name"], s["criteria"]["alt_min"]) for s in got["selections"]], [("high", 50)])
        self.assertEqual(self.call("POST", "/api/selections", {"name": "  ", "criteria": self.rule()})[0], 400)
        self.assertEqual(self.call("POST", "/api/selections/delete", {"id": one["id"]})[0], 200)
        self.assertEqual(stacking.load(self.archive), [])
        self.assertEqual(self.call("POST", "/api/selections/delete", {"id": one["id"]})[0], 404)

    def test_check(self):
        self.serve()
        code, got = self.call("GET", "/api/stack/check?c=" + server.urllib.parse.quote(json.dumps(self.rule(skip=["2026-12-03"]))))
        self.assertEqual((code, got["frames"]), (200, 120))
        self.assertIn("2026-12-03", got["command"])
        self.assertEqual(self.call("GET", "/api/stack/check?c=%7B")[0], 400)
        self.assertEqual(self.call("GET", "/api/stack/check")[0], 400)

    def test_read_only_does_not_write(self):
        self.serve(actions=False)
        self.assertEqual(self.call("POST", "/api/selections", {"name": "x", "criteria": self.rule()})[0], 403)
        with tempfile.TemporaryDirectory() as empty:
            self.state.table = stacking.Table(empty)
            code, got = self.call("GET", "/api/stack?target=" + TARGET)
            self.assertEqual(code, 503)
            self.assertIn("astro-index", got["error"])
            self.assertEqual(os.listdir(empty), [])


if __name__ == "__main__":
    unittest.main()
