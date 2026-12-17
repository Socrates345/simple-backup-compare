"""Path safety checks, building the staging folder, and its report.

The only place that writes anything, and it only ever writes inside the staging folder.
"""

from __future__ import annotations

import errno
import os
import shutil
import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime

from .clones import Clone, Kind
from .phone import Phone, PhoneError, folder_name, is_phone
from .scan import (
    MTIME_TOLERANCE,
    Item,
    ScanResult,
    Status,
    ancestors,
    error_text,
    file_hash,
    fs_path,
    is_link,
    key,
)
from .review import collapse, describe, human_size, plural, selectable

FILES_DIR = "files"
REPORT_NAME = "REPORT.txt"
_INCOMING = ".incoming"  # where a file from a phone lands first; removed at the end


class UsageError(Exception):
    """A problem with the folders given: nothing was read or written."""


# ---------------------------------------------------------------- paths


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _inside(child: str, parent: str) -> bool:
    """True if child is parent or below it (both already passed through _real)."""
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:  # different drives
        return False


def default_out(source: str, now: datetime | None = None) -> str:
    """<source>_staging_<YYYY-MM-DD_HHMM> next to the source, with _2, _3... if taken.

    Next to the source, not the backup: the backup is often an external or network drive,
    and copying the staged files there first would double the slow writes.
    Nothing can be next to a folder on a phone: the user folder is used instead.
    """
    if is_phone(source):
        parent, name = os.path.expanduser("~"), folder_name(source)
    else:
        parent, name = os.path.split(os.path.abspath(source))
    if not name:
        raise UsageError(
            f"The source is a drive or share root ({source}), so there is no folder next to it "
            "for the staging folder. Pick a staging folder (outside the source and the backup)."
        )
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M")
    base = os.path.join(parent, f"{name}_staging_{stamp}")
    candidate, n = base, 2
    while os.path.lexists(candidate):
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def check_paths(source: str, backup: str, out: str) -> None:
    """Refuse any combination where staging could touch the source or the backup."""
    if is_phone(out):
        raise UsageError("The staging folder can't be on a phone.")
    if is_phone(source) and is_phone(backup):
        raise UsageError("Only one of the two folders can be on a phone.")
    local = []  # a phone can't overlap with a folder on the PC, and is checked by the scan
    for label, path in (("Source", source), ("Backup", backup)):
        if is_phone(path):
            continue
        if not os.path.isdir(path):
            raise UsageError(f"{label} folder not found: {path}")
        local.append(_real(path))
    ro = _real(out)
    if len(local) == 2:
        rs, rb = local
        if rs == rb:
            raise UsageError("Source and backup are the same folder.")
        if _inside(rs, rb) or _inside(rb, rs):
            raise UsageError("One of the two folders is inside the other. Pick two separate folders.")
    if any(_inside(ro, path) for path in local):
        raise UsageError(f"The staging folder can't be inside the source or the backup: {out}")
    if any(_inside(path, ro) for path in local):
        raise UsageError(f"The source or the backup is inside the staging folder: {out}")
    if os.path.lexists(out) and (not os.path.isdir(out) or os.listdir(out)):
        raise UsageError(f"The staging folder already exists and is not empty: {out}")


def check_space(selection: Iterable[Item], out: str) -> None:
    """Refuse to start if the staging folder's drive can't hold the selected files."""
    needed = sum(i.size for i in selection if not i.is_dir)
    probe = os.path.abspath(out)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return
        probe = parent
    free = shutil.disk_usage(probe).free
    if needed > free:
        raise UsageError(
            f"Not enough free space for the staging folder: {human_size(needed)} to copy, "
            f"{human_size(free)} free on that drive. Tick less, or pick a staging folder on another drive."
        )


def _disk_full(exc: OSError) -> bool:
    return exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112)


# ---------------------------------------------------------------- staging


@dataclass
class StageOutcome:
    staged: list[Item] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (rel, message)
    warnings: list[tuple[str, str]] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        return sum(i.size for i in self.staged if not i.is_dir)


