import os
import unittest

from simple_backup_compare.review import (
    collapse,
    default_selection,
    describe,
    human_size,
    selectable,
)
from simple_backup_compare.scan import Status, compare

from helpers import OLD, FolderTest


def p(rel: str) -> str:
    return rel.replace("/", os.sep)


class ReviewTest(FolderTest):
    def setUp(self) -> None:
        super().setUp()
        self.write(self.src, "docs/sub/new.txt", "abc")
        self.write(self.src, "newdir/deep/c.txt", "12345")
        self.write(self.src, "newdir/d.txt", "1")
        os.makedirs(os.path.join(self.src, "emptynew"))
        self.write(self.src, "mod.txt", "longer text")
        self.write(self.bak, "mod.txt", "old")
        self.write(self.src, "conf.txt", "a", OLD)
        self.write(self.bak, "conf.txt", "b", OLD + 60)
        self.write(self.bak, "old/e.txt")
        os.makedirs(os.path.join(self.bak, "docs"))
        self.items = compare(self.src, self.bak).items

    def rels(self, items):
        return [i.rel for i in items]

    def test_selectable_and_default(self):
        self.assertEqual(
            self.rels(selectable(self.items)),
            ["conf.txt", p("docs/sub/new.txt"), "emptynew", "mod.txt", p("newdir/d.txt"), p("newdir/deep/c.txt")],
        )
        default = default_selection(self.items)
        self.assertNotIn("conf.txt", self.rels(default))
        self.assertEqual(describe(default), "4 files (20 B) and 1 empty folder")

    def test_collapse_whole_new_and_old_folders(self):
        rows = {r.item.rel: r for r in collapse(self.items)}
        self.assertEqual((rows["newdir"].files, rows["newdir"].size), (2, 6))
        self.assertEqual(rows["old"].files, 1)
        self.assertNotIn(p("newdir/d.txt"), rows)
        self.assertIn(p("docs/sub"), rows)  # new folder inside an existing one

    def test_small_changes_not_ticked_by_default(self):
        big = 2 * 1024 * 1024
        self.write(self.src, "song.mp3", "x" * (big + 11))
        self.write(self.bak, "song.mp3", "x" * big)
        items = compare(self.src, self.bak).items
        song = next(i for i in items if i.rel == "song.mp3")
        self.assertEqual(song.status, Status.SMALL)
        self.assertIn(song, selectable(items))
        self.assertNotIn(song, default_selection(items))

    def test_human_size(self):
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1536), "1.5 KB")
        self.assertEqual(human_size(3 * 1024**3), "3.0 GB")


if __name__ == "__main__":
    unittest.main()
