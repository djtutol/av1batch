---
name: av1batch
description: Convert videos to AV1 with av1batch.py to save disk space - try one file the user names (the original stays untouched), then a whole folder - check its progress, stop or resume it, and find or remove duplicate videos. Use when the user wants to shrink, re-encode or convert a video, a video collection or a folder to AV1, asks how an av1batch run is going, or wants duplicate video files found. Not for editing, cutting or converting to formats other than AV1 MKV.
---

# av1batch

`av1batch.py` converts every video under a folder to AV1 (`.mkv`), largest first. It checks each result (codec, duration, track count, frame count, test decode) before it moves or deletes the original, and records progress in `<root>/.av1batch/` so a stopped run resumes where it left off. By default originals are moved to `<root>_orig`, never deleted.

## Find the script and ffmpeg

1. Script: `$AV1BATCH_SCRIPT` if set. Otherwise `av1batch.py` two folders up from this `SKILL.md`, after resolving symlinks. That holds for a plugin install (the plugin copy contains the script), a link into the repository and the repository itself. To get the path:
   `python3 -c "import os,sys; print(os.path.join(os.path.dirname(os.path.realpath(sys.argv[1])), '..', '..', 'av1batch.py'))" <path of this SKILL.md>`
   Use `python` instead of `python3` on Windows.
   Use the Python command that works: on Windows try `python`, then `py -3`.
2. ffmpeg: the script uses `$AV1BATCH_FFDIR/ffmpeg` if that variable is set, else `ffmpeg` on PATH. It needs `av1_nvenc` (NVIDIA RTX 40 or newer) or `libsvtav1` (any CPU), plus `libdav1d`. On Windows, `setup-windows.ps1` next to the script checks Python, ffmpeg and ffprobe in one go and changes nothing: `powershell -ExecutionPolicy Bypass -File <folder>\setup-windows.ps1`. It ends with `Missing: ...` (exit 1) or `Everything av1batch needs is here` (exit 0). Install only after the user says yes, by adding `-Install`: it installs through winget only what is missing (Python 3.12, Gyan.FFmpeg); then the user opens a new terminal. Elsewhere, point the user to the setup section of the repository README. Never install drivers.
3. Encoder: run `python3 <script> --check-encoder` once (about a second, no video read). It test-encodes a generated picture with both encoders, prints `auto picks: nvenc|svt`, and a `Fix:` line when neither works (exit code 1). Leave `--encoder` out: the default `auto` does the same test at run start and falls back from NVENC to SVT (CPU, about 4x slower), logging `encoder choice: ...` with the reason. Pass `--encoder nvenc` or `--encoder svt` only when the user asks for one; it is then used as given, with no test or fallback. AMD and Intel GPUs are not used by av1batch; on them it runs SVT on the CPU.

## Try one file

When the user names one video file (or asks to try one first and picks one), convert just that file:

```
python3 <script> --try "<file>"
```

The original is only read: it is not moved, renamed or deleted, and no other file in its folder is looked at or changed (no `.av1batch` state folder either). The output goes to a new `av1batch-trial` folder beside the file as `<name>.av1.mkv`; a repeat gets `<name>.av1 (2).mkv`, so nothing is overwritten. `--trial-dir <folder>` puts it elsewhere; existing files of the same names (output, temp output, `.log`) are never written over, the next free number is used instead. `--try <file> --dry-run` writes nothing and only shows the file it would make. Quote paths with spaces; non-ASCII names work. Show the user the `output:` and `original:` lines and the size line, and ask them to play the output. A `note: above --max-ratio` means a folder run would keep that original as it is. The trial output and its `.log` are the user's to delete. `--limit 1` is not a one-file trial: it converts the first file of a folder's queue (the largest) and moves its original to the backup folder.

## Run a folder

Always start with a dry run and show the user the summary line ("N files to process (X GB)") and the first few entries:

```
python3 <script> <root> --dry-run
```

A dry run changes, moves and creates nothing (no `<root>/.av1batch` folder either) and runs no test encode; its `encoder choice:` line is from ffmpeg's encoder list only. If it prints a `note:` that the backup is on the same drive, tell the user that free space will go down, not up, while originals are kept there.

If the user has not tried a file yet, suggest `--try` on one of the listed files first. `--limit 1` then converts the first file of the queue in place, with its original moved to `<root>_orig`, so nothing is lost. Show the user the `output:` and `original:` paths it prints. To undo a file, give them the restore steps in the README section "원본 되돌리기" / README.en.md "Restore an original": first rename the output aside (`clip.mkv` -> `clip.av1.mkv`), then move the original back without overwriting (`Move-Item` without `-Force`, or `mv -n`). Never overwrite a file to restore one.

