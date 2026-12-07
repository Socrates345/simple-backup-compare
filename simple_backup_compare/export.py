"""The full list of differences as a CSV file for Excel."""

from __future__ import annotations

import csv
import os
from collections.abc import Iterable
from datetime import datetime

from .review import default_selection, human_size
from .scan import Item, ScanResult, ancestors, fs_path, key

REVIEW_NAME = "REVIEW.csv"
SEPARATOR = ";"  # what Excel expects with European regional settings

AFTER_LEVELS = ["Name", "Size", "Source modified", "Backup modified", "Reason", "Staged"]

# A cell starting with one of these is read by Excel as a formula: a file named
# "=HYPERLINK(...)" must stay text. Such cells get a leading apostrophe.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: str) -> str:
    return "'" + value if value.startswith(_FORMULA_START) else value


def _date(mtime: float | None) -> str:
    return "" if mtime is None else datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")


def csv_rows(items: Iterable[Item]) -> list[Item]:
    """Files, plus the folders that would otherwise not show: empty ones and file/folder clashes."""
    items = list(items)
    has_content = {a for i in items for a in ancestors(key(i.rel))}
    return [i for i in items if not i.is_dir or i.type_clash or key(i.rel) not in has_content]


def header(levels: int) -> list[str]:
    return ["Status", *(f"Level {n}" for n in range(1, levels + 1)), *AFTER_LEVELS]


def write_review_csv(path: str, result: ScanResult, include_conflicts: bool = False) -> str:
    """One row per file (and per empty folder), the folder path split into one column per level,
    then skipped items and scan errors."""
    rows = csv_rows(result.items)
    levels = max((len(i.rel.split(os.sep)) - 1 for i in rows), default=0)
    default = {key(i.rel) for i in default_selection(result.items, include_conflicts)}

    with open(fs_path(path), "w", encoding="utf-8-sig", errors="replace", newline="") as fh:
        writer = csv.writer(fh, delimiter=SEPARATOR)
        writer.writerow(header(levels))
        for item in rows:
            *folders, name = item.rel.split(os.sep)
            writer.writerow([
                item.status.value,
                *(_cell(f) for f in folders),
                *([""] * (levels - len(folders))),
                _cell(name + (os.sep if item.is_dir else "")),
                "" if item.is_dir else human_size(item.size),
                _date(item.src_mtime),
                _date(item.dst_mtime),
                _cell(item.reason),
                "yes" if key(item.rel) in default else "no",
            ])
        # Skipped items and errors carry a full path: it goes in Name, the levels stay empty.
        for status, entries in (("SKIPPED", result.skipped), ("SCAN ERROR", result.errors)):
            for full_path, why in entries:
                writer.writerow([status, *([""] * levels), _cell(full_path), "", "", "", _cell(why), "no"])
    return path
