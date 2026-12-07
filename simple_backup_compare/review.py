"""What can be staged, what is ticked by default, and how to word it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .scan import Item, Status, ancestors, key


def human_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    raise AssertionError("unreachable")


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------- selection


def _new_dirs_with_content(items: Iterable[Item]) -> set[str]:
    full: set[str] = set()
    for i in items:
        if i.status is Status.NEW:
            full.update(ancestors(key(i.rel)))
    return full


def selectable(items: Iterable[Item]) -> list[Item]:
    """Items that can be staged: files that are NEW / MODIFIED / MODIFIED (small) / CONFLICT, and new
    folders that are empty.

    A new folder with content needs no line of its own: staging its files creates it.
    """
    items = list(items)
    full = _new_dirs_with_content(items)
    return [i for i in items if i.stageable and not (i.is_dir and key(i.rel) in full)]


def default_selection(items: Iterable[Item]) -> list[Item]:
    """Ticked at first: NEW and MODIFIED. Small changes and conflicts wait for the user."""
    return [i for i in selectable(items) if i.status in (Status.NEW, Status.MODIFIED)]


def describe(selection: Iterable[Item]) -> str:
    files = [i for i in selection if not i.is_dir]
    dirs = sum(1 for i in selection if i.is_dir)
    text = f"{plural(len(files), 'file')} ({human_size(sum(i.size for i in files))})"
    if dirs:
        text += f" and {plural(dirs, 'empty folder')}"
    return text


# ---------------------------------------------------------------- tree


@dataclass
class Row:
    item: Item
    files: int = 0  # for a collapsed folder: files under it
    size: int = 0


def collapse(items: Iterable[Item]) -> list[Row]:
    """One row per item, except that a folder that is NEW (or ONLY IN BACKUP) as a whole
    becomes one row with its file count and size."""
    items = list(items)
    whole = {
        key(i.rel): i.status
        for i in items
        if i.is_dir and i.status in (Status.NEW, Status.ONLY_IN_BACKUP)
    }
    rows: dict[str, Row] = {}
    order: list[str] = []
    for i in items:
        k = key(i.rel)
        top = None
        for a in ancestors(k):
            if whole.get(a) is i.status:
                top = a  # keep going: we want the topmost one
        if top is None:
            rows[k] = Row(i)
            order.append(k)
        elif not i.is_dir:
            rows[top].files += 1
            rows[top].size += i.size
    return [rows[k] for k in order]
