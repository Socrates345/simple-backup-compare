import os
import unittest

from simple_backup_compare.scan import DEFAULT_EXCLUDES, Status, compare

from helpers import OLD, FolderTest


def p(rel: str) -> str:
    return rel.replace("/", os.sep)


class CompareTest(FolderTest):
    def statuses(self, **kw) -> dict:
        result = compare(self.src, self.bak, **kw)
        return {i.rel: i.status for i in result.items}

    def test_identical_folders(self):
        self.both("a.txt")
        self.both("d/b.txt")
        result = compare(self.src, self.bak)
        self.assertEqual(result.items, [])
        self.assertEqual(result.unchanged, 2)

    def test_new_files_and_folders(self):
        self.write(self.src, "new.txt")
        self.write(self.src, "nd/deep/c.txt")
        os.makedirs(os.path.join(self.src, "empty"))
        got = self.statuses()
        self.assertEqual(got[p("new.txt")], Status.NEW)
        self.assertEqual(got[p("nd")], Status.NEW)
        self.assertEqual(got[p("nd/deep/c.txt")], Status.NEW)
        self.assertEqual(got[p("empty")], Status.NEW)

    def test_size_differs_is_modified(self):
        self.write(self.src, "a.txt", "longer")
        self.write(self.bak, "a.txt", "x")
        self.assertEqual(self.statuses(), {"a.txt": Status.MODIFIED})

    def test_newer_in_source_is_modified(self):
        self.write(self.src, "a.txt", "x", OLD + 60)
        self.write(self.bak, "a.txt", "y", OLD)
        result = compare(self.src, self.bak)
        self.assertEqual(result.items[0].status, Status.MODIFIED)
        self.assertEqual(result.items[0].reason, "newer in source")

    def test_two_second_tolerance(self):
        self.write(self.src, "a.txt", "x", OLD + 2)
        self.write(self.bak, "a.txt", "x", OLD)
        self.write(self.src, "b.txt", "x", OLD)
        self.write(self.bak, "b.txt", "x", OLD + 2)
        self.assertEqual(self.statuses(), {})
        self.write(self.src, "a.txt", "x", OLD + 3)
        self.assertEqual(self.statuses(), {"a.txt": Status.MODIFIED})

    def test_backup_newer_is_conflict(self):
        self.write(self.src, "a.txt", "x", OLD)
        self.write(self.bak, "a.txt", "y", OLD + 60)
        self.write(self.src, "b.txt", "short", OLD)
        self.write(self.bak, "b.txt", "much longer", OLD + 60)
        got = compare(self.src, self.bak).items
        self.assertEqual([i.status for i in got], [Status.CONFLICT, Status.CONFLICT])
        self.assertTrue(all(i.stageable for i in got))

    def test_only_in_backup(self):
        self.write(self.bak, "gone.txt")
        self.write(self.bak, "olddir/e.txt")
        got = self.statuses()
        self.assertEqual(got["gone.txt"], Status.ONLY_IN_BACKUP)
        self.assertEqual(got["olddir"], Status.ONLY_IN_BACKUP)
        self.assertEqual(got[p("olddir/e.txt")], Status.ONLY_IN_BACKUP)
        self.assertFalse(any(i.stageable for i in compare(self.src, self.bak).items))

    def test_hash_finds_same_size_same_date_change(self):
        self.write(self.src, "a.txt", "aaaa")
        self.write(self.bak, "a.txt", "bbbb")
        self.assertEqual(self.statuses(), {})
        self.assertEqual(self.statuses(use_hash=True), {"a.txt": Status.MODIFIED})

    def test_hash_clears_date_only_change(self):
        self.write(self.src, "a.txt", "same", OLD + 60)
        self.write(self.bak, "a.txt", "same", OLD)
        self.write(self.src, "b.txt", "same", OLD)
        self.write(self.bak, "b.txt", "same", OLD + 60)
        self.assertEqual(len(self.statuses()), 2)
        result = compare(self.src, self.bak, use_hash=True)
        self.assertEqual(result.items, [])
        self.assertEqual(result.unchanged, 2)

    def test_hash_backup_newer_and_different_is_conflict(self):
        self.write(self.src, "a.txt", "aaaa", OLD)
        self.write(self.bak, "a.txt", "bbbb", OLD + 60)
        self.assertEqual(self.statuses(use_hash=True), {"a.txt": Status.CONFLICT})

    def test_default_excludes(self):
        for name in ("Thumbs.db", "desktop.ini", "~$report.docx", "$RECYCLE.BIN/x", "System Volume Information/y"):
            self.write(self.src, name)
        result = compare(self.src, self.bak)
        self.assertEqual(result.items, [])
        self.assertEqual(result.excluded, 5)
        self.assertIn("~$*", DEFAULT_EXCLUDES)

    def test_custom_excludes_name_and_path(self):
        self.write(self.src, "proj/node_modules/pkg/i.js")
        self.write(self.bak, "proj/node_modules/old.js")
        self.write(self.src, "proj/build/out.bin")
        self.write(self.src, "other/build/keep.bin")
        self.write(self.src, "notes.tmp")
        got = self.statuses(excludes=["node_modules", "proj/build/", "*.tmp"])
        self.assertEqual(set(got), {"other", p("other/build"), p("other/build/keep.bin")})

    def test_type_clash(self):
        self.write(self.src, "thing/inside.txt")
        self.write(self.bak, "thing", "a file")
        self.write(self.bak, "x/y.txt")
        self.write(self.src, "x", "now a file")
        items = compare(self.src, self.bak).items
        self.assertEqual([(i.rel, i.status, i.type_clash) for i in items],
                         [("thing", Status.CONFLICT, True), ("x", Status.CONFLICT, True)])
        self.assertFalse(any(i.stageable for i in items))

    def test_backup_spelling_kept(self):
        self.write(self.src, "a.txt", "new content")
        self.write(self.bak, "a.txt", "old")
        item = compare(self.src, self.bak).items[0]
        self.assertEqual(item.stage_rel, "a.txt")

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_links_skipped_on_both_sides(self):
        self.write(self.src, "real/f.txt")
        os.symlink(os.path.join(self.src, "real"), os.path.join(self.src, "link"))
        self.write(self.bak, "link/f.txt")  # a real folder in the backup with the same name
        result = compare(self.src, self.bak)
        self.assertEqual({i.rel for i in result.items}, {"real", p("real/f.txt")})
        self.assertEqual(len(result.skipped), 1)

    def test_progress_called(self):
        self.write(self.src, "a.txt")
        calls = []
        compare(self.src, self.bak, progress=lambda side, n: calls.append((side, n)))
        self.assertEqual(calls, [("source", 1), ("backup", 0)])

    def test_missing_root_raises(self):
        with self.assertRaises(OSError):
            compare(os.path.join(self.root, "nope"), self.bak)


if __name__ == "__main__":
    unittest.main()
