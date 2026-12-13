# Where an original is, and restoring it

Read this when the user asks where an original is, wants one back, or wants to undo a conversion.

## Find it: `<root>/.av1batch/originals.tsv`

- Tab separated. Read the first four columns: path, `deleted`|`backup`|`archive`|`source`, location, source bytes. Newer rows have a fifth column (a modification time the script uses; it may be empty).
- The last row for a path is current. Rows end at LF (CRLF) only in `originals.tsv`, and at LF, CRLF or a lone CR in `state.tsv`: a file name may hold U+2028, U+2029 or U+0085. A restored original stays `done` only while its `state.tsv` row is whole: a row an earlier version wrote right after a row with no line break at its end is read as part of that row.
- Use it, not a guessed `_orig` or archive path, when telling the user where an original is or how to restore it.
- An archive conflict leaves the original in the backup folder, and the record says `backup`.
- A path any `backup` or `archive` row names is left out of a folder run's input (by path alone, also through a junction or link to it; for a set-aside name `<name>.av1arch-<token>`, `<name>` too), as is everything under this run's `--backup-dir` and this run's `--archive-dir` (not when `--backup-dir` or `--archive-dir` is the root itself or a folder above it: plain input under the root stays input; a run whose root is an earlier backup or archive folder reads that folder's own `.av1batch/originals.tsv`, not the parent root's, so its originals are input there). Such an original is not converted or deleted as a source or a duplicate, even when it sits inside the root (an earlier run's `--backup-dir <root>\BK`). Windows paths are compared with `\\?\C:\...`, `\\.\C:\...` and `\\?\UNC\...` taken as `C:\...` and `\\server\...`; a backup folder named with a trailing space or two dots (`BK `, `BK..`, reachable only in the long form) has its videos left out, with the root written plainly, giving `BK` or `BK ` leaves out `BK`, `BK ` and `BK..`; with the root written `\\?\...`, giving `BK ` leaves out `BK` too and giving `BK` leaves out `BK` only (`--archive-dir` the same); a single trailing dot (`BK.`) is compared as `BK`. One folder written as a local drive path (`C:\...`) and as a share of the same PC (`\\localhost\C$\...`, `\\?\UNC\localhost\C$\...`) is also found by the folder's file number (volume number and file ID): a folder under the root with the number of this run's backup or archive folder, and a recorded name in a folder with the number of the recorded path's folder (checked with `\\localhost\C$` for the backup folder; the archive folder by `--dry-run` input lists only). A folder whose number cannot be read (missing, no access, unreachable share, a file system that gives 0) is compared by path only. A file's own number is not compared: a hard link to a kept original under another name or folder is input. Not checked: a share of another PC, a mapped network drive mixed with its share path, a volume GUID path; the user writes such a folder one way only. If `originals.tsv` exists but cannot be read (also text that is not UTF-8), the run stops with exit code 1 before changing any video, `state.tsv` or `originals.tsv` (a converting run still writes its start line in `av1batch.log`).
- The record does not protect: an original in an earlier backup or archive folder after the root was moved or renamed (the record holds old absolute paths), or when the row is cut short. Before `--delete-original` or `--delete-dups`, have the user move such folders outside the root.
- A new video at a path a record names, or anywhere under this run's backup or archive folder, is left out as well. To process it again, the user puts it at a path both outside those folders and named by no record (renaming it inside them is not enough); do not suggest editing `originals.tsv`.
- `source`: the source gave errors while read (or could not be checked for them), so under `--delete-original` the original was left at its own path. Nothing needs restoring; the output is beside it (`output=` in its `state.tsv` note). Do not give the restore steps for it.
- Files converted before this record existed: read the log's `original:` and `archive:` lines.

## Restore it

Give the user the restore steps in the repository README section "원본 되돌리기" / README.en.md "Restore an original":

1. First rename the output aside (`clip.mkv` -> `clip.av1.mkv`).
2. Then move the original back without overwriting (`Move-Item` without `-Force`, or `mv -n`).

Never overwrite a file to restore one.
