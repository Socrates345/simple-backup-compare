import os
import unittest

from simple_backup_compare.clones import Kind, detect_clones
from simple_backup_compare.scan import compare

from helpers import FolderTest


def p(rel: str) -> str:
    return rel.replace("/", os.sep)


class ClonesTest(FolderTest):
    def detect(self):
        result = compare(self.src, self.bak)
        clones, errors = detect_clones(result, self.src, self.bak)
        return {c.backup_rel: c for c in clones}, errors

    def test_renamed(self):
        self.write(self.bak, "IMG_001.jpg", "photo bytes")
        self.write(self.src, "Holiday/beach.jpg", "photo bytes")
        clones, errors = self.detect()
        self.assertEqual(clones["IMG_001.jpg"].kind, Kind.RENAMED)
        self.assertEqual(clones["IMG_001.jpg"].source_rel, p("Holiday/beach.jpg"))
        self.assertEqual(errors, [])

    def test_same_size_other_content_is_no_match(self):
        self.write(self.bak, "a.txt", "aaaa")
        self.write(self.src, "b.txt", "bbbb")
        clones, _ = self.detect()
        self.assertEqual(clones["a.txt"].kind, Kind.NO_MATCH)
        self.assertIsNone(clones["a.txt"].source_rel)

    def test_no_same_size_file(self):
        self.write(self.bak, "a.txt", "aaaa")
        self.write(self.src, "b.txt", "bb")
        clones, _ = self.detect()
        self.assertEqual(clones["a.txt"].kind, Kind.NO_MATCH)

    def test_duplicate_of_a_file_both_sides_have(self):
        self.both("keep.txt", "same content")
        self.write(self.bak, "copy of keep.txt", "same content")
        clones, _ = self.detect()
        self.assertEqual(clones["copy of keep.txt"].kind, Kind.DUPLICATE)
        self.assertEqual(clones["copy of keep.txt"].source_rel, "keep.txt")

    def test_one_rename_per_new_file(self):
        self.write(self.bak, "old1.txt", "content")
        self.write(self.bak, "old2.txt", "content")
        self.write(self.src, "new.txt", "content")
        clones, _ = self.detect()
        kinds = sorted(c.kind.value for c in clones.values())
        self.assertEqual(kinds, ["DUPLICATE", "RENAMED"])
        self.assertEqual({c.source_rel for c in clones.values()}, {"new.txt"})

    def test_two_renames(self):
        self.write(self.bak, "old1.txt", "content")
        self.write(self.bak, "old2.txt", "content")
        self.write(self.src, "new1.txt", "content")
        self.write(self.src, "new2.txt", "content")
        clones, _ = self.detect()
        self.assertEqual({c.kind for c in clones.values()}, {Kind.RENAMED})
        self.assertEqual({c.source_rel for c in clones.values()}, {"new1.txt", "new2.txt"})

    def test_empty_files_not_matched(self):
        self.write(self.bak, "empty.txt", "")
        self.write(self.src, "other-empty.txt", "")
        clones, _ = self.detect()
        self.assertEqual(clones["empty.txt"].kind, Kind.NO_MATCH)
        self.assertEqual(clones["empty.txt"].note, "empty file, not compared")

    def test_only_same_size_files_are_read(self):
        from unittest import mock

        self.write(self.bak, "a.txt", "aaaa")
        self.write(self.src, "b.txt", "bbbbbbbb")
        self.write(self.src, "c.txt", "cccc")
        with mock.patch("simple_backup_compare.clones.file_hash", side_effect=lambda path: path[-5:]) as fh:
            self.detect()
        hashed = sorted(os.path.basename(call.args[0]) for call in fh.call_args_list)
        self.assertEqual(hashed, ["a.txt", "c.txt"])

    def test_folders_and_unchanged_ignored(self):
        self.both("same.txt")
        os.makedirs(os.path.join(self.bak, "old-empty"))
        clones, _ = self.detect()
        self.assertEqual(clones, {})


if __name__ == "__main__":
    unittest.main()
