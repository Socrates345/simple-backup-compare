"""Walk the source and the backup and classify every difference.

Nothing here writes to disk.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from fnmatch import fnmatchcase

from .phone import Phone, PhoneError, PhoneGone, is_phone, usable_name

IS_WINDOWS = os.name == "nt"

# Dates closer than this count as equal: FAT/exFAT drives store times in 2 s steps.
MTIME_TOLERANCE = 2.0

DEFAULT_EXCLUDES = (
    "Thumbs.db",
    "desktop.ini",
    "$RECYCLE.BIN",
    "System Volume Information",
    "~$*",  # Office lock files
)

_CHUNK = 1 << 20


class Status(Enum):
    NEW = "NEW"
    MODIFIED = "MODIFIED"
    SMALL = "MODIFIED (small)"  # size differs only a little on a big file: usually metadata
    CONFLICT = "CONFLICT"
    ONLY_IN_BACKUP = "ONLY IN BACKUP"


@dataclass(frozen=True)
class SmallRule:
    """A size difference of at most `ratio` of the file size, on files of `min_size` bytes
    or more, is a small change. ratio 0 turns it off."""

    ratio: float = 0.001  # 0.1 %
    min_size: int = 1024 * 1024  # 1 MB

    def applies(self, a: int, b: int) -> bool:
        big = max(a, b)
        return self.ratio > 0 and big >= self.min_size and abs(a - b) <= big * self.ratio


@dataclass(frozen=True)
class Entry:
    rel: str
    is_dir: bool
    size: int
    mtime: float | None  # None: the phone gives no date


@dataclass(frozen=True)
class Item:
    status: Status
    rel: str  # spelled as in the source (as in the backup for ONLY_IN_BACKUP)
    is_dir: bool
    size: int = 0
    backup_rel: str | None = None  # spelling in the backup, when the path is on both sides
    reason: str = ""
    type_clash: bool = False  # a file on one side, a folder on the other
    src_mtime: float | None = None
    dst_mtime: float | None = None

    @property
    def stage_rel(self) -> str:
        """Path inside the staging folder: the backup's spelling, so a merge replaces that file."""
        return self.backup_rel or self.rel

    @property
    def stageable(self) -> bool:
        if self.status in (Status.NEW, Status.MODIFIED, Status.SMALL):
            return True
        return self.status is Status.CONFLICT and not self.type_clash


@dataclass
class ScanResult:
    items: list[Item] = field(default_factory=list)
    unchanged: int = 0
    excluded: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, why)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (path, message)
    source_files: list[Entry] = field(default_factory=list)  # every compared source file
    size_only: bool = False  # one side is a phone: same size means unchanged

    def of(self, *statuses: Status) -> list[Item]:
        return [i for i in self.items if i.status in statuses]


def fs_path(path: str) -> str:
    """Absolute path; on Windows with the \\\\?\\ prefix so paths over 260 characters work."""
    path = os.path.abspath(path)
    if not IS_WINDOWS or path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def key(rel: str) -> str:
    """Comparison key of a relative path: case-insensitive on Windows."""
    return os.path.normcase(rel)


def ancestors(k: str) -> Iterator[str]:
    """Parent keys of a relative key, nearest first."""
    parent = os.path.dirname(k)
    while parent:
        yield parent
        parent = os.path.dirname(parent)


def sort_key(rel: str) -> tuple[str, ...]:
    return tuple(part.casefold() for part in rel.split(os.sep))


def file_hash(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def error_text(exc: OSError) -> str:
    return exc.strerror or str(exc)


class _Excluder:
    """Glob patterns matched against an item's name and its relative path (with /)."""

    def __init__(self, patterns: Iterable[str]) -> None:
        cleaned = (p.strip().replace("\\", "/").rstrip("/") for p in patterns)
        self.patterns = [self._fold(p) for p in cleaned if p]

    @staticmethod
    def _fold(text: str) -> str:
        return text.lower() if IS_WINDOWS else text

    def __call__(self, name: str, rel: str) -> bool:
        name = self._fold(name)
        rel = self._fold(rel.replace(os.sep, "/"))
        return any(fnmatchcase(name, p) or fnmatchcase(rel, p) for p in self.patterns)


@dataclass
class _Tree:
    entries: dict[str, Entry] = field(default_factory=dict)
    # Keys we can't see into (unreadable folders, links): nothing at or under them is compared.
    blind: set[str] = field(default_factory=set)


def _is_link(entry: os.DirEntry, st: os.stat_result) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)  # Python 3.12+
    if is_junction is not None:
        return is_junction()
    mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    return mount_point is not None and getattr(st, "st_reparse_tag", 0) == mount_point


