"""Read a phone (MTP) through Windows' Shell, with the PowerShell that ships with Windows.

Explorer shows a phone as "This PC\\<phone>\\...", but that isn't a real folder: Python can't
open it. phone.ps1 does the Shell calls, this module talks to it in JSON lines.
Nothing is ever written to the phone.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PREFIX = "This PC"
SCRIPT = Path(__file__).with_name("phone.ps1")

OPEN_TIMEOUT = 60
LIST_TIMEOUT = 300  # without any answer; a big folder answers in batches
COPY_TIMEOUT = 60  # plus the time for the file's size at COPY_MIN_SPEED
COPY_MIN_SPEED = 1024 * 1024  # bytes per second
SETTLE_TIMEOUT = 10  # for the finished copy to appear with its full size
PICK_TIMEOUT = 3600

# MTP's "4 GB or more, real size unknown".
_UNKNOWN_SIZE = 0xFFFFFFFF

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{n}{i}" for n in ("COM", "LPT") for i in range(1, 10))}

_ERRORS = {
    "gone": "Phone folder not found. Unlock the phone, choose File transfer on it, and check the path.",
    "ambiguous": "Two phones or folders have the same name here. Unplug one, or rename it.",
    "missing": "not found on the phone any more",
    "target": "Windows can't open the staging folder (is its path very long?)",
    "unusable": "That location can't be used. Pick a folder on the phone.",
}


class PhoneError(OSError):
    """A problem with the phone, worded for the page."""


class PhoneGone(PhoneError):
    """The phone, or the picked folder on it, can't be reached."""


@dataclass(frozen=True)
class PhoneEntry:
    name: str
    is_dir: bool
    size: int | None = None
    mtime: float | None = None


def is_phone(path: str) -> bool:
    return bool(_names(path))


def _names(path: str) -> list[str]:
    """["<phone>", "<storage>", ...] for a "This PC\\..." path, [] for any other path."""
    first, *rest = path.split("\\")
    if first.strip().casefold() != PREFIX.casefold():
        return []
    return [part for part in rest if part]


def clean(path: str) -> str:
    return "\\".join([PREFIX, *_names(path)])


def folder_name(path: str) -> str:
    """The picked folder's name, made safe for a Windows folder name."""
    name = "".join("_" if c in '<>:"/|?*' or ord(c) < 32 else c for c in _names(path)[-1])
    return name.rstrip(" .") or "phone"


def usable_name(name: str) -> bool:
    """False for names Windows can't store, or that could lead out of the staging folder."""
    return (
        bool(name)
        and not any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name)
        and name[-1] not in " ."  # also "." and ".."
        and name.split(".")[0].rstrip().upper() not in _RESERVED
    )


def _command() -> list[str]:
    if os.name != "nt":
        raise PhoneError("Phones can only be read on Windows.")
    powershell = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
    )
    # -InputFormat None: PowerShell must leave stdin to the script.
    return [
        powershell, "-NoProfile", "-NoLogo", "-STA", "-InputFormat", "None",
        "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
    ]


class _Shell:
    """One running phone.ps1."""

    def __init__(self) -> None:
        self.process = subprocess.Popen(
            _command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        self.lines: queue.Queue[bytes | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, **message: Any) -> None:
        try:
            self.process.stdin.write(json.dumps(message).encode("ascii") + b"\n")
            self.process.stdin.flush()
        except OSError:
            raise PhoneError("Windows PowerShell stopped unexpectedly.") from None

    def receive(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise PhoneError("the phone didn't answer in time") from None
            if line is None:
                raise PhoneError("Windows PowerShell stopped unexpectedly.")
            if line.startswith(b"{"):
                break
        answer = json.loads(line)
        error = answer.get("error")
        if error:
            text = _ERRORS.get(error) or answer.get("detail") or error
            raise (PhoneGone if error == "gone" else PhoneError)(text)
        return answer

    def close(self) -> None:
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()


def pick(title: str) -> str | None:
    """Windows' folder dialog with phones in it. None when cancelled."""
    shell = _Shell()
    try:
        shell.send(cmd="pick", title=title)
        answer = shell.receive(PICK_TIMEOUT)
    finally:
        shell.close()
    if answer.get("folder"):
        return answer["folder"]  # a normal folder was picked: fine too
    names = answer.get("names")
    if not names:
        return None
    if any("\\" in name for name in names):
        raise PhoneError(_ERRORS["unusable"])
    return "\\".join([PREFIX, *names])


def _parts(rel: str) -> list[str]:
    return rel.split(os.sep) if rel else []


class Phone:
    """A folder on a phone. Relative paths use os.sep, like everywhere else.

    PowerShell starts when first needed, and again after a call that went wrong.
    """

    def __init__(self, path: str) -> None:
        self.names = _names(path)
        self._shell: _Shell | None = None

    def __enter__(self) -> Phone:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None

    def _send(self, **message: Any) -> _Shell:
        if self._shell is None:
            self._shell = _Shell()
            try:
                self._shell.send(cmd="open", names=self.names)
                self._shell.receive(OPEN_TIMEOUT)
            except PhoneError:
                self.close()
                raise
        try:
            self._shell.send(**message)
        except PhoneError:
            self.close()
            raise
        return self._shell

    def _receive(self, timeout: float) -> dict:
        try:
            return self._shell.receive(timeout)
        except PhoneError:
            self.close()  # a late answer must never be taken for the next one
            raise

    def list(self, rel: str) -> Iterator[list[PhoneEntry]]:
        """The folder's entries, in batches."""
        self._send(cmd="list", parts=_parts(rel))
        done = False
        while not done:
            answer = self._receive(LIST_TIMEOUT)
            done = answer["done"]
            yield [self._entry(raw) for raw in answer["items"]]

    @staticmethod
    def _entry(raw: dict) -> PhoneEntry:
        size, modified = raw.get("size"), raw.get("modified")
        if size is not None and (size < 0 or size == _UNKNOWN_SIZE):
            size = None
        mtime = modified / 1000 if modified and modified > 0 else None  # 1970 or before: not a real date
        return PhoneEntry(raw["name"], raw["dir"], size, mtime)

    def has_items(self, rel: str = "") -> bool:
        """Look again, from "This PC" down. Raises PhoneGone if the phone can't be reached."""
        self._send(cmd="check", parts=_parts(rel))
        return self._receive(LIST_TIMEOUT)["any"]

    def copy(self, rel: str, folder: str, size: int) -> tuple[str, int, float | None]:
        """Copy one file into an empty local folder: (path of the copy, size, modified date)."""
        *parts, name = _parts(rel)
        self._send(cmd="copy", parts=parts, name=name, to=os.path.abspath(folder))
        answer = self._receive(LIST_TIMEOUT + COPY_TIMEOUT + size / COPY_MIN_SPEED)
        entry = self._entry({"name": name, "dir": False, **answer})
        if entry.size is None:
            raise PhoneError("the phone gives no size, so the copy can't be checked")
        # The Shell reports no copy errors: only a file of the right size counts.
        deadline = time.monotonic() + SETTLE_TIMEOUT
        while True:
            found = [e for e in os.scandir(folder) if e.is_file(follow_symlinks=False)]
            if len(found) == 1 and os.stat(found[0].path).st_size == entry.size:
                return found[0].path, entry.size, entry.mtime
            if time.monotonic() >= deadline:
                raise PhoneError("the copy from the phone failed or is incomplete")
            time.sleep(0.1)
