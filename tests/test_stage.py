import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime

from simple_backup_compare.cli import main
from simple_backup_compare.export import REVIEW_NAME
from simple_backup_compare.review import default_selection
from simple_backup_compare.scan import compare
from simple_backup_compare.stage import (
    FILES_DIR,
    REPORT_NAME,
    UsageError,
    check_paths,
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
        first = default_out(self.bak, now)
        self.assertEqual(first, os.path.join(self.root, "bak_staging_2026-12-07_0905"))
        os.makedirs(first)
        self.assertEqual(default_out(self.bak, now), first + "_2")

    def test_default_out_refuses_root(self):
        root = os.path.abspath(os.sep)
        with self.assertRaisesRegex(UsageError, "--out"):
            default_out(root)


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

    def test_merge_makes_backup_equal(self):
        """After copying files/ into the backup by hand, a new compare finds nothing to stage."""
        import shutil

        result = compare(self.src, self.bak)
        stage(default_selection(result.items), self.src, self.out)
        shutil.copytree(os.path.join(self.out, FILES_DIR), self.bak, dirs_exist_ok=True)
        again = compare(self.src, self.bak)
        self.assertEqual(again.items, [])

    def test_missing_source_file_is_an_error_not_a_crash(self):
        result = compare(self.src, self.bak)
        os.remove(os.path.join(self.src, "mod.txt"))
        outcome = stage(default_selection(result.items), self.src, self.out)
        self.assertEqual([rel for rel, _ in outcome.errors], ["mod.txt"])
        self.assertFalse(os.path.exists(os.path.join(self.out, FILES_DIR, "mod.txt")))
        self.assertEqual(len(outcome.staged), 2)


class CliTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.write(self.src, "new.txt", "new")
        self.write(self.src, "mod.txt", "longer", OLD + 100)
        self.write(self.bak, "mod.txt", "old")
        self.write(self.src, "conf.txt", "a", OLD)
        self.write(self.bak, "conf.txt", "b", OLD + 100)
        self.write(self.bak, "gone.txt")
        self.out = os.path.join(self.root, "stage")

    def run_cli(self, *args, answers=()):
        replies = iter(answers)

        def ask(prompt):
            try:
                return next(replies)
            except StopIteration:
                raise EOFError from None

        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([self.src, self.bak, "--out", self.out, *args], ask=ask)
        return code, stdout.getvalue(), stderr.getvalue()

    def assert_untouched(self, before_src, before_bak):
        self.assertEqual(self.snapshot(self.src), before_src)
        self.assertEqual(self.snapshot(self.bak), before_bak)

    def test_dry_run_writes_nothing(self):
        before = self.snapshot(self.src), self.snapshot(self.bak)
        code, out, _ = self.run_cli("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)
        self.assertFalse(os.path.exists(self.out))
        self.assert_untouched(*before)

    def test_answer_no(self):
        code, out, _ = self.run_cli(answers=["n"])
        self.assertEqual(code, 0)
        self.assertIn("Cancelled", out)
        self.assertEqual(os.listdir(self.out), [REVIEW_NAME])

    def test_no_input_means_no(self):
        code, out, _ = self.run_cli()
        self.assertIn("Cancelled", out)
        self.assertEqual(os.listdir(self.out), [REVIEW_NAME])

    def test_yes_stages_and_leaves_both_sides_alone(self):
        before = self.snapshot(self.src), self.snapshot(self.bak)
        code, out, _ = self.run_cli(answers=["y"])
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.out, FILES_DIR))), ["mod.txt", "new.txt"])
        self.assertTrue(os.path.isfile(os.path.join(self.out, REPORT_NAME)))
        self.assert_untouched(*before)

    def test_include_conflicts(self):
        code, _, _ = self.run_cli("--yes", "--include-conflicts")
        self.assertEqual(code, 0)
        self.assertIn("conf.txt", os.listdir(os.path.join(self.out, FILES_DIR)))

    def test_usage_error(self):
        os.makedirs(self.out)
        self.write(self.out, "x.txt")
        code, _, err = self.run_cli("--yes")
        self.assertEqual(code, 2)
        self.assertIn("not empty", err)

    def test_nothing_to_stage(self):
        for name in ("new.txt", "mod.txt", "conf.txt"):
            os.remove(os.path.join(self.src, name))
        code, out, _ = self.run_cli("--yes")
        self.assertEqual(code, 0)
        self.assertIn("Nothing to stage", out)
        self.assertEqual(os.listdir(self.out), [REVIEW_NAME])


if __name__ == "__main__":
    unittest.main()
