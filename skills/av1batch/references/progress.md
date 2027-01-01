# Reading a run's progress

Read this when the user asks how a run is going, what it saved, or what failed. All files are in `<root>/.av1batch/`. Reading them changes nothing.

## Log: `av1batch.log`

- Show the last lines: the current `[i/N] file` line, then `done:`, `skip:` or `FAIL` lines.
- Include the file names and reasons under `Information changes`. A dynamic HDR skip adds no state row. A successful encode can still lose information.
- A `note: errors reading the source` line after a `done:` line: see "Report back" in `SKILL.md`. Each run lists, near its start, the files converted in earlier runs from a source with errors reading it, and marks a recorded path where it no longer finds the file (`not found at this recorded path`).
- A background run's outcome is the `Result:` line after `=== run start (pid <pid>)` with its PID; earlier runs' lines above it are not this run's.

## Per-file results: `state.tsv`

If `state.unsaved.tsv` is beside it, another program held `state.tsv`: its rows are newer results in the same form. Read them after those of `state.tsv`, and leave the file to the next run, which merges it. The progress pane does not count them until then.

Tab separated: path, status, source bytes, output bytes, ratio, encode seconds, note. Each recorded result appends a row, so one path can have several rows: for example a `fail` row, then a `done` row after `--retry-failed`. A skip by `--skip-codec` adds no row, and files left out by size (1,000,000 bytes or less) get none; the run's summary and `Result:` line give their count.

Status values:

- `done`: converted. A note with `source_errors=<lines> original=<source|backup> output=<path>` after `out_md5=` means the source gave errors while read (`source_errors=unchecked`: they could not be checked): the output may be missing parts of it, and the original was kept (`source`: at its own path despite `--delete-original`; `backup`: in the backup folder as usual).
- `skip_av1`: already AV1.
- `skip_ratio`: not worth it.
- `skip_noprobe`: no video in it, only sound (with that note). Without a note, from 0.5.3 or earlier: unreadable then; `--retry-failed` tries it again. Since then an unreadable file is `fail`.
- `skip_conflict`: the output name is taken.
- `fail`: failed. A later run retries it only with `--retry-failed`.
- `dup_deleted`: removed as a duplicate by `--delete-dups`; the note `same as <path>` names the copy kept. This row stays when a later search rewrites `duplicates.tsv`.

To summarize:

1. Latest recorded status of each path: its last row. A file that failed and was converted later shows `done`. This is not a count of the files there now: a file `--collect-vr` moved keeps its old path's row and gets another at the new path.
2. Record history: all rows. Moves and duplicate deletions add rows. Skips for dynamic HDR or `--skip-codec` add none.
3. Files converted and video size reduction over all runs: use the `done` rows whose note does not start with `moved from ` (`--collect-vr` wrote those for a file it moved, not a conversion). Count them, and add up their source and output bytes.
4. A path is not processed again while its last status is `done`.
5. The byte difference is the video size reduction over all runs, not free space gained. For one run, use its `Result:` line for the counts and its `Space this run` block in the log for space (see "Report back" in `SKILL.md`).

## Where the originals are

Use `originals.tsv`, as `originals.md` in this folder describes, not a guessed `_orig` or archive path.
