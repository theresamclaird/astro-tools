"""Tests for tools/dashboard/jobs.py and the server's job endpoints, using fake tool scripts.

    python3 -m unittest discover tests
"""
import http.client
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "dashboard"))
import archive_index  # noqa: E402
import jobs  # noqa: E402
import index  # noqa: E402

INGEST = """#!/usr/bin/env python3
import os, sys
print("args:", " ".join(sys.argv[1:]))
print("conf:", os.environ.get("ASTRO_TEST_VAR"), "archive:", os.environ.get("ASTRO_ARCHIVE"))
print("progress 10%\\rprogress 50%\\rprogress 100%")
print("New files to add: 3 (0.5 GiB)   already in archive: 7")
if "--yes" in sys.argv:
    print("Copied and verified 3 file(s), 0.5 GiB.")
"""
FETCH = """#!/usr/bin/env python3
import sys
print("args:", " ".join(sys.argv[1:]))
if "--dry-run" in sys.argv:
    print("Would copy 533 new file(s), 8.8 GB, into /x/incoming/hermes:")
else:
    print("Fetched and verified 533 file(s), 8.8 GB, into /x/incoming/hermes.")
"""
CLEAN = """#!/usr/bin/env python3
import sys
print("args:", " ".join(sys.argv[1:]))
print("Keeping 2: not in the archive")
print("Keeping 1: archived but not yet backed up (run astro-backup)")
print(("Would delete" if "--dry-run" in sys.argv else "Deleted") + " 5 file(s), 1.2 GB, at x.")
"""
SLOW = """#!/bin/bash
echo "start $*"
trap 'echo "got interrupt"; exit 130' INT
for i in $(seq 1 300); do sleep 0.1; done
echo "end"
"""


def write(path, text, mode=0o755):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, mode)


