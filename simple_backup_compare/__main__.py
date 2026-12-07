"""python -m simple_backup_compare: start the page and open it in the browser."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .ui import serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="simple-backup-compare",
        description="Opens the page in your browser. Keep this window open while you use it.",
    )
    parser.add_argument("--no-browser", action="store_true", help="only print the page's address")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    return serve(open_browser=not args.no_browser)


if __name__ == "__main__":
    sys.exit(main())
