# Android phone as source or backup

## Context

An Android phone shows up in Explorer as `This PC\<phone>`, but it is an MTP device, not a real folder. **Browse…** can't show it, and `os.scandir` / `shutil.copy2` can't open it. Copying the whole phone folder to the PC first takes too long.

Goal: pick a phone folder, compare it by listing only, and copy only the ticked files. No new dependencies. The tool still never writes to the source or the backup.

## Decisions

| Topic | Choice |
| --- | --- |
| Phone side | Source **or** backup, not both at once |
| Same path and size | Unchanged, whatever the dates |
| Different size | Current rules when both dates are known. Date missing: `CONFLICT`, so it isn't ticked |
| Default staging folder | Phone is the source: `<user folder>\<name>_staging_<date>`. Otherwise next to the source, as today |
| SHA-256, renamed-file detection | Off when a phone is involved: both need the file contents |
| Access | Windows' Shell interface, through the built-in PowerShell 5.1 |

## Step 0: test on the real PC first

**Passed on 2026-12-17.** Names, sizes and dates are complete, dates are in UTC, and `CopyHere` returns once the file is complete, with its date kept. Listing takes 38 s per 1,000 items. Saved paths don't reopen, walking by name does. A locked phone isn't found at all. Not tested: files over 4 GB, pasting onto the phone. The script has been deleted.

This container has no Windows and no phone, and the sources found don't confirm how the Shell handles MTP copies and dates. So nothing else is built until this passes.

Add a temporary `tools/phone_probe.ps1`. The user picks a phone folder containing a few files. The script writes nothing to the phone and prints **no file names or paths**, only results:

1. Does the dialog show the phone, and can the folder be reached again by walking names from "This PC"?
2. Does `System.FileName` include the extension? Are `System.Size` (including a file over 4 GB, if there is one) and `System.DateModified` filled in? Is the date local or UTC?
3. How long does listing take per 1,000 items?
4. Does `CopyHere` of one file into `.tmp-probe\` finish, with the right size? Is the date kept? The copy is then deleted.
5. What does a locked phone look like: an error, or an empty folder?

By hand, for the phone as backup: paste a test folder onto a same-named test folder on the phone, and note whether Explorer merges it and offers to replace files.

**If listing or copying is unreliable, stop and come back to the user.** The fallback is the lower-level Windows Portable Devices API, which is much more code. Delete the probe afterwards.

## Step 1: phone access

New `simple_backup_compare/phone.ps1` (about 100 lines) and `phone.py`:

- **One PowerShell process per job**, started by its full System32 path with `-NoProfile -ExecutionPolicy Bypass -File` (this process only). Commands and replies are one ASCII-escaped JSON object per line over stdin/stdout, so file names are never run as code. It exits when stdin closes.
- **Commands:** `pick` (dialog), `open` (root folder), `list` (one folder), `copy` (one file to a local temporary folder).
- **Paths** are shown as `This PC\<phone>\<storage>\<folder>` and resolved by name, one level at a time. An ambiguous name is refused.
- `phone.py` provides `is_phone(path)`, `pick()`, and a `Phone` class with `list(rel)` and `copy(rel, folder)`.

## Step 2: compare (`scan.py`)

- Add `_walk_phone`, returning the same `_Tree` as `_walk` and reusing `_Excluder`, `Entry`, `key` and the `blind` set. Excluded folders are never entered.
- `Entry.mtime` can be `None`. `_classify` gets a `size_only` flag for the rules above.
- Guard against wrong results:
  - Empty root: stop with "Unlock the phone and choose File transfer".
  - Root no longer reachable and non-empty after the scan: stop, with no partial result.
  - Unreadable folder, or file without a size: scan error and `blind`, so it can't show up as `NEW`.
  - Duplicate names in one folder, or names that are invalid on Windows (`:`, `?`, `..`, separators, reserved names, trailing dot or space): skipped and listed. This also keeps every copy inside the staging folder.

## Step 3: stage (`stage.py`)

- `default_out`: use the user folder for a phone source.
- `check_paths`: skip the local-folder checks for the phone side and keep all the others. Refuse a phone as the staging folder, or on both sides.
- `stage`: for a phone source, copy each file to its own temporary folder inside the staging folder. Wait for the expected size and for the file to be released, then `os.replace` it to `stage_rel` and set the phone's date if known.
- No answer in time (6 minutes, plus 1 s per MB), or a wrong size: stop PowerShell, remove the partial file, list it under copy errors, and start a new process for the next file. If the phone is gone, stop there and list the rest as not copied.
- `check_space`, the disk-full handling and the report are reused. The report says "size only (phone)".
- Phone as backup: staging itself doesn't change. The paste instructions follow what Step 0 showed.

## Step 4: page (`ui.py`, `ui.html`)

- `clean_path` leaves `This PC\...` paths as they are.
- Add a **Phone…** button next to each **Browse…**, shown on Windows only, with a `/api/browse-phone` route. The existing dialog doesn't change.
- With a phone path, grey out the two content options with a short reason. The server enforces this too, including on `/api/detect`.
- The review shows "Compared by size only (phone)". It also says that renamed files appear as `NEW`.

## Step 5: docs

Update `README.md`, `docs/how-it-works.md` and `CHANGELOG.md`: usage, limits (speed, size only, no rename detection) and the Microsoft Shell links under Sources.

## Verification

- **Here:** `python -m unittest discover -s tests`. All existing tests must still pass. New `tests/test_phone.py` uses a fake phone to cover:
  - both directions, same size with different dates, and missing dates
  - locked phone, disconnection while scanning and while copying, stalled copy, wrong size
  - duplicate and unsafe names, files over 4 GB (size only), staging defaults, refused combinations
  - the JSON exchange, with a small fake child process and non-ASCII names
- **On Windows, by the user:** the same test command, then a small phone folder:
  1. Pick it, compare, stage two files, open them, and check `REPORT.txt`.
  2. Paste into the backup and compare again: those files are now unchanged.
  3. Repeat with the phone locked, then unplugged during a copy.
  4. Repeat once with the phone as the backup.
- `phone.ps1` can't be run in this container. Until the Windows checks are done, it counts as untested.