def is_link(path: str) -> bool:
    """A symlink, or on Windows a junction. Doesn't follow it."""
    if os.path.islink(path):
        return True
    is_junction = getattr(os.path, "isjunction", None)  # Python 3.12+
    if is_junction is not None:
        return is_junction(path)
    mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    if mount_point is None:
        return False
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == mount_point
    except OSError:
        return False


def _walk(
    root: str,
    side: str,
    exclude: _Excluder,
    result: ScanResult,
    progress: Callable[[str, int], None] | None,
) -> _Tree:
    tree = _Tree()
    root_fs = fs_path(root)
    stack = [""]
    seen = 0
    while stack:
        rel_dir = stack.pop()
        abs_dir = os.path.join(root_fs, rel_dir) if rel_dir else root_fs
        try:
            with os.scandir(abs_dir) as it:
                listing = list(it)
        except OSError as exc:
            if not rel_dir:
                raise
            result.errors.append((os.path.join(root, rel_dir), f"can't list folder: {error_text(exc)}"))
            tree.blind.add(key(rel_dir))
            continue
        for de in listing:
            rel = os.path.join(rel_dir, de.name) if rel_dir else de.name
            if exclude(de.name, rel):
                result.excluded += 1
                continue
            shown = os.path.join(root, rel)
            try:
                st = de.stat(follow_symlinks=False)
            except OSError as exc:
                result.errors.append((shown, f"can't read: {error_text(exc)}"))
                tree.blind.add(key(rel))
                continue
            if _is_link(de, st):
                result.skipped.append((shown, "link or junction, not followed"))
                tree.blind.add(key(rel))
                continue
            if stat.S_ISDIR(st.st_mode):
                tree.entries[key(rel)] = Entry(rel, True, 0, st.st_mtime)
                stack.append(rel)
            elif stat.S_ISREG(st.st_mode):
                tree.entries[key(rel)] = Entry(rel, False, st.st_size, st.st_mtime)
            else:
                result.skipped.append((shown, "not a regular file or folder"))
                tree.blind.add(key(rel))
                continue
            seen += 1
            if progress and seen % 500 == 0:
                progress(side, seen)
    if progress:
        progress(side, seen)
    return tree


def _walk_phone(
    root: str,
    side: str,
    exclude: _Excluder,
    result: ScanResult,
    progress: Callable[[str, int], None] | None,
) -> _Tree:
    """_walk for a folder on a phone.

    A phone that gets unplugged or locked can look like empty folders. So the phone is asked
    again about every empty folder, and once more at the end: in doubt, the scan fails.
    """
    tree = _Tree()
    lost = PhoneError("The connection to the phone was lost during the scan. Reconnect it and compare again.")
    stack = [""]
    seen = 0
    with Phone(root) as phone:
        while stack:
            rel_dir = stack.pop()
            listing = []
            try:
                for batch in phone.list(rel_dir):
                    listing.extend(batch)
                    if progress:
                        progress(side, seen + len(listing))
                if not listing and phone.has_items(rel_dir):
                    raise lost
            except PhoneError as exc:
                if not rel_dir or exc is lost or isinstance(exc, PhoneGone):
                    raise
                _still_there(phone, lost)
                result.errors.append((f"{root}\\{rel_dir}", f"can't list folder: {error_text(exc)}"))
                tree.blind.add(key(rel_dir))
                continue
            if not rel_dir and not listing:
                raise PhoneError("The phone folder is empty. Unlock the phone and choose File transfer on it.")
            seen += len(listing)
            names = Counter(key(e.name) for e in listing)
            for e in listing:
                rel = os.path.join(rel_dir, e.name) if rel_dir else e.name
                shown = f"{root}\\{rel}"
                if not usable_name(e.name):
                    result.skipped.append((shown, "name not possible on Windows"))
                    if os.path.basename(e.name) == e.name:
                        tree.blind.add(key(rel))
                elif exclude(e.name, rel):
                    result.excluded += 1
                elif names[key(e.name)] > 1:
                    result.skipped.append((shown, "several items with this name in the same folder"))
                    tree.blind.add(key(rel))
                elif e.is_dir:
                    tree.entries[key(rel)] = Entry(rel, True, 0, e.mtime)
                    stack.append(rel)
                elif e.size is None:
                    result.errors.append((shown, "can't read: the phone gives no size"))
                    tree.blind.add(key(rel))
                else:
                    tree.entries[key(rel)] = Entry(rel, False, e.size, e.mtime)
        _still_there(phone, lost)
    return tree


