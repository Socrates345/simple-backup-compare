import os
import shutil
import unittest
from datetime import datetime

from simple_backup_compare.clones import detect_clones
from simple_backup_compare.review import default_selection
from simple_backup_compare.scan import Item, Status, compare
from simple_backup_compare.stage import (
    FILES_DIR,
    REPORT_NAME,
    UsageError,
    check_paths,
    check_space,
    default_out,
    stage,
    write_report,
)

from helpers import OLD, FolderTest


class PathsTest(FolderTest):
    def out(self, name="stage"):
        return os.path.join(self.root, name)

    def test_ok(self):
        check_paths(self.src, self.bak, self.out())

    def test_missing_folder(self):
        with self.assertRaisesRegex(UsageError, "Source folder not found"):
            check_paths(os.path.join(self.root, "nope"), self.bak, self.out())

    def test_same_folder(self):
        with self.assertRaisesRegex(UsageError, "same folder"):
            check_paths(self.src, self.src + os.sep, self.out())

    def test_nested(self):
        inner = os.path.join(self.bak, "inner")
        os.makedirs(inner)
        with self.assertRaisesRegex(UsageError, "inside the other"):
            check_paths(inner, self.bak, self.out())
        with self.assertRaisesRegex(UsageError, "inside the other"):
            check_paths(self.bak, inner, self.out())

    def test_out_inside_source_or_backup(self):
        for side in (self.src, self.bak):
            with self.assertRaisesRegex(UsageError, "can't be inside"):
                check_paths(self.src, self.bak, os.path.join(side, "stage"))

    def test_out_containing_a_folder(self):
        with self.assertRaisesRegex(UsageError, "inside the staging folder"):
            check_paths(self.src, self.bak, self.root)

    def test_out_not_empty(self):
        self.write(self.out(), "x.txt")
        with self.assertRaisesRegex(UsageError, "not empty"):
            check_paths(self.src, self.bak, self.out())
        os.makedirs(self.out("empty"))
        check_paths(self.src, self.bak, self.out("empty"))

    def test_default_out(self):
        now = datetime(2026, 12, 7, 9, 5)
        first = default_out(self.src, now)
        self.assertEqual(first, os.path.join(self.root, "src_staging_2026-12-07_0905"))
        os.makedirs(first)
        self.assertEqual(default_out(self.src, now), first + "_2")

    def test_default_out_refuses_root(self):
        root = os.path.abspath(os.sep)
        with self.assertRaisesRegex(UsageError, "drive or share root"):
            default_out(root)

    def test_check_space(self):
        huge = Item(Status.NEW, "big.bin", False, size=1 << 60)
        with self.assertRaisesRegex(UsageError, "Not enough free space"):
            check_space([huge], self.out("not/yet/there"))
        check_space([Item(Status.NEW, "small.txt", False, size=10)], self.out())


class StageTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.write(self.src, "a/new.txt", "new", OLD + 100)
        self.write(self.src, "mod.txt", "longer", OLD + 100)
        self.write(self.bak, "mod.txt", "old")
        os.makedirs(os.path.join(self.src, "empty"))
        self.out = os.path.join(self.root, "stage")

    def test_stage_and_report(self):
        result = compare(self.src, self.bak)
        selection = default_selection(result.items)
        outcome = stage(selection, self.src, self.out, use_hash=True)
        self.assertEqual(outcome.errors, [])
        files = os.path.join(self.out, FILES_DIR)
        self.assertEqual(sorted(os.listdir(files)), ["a", "empty", "mod.txt"])
        staged = os.path.join(files, "a", "new.txt")
        with open(staged, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "new")
        self.assertAlmostEqual(os.stat(staged).st_mtime, OLD + 100, delta=1)

        report = write_report(self.out, source=self.src, backup=self.bak, result=result,
                              selection=selection, outcome=outcome, use_hash=True)
        self.assertEqual(report, os.path.join(self.out, REPORT_NAME))
        with open(report, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("NEXT STEP", text)
        self.assertIn("SHA-256", text)
        self.assertIn("STAGED (3)", text)

    def test_report_lists_renames_and_copies(self):
        self.write(self.bak, "old name.txt", "same content")
        self.write(self.src, "new name.txt", "same content")
        self.write(self.bak, "extra copy.txt", "longer")  # same as the source's mod.txt
        self.write(self.bak, "deleted.txt", "gone")
        result = compare(self.src, self.bak)
        clones, _ = detect_clones(result, self.src, self.bak)
        renamed = {c.source_rel for c in clones}
        selection = [i for i in default_selection(result.items) if i.rel not in renamed]
        outcome = stage(selection, self.src, self.out)
        report = write_report(self.out, source=self.src, backup=self.bak, result=result,
                              selection=selection, outcome=outcome, use_hash=False, clones=clones)
        with open(report, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("RENAMED OR MOVED IN THE SOURCE", text)
        self.assertIn("old name.txt  ->  new name.txt", text)
        self.assertIn("new name.txt  (12 B, already in the backup as old name.txt)", text)
        self.assertIn("extra copy.txt  (same as mod.txt)", text)
        self.assertIn("NO COPY IN THE SOURCE", text)
        self.assertIn("  deleted.txt", text)

    def test_report_without_clone_check(self):
        self.write(self.bak, "deleted.txt", "gone")
        result = compare(self.src, self.bak)
        selection = default_selection(result.items)
        outcome = stage(selection, self.src, self.out)
        report = write_report(self.out, source=self.src, backup=self.bak, result=result,
                              selection=selection, outcome=outcome, use_hash=False)
        with open(report, encoding="utf-8") as fh:
            self.assertIn("renamed files not checked", fh.read())

    def test_merge_makes_backup_equal(self):
        """After copying files/ into the backup by hand, a new compare finds nothing to stage."""
        import shutil

        result = compare(self.src, self.bak)
        stage(default_selection(result.items), self.src, self.out)
        shutil.copytree(os.path.join(self.out, FILES_DIR), self.bak, dirs_exist_ok=True)
        again = compare(self.src, self.bak)
        self.assertEqual(again.items, [])

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_link_swapped_in_after_the_scan_is_not_followed(self):
        secret = self.write(self.root, "elsewhere/secret.txt", "private")
        result = compare(self.src, self.bak)
        os.remove(os.path.join(self.src, "mod.txt"))
        os.symlink(secret, os.path.join(self.src, "mod.txt"))
        shutil.rmtree(os.path.join(self.src, "a"))
        os.symlink(os.path.dirname(secret), os.path.join(self.src, "a"))  # a folder swapped too
        outcome = stage(default_selection(result.items), self.src, self.out)
        self.assertEqual(sorted(rel for rel, _ in outcome.errors), [os.path.join("a", "new.txt"), "mod.txt"])
        self.assertTrue(all("link" in msg for _, msg in outcome.errors))
        self.assertFalse(os.path.exists(os.path.join(self.out, FILES_DIR, "mod.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.out, FILES_DIR, "a", "new.txt")))

    def test_missing_source_file_is_an_error_not_a_crash(self):
        result = compare(self.src, self.bak)
        os.remove(os.path.join(self.src, "mod.txt"))
        outcome = stage(default_selection(result.items), self.src, self.out)
        self.assertEqual([rel for rel, _ in outcome.errors], ["mod.txt"])
        self.assertFalse(os.path.exists(os.path.join(self.out, FILES_DIR, "mod.txt")))
        self.assertEqual(len(outcome.staged), 2)


if __name__ == "__main__":
    unittest.main()
