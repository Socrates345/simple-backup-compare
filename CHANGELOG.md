# Changelog

## Unreleased

- **Android phones:** a **Phone…** button picks a folder on a phone (MTP) as the source or the backup. It is listed without copying anything, and only the ticked files are copied from it. Compared by size only; no SHA-256 and no renamed-file detection. The default staging folder for a phone source is in the user folder.
- **Default staging folder** is now created next to the source (`<source>_staging_<date>`) instead of next to the backup. The backup is often an external or network drive, so staging there meant writing every file to it twice.
- **Free space check** before staging: refused if the ticked files don't fit on the staging folder's drive. If the drive fills up anyway, copying stops and the rest is listed under copy errors.

## 1.0.0 (2026-12-07)

First release.

- **Browser page** served by Python's own `http.server` on `127.0.0.1`: pick the source and the backup (with the Windows folder dialog), compare, review, stage. Start it with `python -m simple_backup_compare`.
- **Statuses:** `NEW`, `MODIFIED`, `MODIFIED (small)` (a size difference of at most 0.1 % on files of 1 MB or more, not ticked at first), `CONFLICT` (the backup copy is newer), `ONLY IN BACKUP`.
- **To stage tab:** a tree with checkboxes, status filters, search and live totals.
- **Only in backup tab:** renamed and moved files are found by content (SHA-256, same-size files only). A `NEW` file that is a renamed copy isn't ticked, and the report lists the renames to do by hand.
- **Staging folder** with the backup's tree and the original file dates, plus `REPORT.txt`. Nothing is ever written to the source or the backup.
- **Privacy and safety:** random session token, `Host`/`Origin` checks, strict Content-Security-Policy, nothing loaded from the internet, file names always shown as text. Links are never followed, also when one appears between the scan and the copy.
- **No dependencies:** Python 3.10+ standard library only.
