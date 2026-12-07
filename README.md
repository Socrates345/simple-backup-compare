<div align="center">

# Simple Backup Compare

**See what your backup is missing, approve it, copy it in yourself.**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![Windows](https://img.shields.io/badge/platform-Windows-0078D6)
![MIT](https://img.shields.io/badge/license-MIT-green)

</div>

A command-line tool for anyone who keeps a backup folder by hand. It compares your working folder with the backup, shows what is new, changed or in conflict, and, once you say yes, copies only those files into a separate staging folder with the backup's tree. You paste that folder into the backup yourself, so the tool never writes to your source or your backup.

```mermaid
flowchart LR
    A["Source folder"] --> C["Compare<br/>size + date, optional SHA-256"]
    B["Backup folder"] --> C
    C --> D["Review<br/>terminal + REVIEW.csv in Excel<br/>y / N / e = edit list"]
    D --> E["Staging folder<br/>files\ + REPORT.txt"]
    E --> F["You paste files\ into the backup"]
```

## What it does

- **Compares** both folders recursively: `+ NEW`, `~ MOD` (other size, or the source copy is more than 2 s newer), `! CONFLICT` (the backup copy is newer), `- ONLY IN BACKUP`.
- **Lets you review** before anything is copied. The terminal shows a tree, or one line per top-level folder when there are more than 50 lines. The full list goes to `REVIEW.csv` for Excel: one row per file, its folders split into one column per level, size, dates, reason. Then a yes/no question; `e` opens the list in Notepad so you can drop items or add conflicts.
- **Stages** only what you approved, into `<backup>_staging_<date>\files`, with the same folder tree as the backup and the original file dates.
- **Writes a report** (`REPORT.txt`) next to `files\` and `REVIEW.csv`: what was staged, left out, in conflict, only in the backup, skipped.
- **Leaves the backup alone:** items that are only in the backup are listed, never deleted. Conflicts are not staged unless you ask.

## Setup

Python 3.10 or newer. Nothing to install: the tool uses only the standard library.

```powershell
cd <folder where you cloned simple-backup-compare>
python -m simple_backup_compare --help
```

## Daily use

```powershell
python -m simple_backup_compare "<source folder>" "<backup folder>"              # compare, review, stage
python -m simple_backup_compare "<source folder>" "<backup folder>" --dry-run    # compare and show only, no REVIEW.csv
python -m simple_backup_compare "<source folder>" "<backup folder>" --hash       # also compare file content
python -m simple_backup_compare "<source folder>" "<backup folder>" --exclude node_modules --exclude "*.tmp"
python -m simple_backup_compare "<source folder>" "<backup folder>" --out "<staging folder>"
python -m simple_backup_compare "<source folder>" "<backup folder>" --include-conflicts
python -m simple_backup_compare "<source folder>" "<backup folder>" --yes        # no question
```

Then open the staging folder's `files\`, press Ctrl+A, copy, paste into the backup, and choose **Replace the files in the destination**. Delete the staging folder when you are done.

Tests:

```powershell
python -m unittest discover -s tests
```

## Docs

| | |
| --- | --- |
| [How it works](docs/how-it-works.md) | The comparison rules, review and `REVIEW.csv`, the staging folder, safety checks, excludes, exit codes, limits |

## Sources

- [Python standard library](https://docs.python.org/3/library/): `os.scandir`, `shutil.copy2`, `hashlib`, `argparse`.
- [Robocopy](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/robocopy) and [FreeFileSync](https://freefilesync.org/): both sync straight into the backup (robocopy's `/L` only lists). This tool stops before that step and leaves the final copy to you.

## License

MIT, see [LICENSE](LICENSE).
