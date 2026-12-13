# Reading a run's progress

Read this when the user asks how a run is going, what it saved, or what failed. All files are in `<root>/.av1batch/`. Reading them changes nothing.

## Log: `av1batch.log`

- Show the last lines: the current `[i/N] file` line, then `done:`, `skip:` or `FAIL` lines.
- A background run's outcome is the `Result:` line after `=== run start (pid <pid>)` with its PID; earlier runs' lines above it are not this run's.

## Per-file results: `state.tsv`

Tab separated, one row per file: path, status, source bytes, output bytes, ratio, encode seconds, note.

Status values:

- `done`: converted.
- `skip_av1`: already AV1.
- `skip_ratio`: not worth it.
- `skip_noprobe`: unreadable.
- `skip_conflict`: the output name is taken.
- `fail`: failed. A later run retries it only with `--retry-failed`.
- `dup_deleted`: removed as a duplicate.

To summarize:

1. Count rows by status.
2. Add up the source and output bytes of the `done` rows. Leave out `done` rows whose note starts with `moved from `: `--collect-vr` wrote them for a file it moved, not a conversion.
3. That difference is the video size reduction over all runs, not free space gained. For one run's space, use its `Space this run` block in the log (see "Report back" in `SKILL.md`).

## Where the originals are

Use `originals.tsv`, as `references/originals.md` describes, not a guessed `_orig` or archive path.
