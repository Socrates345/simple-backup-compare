"""Find out what happened to files that are only in the backup: renamed, moved, or deleted.

A backup-only file is compared with the source files of exactly the same size, by SHA-256.
Only same-size files are read, so this stays fast. Nothing is written.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from .scan import ScanResult, Status, error_text, file_hash, fs_path, key, sort_key


class Kind(Enum):
    RENAMED = "RENAMED"  # same content as a NEW source file: renamed or moved in the source
    DUPLICATE = "DUPLICATE"  # same content as a source file the backup already has: an extra copy
    NO_MATCH = "NO MATCH"  # no source file with the same content: deleted in the source?


@dataclass(frozen=True)
class Clone:
    backup_rel: str
    kind: Kind
    source_rel: str | None = None
    note: str = ""


def detect_clones(
    result: ScanResult,
    source: str,
    backup: str,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[list[Clone], list[tuple[str, str]]]:
    """One Clone per backup-only file, and the files that couldn't be read."""
    only = [i for i in result.items if i.status is Status.ONLY_IN_BACKUP and not i.is_dir]
    by_size: dict[int, list[str]] = defaultdict(list)
    for entry in result.source_files:
        by_size[entry.size].append(entry.rel)
    for rels in by_size.values():
        rels.sort(key=sort_key)
    new_files = {key(i.rel) for i in result.items if i.status is Status.NEW and not i.is_dir}

    errors: list[tuple[str, str]] = []
    hashes: dict[str, str | None] = {}

    def digest(root: str, rel: str) -> str | None:
        path = os.path.join(root, rel)
        if path not in hashes:
            try:
                hashes[path] = file_hash(fs_path(path))
            except OSError as exc:
                errors.append((path, f"can't read: {error_text(exc)}"))
                hashes[path] = None
        return hashes[path]

    claimed: set[str] = set()
    clones: list[Clone] = []
    for n, item in enumerate(only, 1):
        if progress:
            progress(n, len(only))
        if item.size == 0:
            clones.append(Clone(item.rel, Kind.NO_MATCH, note="empty file, not compared"))
            continue
        candidates = by_size.get(item.size, [])
        wanted = digest(backup, item.rel) if candidates else None
        matches = [c for c in candidates if wanted is not None and digest(source, c) == wanted]
        if not matches:
            note = "" if wanted is not None or not candidates else "couldn't be read"
            clones.append(Clone(item.rel, Kind.NO_MATCH, note=note))
            continue
        # A NEW source file not already paired: the file was renamed or moved.
        fresh = [c for c in matches if key(c) in new_files and key(c) not in claimed]
        if fresh:
            claimed.add(key(fresh[0]))
            clones.append(Clone(item.rel, Kind.RENAMED, fresh[0]))
        else:
            # Same content is still in the source (and that copy is or will be in the backup).
            existing = [c for c in matches if key(c) not in new_files] or matches
            clones.append(Clone(item.rel, Kind.DUPLICATE, existing[0]))
    return clones, errors