def stage(
    selection: Iterable[Item],
    source: str,
    out: str,
    *,
    use_hash: bool = False,
    progress: Callable[[int, int], None] | None = None,
) -> StageOutcome:
    """Copy the selected items from the source into <out>/files, mirroring the backup's tree."""
    selection = list(selection)
    outcome = StageOutcome()
    files_root = os.path.join(out, FILES_DIR)
    os.makedirs(fs_path(files_root), exist_ok=True)
    links: dict[str, bool] = {}  # source paths already checked
    stopped = ""  # drive full or phone gone: stop copying, every later file would fail too
    incoming = os.path.join(out, _INCOMING)
    with Phone(source) if is_phone(source) else nullcontext() as phone:
        for n, item in enumerate(selection, 1):
            if stopped:
                outcome.errors.append((item.rel, f"not copied: {stopped}"))
                continue
            dst = fs_path(os.path.join(files_root, item.stage_rel))
            try:
                if item.is_dir:
                    os.makedirs(dst, exist_ok=True)
                elif phone:
                    _copy_from_phone(phone, item, incoming, dst, outcome)
                else:
                    _refuse_links(source, item.rel, links)
                    _copy(item, fs_path(os.path.join(source, item.rel)), dst, use_hash, outcome)
                outcome.staged.append(item)
            except OSError as exc:
                outcome.errors.append((item.rel, error_text(exc)))
                if _disk_full(exc):
                    stopped = "the staging folder's drive is full"
                elif phone and not _reachable(phone):
                    stopped = "the connection to the phone was lost"
                if not item.is_dir:
                    try:
                        os.remove(dst)
                    except OSError:
                        pass
            if progress:
                progress(n, len(selection))
    shutil.rmtree(fs_path(incoming), ignore_errors=True)
    return outcome


def _reachable(phone: Phone) -> bool:
    try:
        return phone.has_items()
    except PhoneError:
        return False


def _copy_from_phone(phone: Phone, item: Item, incoming: str, dst: str, outcome: StageOutcome) -> None:
    """The Shell picks the copy's name, so it goes through an empty folder and is moved from there."""
    shutil.rmtree(fs_path(incoming), ignore_errors=True)
    os.makedirs(fs_path(incoming))
    try:
        copied, size, mtime = phone.copy(item.rel, incoming, item.size)
    except PhoneError:
        phone.close()  # stops a copy that is still running
        shutil.rmtree(fs_path(incoming), ignore_errors=True)
        if shutil.disk_usage(os.path.dirname(incoming)).free < item.size:  # the Shell doesn't say why
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)) from None
        raise
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    _move(fs_path(copied), dst)
    if mtime is not None:
        os.utime(dst, (mtime, mtime))
    if size != item.size or (
        mtime is not None and item.src_mtime is not None and abs(mtime - item.src_mtime) > MTIME_TOLERANCE
    ):
        outcome.warnings.append((item.rel, "changed since the scan; the current version was staged"))


def _move(src: str, dst: str) -> None:
    """os.replace, with some patience: Windows or an antivirus may still hold a fresh file."""
    for _ in range(50):
        try:
            return os.replace(src, dst)
        except PermissionError:
            time.sleep(0.2)
    os.replace(src, dst)


def _refuse_links(source: str, rel: str, checked: dict[str, bool]) -> None:
    """The scan doesn't follow links. If the file or one of its folders became a link or
    junction since then, copying would follow it to whatever it points at: refuse."""
    parts = rel.split(os.sep)
    for depth in range(1, len(parts) + 1):
        path = os.path.join(source, *parts[:depth])
        if path not in checked:
            checked[path] = is_link(fs_path(path))
        if checked[path]:
            raise OSError(f"became a link or junction since the scan, not copied: {os.path.join(*parts[:depth])}")


def _copy(item: Item, src: str, dst: str, use_hash: bool, outcome: StageOutcome) -> None:
    before = os.stat(src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)  # copy2 keeps the modified date, so the next compare sees them equal
    after = os.stat(src)
    copied = os.stat(dst)
    if copied.st_size != after.st_size or before.st_size != after.st_size:
        raise OSError(f"size check failed: the file changed while it was copied ({item.rel})")
    if use_hash and file_hash(src) != file_hash(dst):
        raise OSError(f"hash check failed: the copy differs from the source ({item.rel})")
    if after.st_size != item.size or abs(after.st_mtime - before.st_mtime) > MTIME_TOLERANCE:
        outcome.warnings.append((item.rel, "changed since the scan; the current version was staged"))


# ---------------------------------------------------------------- report


def _section(title: str, lines: list[str]) -> list[str]:
    return ["", f"{title} ({len(lines):,})", *(f"  {line}" for line in lines or ["(none)"])]


_TAGS = {s: s.value for s in (Status.NEW, Status.MODIFIED, Status.SMALL, Status.CONFLICT)}
_TAG_WIDTH = max(len(t) for t in _TAGS.values()) + 2


def _item_lines(items: Iterable[Item]) -> list[str]:
    lines = []
    for row in collapse(items):
        i = row.item
        tag = _TAGS.get(i.status, "")
        name = i.rel + (os.sep if i.is_dir else "")
        if i.is_dir and i.status in (Status.NEW, Status.ONLY_IN_BACKUP):
            detail = f"{plural(row.files, 'file')}, {human_size(row.size)}" if row.files else "empty folder"
        else:
            detail = ", ".join(p for p in (None if i.is_dir else human_size(i.size), i.reason) if p)
        prefix = f"{tag:<{_TAG_WIDTH}}" if tag else ""
        lines.append(prefix + name + (f"  ({detail})" if detail else ""))
    return lines


