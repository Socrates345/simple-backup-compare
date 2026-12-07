"""Path safety checks, building the staging folder, and its report.

The only place that writes anything, and it only ever writes inside the staging folder.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime

from .scan import MTIME_TOLERANCE, Item, ScanResult, Status, error_text, file_hash, fs_path, key
from .review import collapse, describe, human_size, plural, selectable

FILES_DIR = "files"
REPORT_NAME = "REPORT.txt"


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


def default_out(backup: str, now: datetime | None = None) -> str:
    """<backup>_staging_<YYYY-MM-DD_HHMM> next to the backup, with _2, _3... if taken."""
    parent, name = os.path.split(os.path.abspath(backup))
    if not name:
        raise UsageError(
            f"The backup is a drive or share root ({backup}), so there is no folder next to it "
            "for the staging folder. Pass --out <folder> (outside the backup)."
        )
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M")
    base = os.path.join(parent, f"{name}_staging_{stamp}")
    candidate, n = base, 2
    while os.path.lexists(candidate):
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def check_paths(source: str, backup: str, out: str, allow: Iterable[str] = ()) -> None:
    """Refuse any combination where staging could touch the source or the backup.

    `allow`: file names the staging folder may already hold (the review list written earlier).
    """
    for label, path in (("Source", source), ("Backup", backup)):
        if not os.path.isdir(path):
            raise UsageError(f"{label} folder not found: {path}")
    rs, rb, ro = _real(source), _real(backup), _real(out)
    if rs == rb:
        raise UsageError("Source and backup are the same folder.")
    if _inside(rs, rb) or _inside(rb, rs):
        raise UsageError("One of the two folders is inside the other. Pick two separate folders.")
    if _inside(ro, rs) or _inside(ro, rb):
        raise UsageError(f"The staging folder can't be inside the source or the backup: {out}")
    if _inside(rs, ro) or _inside(rb, ro):
        raise UsageError(f"The source or the backup is inside the staging folder: {out}")
    if os.path.lexists(out) and (not os.path.isdir(out) or set(os.listdir(out)) - set(allow)):
        raise UsageError(f"The staging folder already exists and is not empty: {out}")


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
    for n, item in enumerate(selection, 1):
        dst = fs_path(os.path.join(files_root, item.stage_rel))
        try:
            if item.is_dir:
                os.makedirs(dst, exist_ok=True)
            else:
                _copy(item, fs_path(os.path.join(source, item.rel)), dst, use_hash, outcome)
            outcome.staged.append(item)
        except OSError as exc:
            outcome.errors.append((item.rel, error_text(exc)))
            if not item.is_dir:
                try:
                    os.remove(dst)
                except OSError:
                    pass
        if progress:
            progress(n, len(selection))
    return outcome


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


def _item_lines(items: Iterable[Item]) -> list[str]:
    lines = []
    for row in collapse(items):
        i = row.item
        tag = {Status.NEW: "NEW", Status.MODIFIED: "MOD", Status.CONFLICT: "CONFLICT"}.get(i.status, "")
        name = i.rel + (os.sep if i.is_dir else "")
        if i.is_dir and i.status in (Status.NEW, Status.ONLY_IN_BACKUP):
            detail = f"{plural(row.files, 'file')}, {human_size(row.size)}" if row.files else "empty folder"
        else:
            detail = ", ".join(p for p in (None if i.is_dir else human_size(i.size), i.reason) if p)
        prefix = f"{tag:<9}" if tag else ""
        lines.append(prefix + name + (f"  ({detail})" if detail else ""))
    return lines


def write_report(
    out: str,
    *,
    source: str,
    backup: str,
    result: ScanResult,
    selection: list[Item],
    outcome: StageOutcome,
    use_hash: bool,
) -> str:
    path = os.path.join(out, REPORT_NAME)
    chosen = {key(i.rel) for i in outcome.staged}
    picked = {key(i.rel) for i in selection}
    left_out = [i for i in selectable(result.items) if i.status is not Status.CONFLICT and key(i.rel) not in picked]
    conflicts = [i for i in result.of(Status.CONFLICT) if key(i.rel) not in picked]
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
        "     destination\". Those are the MOD (and any CONFLICT) files listed below.",
        "  5. Delete this staging folder when you are done. Nothing was changed in the backup.",
    ]
    lines += _section("STAGED", _item_lines(i for i in result.items if key(i.rel) in chosen))
    if outcome.errors:
        lines += _section("COPY ERRORS, NOT STAGED", [f"{rel}  ({msg})" for rel, msg in outcome.errors])
    if outcome.warnings:
        lines += _section("CHANGED DURING STAGING", [f"{rel}  ({msg})" for rel, msg in outcome.warnings])
    lines += _section("LEFT OUT AT REVIEW", _item_lines(left_out))
    lines += _section("CONFLICTS, NOT STAGED (check these by hand)", _item_lines(conflicts))
    lines += _section(
        "ONLY IN BACKUP, NOT TOUCHED (deleted or renamed in the source?)",
        _item_lines(result.of(Status.ONLY_IN_BACKUP)),
    )
    lines += _section("SKIPPED", [f"{p}  ({why})" for p, why in result.skipped])
    lines += _section("SCAN ERRORS", [f"{p}  ({msg})" for p, msg in result.errors])
    lines += ["", f"Unchanged files: {result.unchanged:,}   Excluded by pattern: {result.excluded:,}"]

    with open(fs_path(path), "w", encoding="utf-8", errors="replace", newline="") as fh:
        fh.write(os.linesep.join(lines) + os.linesep)
    return path
