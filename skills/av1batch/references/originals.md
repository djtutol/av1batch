# Where an original is, and restoring it

Read this when the user asks where an original is, wants one back, or wants to undo a conversion.

## Find it: `<root>/.av1batch/originals.tsv`

- Tab separated. Read the first four columns: path, `deleted`|`backup`|`archive`|`source`, location, source bytes. Newer rows have a fifth column (a modification time the script uses; it may be empty).
- The last row for a path is current.
- Use it, not a guessed `_orig` or archive path, when telling the user where an original is or how to restore it.
- An archive conflict leaves the original in the backup folder, and the record says `backup`.
- A path any `backup` row names is left out of a folder run's input, as is this run's `--backup-dir` inside the root: such an original is not converted or deleted as a source or a duplicate, even when it sits inside the root (an earlier run's `--backup-dir <root>\BK`).
- `source`: the source gave errors while read (or could not be checked for them), so under `--delete-original` the original was left at its own path. Nothing needs restoring; the output is beside it (`output=` in its `state.tsv` note). Do not give the restore steps for it.
- Files converted before this record existed: read the log's `original:` and `archive:` lines.

## Restore it

Give the user the restore steps in the repository README section "원본 되돌리기" / README.en.md "Restore an original":

1. First rename the output aside (`clip.mkv` -> `clip.av1.mkv`).
2. Then move the original back without overwriting (`Move-Item` without `-Force`, or `mv -n`).

Never overwrite a file to restore one.