def _only_in_backup(result: ScanResult, clones: list[Clone] | None) -> list[str]:
    only = result.of(Status.ONLY_IN_BACKUP)
    if clones is None:
        return _section(
            "ONLY IN BACKUP, NOT TOUCHED (renamed files not checked)",
            _item_lines(only),
        )
    renamed = [c for c in clones if c.kind is Kind.RENAMED]
    copies = [c for c in clones if c.kind is Kind.DUPLICATE]
    gone = [c for c in clones if c.kind is Kind.NO_MATCH]
    has_files = {a for i in only if not i.is_dir for a in ancestors(key(i.rel))}
    empty_dirs = [i for i in only if i.is_dir and key(i.rel) not in has_files]
    return [
        *_section(
            "RENAMED OR MOVED IN THE SOURCE (rename or move these in the backup by hand)",
            [f"{c.backup_rel}  ->  {c.source_rel}" for c in renamed],
        ),
        *_section(
            "EXTRA COPIES IN THE BACKUP (the same content is still in the source)",
            [f"{c.backup_rel}  (same as {c.source_rel})" for c in copies],
        ),
        *_section(
            "ONLY IN BACKUP, NO COPY IN THE SOURCE (deleted in the source?), NOT TOUCHED",
            [c.backup_rel + (f"  ({c.note})" if c.note else "") for c in gone]
            + [f"{i.rel}{os.sep}  (empty folder)" for i in empty_dirs],
        ),
    ]


def write_report(
    out: str,
    *,
    source: str,
    backup: str,
    result: ScanResult,
    selection: list[Item],
    outcome: StageOutcome,
    use_hash: bool,
    clones: list[Clone] | None = None,
) -> str:
    path = os.path.join(out, REPORT_NAME)
    chosen = {key(i.rel) for i in outcome.staged}
    picked = {key(i.rel) for i in selection}
    renamed_from = {key(c.source_rel): c.backup_rel for c in clones or [] if c.kind is Kind.RENAMED and c.source_rel}
    left_out = [
        replace(i, reason=f"already in the backup as {renamed_from[key(i.rel)]}") if key(i.rel) in renamed_from else i
        for i in selectable(result.items)
        if i.status is not Status.CONFLICT and key(i.rel) not in picked
    ]
    conflicts = [i for i in result.of(Status.CONFLICT) if key(i.rel) not in picked]
    if result.size_only:
        check = "size only (phone)"
    else:
        check = "size + date (2 s tolerance)" + (" + SHA-256 content" if use_hash else "")
    files_dir = os.path.join(out, FILES_DIR)

    lines = [
        "simple-backup-compare report",
        "",
        f"Created:  {datetime.now():%Y-%m-%d %H:%M}",
        f"Source:   {source}",
        f"Backup:   {backup}",
        f"Check:    {check}",
        f"Staged:   {describe(outcome.staged)}",
        "",
        "NEXT STEP",
        f"  1. Open {files_dir}",
        "  2. Select everything (Ctrl+A) and copy it (Ctrl+C).",
        f"  3. Open {backup} and paste (Ctrl+V).",
        '  4. Windows asks about files that already exist: choose "Replace the files in the',
        "     destination\". Those are the MODIFIED and CONFLICT files listed below.",
        "  5. Delete this staging folder when you are done. Nothing was changed in the backup.",
    ]
    if is_phone(backup):
        lines += ["  The backup is on a phone: compare again after pasting, to check that everything arrived."]
    lines += _section("STAGED", _item_lines(i for i in result.items if key(i.rel) in chosen))
    if outcome.errors:
        lines += _section("COPY ERRORS, NOT STAGED", [f"{rel}  ({msg})" for rel, msg in outcome.errors])
    if outcome.warnings:
        lines += _section("CHANGED DURING STAGING", [f"{rel}  ({msg})" for rel, msg in outcome.warnings])
    lines += _section("LEFT OUT AT REVIEW", _item_lines(left_out))
    lines += _section("CONFLICTS, NOT STAGED (check these by hand)", _item_lines(conflicts))
    lines += _only_in_backup(result, clones)
    lines += _section("SKIPPED", [f"{p}  ({why})" for p, why in result.skipped])
    lines += _section("SCAN ERRORS", [f"{p}  ({msg})" for p, msg in result.errors])
    lines += ["", f"Unchanged files: {result.unchanged:,}   Excluded by pattern: {result.excluded:,}"]

    with open(fs_path(path), "w", encoding="utf-8", errors="replace", newline="") as fh:
        fh.write(os.linesep.join(lines) + os.linesep)
    return path