Long runs keep originals too unless the user has explicitly chosen to delete them. Get explicit user confirmation before adding any option that deletes:
- `--delete-original`: deletes verified originals. VR originals are still kept in `<root>_orig`.
- `--delete-vr-original`: deletes VR originals too.
- `--delete-dups`: deletes duplicate copies at run start.

`--collect-vr` moves VR files of one name spread over several folders into one folder after the group is done. It is off by default (no file changes folder); add it only when the user asks for that regrouping.

A full collection takes hours to days. Start long runs in the background by adding `--detach`, the same on every system: `python3 <script> "<root>" [options] --detach`. It starts the run apart from the terminal and this session and waits until the run holds the root's lock and has opened its log (the encoder test before that can take a minute or two). Then it prints `Started in the background: PID <pid>` with the log path and the run's raw output file (`<root>/.av1batch/run.out`, UTF-8) and returns 0; on macOS the run also keeps the Mac awake until it ends. That 0 means only that the conversion is under way, not that it will succeed. If the run ends first (another run on the root, no encoder), it prints that run's output and exit code instead, and a run that already finished gives its own exit code. If the run has not confirmed its start within 5 minutes, it says `Could not confirm that the background run started` and returns 1: check `run.out` and the log before starting again. Tell the user where the log is. The final outcome is the `Result:` line after `=== run start (pid <pid>)` with that PID in the log; earlier runs' lines above it are not this run's.

Only one real run per root is allowed. A second one exits with "Another av1batch run is already working on …". `--dry-run` and `--find-dups` only read, so they can run alongside a run in progress.

## Progress, stop, resume

- Log: `<root>/.av1batch/av1batch.log`. Show the last lines: the current `[i/N] file` line, then `done:`, `skip:` or `FAIL` lines.
- Per-file results: `<root>/.av1batch/state.tsv`, tab separated: path, status, source bytes, output bytes, ratio, encode seconds, note. To summarize, count rows by status, and add up the source and output bytes of the `done` rows. That difference is the video size reduction over all runs, not free space gained. Leave out `done` rows whose note starts with `moved from `: `--collect-vr` wrote them for a file it moved, not a conversion.
- Where each original is now: `<root>/.av1batch/originals.tsv`, tab separated: path, `deleted`|`backup`|`archive`, location, source bytes; the last row for a path is current. Use it, not a guessed `_orig` or archive path, when telling the user where an original is or how to restore it. An archive conflict leaves the original in the backup folder, and the record says `backup`. Files converted before this record existed: read the log's `original:` and `archive:` lines.
- Status values:
  - `done`: converted.
  - `skip_av1`: already AV1.
  - `skip_ratio`: not worth it.
  - `skip_noprobe`: unreadable.
  - `skip_conflict`: the output name is taken.
  - `fail`: retried with `--retry-failed`.
  - `dup_deleted`: removed as a duplicate.
- Stop after the current file: create the empty file `<root>/.av1batch/STOP`.
- Resume: run the same command again. Finished files are skipped.
- To end a run at once, send an interrupt (Ctrl+C) or kill it by its PID only. Never use `pkill -f` or `killall`: they can match other processes, including the shell that runs them.

## Duplicates

1. Run `python3 <script> <root> --find-dups` first. It only writes the report `<root>/.av1batch/duplicates.tsv` with these columns: kind, md5, size, keep, duplicate, result.
2. Show the user the report: which copy is kept and which one would go. Rows marked `unconfirmed` (same name and size, different bytes) are never deleted automatically. Ask the user which copy to keep.
3. Delete only after the user confirms, by running the normal command with `--delete-dups` added.

## Report back

Report back in the user's language. Give the outcome first: files converted, failures and why. A folder run's last line is `Result: N converted, M skipped, K failed; exit code C` (with `, N not started` after a stop, and a count of earlier failures not retried). Exit codes: 0 no file failed in this run; 3 at least one file failed (read its `FAIL` line; `--try` gives 3 when the file could not be converted); 1 the run could not start (no encoder, another run on the root); 2 wrong arguments; 130 interrupted. Then space, keeping these apart, from the run's `Space this run` block in the log:
- video size reduction (`video size:`, from file sizes);
- where the originals are (`originals:` deleted, kept in the backup folder, or moved to the archive);
- each drive's free-space change: `expected` is computed from file sizes, `observed` is measured and includes any other writes; say "not available" where the log does, and do not add numbers from earlier runs.
With the default backup on the same drive, the drive has less free space after converting; say so plainly. Then list anything the user should check. VR originals are kept in `<root>_orig`, or on the archive drive given with `--archive-dir`; the user may want to check playback before deleting them.