def _still_there(phone: Phone, lost: PhoneError) -> None:
    try:
        ok = phone.has_items()
    except PhoneError:
        ok = False
    if not ok:
        raise lost


def _same_content(src: str, dst: str, result: ScanResult) -> bool | None:
    try:
        return file_hash(src) == file_hash(dst)
    except OSError as exc:
        result.errors.append((exc.filename or src, f"can't hash: {error_text(exc)}"))
        return None


def _classify(
    s: Entry, d: Entry, source: str, backup: str, use_hash: bool, small: SmallRule, result: ScanResult
) -> Item | None:
    dated = s.mtime is not None and d.mtime is not None
    newer_src = dated and s.mtime - d.mtime > MTIME_TOLERANCE
    newer_dst = dated and d.mtime - s.mtime > MTIME_TOLERANCE

    def item(status: Status, reason: str) -> Item:
        return Item(
            status, s.rel, False, s.size, backup_rel=d.rel, reason=reason,
            src_mtime=s.mtime, dst_mtime=d.mtime,
        )

    if s.size != d.size:
        if not dated:
            return item(Status.CONFLICT, "size differs, and the phone gives no date")
        if newer_dst:
            return item(Status.CONFLICT, "backup copy is newer, size differs")
        diff = abs(s.size - d.size)
        reason = f"size differs by {diff:,} byte{'' if diff == 1 else 's'}"
        return item(Status.SMALL if small.applies(s.size, d.size) else Status.MODIFIED, reason)

    if result.size_only:
        return None

    same = None
    if use_hash:
        same = _same_content(
            fs_path(os.path.join(source, s.rel)), fs_path(os.path.join(backup, d.rel)), result
        )
    if same is True:
        return None
    if same is False:
        if newer_dst:
            return item(Status.CONFLICT, "backup copy is newer, content differs")
        return item(Status.MODIFIED, "content differs" if newer_src else "content differs, same size and date")
    # No hash (or hashing failed): judge by date.
    if newer_src:
        return item(Status.MODIFIED, "newer in source")
    if newer_dst:
        return item(Status.CONFLICT, "backup copy is newer")
    return None


def compare(
    source: str,
    backup: str,
    *,
    excludes: Iterable[str] = DEFAULT_EXCLUDES,
    use_hash: bool = False,
    small: SmallRule = SmallRule(),
    progress: Callable[[str, int], None] | None = None,
) -> ScanResult:
    """Compare two folders. Raises OSError if either root can't be listed.

    With a phone on one side, files are compared by size only and use_hash is ignored."""
    result = ScanResult(size_only=is_phone(source) or is_phone(backup))
    exclude = _Excluder(excludes)
    src = (_walk_phone if is_phone(source) else _walk)(source, "source", exclude, result, progress)
    dst = (_walk_phone if is_phone(backup) else _walk)(backup, "backup", exclude, result, progress)

    blind = src.blind | dst.blind
    clash = {
        k
        for k in src.entries.keys() & dst.entries.keys()
        if src.entries[k].is_dir != dst.entries[k].is_dir
    }

    def hidden(k: str) -> bool:
        return k in blind or any(a in blind or a in clash for a in ancestors(k))

    items: list[Item] = []
    for k, s in src.entries.items():
        if hidden(k):
            continue
        d = dst.entries.get(k)
        if d is None:
            items.append(Item(Status.NEW, s.rel, s.is_dir, s.size, src_mtime=s.mtime))
        elif k in clash:
            reason = "folder in source, file in backup" if s.is_dir else "file in source, folder in backup"
            items.append(
                Item(
                    Status.CONFLICT, s.rel, s.is_dir, s.size, backup_rel=d.rel, reason=reason,
                    type_clash=True, src_mtime=s.mtime, dst_mtime=d.mtime,
                )
            )
        elif not s.is_dir:
            found = _classify(s, d, source, backup, use_hash, small, result)
            if found is None:
                result.unchanged += 1
            else:
                items.append(found)
    for k, d in dst.entries.items():
        if k not in src.entries and not hidden(k):
            items.append(Item(Status.ONLY_IN_BACKUP, d.rel, d.is_dir, d.size, dst_mtime=d.mtime))

    items.sort(key=lambda i: sort_key(i.rel))
    result.items = items
    result.source_files = [e for k, e in src.entries.items() if not e.is_dir and not hidden(k)]
    return result
