import http.client
import json
import os
import shutil
import subprocess
import threading
import time
import unittest

from simple_backup_compare.stage import FILES_DIR, REPORT_NAME
from simple_backup_compare.ui import Session, clean_path, make_server

from helpers import OLD, FolderTest

TOKEN = "test-token-123"
HERE = os.path.dirname(os.path.abspath(__file__))


class ServerTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.session = Session()
        self.server = make_server(self.session, TOKEN)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def request(self, method, path, body=None, token=TOKEN, host=None, origin=None, ctype="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token is not None:
            headers["X-Token"] = token
        if origin:
            headers["Origin"] = origin
        data = None
        if method == "POST":
            data = json.dumps(body or {}).encode()
            headers["Content-Type"] = ctype
        conn.request(method, path, body=data, headers=headers)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res, raw

    def api(self, path, body=None, expect=200):
        res, raw = self.request("POST", path, body)
        data = json.loads(raw)
        self.assertEqual(res.status, expect, data)
        return data

    def wait(self):
        for _ in range(200):
            job = self.api("/api/job")
            if not job["running"]:
                return job
            time.sleep(0.05)
        self.fail("job didn't finish")

    # ------------------------------------------------------------ security

    def test_page_needs_token(self):
        res, _ = self.request("GET", "/")
        self.assertEqual(res.status, 403)
        res, _ = self.request("GET", "/?t=wrong")
        self.assertEqual(res.status, 403)
        res, _ = self.request("GET", "/?t=%C3%A9")  # non-ASCII must not crash the check
        self.assertEqual(res.status, 403)

    def test_page_with_token(self):
        res, raw = self.request("GET", f"/?t={TOKEN}")
        self.assertEqual(res.status, 200)
        csp = res.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        nonce = csp.split("'nonce-")[1].split("'")[0]
        page = raw.decode()
        self.assertIn(f'<script nonce="{nonce}">', page)
        self.assertNotIn("__NONCE__", page)
        self.assertNotIn("http://", page)  # loads nothing from anywhere
        self.assertNotIn("https://", page)
        self.assertEqual(res.getheader("X-Frame-Options"), "DENY")
        self.assertNotIn("img-src", csp)

    def test_bad_host_refused(self):
        res, _ = self.request("GET", f"/?t={TOKEN}", host="evil.example:80")
        self.assertEqual(res.status, 403)
        res, _ = self.request("POST", "/api/init", host=f"evil.example:{self.port}")
        self.assertEqual(res.status, 403)

    def test_localhost_host_allowed(self):
        res, _ = self.request("POST", "/api/init", host=f"localhost:{self.port}")
        self.assertEqual(res.status, 200)

    def test_foreign_origin_refused(self):
        res, _ = self.request("POST", "/api/init", origin="https://evil.example")
        self.assertEqual(res.status, 403)
        res, _ = self.request("POST", "/api/init", origin=f"http://127.0.0.1:{self.port}")
        self.assertEqual(res.status, 200)

    def test_api_needs_token_and_json(self):
        res, _ = self.request("POST", "/api/init", token=None)
        self.assertEqual(res.status, 403)
        res, _ = self.request("POST", "/api/init", token="wrong")
        self.assertEqual(res.status, 403)
        res, _ = self.request("POST", "/api/init", ctype="text/plain")
        self.assertEqual(res.status, 415)
        res, _ = self.request("GET", "/api/init")
        self.assertEqual(res.status, 404)  # GET only serves the page

    def test_unknown_route(self):
        self.api("/api/nope", expect=404)

    # ------------------------------------------------------------ flow

    def test_init(self):
        data = self.api("/api/init")
        self.assertIn("Thumbs.db", data["default_excludes"])
        self.assertNotIn("small_pct", data)

    def test_compare_and_stage(self):
        self.write(self.src, "Photos/2026/a.jpg", "aaa")
        self.write(self.src, "Photos/2026/b.jpg", "bbbb")
        self.write(self.src, "mod.txt", "longer", OLD + 100)
        self.write(self.bak, "mod.txt", "old")
        self.write(self.src, "conf.txt", "a", OLD)
        self.write(self.bak, "conf.txt", "b", OLD + 100)
        self.write(self.bak, "gone.txt")
        before = self.snapshot(self.src), self.snapshot(self.bak)
        out = os.path.join(self.root, "stage")

        self.api("/api/compare", {"source": f'"{self.src}"', "backup": self.bak, "out": out})
        self.assertIsNone(self.wait()["error"])
        data = self.api("/api/items")
        self.assertEqual(data["out"], out)
        by_name = {it["parts"][-1]: it for it in data["items"]}
        self.assertTrue(by_name["a.jpg"]["pick"] and by_name["a.jpg"]["on"])
        self.assertTrue(by_name["conf.txt"]["pick"])
        self.assertFalse(by_name["conf.txt"]["on"])
        self.assertFalse(by_name["gone.txt"]["pick"])
        self.assertFalse(by_name["Photos"]["pick"])  # created with its files

        # untick b.jpg, tick the conflict, and try to sneak in a non-pickable item
        ids = [by_name[n]["id"] for n in ("a.jpg", "mod.txt", "conf.txt", "gone.txt")]
        self.api("/api/stage", {"ids": ids, "out": out})
        self.assertIsNone(self.wait()["error"])
        staged = self.api("/api/staged")
        self.assertEqual(staged["text"], "3 files (10 B)")
        self.assertEqual(staged["replaces"], 2)
        files = os.path.join(out, FILES_DIR)
        self.assertEqual(sorted(os.listdir(files)), ["Photos", "conf.txt", "mod.txt"])
        self.assertEqual(os.listdir(os.path.join(files, "Photos", "2026")), ["a.jpg"])
        self.assertTrue(os.path.isfile(os.path.join(out, REPORT_NAME)))
        self.assertEqual((self.snapshot(self.src), self.snapshot(self.bak)), before)

        # a second stage into the same folder is refused
        self.api("/api/stage", {"ids": ids, "out": out}, expect=400)

    def compare_and_items(self, **extra):
        self.api("/api/compare", {"source": self.src, "backup": self.bak, **extra})
        self.assertIsNone(self.wait()["error"])
        return self.api("/api/items")

    def test_clones_found_during_compare(self):
        self.write(self.bak, "IMG_001.jpg", "photo")
        self.write(self.src, "Holiday/beach.jpg", "photo")
        self.write(self.bak, "deleted.txt", "gone")
        data = self.compare_and_items(detect=True)
        ids = {"/".join(it["parts"]): it["id"] for it in data["items"]}
        clones = {c["backup_id"]: c for c in data["clones"]}
        renamed = clones[ids["IMG_001.jpg"]]
        self.assertEqual(renamed["kind"], "RENAMED")
        self.assertEqual(renamed["source_id"], ids["Holiday/beach.jpg"])
        self.assertEqual(renamed["source_path"], os.path.join("Holiday", "beach.jpg"))
        self.assertEqual(clones[ids["deleted.txt"]]["kind"], "NO MATCH")
        self.assertIsNone(clones[ids["deleted.txt"]]["source_id"])

        out = os.path.join(self.root, "stage")
        self.api("/api/stage", {"ids": [ids["Holiday/beach.jpg"]], "out": out})
        self.assertIsNone(self.wait()["error"])
        self.assertEqual(self.api("/api/staged")["renames"], 1)
        with open(os.path.join(out, REPORT_NAME), encoding="utf-8") as fh:
            self.assertIn("IMG_001.jpg  ->  " + os.path.join("Holiday", "beach.jpg"), fh.read())

    def test_clones_on_demand(self):
        self.write(self.bak, "old.txt", "content")
        self.write(self.src, "new.txt", "content")
        data = self.compare_and_items(detect=False)
        self.assertIsNone(data["clones"])
        self.assertIsNone(self.api("/api/clones")["clones"])
        self.api("/api/detect")
        self.assertIsNone(self.wait()["error"])
        clones = self.api("/api/clones")["clones"]
        self.assertEqual([c["kind"] for c in clones], ["RENAMED"])
        self.assertIsNotNone(self.api("/api/items")["clones"])

    def test_small_change(self):
        mb = 1024 * 1024
        self.write(self.src, "big.bin", "x" * (2 * mb + 5), OLD + 60)
        self.write(self.bak, "big.bin", "x" * (2 * mb), OLD)
        data = self.compare_and_items()
        self.assertEqual(data["items"][0]["status"], "MODIFIED (small)")
        self.assertTrue(data["items"][0]["pick"])
        self.assertFalse(data["items"][0]["on"])

    def test_detect_needs_a_comparison(self):
        self.api("/api/detect", expect=400)
        self.api("/api/clones", expect=400)

    def test_compare_errors(self):
        self.assertIn("Pick both", self.api("/api/compare", {"source": "", "backup": self.bak}, expect=400)["error"])
        self.assertIn("same folder", self.api("/api/compare", {"source": self.src, "backup": self.src}, expect=400)["error"])
        self.api("/api/items", expect=400)
        self.api("/api/stage", {"ids": [0]}, expect=400)

    def test_stage_rejects_bad_ids(self):
        self.write(self.src, "a.txt")
        self.api("/api/compare", {"source": self.src, "backup": self.bak})
        self.wait()
        self.api("/api/stage", {"ids": "all"}, expect=400)
        self.api("/api/stage", {"ids": [999]}, expect=400)

    def test_open_only_after_staging(self):
        self.api("/api/open", {"what": "folder"}, expect=400)

    def test_browse(self):
        from unittest import mock

        picked = subprocess.CompletedProcess([], 0, stdout="/picked/folder".encode())
        with mock.patch("simple_backup_compare.ui.subprocess.run", return_value=picked) as run:
            self.assertEqual(self.api("/api/browse", {"which": "source"})["path"], os.path.normpath("/picked/folder"))
        self.assertEqual(run.call_args.args[0][-2], "Source folder")
        cancelled = subprocess.CompletedProcess([], 0, stdout=b"")
        with mock.patch("simple_backup_compare.ui.subprocess.run", return_value=cancelled):
            self.assertIsNone(self.api("/api/browse", {"which": "backup"})["path"])
        missing = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"No module named 'tkinter'")
        with mock.patch("simple_backup_compare.ui.subprocess.run", return_value=missing):
            self.assertIn("Type or paste", self.api("/api/browse", {"which": "source"}, expect=400)["error"])

    def test_quit(self):
        self.api("/api/quit")
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())


class CleanPathTest(unittest.TestCase):
    def test_quotes_and_blanks(self):
        self.assertIsNone(clean_path("  "))
        self.assertIsNone(clean_path(None))
        self.assertIsNone(clean_path(5))
        self.assertEqual(clean_path(' "/a/b" '), os.path.abspath("/a/b"))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class PageLogicTest(unittest.TestCase):
    def test_js(self):
        done = subprocess.run(
            ["node", os.path.join(HERE, "ui_logic.test.mjs")], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
