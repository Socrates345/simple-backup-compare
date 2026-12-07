"""Show the differences and let the user pick what gets staged."""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .scan import IS_WINDOWS, Item, ScanResult, Status, ancestors, key

LABELS = {
    Status.NEW: "+ NEW",
    Status.MODIFIED: "~ MOD",
    Status.CONFLICT: "! CONFLICT",
    Status.ONLY_IN_BACKUP: "- ONLY IN BACKUP",
}
_COLORS = {Status.NEW: "32", Status.MODIFIED: "33", Status.CONFLICT: "31", Status.ONLY_IN_BACKUP: "90"}
_LABEL_WIDTH = max(len(v) for v in LABELS.values()) + 2
_INDENT = "    "

# Tags of the review list (tab-separated from the path).
_TAGS = {Status.NEW: "NEW", Status.MODIFIED: "MOD", Status.CONFLICT: "CONFLICT"}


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
    """Items that can be staged: files that are NEW / MOD / CONFLICT, and new folders that are empty.

    A new folder with content needs no line of its own: staging its files creates it.
    """
    items = list(items)
    full = _new_dirs_with_content(items)
    return [i for i in items if i.stageable and not (i.is_dir and key(i.rel) in full)]


def default_selection(items: Iterable[Item], include_conflicts: bool = False) -> list[Item]:
    return [i for i in selectable(items) if i.status is not Status.CONFLICT or include_conflicts]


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


def _detail(row: Row) -> str:
    i = row.item
    if i.is_dir and i.status in (Status.NEW, Status.ONLY_IN_BACKUP):
        if row.files:
            return f"{plural(row.files, 'file')}, {human_size(row.size)}"
        return "empty folder"
    parts = [] if i.is_dir else [human_size(i.size)]
    if i.reason:
        parts.append(i.reason)
    return ", ".join(parts)


def render_tree(items: Iterable[Item], color: bool = False) -> list[str]:
    lines: list[str] = []
    prev: list[str] = []
    for row in collapse(items):
        i = row.item
        parts = i.rel.split(os.sep)
        parents = parts[:-1]
        common = 0
        while common < min(len(parents), len(prev)) and parents[common] == prev[common]:
            common += 1
        for depth in range(common, len(parents)):
            lines.append(" " * _LABEL_WIDTH + _INDENT * depth + parents[depth] + os.sep)
        label = LABELS[i.status].ljust(_LABEL_WIDTH)
        if color:
            label = f"\033[{_COLORS[i.status]}m{label}\033[0m"
        name = parts[-1] + (os.sep if i.is_dir else "")
        detail = _detail(row)
        lines.append(f"{label}{_INDENT * len(parents)}{name}" + (f"  ({detail})" if detail else ""))
        prev = parents
    return lines


TOP_LEVEL_FILES = "(files at the top level)"


def folder_summary(items: Iterable[Item], limit: int = 50) -> list[str]:
    """One line per top-level folder: file count and size per status."""
    groups: dict[str, dict[Status, list[int]]] = {}
    for i in items:
        parts = i.rel.split(os.sep)
        name = TOP_LEVEL_FILES if len(parts) == 1 and not i.is_dir else parts[0] + os.sep
        cells = groups.setdefault(name, {s: [0, 0] for s in LABELS})
        if not i.is_dir or (i.status is Status.CONFLICT):
            cells[i.status][0] += 1
            cells[i.status][1] += 0 if i.is_dir else i.size
    order = sorted((g for g in groups if g != TOP_LEVEL_FILES), key=str.casefold)
    if TOP_LEVEL_FILES in groups:
        order.append(TOP_LEVEL_FILES)

    def cell(count: int, size: int) -> str:
        return f"{count:,} ({human_size(size)})" if count else "-"

    table = [["Folder", *(s.value for s in LABELS)]]
    table += [[g, *(cell(*groups[g][s]) for s in LABELS)] for g in order[:limit]]
    widths = [max(len(row[c]) for row in table) for c in range(len(table[0]))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in table]
    if len(order) > limit:
        lines.append(f"... and {len(order) - limit:,} more folders")
    return lines


