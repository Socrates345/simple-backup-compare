import csv
import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

from simple_backup_compare.cli import TREE_LIMIT, main
from simple_backup_compare.export import AFTER_LEVELS, REVIEW_NAME, write_review_csv
from simple_backup_compare.review import TOP_LEVEL_FILES, folder_summary
from simple_backup_compare.scan import compare
from simple_backup_compare.stage import FILES_DIR, REPORT_NAME, UsageError, check_paths

from helpers import OLD, FolderTest


def p(rel: str) -> str:
    return rel.replace("/", os.sep)


class CsvTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.write(self.src, "Photos/2026/June/img1.jpg", "aaa", OLD + 100)
        self.write(self.src, "newdir/a.txt", "aaa", OLD + 100)
        os.makedirs(os.path.join(self.src, "Docs", "emptynew"))
        os.makedirs(os.path.join(self.bak, "Docs"))
        self.write(self.src, "mod.txt", "longer", OLD + 100)
        self.write(self.bak, "mod.txt", "old", OLD)
        self.write(self.src, "conf.txt", "a", OLD)
        self.write(self.bak, "conf.txt", "b", OLD + 100)
        self.write(self.bak, "gone/old.txt")
        self.write(self.src, "=HYPERLINK(1).txt")
        self.write(self.src, "-notes.txt")
        self.path = os.path.join(self.root, REVIEW_NAME)

    def rows(self):
        with open(self.path, "rb") as fh:
            raw = fh.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM for Excel")
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter=";")
        rows = list(reader)
        self.assertEqual({len(r) for r in rows}, {len(rows[0])}, "every row has every column")
        return rows

    def by_name(self, rows):
        return {r[4]: r for r in rows[1:]}  # Status, Level 1-3, Name

    def test_header_and_levels(self):
        write_review_csv(self.path, compare(self.src, self.bak))
        rows = self.rows()
        self.assertEqual(rows[0], ["Status", "Level 1", "Level 2", "Level 3", *AFTER_LEVELS])
        img = self.by_name(rows)["img1.jpg"]
        self.assertEqual(img[:5], ["NEW", "Photos", "2026", "June", "img1.jpg"])
        self.assertEqual(self.by_name(rows)["mod.txt"][:5], ["MOD", "", "", "", "mod.txt"])

    def test_content(self):
        write_review_csv(self.path, compare(self.src, self.bak))
        rows = self.by_name(self.rows())
        mod = rows["mod.txt"]
        self.assertEqual(mod[5], "6 B")
        self.assertTrue(mod[6] > mod[7], "source date after backup date")
        self.assertEqual((mod[8], mod[9]), ("size differs", "yes"))
        self.assertEqual((rows["conf.txt"][0], rows["conf.txt"][9]), ("CONFLICT", "no"))
        gone = rows["old.txt"]
        self.assertEqual((gone[0], gone[1], gone[6]), ("ONLY IN BACKUP", "gone", ""))
        self.assertEqual(rows["a.txt"][9], "yes")

    def test_only_files_and_empty_folders(self):
        write_review_csv(self.path, compare(self.src, self.bak))
        names = [r[4] for r in self.rows()[1:]]
        self.assertIn("emptynew" + os.sep, names)
        for folder in ("newdir", "Photos", "2026", "June", "gone"):
            self.assertNotIn(folder + os.sep, names)
        empty = self.by_name(self.rows())["emptynew" + os.sep]
        self.assertEqual((empty[1], empty[5], empty[9]), ("Docs", "", "yes"))

    def test_type_clash_folder_has_a_row(self):
        self.write(self.src, "thing/inside.txt")
        self.write(self.bak, "thing", "a file")
        write_review_csv(self.path, compare(self.src, self.bak))
        clash = self.by_name(self.rows())["thing" + os.sep]
        self.assertEqual((clash[0], clash[9]), ("CONFLICT", "no"))

    def test_top_level_only_has_no_level_columns(self):
        result = compare(self.src, self.bak)
        result.items = [i for i in result.items if os.sep not in i.rel]
        write_review_csv(self.path, result)
        self.assertEqual(self.rows()[0], ["Status", *AFTER_LEVELS])

    def test_include_conflicts_marks_them(self):
        write_review_csv(self.path, compare(self.src, self.bak), include_conflicts=True)
        self.assertEqual(self.by_name(self.rows())["conf.txt"][9], "yes")

    def test_formula_like_names_stay_text(self):
        write_review_csv(self.path, compare(self.src, self.bak))
        names = [r[4] for r in self.rows()[1:]]
        self.assertIn("'=HYPERLINK(1).txt", names)
        self.assertIn("'-notes.txt", names)

    def test_skipped_and_errors_listed(self):
        result = compare(self.src, self.bak)
        result.skipped.append(("/x/link", "link or junction, not followed"))
        result.errors.append(("/x/locked", "can't list folder: Permission denied"))
        write_review_csv(self.path, result)
        rows = self.rows()
        self.assertEqual([r[0] for r in rows[-2:]], ["SKIPPED", "SCAN ERROR"])
        self.assertEqual(rows[-1][1:5], ["", "", "", "/x/locked"])


