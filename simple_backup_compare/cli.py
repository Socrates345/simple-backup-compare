"""Command line: compare, review, confirm, stage."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from . import __version__
from .export import REVIEW_NAME, write_review_csv
from .review import (
    default_selection,
    describe,
    edit_selection,
    folder_summary,
    render_tree,
    selectable,
    summary,
)
from .scan import DEFAULT_EXCLUDES, IS_WINDOWS, Item, compare, error_text, fs_path
from .stage import FILES_DIR, UsageError, check_paths, default_out, stage, write_report

EXIT_OK, EXIT_COPY_ERRORS, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130
_LIST_LIMIT = 20
TREE_LIMIT = 50  # more lines than this: a per-folder summary instead of the tree


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="simple-backup-compare",
        description=(
            "Compare a working folder with its backup, show what is new or changed, and after "
            "you confirm, copy only that into a new staging folder that you merge into the "
            "backup by hand. Never writes to the source or the backup."
        ),
    )
    p.add_argument("source", help="the working folder (what the backup should look like)")
    p.add_argument("backup", help="the existing backup folder")
    p.add_argument(
        "--out",
        metavar="FOLDER",
        help="staging folder (default: <backup>_staging_<YYYY-MM-DD_HHMM> next to the backup)",
    )
    p.add_argument(
        "--hash",
        action="store_true",
        help="also compare the content (SHA-256) of files with the same size on both sides; slower",
    )
    p.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="skip names or relative paths matching GLOB on both sides (repeatable); "
        f"always skipped: {', '.join(DEFAULT_EXCLUDES)}",
    )
    p.add_argument(
        "--include-conflicts",
        action="store_true",
        help="also stage files whose backup copy is newer (the source version wins)",
    )
    p.add_argument("--dry-run", action="store_true", help="compare and show, write nothing (no REVIEW.csv either)")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask, stage everything selected")
    p.add_argument("--no-color", action="store_true", help="plain output")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _setup_streams() -> None:
    # Odd file names must never crash the output (redirected output on Windows uses a code page).
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")


def _use_color(no_color: bool) -> bool:
    if no_color or os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return False
    if not IS_WINDOWS:
        return True
    try:  # turn on ANSI colors in the Windows console
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def _scan_progress() -> Callable[[str, int], None] | None:
    if not sys.stderr.isatty():
        return None

    def show(side: str, count: int) -> None:
        print(f"\rScanning {side}: {count:,} items ", end="", file=sys.stderr, flush=True)

    return show


def _print_list(title: str, entries: list[tuple[str, str]]) -> None:
    if not entries:
        return
    print(f"\n{title} ({len(entries):,}):")
    for path, why in entries[:_LIST_LIMIT]:
        print(f"  {path}  ({why})")
    if len(entries) > _LIST_LIMIT:
        print(f"  ... and {len(entries) - _LIST_LIMIT:,} more")


def _review(
    items: list[Item], selected: list[Item], out: str, ask: Callable[[str], str]
) -> list[Item] | None:
    """Ask until the user says yes (returns the selection) or no (returns None)."""
    while True:
        answer = ask(f"\nStage {describe(selected)} into {out}? [y/N/e] ").strip().lower()
        if answer in ("y", "yes"):
            return selected
        if answer != "e":
            return None
        selected, unknown = edit_selection(items, selected, ask=ask)
        if unknown:
            print(f"Not understood, ignored ({len(unknown):,} lines):")
            for line in unknown[:_LIST_LIMIT]:
                print(f"  {line}")
        print(f"Selection: {describe(selected)}")


def main(argv: list[str] | None = None, ask: Callable[[str], str] = input) -> int:
    _setup_streams()
    args = build_parser().parse_args(argv)
    source, backup = os.path.abspath(args.source), os.path.abspath(args.backup)
    try:
        out = os.path.abspath(args.out) if args.out else default_out(backup)
        check_paths(source, backup, out)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    try:
        return _run(args, source, backup, out, ask)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        if os.path.isdir(out):
            print(f"The staging folder is incomplete, delete it: {out}", file=sys.stderr)
        return EXIT_INTERRUPTED


def _open_file(path: str) -> None:
    """Open the review list in its default app (Excel for .csv). Windows only."""
    if IS_WINDOWS:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError as exc:
            print(f"(Couldn't open it: {error_text(exc)})")


def _run(args: argparse.Namespace, source: str, backup: str, out: str, ask: Callable[[str], str]) -> int:
    progress = _scan_progress()
    try:
        result = compare(
            source,
            backup,
            excludes=[*DEFAULT_EXCLUDES, *args.exclude],
            use_hash=args.hash,
            progress=progress,
        )
    except OSError as exc:
        print(f"error: can't read {exc.filename or 'a folder'}: {error_text(exc)}", file=sys.stderr)
        return EXIT_USAGE
    finally:
        if progress:
            print(file=sys.stderr)

    review_csv = None
    if result.items and not args.dry_run:
        try:
            os.makedirs(fs_path(out), exist_ok=True)
            review_csv = write_review_csv(os.path.join(out, REVIEW_NAME), result, args.include_conflicts)
        except OSError as exc:
            print(f"error: can't write the review list in {out}: {error_text(exc)}", file=sys.stderr)
            return EXIT_USAGE

    print(f"Source: {source}\nBackup: {backup}\n")
    tree = render_tree(result.items, color=_use_color(args.no_color))
    if not tree:
        print("No differences.")
    elif len(tree) <= TREE_LIMIT:
        print("\n".join(tree))
    else:
        print(f"Too many differences to list here ({len(tree):,} lines). Files and size per top-level folder:\n")
        print("\n".join(folder_summary(result.items)))
    print("\n" + summary(result))
    _print_list("Skipped", result.skipped)
    _print_list("Scan errors", result.errors)
    if review_csv:
        print(f"\nFull list: {review_csv}")
        if not args.yes and sys.stdin.isatty():
            _open_file(review_csv)
    leftover = f"The staging folder only holds {REVIEW_NAME}: delete {out} when you are done."

    if not selectable(result.items):
        print("\nNothing to stage: the backup already has everything from the source.")
        if review_csv:
            print(leftover)
        return EXIT_OK
    if args.dry_run:
        print(f"\nDry run: nothing was written. Without --dry-run you also get the full list in {REVIEW_NAME}")
        print("(and you can still answer N).")
        return EXIT_OK

    selected = default_selection(result.items, args.include_conflicts)
    if not args.yes:
        try:
            chosen = _review(result.items, selected, out, ask)
        except EOFError:
            chosen = None
        if chosen is None:
            print(f"Cancelled. Nothing was staged. {leftover}")
            return EXIT_OK
        selected = chosen
    if not selected:
        print(f"Nothing selected. Nothing was staged. {leftover}")
        return EXIT_OK

    try:
        # Again: time has passed since the first check. The review list is ours.
        check_paths(source, backup, out, allow=(REVIEW_NAME,))
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    def copy_progress(n: int, total: int) -> None:
        if sys.stderr.isatty():
            print(f"\rStaging: {n:,}/{total:,} ", end="", file=sys.stderr, flush=True)

    outcome = stage(selected, source, out, use_hash=args.hash, progress=copy_progress)
    if sys.stderr.isatty():
        print(file=sys.stderr)
    report = write_report(
        out, source=source, backup=backup, result=result,
        selection=selected, outcome=outcome, use_hash=args.hash,
    )

    print(f"\nStaged {describe(outcome.staged)}.")
    _print_list("Copy errors, not staged", outcome.errors)
    _print_list("Changed during staging", outcome.warnings)
    print(f"\nReport:  {report}")
    print(f"Next:    copy everything inside {os.path.join(out, FILES_DIR)}")
    print(f"         into {backup}")
    print('         and choose "Replace the files in the destination" when Windows asks.')
    return EXIT_COPY_ERRORS if outcome.errors else EXIT_OK
