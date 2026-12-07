import os
import shutil
import tempfile
import time
import unittest

# Test folders live inside the project, never in the system temp folder.
TMP_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".tmp-tests")

OLD = time.time() - 10 * 24 * 3600  # a fixed "backup time" in the past


class FolderTest(unittest.TestCase):
    def setUp(self) -> None:
        os.makedirs(TMP_ROOT, exist_ok=True)
        self.root = tempfile.mkdtemp(dir=TMP_ROOT)
        self.src = os.path.join(self.root, "src")
        self.bak = os.path.join(self.root, "bak")
        os.makedirs(self.src)
        os.makedirs(self.bak)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        try:
            os.rmdir(TMP_ROOT)  # only if no other test still uses it
        except OSError:
            pass

    def write(self, side: str, rel: str, text: str = "x", mtime: float = OLD) -> str:
        path = os.path.join(side, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.utime(path, (mtime, mtime))
        return path

    def both(self, rel: str, text: str = "x", mtime: float = OLD) -> None:
        self.write(self.src, rel, text, mtime)
        self.write(self.bak, rel, text, mtime)

    def snapshot(self, folder: str) -> dict:
        found = {}
        for dirpath, dirnames, filenames in os.walk(folder):
            for name in dirnames + filenames:
                path = os.path.join(dirpath, name)
                st = os.lstat(path)
                found[os.path.relpath(path, folder)] = (st.st_size, st.st_mtime)
        return found