class SummaryTest(FolderTest):
    def test_folder_summary(self):
        for n in range(3):
            self.write(self.src, f"Photos/2026/img{n}.jpg", "12345")
        self.write(self.bak, "Old/x.txt", "1")
        self.write(self.src, "top.txt", "1")
        lines = folder_summary(compare(self.src, self.bak).items)
        self.assertTrue(lines[0].startswith("Folder"))
        photos = next(line for line in lines if line.startswith("Photos" + os.sep))
        self.assertIn("3 (15 B)", photos)
        self.assertTrue(lines[-1].startswith(TOP_LEVEL_FILES))
        self.assertTrue(any(line.startswith("Old" + os.sep) for line in lines))

    def test_folder_summary_limit(self):
        for n in range(5):
            self.write(self.src, f"d{n}/f.txt")
        lines = folder_summary(compare(self.src, self.bak).items, limit=2)
        self.assertEqual(lines[-1], "... and 3 more folders")


class CliCsvTest(FolderTest):
    def run_cli(self, *args, answers=()):
        replies = iter(answers)

        def ask(prompt):
            try:
                return next(replies)
            except StopIteration:
                raise EOFError from None

        out = os.path.join(self.root, "stage")
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            code = main([self.src, self.bak, "--out", out, *args], ask=ask)
        return code, stdout.getvalue(), out

    def test_many_differences_show_summary_and_csv(self):
        for n in range(TREE_LIMIT + 5):
            self.write(self.src, f"existing/f{n:03}.txt")
        os.makedirs(os.path.join(self.bak, "existing"))
        code, text, out = self.run_cli(answers=["y"])
        self.assertEqual(code, 0)
        self.assertIn("Too many differences", text)
        self.assertNotIn("f001.txt", text)
        self.assertIn(os.path.join(out, REVIEW_NAME), text)
        self.assertEqual(sorted(os.listdir(out)), sorted([FILES_DIR, REPORT_NAME, REVIEW_NAME]))
        self.assertEqual(len(os.listdir(os.path.join(out, FILES_DIR, "existing"))), TREE_LIMIT + 5)

    def test_few_differences_show_tree(self):
        self.write(self.src, "a.txt")
        code, text, out = self.run_cli(answers=["n"])
        self.assertIn("a.txt", text)
        self.assertNotIn("Too many", text)
        self.assertIn(f"only holds {REVIEW_NAME}", text)

    def test_no_differences_no_folder(self):
        self.write(self.src, "same.txt")
        self.write(self.bak, "same.txt")
        code, text, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("No differences", text)
        self.assertFalse(os.path.exists(out))


class AllowTest(FolderTest):
    def test_allow_review_file_only(self):
        out = os.path.join(self.root, "stage")
        self.write(out, REVIEW_NAME)
        check_paths(self.src, self.bak, out, allow=(REVIEW_NAME,))
        with self.assertRaises(UsageError):
            check_paths(self.src, self.bak, out)
        self.write(out, "other.txt")
        with self.assertRaises(UsageError):
            check_paths(self.src, self.bak, out, allow=(REVIEW_NAME,))


if __name__ == "__main__":
    unittest.main()
