import json
import os
import sys
from datetime import datetime
from unittest import mock

from simple_backup_compare import phone
from simple_backup_compare.review import default_selection
from simple_backup_compare.scan import Status, compare
from simple_backup_compare.stage import REPORT_NAME, UsageError, check_paths, default_out, stage, write_report
from simple_backup_compare.ui import clean_path

from helpers import OLD, FolderTest
from test_ui import ServerTest

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_phone.py")
PHONE = "This PC\\Téléphone\\Internal storage\\DCIM"


class PhoneSetup:
    """self.src is what is on the phone."""

    def setUp(self):
        super().setUp()
        self.spec_file = os.path.join(self.root, "spec.json")
        self.log = os.path.join(self.root, "log.txt")
        self.spec = {"names": PHONE.split("\\")[1:], "root": self.src, "log": self.log}
        self.set()
        self.processes = []
        real = phone._Shell

        def shell():
            self.processes.append(real())
            return self.processes[-1]

        for patch in (
            mock.patch.object(phone, "_command", lambda: [sys.executable, FAKE, self.spec_file]),
            mock.patch.object(phone, "_Shell", shell),
            mock.patch.object(phone, "SETTLE_TIMEOUT", 0.3),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        for shell in self.processes:
            self.assertIsNotNone(shell.process.poll(), "a PowerShell was left running")
            shell.process.stdout.close()
        super().tearDown()

    def set(self, **values):
        self.spec.update(values)
        with open(self.spec_file, "w", encoding="utf-8") as fh:
            json.dump(self.spec, fh)

    def commands(self, cmd):
        with open(self.log, encoding="utf-8") as fh:
            return [rel for c, rel in map(json.loads, fh) if c == cmd]


class ScanPhoneTest(PhoneSetup, FolderTest):
    def statuses(self, source=PHONE, backup=None, **options):
        self.result = compare(source, backup or self.bak, **options)
        return {i.rel.replace(os.sep, "/"): i.status for i in self.result.items}

    def test_phone_as_source(self):
        self.write(self.src, "a/é 日本.jpg", "new")
        self.write(self.src, "a/b/same.jpg", "1234", OLD)
        self.write(self.bak, "a/b/same.jpg", "abcd", OLD + 5000)  # same size: unchanged
        self.write(self.src, "grown.jpg", "12345", OLD + 60)
        self.write(self.bak, "grown.jpg", "123", OLD)
        self.write(self.src, "older.jpg", "12345", OLD)
        self.write(self.bak, "older.jpg", "123", OLD + 60)
        self.write(self.bak, "gone.jpg")
        before = self.snapshot(self.src)
        self.assertEqual(self.statuses(use_hash=True), {
            "a/é 日本.jpg": Status.NEW,
            "grown.jpg": Status.MODIFIED,
            "older.jpg": Status.CONFLICT,
            "gone.jpg": Status.ONLY_IN_BACKUP,
        })
        self.assertEqual(self.result.unchanged, 1)
        self.assertTrue(self.result.size_only)
        self.assertEqual(self.result.errors, [])
        self.assertEqual(self.snapshot(self.src), before)
        self.assertEqual(self.commands("copy"), [])

    def test_phone_as_backup(self):
        self.write(self.src, "old.jpg")
        self.write(self.src, "same.jpg", "12", OLD)
        self.write(self.bak, "same.jpg", "ab", OLD + 500)
        self.write(self.bak, "new.jpg")
        self.assertEqual(
            self.statuses(self.bak, PHONE), {"new.jpg": Status.NEW, "old.jpg": Status.ONLY_IN_BACKUP}
        )

    def test_no_date(self):
        self.both("same.jpg")
        self.write(self.src, "other.jpg", "12345", OLD + 60)
        self.write(self.bak, "other.jpg", "1", OLD)
        self.set(override={"same.jpg": {"modified": None}, "other.jpg": {"modified": -5}})
        self.assertEqual(self.statuses(), {"other.jpg": Status.CONFLICT})
        self.assertEqual(default_selection(self.result.items), [])

    def test_big_and_unknown_sizes(self):
        for name in ("big.mp4", "none.mp4", "max.mp4"):
            self.write(self.src, name)
        self.write(self.bak, "none.mp4", "other")
        big = 6 * 1024**3
        self.set(override={"big.mp4": {"size": big}, "none.mp4": {"size": None}, "max.mp4": {"size": 0xFFFFFFFF}})
        self.assertEqual(self.statuses(), {"big.mp4": Status.NEW})
        self.assertEqual(self.result.items[0].size, big)
        self.assertEqual(len(self.result.errors), 2)

    def test_unsafe_and_duplicate_names(self):
        self.write(self.src, "ok.jpg")
        self.write(self.bak, "twin.jpg")
        bad = ["..", "a:b.jpg", "..\\..\\evil.exe", "x/../../evil", "CON.txt", "dot.", "", "tab\t"]
        twins = ["twin.jpg", "twin.jpg"]
        self.set(extra=[{"name": n, "dir": False, "size": 1, "modified": 1000} for n in bad + twins])
        self.assertEqual(self.statuses(), {"ok.jpg": Status.NEW})
        self.assertEqual(len(self.result.skipped), len(bad) + len(twins))

    def test_excluded_folder_is_not_entered(self):
        self.write(self.src, "cache/x.jpg")
        self.write(self.src, "keep/y.jpg")
        self.statuses(excludes=["cache"])
        self.assertEqual(self.commands("list"), ["", "keep"])

    def test_really_empty_folder(self):
        self.write(self.src, "x.jpg")
        os.makedirs(os.path.join(self.src, "empty"))
        self.assertEqual(self.statuses(), {"empty": Status.NEW, "x.jpg": Status.NEW})

    def test_locked_or_empty_phone(self):
        with self.assertRaisesRegex(OSError, "Unlock"):
            self.statuses()  # nothing in the folder
        self.write(self.src, "x.jpg")
        self.set(locked=True)
        with self.assertRaisesRegex(phone.PhoneGone, "Unlock"):
            self.statuses()

    def test_connection_lost(self):
        self.write(self.src, "a/x.jpg")
        self.write(self.src, "b.jpg")
        for trouble in ({"lost": True}, {"looks_empty": ["a"]}, {"lost": True, "unreadable": ["a"]}):
            with self.subTest(trouble):
                self.set(**{"lost": False, "looks_empty": [], "unreadable": [], **trouble})
                with self.assertRaises(phone.PhoneError):
                    self.statuses()

    def test_unreadable_folder(self):
        self.write(self.src, "a/x.jpg")
        self.write(self.src, "b.jpg")
        self.write(self.bak, "a/x.jpg", "other size")
        self.set(unreadable=["a"])
        self.assertEqual(self.statuses(), {"b.jpg": Status.NEW})
        self.assertEqual(len(self.result.errors), 1)


class StagePhoneTest(PhoneSetup, FolderTest):
    def stage_all(self):
        self.result = compare(PHONE, self.bak)
        self.out = os.path.join(self.root, "stage")
        self.selection = default_selection(self.result.items)
        self.outcome = stage(self.selection, PHONE, self.out)
        self.assertFalse(os.path.exists(os.path.join(self.out, ".incoming")))
        return sorted(
            os.path.relpath(os.path.join(d, f), os.path.join(self.out, "files")).replace(os.sep, "/")
            for d, _, files in os.walk(os.path.join(self.out, "files")) for f in files
        )

    def test_copies_only_what_is_selected(self):
        self.write(self.src, "a/é.jpg", "photo", OLD)
        self.write(self.src, "empty.txt", "")
        self.both("same.jpg")
        before = self.snapshot(self.src)
        self.assertEqual(self.stage_all(), ["a/é.jpg", "empty.txt"])
        self.assertEqual((self.outcome.errors, self.outcome.warnings), ([], []))
        self.assertAlmostEqual(os.stat(os.path.join(self.out, "files", "a", "é.jpg")).st_mtime, OLD, delta=1)
        self.assertEqual(self.snapshot(self.src), before)
        self.assertEqual(sorted(self.commands("copy")), ["a/é.jpg", "empty.txt"])
        report = write_report(self.out, source=PHONE, backup=self.bak, result=self.result,
                              selection=self.selection, outcome=self.outcome, use_hash=False)
        with open(report, encoding="utf-8") as fh:
            self.assertIn("size only (phone)", fh.read())

    def test_failed_copies_do_not_stop_the_others(self):
        for name in ("1.jpg", "2.jpg", "3.jpg", "4.jpg"):
            self.write(self.src, name, "photo")
        self.set(copy={"1.jpg": "short", "2.jpg": "crash", "3.jpg": "hang"})
        with mock.patch.object(phone, "COPY_TIMEOUT", 0.5), mock.patch.object(phone, "LIST_TIMEOUT", 5):
            self.assertEqual(self.stage_all(), ["4.jpg"])
        self.assertEqual([rel for rel, _ in self.outcome.errors], ["1.jpg", "2.jpg", "3.jpg"])

    def test_phone_lost_while_copying(self):
        for name in ("1.jpg", "2.jpg", "3.jpg"):
            self.write(self.src, name, "photo")
        result = compare(PHONE, self.bak)
        out = os.path.join(self.root, "stage")
        outcome = stage(default_selection(result.items), PHONE, out,
                        progress=lambda n, _: self.set(locked=True, copy={"2.jpg": "crash"}))
        self.assertEqual([i.rel for i in outcome.staged], ["1.jpg"])
        self.assertEqual([rel for rel, _ in outcome.errors], ["2.jpg", "3.jpg"])
        self.assertIn("connection to the phone was lost", outcome.errors[1][1])

    def test_changed_since_the_scan(self):
        self.write(self.src, "a.jpg", "photo")
        result = compare(PHONE, self.bak)
        self.write(self.src, "a.jpg", "longer photo")
        outcome = stage(result.items, PHONE, os.path.join(self.root, "stage"))
        self.assertEqual(len(outcome.staged), 1)
        self.assertEqual(len(outcome.warnings), 1)

    def test_disk_full(self):
        self.write(self.src, "1.jpg", "photo")
        self.write(self.src, "2.jpg", "photo")
        self.set(copy={"1.jpg": "short"})
        with mock.patch("simple_backup_compare.stage.shutil.disk_usage") as usage:
            usage.return_value.free = 0
            self.assertEqual(self.stage_all(), [])
        self.assertIn("drive is full", self.outcome.errors[1][1])


class PathTest(FolderTest):
    def test_paths(self):
        self.assertTrue(phone.is_phone(PHONE))
        for other in ("This PC", "This PC\\", "C:\\This PC\\x", self.src, ""):
            self.assertFalse(phone.is_phone(other), other)
        self.assertEqual(clean_path(' "this pc\\Phone\\DCIM\\" '), "This PC\\Phone\\DCIM")

    def test_default_out_is_in_the_user_folder(self):
        with mock.patch("simple_backup_compare.stage.os.path.expanduser", return_value=self.root):
            out = default_out("This PC\\My: phone", datetime(2026, 1, 2, 3, 4))
        self.assertEqual(out, os.path.join(self.root, "My_ phone_staging_2026-01-02_0304"))

    def test_check_paths(self):
        out = os.path.join(self.root, "stage")
        check_paths(PHONE, self.bak, out)
        check_paths(self.src, PHONE, out)
        for args in (
            (PHONE, PHONE + "\\Camera", out),
            (self.src, self.bak, PHONE),
            (PHONE, self.bak, os.path.join(self.bak, "stage")),
            (PHONE, self.bak, self.root),
            (PHONE, os.path.join(self.root, "nope"), out),
        ):
            with self.assertRaises(UsageError):
                check_paths(*args)


class PhoneApiTest(PhoneSetup, ServerTest):
    def test_whole_run(self):
        self.write(self.src, "x.jpg", "photo")
        self.write(self.bak, "old.jpg", "photo")
        out = os.path.join(self.root, "stage")
        self.api("/api/compare", {"source": PHONE, "backup": self.bak, "out": out, "hash": True, "detect": True})
        self.assertIsNone(self.wait()["error"])
        data = self.api("/api/items")
        self.assertEqual((data["size_only"], data["hash"], data["clones"]), (True, False, None))
        self.assertEqual(data["source"], PHONE)
        self.assertIn("phone", self.api("/api/detect", expect=400)["error"])
        self.api("/api/stage", {"ids": [it["id"] for it in data["items"] if it["on"]], "out": out})
        self.assertIsNone(self.wait()["error"])
        self.assertFalse(self.api("/api/staged")["phone_backup"])
        self.assertTrue(os.path.isfile(os.path.join(out, "files", "x.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(out, REPORT_NAME)))

    def test_locked_phone_message(self):
        self.set(locked=True)
        self.api("/api/compare", {"source": PHONE, "backup": self.bak})
        self.assertIn("Unlock", self.wait()["error"])

    def test_pick(self):
        self.set(pick={"names": ["Téléphone", "DCIM"]})
        self.assertEqual(self.api("/api/browse-phone", {"which": "source"})["path"], "This PC\\Téléphone\\DCIM")
        self.set(pick={"cancelled": True})
        self.assertIsNone(self.api("/api/browse-phone", {"which": "backup"})["path"])
        self.set(pick={"error": "unusable"})
        self.assertIn("can't be used", self.api("/api/browse-phone", {}, expect=400)["error"])


# Imported for its helpers: don't run its tests twice.
del ServerTest
