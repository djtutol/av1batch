---
name: av1batch
description: Batch-convert a folder of videos (H.264 etc.) to AV1 with av1batch.py to save disk space, check its progress, stop or resume it, and find or remove duplicate videos. Use when the user wants to shrink, re-encode or convert a video collection or folder to AV1, asks how an av1batch run is going, or wants duplicate video files found. Not for editing, cutting or converting a single clip to another format.
---

# av1batch

`av1batch.py` converts every video under a folder to AV1 (`.mkv`), largest first. It checks each result (codec, duration, track count, frame count, test decode) before it moves or deletes the original, and records progress in `<root>/.av1batch/` so a stopped run resumes where it left off.

## Find the script and ffmpeg

1. Script: `$AV1BATCH_SCRIPT` if set. Otherwise `av1batch.py` two folders up from this `SKILL.md`, after resolving symlinks. The skill folder is usually a link into the repository. To get the path:
   `python3 -c "import os,sys; print(os.path.join(os.path.dirname(os.path.realpath(sys.argv[1])), '..', '..', 'av1batch.py'))" <path of this SKILL.md>`
   Use `python` instead of `python3` on Windows.
2. ffmpeg: the script uses `$AV1BATCH_FFDIR/ffmpeg` if that variable is set, else `ffmpeg` on PATH. It needs `av1_nvenc` (NVIDIA RTX 40 or newer) or `libsvtav1` (any CPU), plus `libdav1d`. The script exits at once if the encoder is missing. If that happens, tell the user and point them to the setup section of the repository README. Do not install drivers or ffmpeg without asking.
3. Encoder choice: use the default NVENC when `nvidia-smi` works and ffmpeg lists `av1_nvenc`. Otherwise use `--encoder svt`, which is CPU only and about 4x slower. On macOS always use `--encoder svt`.

## Run

Always start with a dry run and show the user the summary line ("N files to process (X GB)") and the first few entries:

```
python3 <script> <root> --dry-run
```

Then suggest a one-file trial before a long run: `--limit 1`. Without `--delete-original`, originals are moved to `<root>_orig`, so nothing is lost.

Get explicit user confirmation before adding any option that deletes:
- `--delete-original`: deletes verified originals. VR originals are still kept in `<root>_orig`.
- `--delete-vr-original`: deletes VR originals too.
- `--delete-dups`: deletes duplicate copies at run start.

A full collection takes hours to days. Start long runs detached from the terminal, and tell the user where the log is.
- Linux / WSL / macOS: `nohup python3 <script> <root> [options] > run_all.out 2>&1 &`. On WSL or Linux, prefixing `setsid` also survives closing the terminal. On macOS, wrap the command in `caffeinate -i` so the machine does not sleep.
- Windows (PowerShell): `Start-Process python -ArgumentList '<script>','<root>' -RedirectStandardOutput run_all.out -RedirectStandardError run_all.err -WindowStyle Minimized`. Append the options to `-ArgumentList` as further quoted items. Setting `$env:PYTHONUTF8=1` first keeps non-ASCII file names readable.

Only one real run per root is allowed. A second one exits with "Another av1batch run is already working on …". `--dry-run` and `--find-dups` only read, so they can run alongside a run in progress.

## Progress, stop, resume

- Log: `<root>/.av1batch/av1batch.log`. Show the last lines: the current `[i/N] file` line, then `done:`, `skip:` or `FAIL` lines.
- Per-file results: `<root>/.av1batch/state.tsv`, tab separated: path, status, source bytes, output bytes, ratio, encode seconds, note. To summarize, count rows by status, and add up the source and output bytes of the `done` rows.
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

Report back in the user's language. Give the outcome first: files converted, GB saved, failures and why. Then list anything the user should check. VR originals are kept in `<root>_orig`, or on the archive drive given with `--archive-dir`; the user may want to check playback before deleting them.
