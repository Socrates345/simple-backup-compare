# How it works

## Starting it

```powershell
python -m simple_backup_compare
```

The terminal prints the page's address and opens it in your default browser. Keep the terminal open while you use it. Stop with **Quit** on the page or Ctrl+C in the terminal. `--no-browser` only prints the address.

## The start screen

- **Source and backup:** type, paste (quotes from Explorer's "Copy as path" are removed), or **Browse…** for the Windows folder dialog.
- **Phone…** (Windows only) for a folder on an Android phone: see [Phones](#phones).
- **Look for renamed and moved files** (on by default): see [The Only in backup tab](#the-only-in-backup-tab).
- **Also compare the content** (off by default): see SHA-256 below.
- **Skip these:** patterns, one per line. See [What is skipped](#what-is-skipped).
- **Staging folder:** leave empty for the default.

## The statuses

Each path is compared between the source and the backup. On Windows the comparison ignores case, like Windows does.

| Status | When | Ticked at first |
| --- | --- | --- |
| `NEW` | In the source, not in the backup | Yes, unless it is a renamed copy of a backup file |
| `MODIFIED` | On both sides, and the size differs, or the source copy is more than 2 s newer | Yes |
| `MODIFIED (small)` | Like `MODIFIED`, but the size differs only a little on a big file (see below) | No |
| `CONFLICT` | On both sides, and the backup copy is more than 2 s newer. Also a file on one side and a folder with the same name on the other | No |
| `ONLY IN BACKUP` | In the backup, not in the source: shown on its own tab | Never staged |

- **2 s tolerance:** dates closer than 2 seconds count as equal, because FAT/exFAT drives (most USB sticks and SD cards) store times in 2-second steps.
- **Small changes:** a size difference of at most 0.1 % of the file size, on files of 1 MB or more (fixed in `SmallRule`, `simple_backup_compare/scan.py`). On a media file that is usually an edited tag or cover, so it is listed but not ticked. Files under 1 MB are never "small", so a real edit to a document always shows as `MODIFIED`. A small change where the backup copy is newer is a `CONFLICT`.
- **SHA-256:** with "Also compare the content", files with the same size on both sides are also compared by content. Same content means unchanged, even if the dates differ. Different content means `MODIFIED`, or `CONFLICT` if the backup copy is newer. It reads both copies in full, so it is slow on big folders.
- **Folders:** only their existence is compared, not their dates. A new folder with files in it is created when its files are staged. An empty new folder can be staged on its own.
- **File vs folder clash:** shown as `CONFLICT` without a checkbox, never staged. Nothing below that path is compared. Sort it out by hand.

## The To stage tab

A tree with checkboxes.

- Folders are collapsed when there are more than 300 rows, expanded otherwise. **Expand all** / **Collapse all**.
- A folder's row shows how many files under it have each status, and their size. Its checkbox ticks or unticks every file under it that is currently shown (half-filled when some are ticked).
- Click a file row to tick or untick it.
- Status chips filter what is shown. The search box matches file and folder names (case-insensitive) and expands everything that matches.
- **Tick shown** / **Untick shown** act on what the filters and search show. **Reset** goes back to what was ticked at first.
- The bottom bar shows what is ticked (files, size, conflicts) and the staging folder, which you can change.
- At most 3,000 rows are drawn at once. Above that, narrow it down with filters or search.

## The Only in backup tab

Files that are in the backup but not in the source. Nothing on this tab is ever deleted, moved or changed: it only tells you what happened to them.

With **Look for renamed and moved files** (or the **Detect renamed and moved files** button on the tab), each of these files is compared with every source file of exactly the same size, by SHA-256. Only same-size files are read, so this is quick even on big folders.

| Result | Meaning | What happens |
| --- | --- | --- |
| Renamed / moved | Same content as a `NEW` source file | That `NEW` file is not ticked (its content is already in the backup) and shows "already in the backup as …". `REPORT.txt` lists `old -> new`: rename or move it in the backup by hand. Tick the `NEW` file if you'd rather have a fresh copy |
| Extra copy | Same content as a source file the backup already has (or will have) | The backup holds a second copy. Listed, not touched |
| No copy in source | No source file with the same content | Probably deleted in the source, or changed and renamed at the same time. Listed, not touched |
| Not checked | Detection hasn't run | Click **Detect renamed and moved files** |

- **One pairing per file:** each `NEW` file is paired with at most one backup file. A second backup file with the same content becomes an "extra copy".
- **Empty files** are never matched: every empty file has the same content.
- **Renamed and changed at once:** a file that was renamed and also edited has different content, so it shows as "No copy in source" plus a `NEW` file.

## The staging folder

By default it is `<source>_staging_<YYYY-MM-DD_HHMM>`, next to the source (then `_2`, `_3`… if that name is taken). The source is usually on the fast internal disk, while the backup is often an external or network drive: staging there would write every file to the slow drive twice.

```text
Source_staging_2026-12-07_0913\
├── files\        same tree as the backup: copy its content into the backup
└── REPORT.txt    what was staged, left out, in conflict, renamed, only in the backup, skipped
```

- **Same names as the backup:** a `MODIFIED` file is staged under the backup's spelling of its path, so the merge replaces that exact file.
- **Dates kept:** files are copied with `shutil.copy2`, which keeps the modified date, so after the merge a new compare finds them equal.
- **Free space:** before copying, the total size of what is ticked is checked against the free space on the staging folder's drive. If it doesn't fit, nothing is copied. If the drive fills up anyway, copying stops and the files not copied are listed under copy errors.
- **Checked copies:** each copy's size is checked. With "Also compare the content" its SHA-256 is checked too. A file that fails is removed from `files\` and listed under copy errors.
- **Files that change during staging:** a file whose size or date changed since the scan is staged as it is now, and listed under "changed during staging".

To merge, open `files\`, select everything (Ctrl+A), copy it, paste it into the backup, and choose **Replace the files in the destination** when Windows asks. Then do the renames listed in the report, and delete the staging folder.

## Phones

Explorer shows an Android phone under "This PC", but it isn't a real folder (it uses MTP), so the normal folder dialog and Python can't open it. **Phone…** reads it through Windows' own Shell interface, with the PowerShell 5.1 that ships with Windows (`simple_backup_compare/phone.ps1`).

Plug the phone in, unlock it, choose **File transfer** on it, and keep it unlocked. One of the two folders can be on a phone, not both. The path looks like `This PC\<phone>\<storage>\DCIM`. You can also type it, always starting with `This PC`, even if your Windows uses another language.

- **Compared by size only:** same path and same size means unchanged, whatever the dates. An edit that keeps exactly the same size is missed.
- **Different size:** the usual statuses. If the phone gives no date, the file is a `CONFLICT`, so it isn't ticked.
- **Off with a phone:** SHA-256 and renamed-file detection, because they would read whole files from the phone. A renamed file shows as `NEW` plus `ONLY IN BACKUP`.
- **Speed:** listing took 38 s per 1,000 items in our test. Skip patterns help: an excluded folder isn't entered.
- **Staging folder:** for a phone source, the default is `<user folder>\<name>_staging_<date>`.
- **Copying:** each file lands in `.incoming` inside the staging folder, its size is checked, then it is moved to its place in `files\` with the phone's date. `.incoming` is deleted at the end.
- **Lost connection:** if the phone is unplugged or locked during the scan, the comparison stops with an error instead of showing files as missing. During staging, the files not copied are listed under copy errors.
- **Skipped and listed:** names Windows can't store (`:`, `?`, `CON`…) and items with the same name in the same folder. Files without a size are listed as scan errors.
- **Not seen:** files that Windows itself doesn't show on the phone.
- **Phone as the backup:** the tool never writes to the phone, you paste `files\` there yourself. Compare again afterwards to check that everything arrived.

## Privacy and safety

- The page is served by Python's own web server on `127.0.0.1` only (not reachable from the network), on a port the system picks.
- Every request needs a random token created at start-up (it is in the printed address). Requests whose `Host` or `Origin` isn't this local address are refused, so other websites open in the browser can't use it.
- The page loads nothing from the internet. A Content-Security-Policy allows only its own script and style, and connections only back to itself. File names are always inserted as text, never as HTML.
- **Browse…** runs the folder dialog with Python's `tkinter`, which the python.org Windows installer includes by default. Without it, type or paste the path.
- **The token in the address** ends up in your browser history. It is only valid while that run of the tool is open: each start creates a new one.
- **Where the staging folder goes:** by default it sits next to the source. If the source is in a cloud-synced folder (OneDrive…) or on a shared drive, the staged copies and `REPORT.txt` go there too. The report lists full paths, including the source path, which usually contains your Windows user name. Pick another staging folder if that matters.
- **Links swapped in after the scan:** just before copying, each file and every folder above it in the source is checked again. If one has become a link or junction since the scan, that file is not copied (it would copy whatever the link points at) and is listed under copy errors.

Nothing is ever written to the source or the backup. Comparing or staging is refused when:

- the source or the backup folder doesn't exist
- they are the same folder, or one is inside the other
- the staging folder is inside the source or the backup, or contains one of them
- the staging folder already exists and isn't empty
- the source is a drive or share root (`E:\`) and no staging folder is given
- the staging folder's drive doesn't have room for what is ticked (staging only)

These checks run again just before staging.

## What is skipped

- **Always** (on both sides): `Thumbs.db`, `desktop.ini`, `$RECYCLE.BIN`, `System Volume Information`, `~$*` (Office lock files).
- **Your patterns** match a name (`node_modules`, `*.tmp`) or a relative path with `/` (`Projects/build`). On Windows they ignore case. An excluded folder isn't entered.
- **Symlinks and junctions** are not followed. They are listed as skipped, and nothing at that path is compared on either side.
- **Unreadable folders** are listed as scan errors, and nothing below them is compared, so they can't show up as `NEW` by mistake.

## Limits

- **Disk space:** the staging folder is a full copy of what is staged.
- **Cloud files:** OneDrive "online-only" files are downloaded when they are hashed or staged.
- **What is copied:** file content and dates only. Permissions (ACLs) and alternate data streams are not copied.
