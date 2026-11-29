"""Tests for tools/fetch.py with a local source folder standing in for the Mac's app cache.

    python3 -m unittest discover tests
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import fetch  # noqa: E402


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        write(os.path.join(self.arc, "MANIFEST.sha256"), b"")
        # Already archived
        self.old = "Light_NGC 281_30.0s_LP_20261126-220000.fit"
        write(os.path.join(self.arc, "Targets", "NGC281", "raw", "2026-11-26_S30-TX_LP", self.old), b"a" * 100)
        # The app cache: bb849c07/MyWorks/<target>_sub/
        self.src = os.path.join(self.tmp, "Download")
        sub = os.path.join(self.src, "bb849c07", "MyWorks", "NGC 281_sub")
        write(os.path.join(sub, self.old), b"a" * 100)                                       # archived
        write(os.path.join(sub, self.old.replace(".fit", "_1.fit")), b"a" * 100)              # extra copy
        self.new = ["Light_NGC 281_30.0s_LP_20261128-2200%02d.fit" % i for i in range(5)]
        for i, n in enumerate(self.new):
            write(os.path.join(sub, n), bytes([65 + i]) * (200 + i))
        write(os.path.join(self.src, "bb849c07", "MyWorks", "NGC 281", "Stacked_5_NGC 281_30.0s_LP_20261129-050000.fit"),
              b"s" * 300)
        write(os.path.join(sub, "._" + self.new[0]), b"apple")                               # macOS metadata
        write(os.path.join(sub, "notes.txt"), b"not fits")
        self.dest = os.path.join(self.arc, "incoming", "Download")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_fetch(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = fetch.main([self.src, "--archive", self.arc] + list(args))
        return code, out.getvalue()

    def fetched(self):
        out = set()
        for root, _, files in os.walk(self.dest):
            for f in files:
                out.add(os.path.relpath(os.path.join(root, f), self.dest))
        return out

    def test_copies_only_what_is_new(self):
        code, out = self.run_fetch()
        self.assertEqual(code, 0, out)
        self.assertIn("1 already archived", out)
        self.assertIn("1 extra copies", out)
        want = {"bb849c07/MyWorks/NGC 281_sub/" + n for n in self.new}
        want.add("bb849c07/MyWorks/NGC 281/Stacked_5_NGC 281_30.0s_LP_20261129-050000.fit")
        self.assertEqual(self.fetched(), want)
        for n in self.new:      # contents intact
            with open(os.path.join(self.dest, "bb849c07/MyWorks/NGC 281_sub", n), "rb") as a, \
                    open(os.path.join(self.src, "bb849c07/MyWorks/NGC 281_sub", n), "rb") as b:
                self.assertEqual(a.read(), b.read())
        self.assertFalse(os.path.exists(os.path.join(self.dest, ".fetch-partial")))
        self.assertIn("Fetched and verified 6 file(s)", out)
        self.assertIn("night 2026-11-28", out)
        # Second run: everything is already waiting in incoming/
        code, out = self.run_fetch()
        self.assertEqual(code, 0)
        self.assertIn("Nothing new", out)
        self.assertIn("6 already fetched", out)
        # The source is untouched
        self.assertEqual(len(os.listdir(os.path.join(self.src, "bb849c07", "MyWorks", "NGC 281_sub"))), 9)

    def test_dry_run_copies_nothing(self):
        code, out = self.run_fetch("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Would copy 6 new file(s)", out)
        self.assertEqual(self.fetched(), set())

    def test_batches(self):
        with mock.patch.object(fetch, "BATCH_FILES", 2):
            code, out = self.run_fetch()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("files,"), 3)            # 6 files in batches of 2
        self.assertEqual(len(self.fetched()), 6)

    def test_bad_copy_is_retried_then_reported(self):
        real = fetch.sha256
        bad = self.new[2]
        calls = {"n": 0}

        def flaky(path):                                     # this file arrives corrupted every time
            if path.endswith(bad):
                calls["n"] += 1
                return "0" * 64
            return real(path)
        with mock.patch.object(fetch, "sha256", flaky), mock.patch.object(fetch.time, "sleep"):
            code, out = self.run_fetch()
        self.assertEqual(code, 1)
        self.assertEqual(calls["n"], fetch.TRIES)
        self.assertIn("checksum mismatch", out)
        self.assertIn("FAILED (1)", out)
        self.assertNotIn("bb849c07/MyWorks/NGC 281_sub/" + bad, self.fetched())   # never left in place
        self.assertEqual(len(self.fetched()), 5)
        # A later run picks up just that file
        code, out = self.run_fetch()
        self.assertEqual(code, 0)
        self.assertIn("Fetched and verified 1 file(s)", out)

    def test_copy_with_different_size_is_fetched(self):
        write(os.path.join(self.src, "bb849c07", "MyWorks", "NGC 281_sub", self.new[0].replace(".fit", "_1.fit")),
              b"different")
        code, out = self.run_fetch("--dry-run")
        self.assertIn("Would copy 7 new file(s)", out)

    def test_empty_source(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        out = io.StringIO()
        with redirect_stdout(out):
            code = fetch.main([empty, "--archive", self.arc])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Nothing new", out.getvalue())

    def test_missing_source(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = fetch.main([os.path.join(self.tmp, "nope"), "--archive", self.arc])
        self.assertEqual(code, 1)
        self.assertIn("Could not read", out.getvalue())

    def test_source_spec(self):
        s = fetch.Source("hermes:Library/Containers/x/Download")
        self.assertEqual((s.host, s.path, s.name), ("hermes", "Library/Containers/x/Download", "hermes"))
        s = fetch.Source("hermes.mclaird.net:~/Download")
        self.assertEqual((s.host, s.path, s.name), ("hermes.mclaird.net", "Download", "hermes"))
        s = fetch.Source(self.src)
        self.assertIsNone(s.host)
        self.assertEqual(s.name, "Download")


if __name__ == "__main__":
    unittest.main()