def wait_for(cond, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        write(os.path.join(self.repo, "tools", "ingest.py"), INGEST)
        write(os.path.join(self.repo, "tools", "fetch.py"), FETCH)
        write(os.path.join(self.repo, "tools", "clean.py"), CLEAN)
        write(os.path.join(self.repo, "tools", "backup-to-nas.sh"), SLOW)
        write(os.path.join(self.repo, "tools", "stack", "astro-stack.sh"), SLOW)
        write(os.path.join(self.repo, "tools", "nightly.sh"), SLOW)
        self.arc = os.path.join(self.tmp, "Astro")
        os.makedirs(os.path.join(self.arc, "Targets", "M31_Andromeda-Galaxy", "raw"))
        write(os.path.join(self.arc, "incoming", "export", "Light_x.fit"), "x", 0o644)
        # A just-written file always looks freshly copied (its ctime cannot be set back), so the
        # copy-in-progress window is 0 here except in the test of that check.
        self._recent = jobs.RECENT_CHANGE_S
        jobs.RECENT_CHANGE_S = 0
        self.conf = os.path.join(self.tmp, "config")
        write(self.conf, "ASTRO_TEST_VAR=from-config\nASTRO_NAS=nas:/x\n", 0o644)
        self.state = os.path.join(self.tmp, "state")
        self.finished = []
        self.mgr = self.manager()

    def tearDown(self):
        jobs.RECENT_CHANGE_S = self._recent
        for j in self.mgr.list():
            if j["status"] in ("running", "cancelling"):
                try:
                    os.killpg(j["pgid"], signal.SIGKILL)
                except OSError:
                    pass
        shutil.rmtree(self.tmp)

    def manager(self, fetch_sources=("hermes:Download",)):
        return jobs.JobManager(self.repo, self.arc, self.conf, self.state, nas="nas:/x",
                               on_finish=self.finished.append, fetch_sources=fetch_sources)

    def data(self):
        return archive_index.scan(self.arc, None, "nas:/x")

    def wait_done(self, jid, mgr=None):
        mgr = mgr or self.mgr
        self.assertTrue(wait_for(lambda: mgr.get(jid)["status"] not in ("running", "cancelling")), "job did not end")
        return mgr.get(jid)

    def log(self, jid):
        return self.mgr.log_chunk(jid, 0)["text"]

    def test_ingest_dry_run_and_summary(self):
        j = self.mgr.start("ingest", {"source": "incoming", "dry_run": True}, self.data())
        self.assertEqual(j["status"], "running")
        j = self.wait_done(j["id"])
        self.assertEqual((j["status"], j["exit_code"]), ("succeeded", 0))
        out = self.log(j["id"])
        self.assertIn("args: %s --dry-run" % os.path.join(self.arc, "incoming"), out)
        self.assertIn("conf: from-config archive: %s" % self.arc, out)     # the config is sourced like the wrapper
        self.assertEqual(j["summary"]["new_files"], 3)
        self.assertEqual(j["summary"]["already"], 7)
        self.assertEqual(len(self.finished), 1)
        j = self.wait_done(self.mgr.start("ingest", {"source": "incoming"}, self.data())["id"])
        self.assertIn("--yes", self.log(j["id"]))
        self.assertEqual(j["summary"]["copied"], 3)

    def test_fetch(self):
        j = self.wait_done(self.mgr.start("fetch", {"dry_run": True}, self.data())["id"])
        self.assertIn("args: --dry-run", self.log(j["id"]))
        self.assertEqual((j["summary"]["would_copy"], j["summary"]["would_gb"]), (533, 8.8))
        self.assertFalse(j["summary"]["nothing_new"])
        j = self.wait_done(self.mgr.start("fetch", {}, self.data())["id"])
        self.assertEqual(j["summary"]["copied"], 533)
        self.assertEqual(self.mgr.options(self.data())["fetch_sources"], ["hermes:Download"])
        with self.assertRaises(jobs.JobError):
            self.manager(fetch_sources=()).start("fetch", {"dry_run": True}, self.data())

    def test_clean(self):
        j = self.wait_done(self.mgr.start("clean", {"dry_run": True}, self.data())["id"])
        self.assertIn("args: --dry-run", self.log(j["id"]))
        self.assertEqual((j["summary"]["would_delete"], j["summary"]["would_gb"]), (5, 1.2))
        self.assertEqual(j["summary"]["kept"], {"not in the archive": 2,
                                                "archived but not yet backed up (run astro-backup)": 1})
        j = self.wait_done(self.mgr.start("clean", {}, self.data())["id"])
        self.assertIn("args: --yes", self.log(j["id"]))
        self.assertEqual(j["summary"]["deleted"], 5)
        with unittest.mock.patch.object(jobs, "seestar_mounts", lambda: ["/media/Seestar/MyWorks"]):
            j = self.wait_done(self.mgr.start("clean", {"source": "seestar", "dry_run": True}, self.data())["id"])
        self.assertIn("args: /media/Seestar/MyWorks --dry-run", self.log(j["id"]))
        with unittest.mock.patch.object(jobs, "seestar_mounts", lambda: []):
            with self.assertRaises(jobs.JobError):
                self.mgr.start("clean", {"source": "seestar", "dry_run": True}, self.data())

    def test_stack_chosen_frames(self):
        t = "M31_Andromeda-Galaxy"
        raw = os.path.join(self.arc, "Targets", t, "raw", "2026-12-01_S30-TX_LP")
        for i in range(60):
            write(os.path.join(raw, "Light_M 31_30.0s_LP_20261201-20%02d00.fit" % i), "x", 0o644)
        c = {"group": "S30-TX_LP", "skip": ["2026-12-09"]}
        with self.assertRaises(jobs.JobError) as cm:                           # no table of frames yet
            self.mgr.start("stack", {"target": t, "criteria": c}, self.data())
        self.assertEqual(cm.exception.status, 503)
        db = index.connect(self.arc)
        index.update(db, self.arc, quiet=True)
        db.close()
        j = self.mgr.start("stack", {"target": t, "criteria": c, "name": "Not the 9th", "dry_run": True}, self.data())
        self.assertIn("Not the 9th", j["label"])
        self.assertTrue(wait_for(lambda: "start" in self.log(j["id"])))
        args = self.log(j["id"])
        self.assertIn("night not in ('2026-12-09')", args)
        self.assertIn("-not-the-9th-", args)
        self.assertIn("--dry-run", args)
        self.mgr.cancel(j["id"])
        self.wait_done(j["id"])
        for bad in (dict(c, skip=["2026-12-01"]), dict(c, group="S50_LP"), dict(c, alt_min="1 or 1"), "all"):
            with self.subTest(bad), self.assertRaises(jobs.JobError):
                self.mgr.start("stack", {"target": t, "criteria": bad}, self.data())

    def test_stack_plan_summary(self):
        s = jobs.summarize("stack", "dry", """
1200 frames (10.0 h), 30 GB raw, scope/filter S30-TX_IRCUT, exposure: 30 s
2 stored master(s) reused, 1 new batch(es) to stack, 3 master(s) in the result
Scratch: /x  (~80 GB needed at peak for the largest new batch, 900 GB free)
""")
        self.assertEqual((s["frames"], s["hours"], s["stacks"], s["reused"], s["batches"], s["need_gb"], s["free_gb"]),
                         (1200, 10.0, 1, 2, 1, 80, 900))

    def test_stack_one_scope_filter_of_a_mixed_target(self):
        raw = os.path.join(self.arc, "Targets", "M31_Andromeda-Galaxy", "raw")
        for night in ("2026-10-11_S50_mosaic_IRCUT", "2026-11-24_S30-TX_LP"):
            os.makedirs(os.path.join(raw, night), exist_ok=True)
        d = self.data()
        j = self.mgr.start("stack", {"target": "M31_Andromeda-Galaxy", "group": "S30-TX_LP", "dry_run": True}, d)
        self.assertEqual(j["argv"][2:6], ["M31_Andromeda-Galaxy", "--nights", "????-??-??_S30-TX_*LP", "--name"])
        self.assertTrue(j["argv"][6].endswith("_siril-all_S30-TX_LP"))
        self.assertIn("(S30-TX_LP)", j["label"])
        self.mgr.cancel(j["id"])
        self.wait_done(j["id"])
        self.assertEqual(jobs.scope_filter("2026-10-11_S50_mosaic_IRCUT"), "S50_IRCUT")
        with self.assertRaises(jobs.JobError):
            self.mgr.start("stack", {"target": "M31_Andromeda-Galaxy", "group": "S50_LP"}, d)

    def test_validation(self):
        d = self.data()
        bad = [("rm", {}), ("stack", {"target": "../etc"}), ("ingest", {"source": "/etc"}),
               ("backup", {"dest": "/tmp"}), ("ingest", {"source": "seestar", "dry_run": True})]
        with unittest.mock.patch.object(jobs, "seestar_mounts", lambda: []):    # whatever is plugged in here
            for kind, p in bad:
                with self.assertRaises(jobs.JobError, msg=(kind, p)):
                    self.mgr.start(kind, p, d)
        self.assertEqual(self.mgr.list(), [])

    def test_recent_incoming_needs_confirmation(self):
        jobs.RECENT_CHANGE_S = 120                         # the file was written moments ago
        with self.assertRaises(jobs.JobError) as cm:
            self.mgr.start("ingest", {"source": "incoming", "dry_run": True}, self.data())
        self.assertEqual(cm.exception.status, 409)
        j = self.mgr.start("ingest", {"source": "incoming", "dry_run": True, "allow_recent": True}, self.data())
        self.wait_done(j["id"])

    def test_one_at_a_time_and_cancel(self):
        j = self.mgr.start("stack", {"target": "M31_Andromeda-Galaxy"}, self.data())
        self.assertTrue(wait_for(lambda: "start M31_Andromeda-Galaxy" in self.log(j["id"])))
        with self.assertRaises(jobs.JobError) as cm:
            self.mgr.start("backup", {}, self.data())
        self.assertEqual(cm.exception.status, 409)
        self.mgr.cancel(j["id"])
        j = self.wait_done(j["id"])
        self.assertEqual(j["status"], "cancelled")
        self.assertIn("got interrupt", self.log(j["id"]))     # SIGINT first, so tools can clean up
        with self.assertRaises(jobs.JobError):
            self.mgr.cancel(j["id"])

    def test_backup_destinations(self):
        d = self.data()
        j = self.mgr.start("backup", {"full": True}, d)        # default: ASTRO_NAS
        self.assertEqual(j["argv"][-2:], ["--full", "nas:/x"])
        self.mgr.cancel(j["id"])
        self.wait_done(j["id"])

    def test_full_check_estimate(self):
        write(os.path.join(self.repo, "tools", "backup-to-nas.sh"), """#!/bin/bash
echo "=== $(date) backup x -> nas:/x (full verification)"
echo "Archive: ~1200 GiB   Free at destination: 1 GiB"
echo "=== $(date +%H:%M:%S) copy complete"
echo "=== $(date +%H:%M:%S) verifying all 5 files (the destination checksums its own disks)"
sleep 30
""")
        j = self.mgr.start("backup", {"full": True}, self.data())
        self.assertTrue(wait_for(lambda: "verifying all" in self.log(j["id"])))
        t0 = time.time() - 86400
        runs = [{"dest": "nas:/x", "status": "ok", "verify_start": t0, "end": t0 + 1200 / 20 * 60, "archive_gib": 1200}]
        e = self.mgr.estimate(self.mgr.get(j["id"]), runs)
        self.assertEqual(e["phase"], "verifying")
        self.assertAlmostEqual(e["expected_s"], 3600, delta=1)       # 1200 GiB at 20 GiB/min
        self.assertLess(abs(e["verify_started"] - time.time()), 10)
        self.assertTrue(self.mgr.backup_active())
        self.assertIsNone(self.mgr.estimate(self.mgr.get(j["id"]), []).get("expected_s"))   # no history: no guess
        self.mgr.cancel(j["id"])
        self.wait_done(j["id"])
        self.assertFalse(self.mgr.backup_active())

    def test_log_chunks_are_whole_lines(self):
        j = self.mgr.start("stack", {"changed": True}, self.data())
        self.assertTrue(wait_for(lambda: self.mgr.log_chunk(j["id"], 0)["text"]))
        c = self.mgr.log_chunk(j["id"], 0)
        self.assertTrue(c["text"].endswith("\n"))
        self.assertEqual(self.mgr.log_chunk(j["id"], c["offset"])["text"], "")
        self.mgr.cancel(j["id"])
        self.wait_done(j["id"])

    def test_external_run_blocks(self):
        p = subprocess.Popen(["/bin/bash", os.path.join(self.repo, "tools", "stack", "astro-stack.sh"), "--changed"],
                             stdout=subprocess.DEVNULL, start_new_session=True)
        try:
            self.assertTrue(wait_for(lambda: any(e["name"] == "astro-stack" for e in self.mgr.external())))
            with self.assertRaises(jobs.JobError) as cm:
                self.mgr.start("backup", {}, self.data())
            self.assertIn("outside the dashboard", str(cm.exception))
        finally:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        # Something merely mentioning the script is not a run of it
        q = subprocess.Popen(["sleep", "5", os.path.join(self.repo, "tools", "stack", "astro-stack.sh")])
        try:
            self.assertEqual(self.mgr.external(), [])
        finally:
            q.kill()
            q.wait()

    def test_restart_picks_up_running_job(self):
        j = self.mgr.start("nightly", {"source": "incoming"}, self.data())
        self.assertTrue(wait_for(lambda: "start" in self.log(j["id"])))
        again = self.manager()                                # a dashboard restart
        self.assertEqual(again.get(j["id"])["status"], "running")
        with self.assertRaises(jobs.JobError):
            again.start("backup", {}, self.data())             # still one at a time
        os.killpg(j["pgid"], signal.SIGKILL)
        self.wait_done(j["id"], again)
        self.assertEqual(again.get(j["id"])["status"], "finished")
        # a job whose process is gone when the dashboard starts is marked interrupted
        meta = os.path.join(self.state, j["id"] + ".json")
        with open(meta) as fh:
            m = json.load(fh)
        m["status"] = "running"
        with open(meta, "w") as fh:
            json.dump(m, fh)
        self.assertEqual(self.manager().get(j["id"])["status"], "interrupted")


class ServerGuardTest(unittest.TestCase):
    """The POST endpoints refuse requests that a foreign web page could make."""

    @classmethod
    def setUpClass(cls):
        import server
        cls.server = server
        cls.tmp = tempfile.mkdtemp()
        arc = os.path.join(cls.tmp, "Astro")
        os.makedirs(os.path.join(arc, "Targets", "M31", "raw"))
        for name, dest in (("backup-1.log", "nas:/x"), ("backup-2.log", "/media/usb")):
            write(os.path.join(arc, "_tools", "logs", name),
                  "=== Sun Nov 29 09:56:43 AM PST 2026 backup %s -> %s (verifying new files only)\n"
                  "Verified: all 1 file(s) copied in this run match the archive.\n"
                  "=== Sun Nov 29 09:57:43 AM PST 2026 BACKUP COMPLETE\n" % (arc, dest), 0o644)
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        saved = server.STATE_DIR, server.SETTINGS        # never touch the real ~/.local/state or ~/.config
        server.STATE_DIR = os.path.join(cls.tmp, "state")
        server.SETTINGS = cls.settings = os.path.join(cls.tmp, "config", "dashboard.json")
        server.Handler.state = server.make_state(arc, None, "nas:/x", "127.0.0.1", cls.port, True)
        server.STATE_DIR, server.SETTINGS = saved
        cls.token = server.Handler.state.token
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": "127.0.0.1:%d" % self.port}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        try:
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_token_in_page(self):
        st, body = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(self.token.encode(), body)

    def test_guards(self):
        ok = {"Content-Type": "application/json", "X-Astro-Token": self.token}
        body = json.dumps({"kind": "stack", "params": {"target": "nope"}})
        self.assertEqual(self.req("GET", "/api/jobs", headers={"Host": "evil.example:%d" % self.port})[0], 421)
        self.assertEqual(self.req("POST", "/api/jobs", body, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.req("POST", "/api/jobs", body, dict(ok, **{"X-Astro-Token": "x"}))[0], 403)
        self.assertEqual(self.req("POST", "/api/jobs", body, dict(ok, Origin="https://evil.example"))[0], 403)
        self.assertEqual(self.req("POST", "/api/jobs", body, dict(ok, **{"Content-Type": "text/plain"}))[0], 415)
        st, resp = self.req("POST", "/api/jobs", body, dict(ok, Origin="http://127.0.0.1:%d" % self.port))
        self.assertEqual(st, 400)                                   # passed the guards, failed validation
        self.assertIn(b"Unknown target", resp)

    def test_retire_destination(self):
        ok = {"Content-Type": "application/json", "X-Astro-Token": self.token}
        post = lambda body, h=ok: self.req("POST", "/api/settings/retired", json.dumps(body), h)
        dests = lambda: {d["dest"]: d for d in json.loads(self.req("GET", "/api/archive?refresh=1")[1])["backups"]["destinations"]}
        self.assertEqual(post({"dest": "/media/usb", "retired": True}, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(post({"dest": "nas:/x", "retired": True})[0], 400)          # the primary stays
        self.assertEqual(post({"dest": "/nowhere", "retired": True})[0], 400)
        self.assertEqual(post({"dest": "/media/usb", "retired": True})[0], 200)
        with open(self.settings) as fh:
            self.assertEqual(json.load(fh)["retired_destinations"], ["/media/usb"])
        self.assertTrue(dests()["/media/usb"]["retired"])
        opts = json.loads(self.req("GET", "/api/jobs/options")[1])
        self.assertNotIn("/media/usb", [d["dest"] for d in opts["destinations"]])
        st, body = self.req("POST", "/api/jobs", json.dumps({"kind": "backup", "params": {"dest": "/media/usb"}}), ok)
        self.assertEqual(st, 400)
        self.assertIn(b"retired", body)
        self.assertEqual(post({"dest": "/media/usb", "retired": False})[0], 200)   # bring it back
        self.assertFalse(dests()["/media/usb"]["retired"])

    def test_read_only(self):
        self.server.Handler.state.actions = False
        try:
            ok = {"Content-Type": "application/json", "X-Astro-Token": self.token}
            self.assertEqual(self.req("POST", "/api/jobs", "{}", ok)[0], 403)
        finally:
            self.server.Handler.state.actions = True

    def test_shared_over_tailscale(self):
        """--allow-host NAME --tailscale-user LOGIN: that name and login only, and a page with no token."""
        st = self.server.Handler.state
        shared = self.server.make_state(st.archive, None, "nas:/x", "127.0.0.1", self.port, False,
                                        allow_hosts=["Prometheus.tail1.ts.net."], ts_users=["Me@Example.com"])
        self.server.Handler.state = shared
        try:
            ts = {"Host": "prometheus.tail1.ts.net", "Tailscale-User-Login": "me@example.com"}
            st_, page = self.req("GET", "/", headers=ts)
            self.assertEqual(st_, 200)
            self.assertIn(b'name="astro-mode" content="read-only"', page)
            self.assertIn(b'name="astro-token" content=""', page)                  # nothing to run commands with
            self.assertEqual(self.req("GET", "/api/archive", headers=dict(ts, Host="prometheus.tail1.ts.net:443"))[0], 200)
            self.assertEqual(self.req("GET", "/", headers=dict(ts, **{"Tailscale-User-Login": "other@example.com"}))[0], 403)
            self.assertEqual(self.req("GET", "/", headers={"Host": "prometheus.tail1.ts.net"})[0], 403)
            self.assertEqual(self.req("GET", "/", headers=dict(ts, Host="evil.example"))[0], 421)
            body = json.dumps({"kind": "backup"})
            self.assertEqual(self.req("POST", "/api/jobs", body, dict(ts, **{"Content-Type": "application/json",
                                                                          "X-Astro-Token": shared.token}))[0], 403)
        finally:
            self.server.Handler.state = st

    def test_backup_copy(self):
        """--backup-copy: read-only page in "copy" mode; a stale scan is served while a new one runs."""
        st = self.server.Handler.state
        copy = self.server.make_state(st.archive, None, "nas:/x", "127.0.0.1", self.port, False)
        copy.backup_copy, copy.scan_ttl = True, 300
        self.server.Handler.state = copy
        try:
            self.assertIn(b'name="astro-mode" content="copy"', self.req("GET", "/")[1])
            first = copy.snapshot()
            os.makedirs(os.path.join(st.archive, "Targets", "M33", "raw"))
            self.assertIs(copy.snapshot(), first)                       # fresh: no re-read
            copy.at -= 301
            self.assertIs(copy.snapshot(), first)                       # stale: served at once, refreshed behind
            for _ in range(100):
                if not copy.refreshing and copy.body is not first:
                    break
                time.sleep(0.05)
            self.assertIn(b'"M33"', copy.snapshot())
        finally:
            self.server.Handler.state = st
            os.rmdir(os.path.join(st.archive, "Targets", "M33", "raw"))
            os.rmdir(os.path.join(st.archive, "Targets", "M33"))

    def test_full_page_mode(self):
        self.assertIn(b'name="astro-mode" content="full"', self.req("GET", "/")[1])


if __name__ == "__main__":
    unittest.main()
