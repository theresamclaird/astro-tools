"""Tests for tools/clean.py with a synthetic archive, manifest, backup logs and incoming/ folder.

    python3 -m unittest discover tests
"""
import datetime
import hashlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import clean  # noqa: E402


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def log_time(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%a %b %d %I:%M:%S %p PST %Y")


class CleanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.arc = os.path.join(self.tmp, "Astro")
        raw = "Targets/NGC281/raw/2026-11-28_S30-TX_LP/"
        self.files = {                                   # archived files
            "Light_NGC 281_30.0s_LP_20261128-220000.fit": b"a" * 100,
            "Light_NGC 281_30.0s_LP_20261128-220030.fit": b"b" * 100,
        }
        lines = []
        for n, data in self.files.items():
            write(os.path.join(self.arc, raw, n), data)
            lines.append("%s  %s%s\n" % (hashlib.sha256(data).hexdigest(), raw, n))
        write(os.path.join(self.arc, "MANIFEST.sha256"), "".join(lines).encode())
        self.inc = os.path.join(self.arc, "incoming", "hermes", "bb849c07", "MyWorks", "NGC 281_sub")
        a, b = list(self.files)
        write(os.path.join(self.inc, a), self.files[a])                              # same file: delete
        write(os.path.join(self.inc, a.replace(".fit", "_1.fit")), self.files[a])     # copy of it: delete
        write(os.path.join(self.inc, b), b"different contents!")                      # same name, other bytes
        write(os.path.join(self.inc, "Light_NGC 281_30.0s_LP_20261128-230000.fit"), b"new")   # not archived
        write(os.path.join(self.arc, "incoming", "export", "only.fit"), self.files[a].replace(b"a", b"a"))
        os.rename(os.path.join(self.arc, "incoming", "export", "only.fit"),
                  os.path.join(self.arc, "incoming", "export", a))                    # a folder that empties
        write(os.path.join(self.arc, "incoming", "export", ".DS_Store"), b"x")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def backup(self, start, dest="nas:/x", complete=True):
        text = "=== %s backup %s -> %s (verifying new files only)\n" % (log_time(start), self.arc, dest)
        if complete:
            text += "Verified: all 1 file(s) copied in this run match the archive.\n=== %s BACKUP COMPLETE\n" % \
                log_time(start + 30)
        write(os.path.join(self.arc, "_tools", "logs", "backup-%d.log" % start), text.encode())

    def run_clean(self, *args, src=None):
        out = io.StringIO()
        with redirect_stdout(out):
            code = clean.main([src or os.path.join(self.arc, "incoming"), "--archive", self.arc, "--nas", "nas:/x"]
                              + list(args))
        return code, out.getvalue()

    def left(self):
        out = set()
        for root, _, fs in os.walk(os.path.join(self.arc, "incoming")):
            for f in fs:
                out.add(os.path.relpath(os.path.join(root, f), os.path.join(self.arc, "incoming")))
        return out

    def test_deletes_only_archived_and_backed_up(self):
        self.backup(time.time() + 60)                     # a backup that started after the files were archived
        before = self.left()
        code, out = self.run_clean("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("Would delete 3 file(s)", out)
        self.assertEqual(self.left(), before)             # dry run: nothing deleted
        code, out = self.run_clean("--yes")
        self.assertEqual(code, 0, out)
        self.assertIn("Deleted 3 file(s)", out)
        self.assertIn("Keeping 1: same name in the archive but different contents", out)
        self.assertIn("Keeping 1: not in the archive", out)
        self.assertEqual(self.left(), {
            "hermes/bb849c07/MyWorks/NGC 281_sub/Light_NGC 281_30.0s_LP_20261128-220030.fit",
            "hermes/bb849c07/MyWorks/NGC 281_sub/Light_NGC 281_30.0s_LP_20261128-230000.fit"})
        self.assertFalse(os.path.exists(os.path.join(self.arc, "incoming", "export")))   # emptied folder removed
        self.assertTrue(os.path.isdir(os.path.join(self.arc, "incoming")))                # the source stays
        for n in self.files:                                                             # the archive is untouched
            self.assertTrue(os.path.isfile(os.path.join(self.arc, "Targets/NGC281/raw/2026-11-28_S30-TX_LP", n)))

    def test_app_video_is_recognized_by_contents(self):
        """astro-ingest renames the app's videos, so the name can't match."""
        name = "6061CB1C-7312-4497-A3A0-C4FBE8B43D1B.mp4"
        rel = "Targets/Moon/raw/2026-12-23_S30-TX/2026-12-23-Lunar-6061CB1C.mp4"
        write(os.path.join(self.arc, rel), b"moon")
        with open(os.path.join(self.arc, "MANIFEST.sha256"), "a") as fh:
            fh.write("%s  %s\n" % (hashlib.sha256(b"moon").hexdigest(), rel))
        lunar = os.path.join(self.arc, "incoming", "hermes", "bb849c07", "MyWorks", "Lunar_video")
        write(os.path.join(lunar, name), b"moon")
        write(os.path.join(lunar, "0" + name[1:]), b"another")
        self.backup(time.time() + 60)
        code, out = self.run_clean("--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(os.listdir(lunar), ["0" + name[1:]])

    def test_not_yet_backed_up_is_kept(self):
        self.backup(time.time() - 3600)                   # the last backup ran before the files were archived
        code, out = self.run_clean("--yes")
        self.assertEqual(code, 0)
        self.assertIn("archived but not yet backed up (run astro-backup)", out)
        self.assertNotIn("Deleted", out)
        self.assertEqual(len(self.left()), 6)

    def test_only_complete_verified_backups_to_the_nas_count(self):
        self.backup(time.time() + 60, complete=False)     # unfinished
        self.backup(time.time() + 120, dest="/media/usb")  # another destination
        code, out = self.run_clean("--yes")
        self.assertIn("nothing can be deleted", out)
        self.assertEqual(len(self.left()), 6)

    def test_question_and_cancel(self):
        self.backup(time.time() + 60)
        with mock.patch("builtins.input", side_effect=EOFError):
            code, out = self.run_clean()
        self.assertEqual(code, 2)
        self.assertIn("nothing deleted", out)
        self.assertEqual(len(self.left()), 6)
        with mock.patch("builtins.input", return_value="y"):
            code, out = self.run_clean()
        self.assertEqual(code, 0)
        self.assertIn("Deleted 3", out)

    def test_refuses_the_archive_itself(self):
        self.backup(time.time() + 60)
        for src in (self.arc, os.path.join(self.arc, "Targets"), os.path.join(self.arc, "Targets", "NGC281")):
            code, out = self.run_clean("--yes", src=src)
            self.assertEqual(code, 1, src)
            self.assertIn("Refusing", out)
        for n in self.files:
            self.assertTrue(os.path.isfile(os.path.join(self.arc, "Targets/NGC281/raw/2026-11-28_S30-TX_LP", n)))

    def test_other_folder_and_missing_folder(self):
        self.backup(time.time() + 60)
        other = os.path.join(self.tmp, "Seestar", "MyWorks")        # e.g. a telescope plugged in by USB
        write(os.path.join(other, "NGC 281_sub", list(self.files)[0]), list(self.files.values())[0])
        code, out = self.run_clean("--yes", src=other)
        self.assertEqual(code, 0, out)
        self.assertIn("Deleted 1 file(s)", out)
        self.assertTrue(os.path.isdir(os.path.join(other, "NGC 281_sub")))   # folders outside incoming/ stay
        os.makedirs(os.path.join(self.tmp, "empty"))
        code, out = self.run_clean("--yes", src=os.path.join(self.tmp, "empty"))
        self.assertEqual(code, 0, out)
        self.assertIn("Nothing there", out)
        code, out = self.run_clean("--yes", src=os.path.join(self.tmp, "nope"))
        self.assertEqual(code, 0)
        self.assertIn("not a folder", out)


if __name__ == "__main__":
    unittest.main()