def summary(result: ScanResult) -> str:
    def files(status: Status) -> list[Item]:
        return [i for i in result.items if i.status is status and not i.is_dir]

    new, mod, _, only = (files(s) for s in LABELS)
    parts = [
        f"New: {plural(len(new), 'file')} ({human_size(sum(i.size for i in new))})",
        f"Modified: {plural(len(mod), 'file')} ({human_size(sum(i.size for i in mod))})",
        f"Conflicts: {len(result.of(Status.CONFLICT)):,}",
        f"Only in backup: {plural(len(only), 'file')}",
        f"Unchanged: {result.unchanged:,}",
    ]
    empty_new = [i for i in selectable(result.items) if i.is_dir]
    if empty_new:
        parts.insert(1, f"New empty folders: {len(empty_new):,}")
    return " | ".join(parts)


# ---------------------------------------------------------------- review list

_HEADER = """\
# simple-backup-compare: review list
#
# Every line below is one item that will be staged.
#   Delete a line to leave that item out.
#   Lines starting with # are ignored.
#   A CONFLICT line means the backup copy is newer. To stage the source
#   version anyway, remove the "# " in front of its line.
#
# Save this file, close it, then go back to the terminal.
"""


def write_review_list(path: str, items: Iterable[Item], selected: Iterable[Item]) -> None:
    chosen = {key(i.rel) for i in selected}
    lines = [_HEADER]
    for i in selectable(items):
        rel = i.rel + (os.sep if i.is_dir else "")
        line = f"{_TAGS[i.status]}\t{rel}"
        if i.status is Status.CONFLICT:
            lines.append(f"#   ({i.reason})")
        lines.append(line if key(i.rel) in chosen else f"# {line}")
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(os.linesep.join(lines) + os.linesep)


def read_review_list(path: str, items: Iterable[Item]) -> tuple[list[Item], list[str]]:
    """Return (selection, lines that were not understood)."""
    by_key = {key(i.rel): i for i in selectable(items)}
    picked: dict[str, Item] = {}
    unknown: list[str] = []
    with open(path, encoding="utf-8-sig", errors="surrogateescape") as fh:
        for raw in fh:
            line = raw.rstrip("\r\n").lstrip(" ")
            if not line.strip() or line.startswith("#"):
                continue
            tag, sep, rel = line.partition("\t")
            if sep and tag.strip() in _TAGS.values():
                rel = rel.rstrip("/" + os.sep)
                item = by_key.get(key(rel))
                if item is not None:
                    picked[key(rel)] = item
                    continue
            unknown.append(line)
    order = {key(i.rel): n for n, i in enumerate(by_key.values())}
    return sorted(picked.values(), key=lambda i: order[key(i.rel)]), unknown


def _open_editor(path: str, ask: Callable[[str], str]) -> None:
    if IS_WINDOWS:
        # Windows 11 Notepad can return at once (it opens a tab in a running window),
        # so don't rely on the process: wait for the user instead.
        subprocess.Popen(["notepad.exe", path])
        ask("Edit the list in Notepad, save it, then press Enter here... ")
        return
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if editor:
        subprocess.run([*shlex.split(editor), path], check=False)
    else:
        ask(f"Edit {path}, save it, then press Enter here... ")


def edit_selection(
    items: list[Item],
    selected: list[Item],
    *,
    ask: Callable[[str], str] = input,
    temp_dir: str | None = None,
    opener: Callable[[str, Callable[[str], str]], None] = _open_editor,
) -> tuple[list[Item], list[str]]:
    """Let the user edit the selection as a text file. The file is deleted afterwards."""
    fd, path = tempfile.mkstemp(prefix="simple-backup-compare-", suffix=".txt", dir=temp_dir)
    os.close(fd)
    try:
        write_review_list(path, items, selected)
        opener(path, ask)
        return read_review_list(path, items)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
