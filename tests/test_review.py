import os
import unittest

from simple_backup_compare.review import (
    collapse,
    default_selection,
    describe,
    edit_selection,
    human_size,
    read_review_list,
    render_tree,
    selectable,
    write_review_list,
)
from simple_backup_compare.scan import Status, compare

from helpers import OLD, TMP_ROOT, FolderTest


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
        self.assertIn("conf.txt", self.rels(default_selection(self.items, include_conflicts=True)))
        self.assertEqual(describe(default), "4 files (20 B) and 1 empty folder")

    def test_collapse_whole_new_and_old_folders(self):
        rows = {r.item.rel: r for r in collapse(self.items)}
        self.assertEqual((rows["newdir"].files, rows["newdir"].size), (2, 6))
        self.assertEqual(rows["old"].files, 1)
        self.assertNotIn(p("newdir/d.txt"), rows)
        self.assertIn(p("docs/sub"), rows)  # new folder inside an existing one

    def test_render_tree(self):
        lines = render_tree(self.items)
        text = "\n".join(lines)
        self.assertIn("! CONFLICT", text)
        self.assertIn("newdir" + os.sep + "  (2 files, 6 B)", text)
        self.assertIn("emptynew" + os.sep + "  (empty folder)", text)
        self.assertIn("- ONLY IN BACKUP", text)
        self.assertNotIn("\033[", text)
        self.assertIn("\033[", "\n".join(render_tree(self.items, color=True)))
        # docs/ appears once as a header line, sub/ is the NEW row under it
        self.assertEqual(sum(1 for line in lines if line.strip() == "docs" + os.sep), 1)

    def test_review_list_roundtrip(self):
        path = os.path.join(self.root, "list.txt")
        default = default_selection(self.items)
        write_review_list(path, self.items, default)
        picked, unknown = read_review_list(path, self.items)
        self.assertEqual(self.rels(picked), self.rels(default))
        self.assertEqual(unknown, [])

    def test_review_list_edits(self):
        path = os.path.join(self.root, "list.txt")
        write_review_list(path, self.items, default_selection(self.items))
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        edited = []
        for line in lines:
            if line.endswith("mod.txt"):
                continue  # leave it out
            if line.startswith("# CONFLICT"):
                line = line[2:]  # stage the conflict anyway
            edited.append(line)
        edited.append("NEW\tnot/in/the/scan.txt")
        edited.append("garbage line")
        with open(path, "w", encoding="utf-8-sig") as fh:  # Notepad may add a BOM
            fh.write("\r\n".join(edited) + "\r\n")
        picked, unknown = read_review_list(path, self.items)
        self.assertNotIn("mod.txt", self.rels(picked))
        self.assertIn("conf.txt", self.rels(picked))
        self.assertIn("emptynew", self.rels(picked))
        self.assertEqual(unknown, ["NEW\tnot/in/the/scan.txt", "garbage line"])

    def test_edit_selection_deletes_its_file(self):
        seen = []

        def opener(path, ask):
            seen.append(path)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("MOD\tmod.txt\n")

        picked, unknown = edit_selection(
            self.items, default_selection(self.items), temp_dir=TMP_ROOT, opener=opener
        )
        self.assertEqual(self.rels(picked), ["mod.txt"])
        self.assertFalse(os.path.exists(seen[0]))

    def test_human_size(self):
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1536), "1.5 KB")
        self.assertEqual(human_size(3 * 1024**3), "3.0 GB")


class StatusesTest(unittest.TestCase):
    def test_labels_cover_all(self):
        from simple_backup_compare.review import LABELS

        self.assertEqual(set(LABELS), set(Status))


if __name__ == "__main__":
    unittest.main()
