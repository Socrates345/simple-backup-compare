# How it works

## The four statuses

Each path is compared between the source and the backup. On Windows the comparison ignores case, like Windows does.

| Status | When | Staged by default |
| --- | --- | --- |
| `+ NEW` | In the source, not in the backup | Yes |
| `~ MOD` | On both sides, and the size differs, or the source copy is more than 2 s newer | Yes |
| `! CONFLICT` | On both sides, and the backup copy is more than 2 s newer. Also when one side has a file and the other a folder with the same name | No |
| `- ONLY IN BACKUP` | In the backup, not in the source (deleted or renamed) | Never: only listed |

- **2 s tolerance:** dates closer than 2 seconds count as equal, because FAT/exFAT drives (most USB sticks and SD cards) store times in 2-second steps.
- **`--hash`:** files with the same size on both sides are also compared by SHA-256 content. Same content means unchanged, even if the dates differ. Different content means `MOD`, or `CONFLICT` if the backup copy is newer. It reads both copies in full, so it is slow on big folders.
- **Folders:** only their existence is compared, not their dates. A new folder with files in it is created when its files are staged. An empty new folder is staged on its own.
- **File vs folder clash:** shown as `CONFLICT` and never staged, even with `--include-conflicts`. Nothing below that path is compared. Sort it out by hand.

## Review

Right after the scan, the staging folder is created with one file in it, `REVIEW.csv`, the full list of differences. On Windows it opens in Excel by default (not with `--yes`, and not when the input is piped).

The terminal shows a tree. A folder that is new as a whole (or exists only in the backup) is one line with its file count and size. If the tree is longer than 50 lines, the terminal shows one line per top-level folder instead, with the file count and size per status, and the details are only in `REVIEW.csv`. Then it asks:

```text
Stage 12 files (3.4 MB) and 1 empty folder into D:\Backup_staging_2026-12-07_0913? [y/N/e]
```

- **`y`** stages the selection.
- **Anything else (or Enter)** cancels, and nothing is written.
- **`e`** opens the selection as a text file in Notepad (`$VISUAL` / `$EDITOR` elsewhere):

```text
NEW	Photos\2026\img_001.jpg
MOD	Notes\todo.txt
#   (backup copy is newer)
# CONFLICT	Budget.xlsx
```

- Delete a line to leave that item out.
- Remove the `# ` in front of a `CONFLICT` line to stage the source version anyway.
- Tag and path are separated by a tab. Lines the tool can't match are listed and ignored.
- Save, close, and press Enter in the terminal (Windows 11 Notepad can open as a tab in an existing window, so the tool waits for Enter, not for Notepad to close). The new totals are shown, and the question is asked again.

The list is a temporary file in your temp folder and is deleted afterwards.

If you cancel (or nothing can be staged), the staging folder is left with only `REVIEW.csv` in it, and the tool tells you to delete it. If there are no differences at all, nothing is created.

### REVIEW.csv

One row per file, then skipped items and scan errors. Unchanged files are not listed. A folder gets its own row only when nothing below it is listed: an empty folder, or a file/folder clash.

| Column | Content |
| --- | --- |
| Status | `NEW`, `MOD`, `CONFLICT`, `ONLY IN BACKUP`, `SKIPPED`, `SCAN ERROR` |
| Level 1, Level 2, … | The folders above the file, one per column (as many columns as the deepest path). Empty for files at the top level |
| Name | File name. A folder ends with `\`. For skipped items and errors, the full path |
| Size | Readable size (`2.1 MB`), empty for folders |
| Source modified, Backup modified | `YYYY-MM-DD HH:MM:SS`, empty when the side doesn't have it |
| Reason | Why it is `MOD` or `CONFLICT` |
| Staged | Staged by default: `yes` / `no` |

- **For Excel:** `;` as the separator (what Excel expects with European regional settings) and UTF-8 with a BOM, so accented names display correctly. With English regional settings Excel puts everything in column A; use Data > From Text/CSV and pick `;`.
- **Safe with odd names:** a cell that starts with `=`, `+`, `-` or `@` gets a leading `'`, so Excel shows a file named `=HYPERLINK(...)` as text and doesn't run it as a formula.
- **A snapshot:** it shows the selection before review. Changes you make with `e` are recorded in `REPORT.txt`.
- **Numbers and dates:** when you open it with a double-click, Excel may convert folder or file names that look like numbers or dates (`06` becomes `6`). Data > From Text/CSV, with those columns set to Text, keeps them exactly.

## The staging folder

By default it is `<backup>_staging_<YYYY-MM-DD_HHMM>`, next to the backup (then `_2`, `_3`… if that name is taken). `--out` sets another one.

```text
Backup_staging_2026-12-07_0913\
├── REVIEW.csv    every difference, written before you answer
├── files\        same tree as the backup: copy its content into the backup
└── REPORT.txt    what was staged, left out, in conflict, only in the backup, skipped
```

- **Same names as the backup:** a `MOD` file is staged under the backup's spelling of its path, so the merge replaces that exact file.
- **Dates kept:** files are copied with `shutil.copy2`, which keeps the modified date, so after the merge a new compare finds them equal.
- **Checked copies:** each copy's size is checked. With `--hash` its SHA-256 is checked too. A file that fails is removed from `files\` and listed under copy errors.
- **Files that change during staging:** a file whose size or date changed since the scan is staged as it is now, and listed under "changed during staging".

To merge, open `files\`, select everything (Ctrl+A), copy it, paste it into the backup, and choose **Replace the files in the destination** when Windows asks.

## Safety

Nothing is ever written to the source or the backup. The tool refuses to run (exit code 2) when:

- the source or the backup folder doesn't exist
- they are the same folder, or one is inside the other
- the staging folder is inside the source or the backup, or contains one of them
- the staging folder already exists and isn't empty (just before staging, the `REVIEW.csv` the tool wrote itself is allowed)
- the backup is a drive or share root (`E:\`) and no `--out` is given

These checks run again just before staging.

## What is skipped

- **Default excludes** (on both sides): `Thumbs.db`, `desktop.ini`, `$RECYCLE.BIN`, `System Volume Information`, `~$*` (Office lock files).
- **`--exclude GLOB`** (repeatable) matches a name (`node_modules`, `*.tmp`) or a relative path with `/` (`Projects/build`). On Windows it ignores case. An excluded folder isn't entered.
- **Symlinks and junctions** are not followed. They are listed as skipped, and nothing at that path is compared on either side.
- **Unreadable folders** are listed as scan errors, and nothing below them is compared, so they can't show up as `NEW` by mistake.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done, cancelled, or nothing to stage |
| 1 | Staged, but some files couldn't be copied (listed in the report) |
| 2 | Bad folders (see Safety) or a folder that can't be read |
| 130 | Interrupted with Ctrl+C. Delete the incomplete staging folder |

## Limits

- **Disk space:** the staging folder is a full copy of what is staged.
- **Cloud files:** OneDrive "online-only" files are downloaded when they are hashed or staged.
- **What is copied:** file content and dates only. Permissions (ACLs) and alternate data streams are not copied.
- **No moves:** a rename in the source shows up as `NEW` plus `ONLY IN BACKUP`.
