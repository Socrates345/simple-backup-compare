<div align="center">

# Simple Backup Compare

**See what your backup is missing, approve it, copy it in yourself.**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6)
![MIT](https://img.shields.io/badge/license-MIT-green)

</div>

For anyone who keeps a backup folder by hand. A local page in your browser compares your working folder with the backup, shows what is new, changed, renamed or in conflict, lets you tick what to keep, and copies only that into a separate staging folder with the backup's tree. You paste that folder into the backup yourself, so the tool never writes to your source or your backup.

```mermaid
flowchart LR
    A["Source folder"] --> C["Compare<br/>size + date, optional SHA-256"]
    B["Backup folder"] --> C
    C --> D["Review in the browser<br/>tree + checkboxes<br/>renamed-file detection"]
    D --> E["Staging folder<br/>files\ + REPORT.txt"]
    E --> F["You paste files\ into the backup"]
```

## What it does

- **Compares** both folders recursively: `NEW`, `MODIFIED` (other size, or the source copy is more than 2 s newer), `MODIFIED (small)` (a size difference of at most 0.1 % on files of 1 MB or more, usually a tag edit), `CONFLICT` (the backup copy is newer), `ONLY IN BACKUP`.
- **Reads Android phones:** pick a phone folder with **Phone…**, as the source or as the backup. Only what you tick is copied from it, and nothing is written to it. Files are compared by size only.
- **Lets you review** in a tree with checkboxes, status filters, search and live totals. `NEW` and `MODIFIED` are ticked at first; small changes and conflicts wait for you.
- **Finds renamed and moved files:** the "Only in backup" tab compares those files by content (SHA-256, same-size files only) with the source. A `NEW` file that is just a renamed copy isn't ticked, and the report lists the renames to do by hand.
- **Stages** only what you ticked, into `<source>_staging_<date>\files` (next to the source, so the slow backup drive is written only once; checked for free space first), with the same folder tree as the backup and the original file dates.
- **Writes a report** (`REPORT.txt`) next to `files\`: what was staged, left out, in conflict, renamed, only in the backup, skipped.
- **Leaves the backup alone:** nothing in the backup is ever deleted, moved or changed by the tool.
- **Stays private:** the page is served by Python itself on `127.0.0.1` with a random token, and loads nothing from the internet.

## Setup

Python 3.10 or newer. Nothing to install: only the standard library is used.

## Daily use

```powershell
cd <folder where you cloned simple-backup-compare>
python -m simple_backup_compare
```

The page opens in your browser. Pick the source and the backup, **Compare**, tick what you want, **Stage**. Then open the staging folder's `files\`, press Ctrl+A, copy, paste into the backup, and choose **Replace the files in the destination**. Do the renames the report lists, and delete the staging folder.

**With a phone:** plug it in, unlock it, choose **File transfer** on it, then use **Phone…** instead of **Browse…**. Listing is slow (38 s per 1,000 items in our test), so pick the smallest folder you need.

Keep the terminal window open while you use the page. **Quit** on the page (or Ctrl+C) stops it.

Tests (the page's logic test also runs if Node.js is installed):

```powershell
python -m unittest discover -s tests
```

## Docs

| | |
| --- | --- |
| [How it works](docs/how-it-works.md) | The statuses and small changes, both tabs, renamed-file detection, the staging folder, privacy and safety, what is skipped, limits |
| [Changelog](CHANGELOG.md) | What changed in each version |

## Sources

- [Python standard library](https://docs.python.org/3/library/): `os.scandir`, `shutil.copy2`, `hashlib`, `http.server` (the page), `tkinter` (the folder dialog).
- [Windows Shell objects](https://learn.microsoft.com/en-us/windows/win32/shell/shell): [BrowseForFolder](https://learn.microsoft.com/en-us/windows/win32/shell/ishelldispatch-browseforfolder), [CopyHere](https://learn.microsoft.com/windows/desktop/shell/folder-copyhere) and [System.FileName](https://learn.microsoft.com/en-us/windows/win32/properties/props-system-filename), used through Windows PowerShell 5.1 to read phones.
- [Node.js](https://nodejs.org/): optional, only to run the test of the page's logic (`tests/ui_logic.test.mjs`).
- [Robocopy](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/robocopy) and [FreeFileSync](https://freefilesync.org/): both sync straight into the backup (robocopy's `/L` only lists). This tool stops before that step and leaves the final copy to you.

## License

MIT, see [LICENSE](LICENSE).
