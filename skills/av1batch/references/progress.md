# Reading a run's progress

Read this when the user asks how a run is going, what it saved, or what failed. All files are in `<root>/.av1batch/`. Reading them changes nothing.

## Log: `av1batch.log`

- Show the last lines: the current `[i/N] file` line, then `done:`, `skip:` or `FAIL` lines.
- A background run's outcome is the `Result:` line after `=== run start (pid <pid>)` with its PID; earlier runs' lines above it are not this run's.

## Per-file results: `state.tsv`

Tab separated: path, status, source bytes, output bytes, ratio, encode seconds, note. Each recorded result appends a row, so one path can have several rows: for example a `fail` row, then a `done` row after `--retry-failed`. Files skipped by `--skip-codec` and files left out by size get no row.

Status values:

- `done`: converted.
- `skip_av1`: already AV1.
- `skip_ratio`: not worth it.
- `skip_noprobe`: unreadable.
- `skip_conflict`: the output name is taken.
- `fail`: failed. A later run retries it only with `--retry-failed`.
- `dup_deleted`: removed as a duplicate.

To summarize:

1. Current status (how many files are done, failed or skipped now): take the last row for each path and count those by status. A file that failed and was converted later counts as `done`.
2. Attempt history: all rows.
3. Video size reduction over all runs: add up the source and output bytes of every `done` row. A `done` file is not processed again, so each conversion has one `done` row. Leave out `done` rows whose note starts with `moved from `: `--collect-vr` wrote them for a file it moved, not a conversion.
4. That difference is the video size reduction over all runs, not free space gained. For one run's space, use its `Space this run` block in the log (see "Report back" in `SKILL.md`).

## Where the originals are

Use `originals.tsv`, as `originals.md` in this folder describes, not a guessed `_orig` or archive path.
