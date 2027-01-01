"""Tests that astro-stack runs one at a time, with a stand-in for siril-cli that can be held up.

    python3 -m unittest discover tests
"""
import os, signal, subprocess, sys, time, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_stack_changed as base  # noqa: E402

# Notes when each Siril run starts and ends, and waits while the file "hold" exists.
SLOW = base.FAKE_SIRIL.replace("#!/bin/bash\n", '''#!/bin/bash
echo start >> "$LOCK_TEST/siril.log"
trap 'echo end >> "$LOCK_TEST/siril.log"' EXIT
while [ -e "$LOCK_TEST/hold" ]; do sleep 0.05; done
''', 1)


class StackLockTest(base.StackChangedTest):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.bin, "siril-cli"), "w") as f:
            f.write(SLOW)
        self.env["LOCK_TEST"] = self.tmp
        self.env.pop("ASTRO_STACK_LOCKED", None)
        self.hold, self.log = os.path.join(self.tmp, "hold"), os.path.join(self.tmp, "siril.log")
        self.started = []

    def tearDown(self):
        for p, out in self.started:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            out.close()
        super().tearDown()

    def start(self, *args):
        out = open(os.path.join(self.tmp, "out%d" % len(self.started)), "w+")
        p = subprocess.Popen(["bash", base.STACK] + list(args), env=self.env, stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        self.started.append((p, out))
        return p, out.name

    def until(self, cond, what):
        end = time.time() + 30
        while time.time() < end:
            if cond():
                return
            time.sleep(0.05)
        self.fail("timed out: " + what)

    def first(self, *args):
        """A run held up in Siril."""
        open(self.hold, "w").close()
        p, out = self.start(*args)
        self.until(lambda: os.path.exists(self.log), "the first run to reach Siril: " + base.read(out))
        return p, out

    M31 = ("M31", "--nights", "*_S50_mosaic_IRCUT")

    def test_second_run_waits_then_reuses_the_first_ones_work(self):
        a, _ = self.first(*self.M31)
        b, out = self.start(*self.M31)
        self.until(lambda: "Waiting for it" in base.read(out), "the second run to wait")
        self.assertIn("Another astro-stack is running: M31_Andromeda-Galaxy, since", base.read(out))
        time.sleep(0.5)
        self.assertEqual(base.read(self.log).split(), ["start"])            # only the first one's Siril
        self.assertIsNone(b.poll())
        os.remove(self.hold)
        self.assertEqual(a.wait(60), 0)
        self.assertEqual(b.wait(60), 0, base.read(out))
        self.assertIn("It has finished; starting", base.read(out))
        self.assertIn("reuse stored master", base.read(out))                # planned after waiting
        steps = base.read(self.log).split()
        self.assertEqual(steps, ["start", "end"] * (len(steps) // 2))       # never two at once

    def test_changed_waits_too_and_its_own_runs_do_not(self):
        a, _ = self.first(*self.M31)
        b, out = self.start("--changed")
        self.until(lambda: "Waiting for it" in base.read(out), "--changed to wait")
        os.remove(self.hold)
        self.assertEqual(a.wait(60), 0)
        self.assertEqual(b.wait(60), 0, base.read(out))
        self.assertEqual(base.read(out).count("Waiting for it"), 1)
        self.assertEqual(self.queued(), [])

    def test_dry_run_does_not_wait(self):
        self.first(*self.M31)
        rc, out = self.run_cmd(["bash", base.STACK, *self.M31, "--dry-run"])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Waiting", out)

    def test_another_work_folder_does_not_get_around_it(self):
        self.first(*self.M31)
        _, out = self.start(*self.M31, "--work", os.path.join(self.tmp, "elsewhere"))
        self.until(lambda: "Waiting for it" in base.read(out), "the run with another --work to wait")

    def test_a_killed_run_leaves_nothing_locked(self):
        a, _ = self.first(*self.M31)
        os.killpg(a.pid, signal.SIGKILL)
        a.wait()
        os.remove(self.hold)
        rc, out = self.run_cmd(["bash", base.STACK, *self.M31])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Waiting", out)


# the inherited tests already run in test_stack_changed
for _name in [n for n in dir(base.StackChangedTest) if n.startswith("test_")]:
    setattr(StackLockTest, _name, None)


if __name__ == "__main__":
    unittest.main()
