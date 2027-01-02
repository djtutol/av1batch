---
name: av1batch
description: Convert videos to AV1 with av1batch.py to save disk space - try one file the user names (the original stays untouched), then a whole folder - check its progress, stop or resume it, and find or remove duplicate videos. Use when the user wants to shrink, re-encode or convert a video, a video collection or a folder to AV1, asks how an av1batch run is going, or wants duplicate video files found. Not for editing, cutting or converting to formats other than AV1 MKV.
---

# av1batch

`av1batch.py` converts the videos under a folder to AV1 (`.mkv`), usually largest first: the files of one VR group run back to back, and a group already started comes first.

- Video files of 1,000,000 bytes or less are left out; the dry run and the `Result:` line say how many (`--try` converts one of any size). During the run, HEVC files are skipped unless `--skip-codec` says otherwise.
- Dolby Vision and HDR10+ dynamic metadata cause a skip for any codec, even with `--skip-codec none` or `--try`. Explain what would be lost. Use `--allow-hdr-loss` only when the user accepts that loss. Folder runs still need `--skip-codec none` for HEVC. AV1 stays excluded.
- Show the per-file notices from `--dry-run`, the run and the final `Information changes` list. Find them later in `.av1batch/av1batch.log` or the trial output's `.log`. A dynamic HDR skip adds no state row, so the next run checks again.
  A dry run reads video files and can take time with many files or high resolutions. AV1 and excluded codecs get only the stream check. Otherwise ffprobe reads the first 16 video packets and retries once with 300 if no frame decodes.
  The check can miss later metadata or information the decoder does not expose. Never take silence or exit code 0 as proof that everything was preserved.
- It checks each result (codec, duration, track count, frame count, test decode) before it moves the original to the backup folder.
  It also fails an output whose video track ends early (`output video ends early`), whose source changed its picture size partway (`picture size changes partway`),
  or whose source had a video stream appear partway, as a TS whose video moves to another PID for a while (`a video stream appears partway`), or an audio track
  that the first look at the file did not list (`an audio track appears partway`): the original stays where it is.
  Data that only looks like audio, in a track whose list entry names no codec, fails as `data that looks like audio appears partway`.
  When it cannot tell whether there is such audio, the file fails too (`could not check for audio that appears partway`). A TS with data or subtitle tracks is read once more to its end
  after the encode (`reading the source once more`): that takes about as long as reading the file from its disk, or somewhat longer on a fast one, and is no hang. Files converted by 0.5.2 or earlier may lack such audio and still be recorded as done:
  before the user deletes the originals of TS or M2TS files with data or subtitle tracks, offer `--try` on them with this version (docs/TROUBLESHOOTING.md).
  A check it cannot make fails the file too: ffmpeg's report unreadable, cut short or without a size (`picture size could not be checked`).
  The video end is held to the source's own video end when the source gives it (an MKV or WebM with a `DURATION` tag on its video track, an MP4 or MOV), else to the file's length,
  within the larger of 1 s and 0.5% of the source's length: a TS whose audio goes on after its video by more than that fails (its original stays). Frame counts allow the larger of 1% and two frames.
- Only `.mp4 .m4v .mov .mkv .avi .wmv .flv .ts .m2ts .mpg .mpeg .webm` are converted, and only these are looked at by `--delete-dups` and `--collect-vr`. Other video types (`.mts`, `.3gp`, `.asf`, `.vob`, ...) stay as they are:
  the start of a run and its `Result:` line count them by type (`2 .vob and 1 .mxf not converted: types left out`). Tell the user.
  The `.vob` of a DVD and the `.mxf` of a camera card are often one video over several files: do not convert them one by one.
- A file that is gone or cannot be read when its turn comes, or whose size could not be read when the folder was listed, fails alone and the run goes on.
  `--retry-failed` tries it again, also one recorded as `skip_noprobe` by an earlier version. When it cannot be settled where an original being moved to the backup is, the whole run stops.
- While another program (Excel) holds `.av1batch/state.tsv`, a run does not start (exit code 1). Held during a run, results go to `state.unsaved.tsv` beside it, which the next run merges: never delete or edit that file. Ask the user to close the program.
  Not merged by the end: exit code 3. When neither file can be written, that result may be missing and the run stops.
- A source with more than one video track (covers not counted) is not converted, since only one track would be kept: every run says `skip: N video tracks: ...` and counts it in the `Result:` line.
- A source with an audio track whose codec ffmpeg does not know is skipped, with `--try` too: `skip: ffmpeg does not know the codec of audio track ...`.
  No encoder or option changes that, and the audio is not dropped. Tell the user the track and tag. They can convert a copy whose audio another program made readable.
  It adds no state row. A file that an earlier version recorded as `fail` needs `--retry-failed`.
  If its first video is AV1 already or of a `--skip-codec` codec, it is skipped for that instead, with no word on its tracks.
- A file whose last successful encode gave errors from reading the source (a damaged or cut-short file), or could not be checked for them, is still converted, and its original goes to the backup folder like any other (`original=backup`).
  Tell the user that parts of the source may be missing from the output, and to play it before deleting the backup.
  If reading ffmpeg's messages fails during an encode (`reading ffmpeg's messages failed`), that attempt is stopped and fails like an ffmpeg error: its output is never committed, the original is not touched, and with no retry left the file is `fail`.
  If a retry succeeds, that retry is what counts: its output is checked and the original backed up as for any other file.
  With no failed file, the run ends with exit code 4 (a failure gives 3 instead).
  Copied streams (audio, subtitles) are not decoded during the encode, so damage there gives no such error; the output check's test decode can still catch it where it reads.
  With NVENC, a codec the GPU supports is decoded on the GPU, which passes over some damage the CPU decoder reports: to check a file more before deleting its backup, suggest `--try <file> --no-hwdec`.
- When `auto` picks NVENC and the ffmpeg build has `libsvtav1`, a file NVENC cannot encode (a 4:2:2 or 4:4:4 source) is tried again with SVT in the same run. SVT makes such a file 4:2:0, and the log says so once it is converted (`references/setup.md`).
  That retry uses ffmpeg `-xerror`: if ffmpeg ends on an error decoding the source, the file fails and its original stays.
- It records progress in `<root>/.av1batch/`, so a stopped run resumes where it left off.
- Originals are moved to `<root>_orig`, never deleted: in this version `--delete-original` and `--delete-vr-original` are turned off (a run given either stops at once with exit code 2 and changes nothing; issue #79).
- A folder run leaves out of its input the videos under this run's `--backup-dir` and this run's `--archive-dir`, and the videos at a path `originals.tsv`
  gives as where an original is kept or archived to (`backup` or `archive`, any row, by path alone; for a set-aside name, its name without the suffix too).
  Junction and link paths are resolved: a video whose real location is one of those is left out, and so is one whose real location cannot be found
  (checked: a junction to the backup folder itself, and a backup folder that is itself a junction, with the root and the backup folder written the same way;
  a junction straight to a folder inside the backup or archive folder, also with a drive path and a share mixed and no record row: the folders above its real location are compared by number, up to the root).
  It says so at its start (`N video file(s) left out as kept originals, ...: <first names>`).
  Such a file is not converted, never chosen as a copy to delete by `--find-dups` or `--delete-dups`,
  and not moved by `--collect-vr`: a run that leaves any file out for safety gathers no VR group at all
  (`collect: skipped this run (N file(s) left out for safety; ...)`, also in the `Result:` line and shown by `--dry-run`): tell the user to resolve them and run again
  (nor an output `state.tsv` finds in such a place for a file converted twice).
  Exception: with `--backup-dir` (or `--archive-dir`) the root itself or a folder above it, plain input under the root is not left out.
  Windows paths are compared with `\\?\C:\...`, `\\.\C:\...` and `\\?\UNC\...` taken as `C:\...` and `\\server\...`, so writing one side that way changes nothing;
  a backup folder named with a trailing space or two dots (`BK `, `BK..`, only reachable as `\\?\...`) has its videos left out,
  also when one is given as a drive path and the other as a share (its number read as a file in it is opened; then that folder only,
  not the neighbours below, unless a `backup` row of `originals.tsv` names the same file name in `BK` or `BK ` and the folder given
  or the recorded one is `BK `: then the neighbour's file of that name is left out too);
  with the root written plainly, giving `BK` or `BK ` leaves out `BK`, `BK ` and `BK..`; with the root written `\\?\...`, giving `BK ` leaves out `BK` too, giving `BK` leaves out `BK` only.
  A single trailing dot (`BK.`) is compared as `BK`.
  One folder written as `C:\...` and as a share of the same PC (`\\localhost\C$\...`) is found by the folder's file number (checked with
  `\\localhost\C$`); a folder whose number cannot be read gets the path tests only, except in a run that changes files
  (a run that backs up, `--delete-dups`), which leaves out a video whose folder cannot be told by number from the backup or archive folder or a recorded
  folder of its name (one side unreadable, one volume numbered by one path and 0 by the other, or 0 on both when one is read by a drive path and
  the other by a share), and says so in one line (`N video file(s) left out: cannot tell whether its folder is <folder>, where originals are kept: ...`,
  with `or N other folder(s) (one named for each file)` when there are more: one folder counted for each video); `--dry-run` and `--find-dups` show it only when checking subfolder records.
  `--collect-vr` gathers nothing in such a run. A share folder that is not found is missing only if the share's root answers when asked again;
  a network path or share name error (WinError 53, 67) always counts as unreadable.
  If this run's backup or archive folder cannot be read, every video in the subfolders of the root may be left out this way (videos directly in the root
  are compared with the record only): tell the user that the run then converts next to nothing, and to write the paths one way and run again.
  A missing folder, another volume, and folders read by one kind of path with no numbers on either side are told apart by path, as before.
  Still tell the user to keep one way of writing the paths and, when they were mixed, before `--delete-dups` or deleting `<root>_orig` by hand,
  to check with `--dry-run` and `--find-dups` that the backed-up originals are left out.
  Not checked: a share of another PC, a mapped network drive mixed with its share path, a volume GUID path: tell the user to write such a folder one way only.
  Windows: a record whose file name holds `~` followed directly by a digit (an 8.3 short name, `LONGVI~1.MP4`) leaves out the video with that short name in that folder
  (`LongVideoName.mp4`), read once when the input is picked, and one there whose short name cannot be read (also where 8.3 names are off);
  where 8.3 names are off and the lookup succeeds, or elsewhere than Windows, nothing changes.
  A run that leaves any video out for safety deletes no copy with `--delete-dups` either
  (`delete-dups: skipped this run (N file(s) left out for safety; ...)`, also in the `Result:` line and shown by `--dry-run`; `--find-dups` says a run would delete none):
  tell the user to resolve them and run again.
  Any error reading, deleting or recording during `--delete-dups` ends the run (`Stopping: --delete-dups met an error`, exit code 3): no more copies are deleted and nothing is converted. Tell the user the cause.
  A copy that vanishes or changes just before its delete is kept, and the run can go on.
  A new video at a path an old record names, or a plain video in this run's backup or archive folder, is left out too:
  to process it again, the user puts it at a path both outside this run's backup and archive folders and named by no record
  (renaming it inside those folders is not enough). Never suggest editing `originals.tsv`.
- An `originals.tsv` that exists but cannot be read (also text that is not UTF-8) stops the run with exit code 1:
  `Cannot read ...; no video, state.tsv or originals.tsv was changed.` A converting run still writes its start line to `av1batch.log`.
- `.av1batch/moving.json` records an original a run was moving into the backup folder. The next run settles it first, by moving files or writing rows, never deleting.
  When it cannot be read or belongs to another folder, or the files are not as it says, a run that changes files stops (exit 1) and says what to check.
  Never suggest deleting either file or editing or deleting `moving.json`. Read `Source` and `Backup` separately. An MKV source path may hold AV1 and the backup may be the only original.
  After a crash, keep `.av1partial-*` until a complete backup is verified. See `references/originals.md` for recovery.
- Folder runs also check subfolder records at every depth, including custom backup and archive locations.
  Missing, empty or incomplete records in `X/.av1batch` protect the sibling `X_orig`. An unpaired suffix alone has no effect.
  If a child's latest kept path is missing or inaccessible, leave out matches elsewhere by filename (ignoring case) and byte count together. Exact recorded paths stay protected regardless of size.
  Check `left out:` in the run log and the total in `Result:`. For unrelated new videos alone in a folder without records or backups, run that folder directly. To convert a kept original, copy it under a new name to a separate input folder outside backups and archives.
  Moving or renaming the input root itself can leave its own absolute paths stale. The name and size fallback applies only to child records. Move old backups outside the input before running, especially with `--delete-dups`.
  Never overlap a parent and child run. An unreadable child record or a child `moving.json` stops even previews. Finish recovery in the child first.
- Still unprotected are old backup or archive folders the checks cannot identify
  (for example, a custom location without a record or an original whose folder and file name both changed),
  and a folder given to `--try` as `--trial-dir` inside the root (unless named `av1batch-trial`): `--try` leaves no record,
  so a folder run cannot know it, and other videos put there are input. `--trial-dir` goes with `--try` only: a folder run given it stops with exit code 2.
  Before adding `--delete-dups`, or before the user deletes `<root>_orig`, ask the user whether the root holds such an earlier backup, archive or trial folder;
  if so, tell them to move it outside the root (one earlier backup folder is also left out when given as `--backup-dir`, one archive folder as `--archive-dir`).

## Before the first command

1. Script: `scripts/av1batch.py` in the folder of this `SKILL.md`, for every install (plugin, link, or a copy of this folder alone). If `$AV1BATCH_SCRIPT` is set, use that path instead (an older setup; it may name the repository's root `av1batch.py`, which runs the same script).
2. Python: the commands here say `python3`. Use the Python command that works: on Windows try `python`, then `py -3`.
3. Encoder: run `python3 <script> --check-encoder` once (about a second, no video read). It prints `auto picks: nvenc|svt`, or a `Fix:` line with exit code 1 when neither encoder works. Leave `--encoder` out of every run unless the user asks for one.
   An ffmpeg before 6.1 gives `is too old: av1batch needs ffmpeg 6.1 or newer` (exit code 1), and every run stops the same way: read `references/setup.md`.

If Python, ffmpeg or an encoder is missing, or the user asks about encoders or GPUs, read `references/setup.md`.

## Requests and commands

| The user wants | Do this | Then |
|---|---|---|
| to try one file they name, or to try one first | `python3 <script> --try "<file>"` | "Try one file" below |
| a folder converted or made smaller | `python3 <script> "<root>" --dry-run` first | "Run a folder" below |
| to know how a run is going, what it saved, what failed | read the log and `state.tsv` | `references/progress.md` |
| to stop a run after the current file | create the empty file `<root>/.av1batch/STOP` | |
| to resume a stopped run | run the same command again; finished files are skipped | failed files run again only with `--retry-failed` |
| to end a run at once | send an interrupt (Ctrl+C) or kill it by its PID only | safety rules below |
| an original back, or to know where it is | look it up in `originals.tsv` | `references/originals.md` |
| duplicate videos found or removed | `python3 <script> "<root>" --find-dups` | `references/duplicates.md` |

## Reference files

Read a file only when its condition holds.

| File | Read it when |
|---|---|
| `references/setup.md` | `--check-encoder` exits 1 or prints `Fix:`; Python, ffmpeg or ffprobe is not found; the user asks to install or set up; the user asks which encoder or GPU is used, wants NVENC or SVT, or asks why a run is slow |
| `references/progress.md` | the user asks how a run is going, how much space or size it saved, which files failed or were skipped, or what a status in `state.tsv` means |
| `references/originals.md` | the user asks where an original is, wants an original back, or wants to undo a conversion |
| `references/duplicates.md` | the user asks to find or remove duplicate videos, or to run with `--delete-dups` |
| `references/background-run.md` | `--detach` prints anything other than `Started in the background`; the user asks what running in the background does, or whether a background run is still going |

## Safety rules

These hold for every request, whether or not a reference file was read.

- Folder runs start with `--dry-run`. Show the user its summary line and first entries before any real run.
- Originals are kept: every run moves them to `<root>_orig`.
  - `--delete-original` and `--delete-vr-original` are turned off in this version: never add them. A run given either says `turned off in this version`, changes nothing and ends with exit code 2.
    When the user asks to delete originals, run the default (originals go to `<root>_orig`) and tell them that av1batch does not delete originals in this version:
    they check the outputs (a `--try`, a default run, several outputs played to the end, a `Result:` line with exit code 0) and `<root>_orig`, then delete what they are sure of from `<root>_orig` by hand.
    Explain that conversion is lossy and a deleted original cannot be brought back. Check the log for HDR10 mastering and MaxCLL/MaxFALL fields missing from the output, including on recent ffmpeg builds. The check compares field presence, not exact values.
    Check for dynamic HDR, transparency (alpha), interlacing (no deinterlacing), data tracks (timecode, GPS), closed captions, depth above 10 bits and odd dimensions. SVT reduces 4:2:2 or 4:4:4 colour to 4:2:0. RGB conversion and its matrix tag use BT.709.
    Recommend keeping originals with information the user needs or could not verify.
  - `--delete-dups` deletes duplicate copies at run start: get explicit user confirmation before adding it.
    A run with it prints a block starting `WARNING: this run deletes files.` (what it deletes, that it cannot be undone, the checks to do first) and goes on without asking: the block is no confirmation, so ask before adding the option.
- Before `--delete-dups`, run `--find-dups`, show its report and ask the user which copy to keep.
- `--limit 1` is not a one-file trial: it works down a folder's queue (usually largest first) and stops after one file is converted in place, its original moved to the backup folder. A file that is skipped or fails does not count. For one file the user names, use `--try`.
- `--collect-vr` moves VR files of one name spread over several folders into one folder after the group is done. It is off by default (no file changes folder); add it only when the user asks for that regrouping.
- Never overwrite a file to restore one (steps in `references/originals.md`).
- To end a run at once, use Ctrl+C or kill it by its PID only. Never use `pkill -f` or `killall`: they can match other processes, including the shell that runs them.
- Only one real run per root is allowed. A second one exits with "Another av1batch run is already working on …".
  The lock goes by the folder's number, so it also holds when the folder is named another way (a drive path and `\\localhost\C$\…`).
  When that number cannot be read, the run stops (exit 1, "Cannot tell whether another av1batch run is working on …") before it changes any video, `state.tsv` or `originals.tsv`.
  The lock file is in the user's temp folder, so it only stops runs sharing that temp folder (not another user's, nor another PC's by a share).
  The user then makes the folder readable, or uses a folder on a file system that gives numbers (NTFS, ext4).
  `--dry-run` and `--find-dups` do not hold the lock, so they can run alongside a run in progress.
  Exception, checked once when the search starts: when its report lists deleted copies, a search takes the lock for an instant to see whether a run holds it.
  It stops (exit 1) instead of rewriting that report while another run is going on, or when the report cannot be read or the lock cannot be checked, each said in its own words (`references/duplicates.md`).
  A conversion started in that instant ends with "Another av1batch run …": run it again. `--try` takes no lock, so this never stops it.
  A `--find-dups` report made during a conversion is provisional; before deleting, search again after the conversion ends.
- After `Could not confirm that the background run started`, check `run.out` and the log before starting again: the first run may still be starting.
- Install programs only after the user says yes. Never install drivers.

## Try one file

When the user names one video file (or asks to try one first and picks one), convert just that file: `python3 <script> --try "<file>"`.

- The original is only read: it is not moved, renamed or deleted. No other file in its folder is looked at or changed, and no `.av1batch` state folder is made.
- The output goes to a new `av1batch-trial` folder beside the file as `<name>.av1.mkv`; a repeat gets `<name>.av1 (2).mkv`, so nothing is overwritten.
- `--trial-dir <folder>` puts it elsewhere (with `--try` only). A later folder run does not leave that folder out unless it is named `av1batch-trial`. Existing files of the same names (output, temp output, `.log`) are never written over; the next free number is used instead.
- `--try <file> --dry-run` writes nothing. It shows the planned output or skip and known risks.
- Quote paths with spaces; non-ASCII names work.
- Show the user the `output:` and `original:` lines and the size line, and ask them to play the output.
- A `note: above --max-ratio` means a folder run would keep that original as it is.
- The trial output and its `.log` are the user's to delete.

## Run a folder

1. Dry run: `python3 <script> "<root>" --dry-run`. Show the user the summary line ("N files to process (X GB)"), the `left out` line below it if there is one, and the first few entries.
   - A dry run changes, moves and creates nothing (no `<root>/.av1batch` folder either) and runs no test encode; its `encoder choice:` line is from ffmpeg's encoder list only.
     It (and `--find-dups`) only checks that ffmpeg is 6.1 or later, with one generated 64x64 frame and no output.
   - If it prints a `note:` that the backup is on the same drive, tell the user that free space will go down, not up, while originals are kept there.
2. If the user has not tried a file yet, suggest `--try` on one of the listed files first.
   - `--limit 1` then converts one file of the queue in place, with its original moved to `<root>_orig`, so nothing is lost. With `--dry-run` it shows only the first candidate, which may not be the file converted.
   - Show the user the `output:` and `original:` paths it prints. To undo a file, follow `references/originals.md`.
3. A full collection takes hours to days. Start long runs in the background by adding `--detach`, the same on every system: `python3 <script> "<root>" [options] --detach`.
   - It returns 0 after printing `Started in the background: PID <pid>`, the log path and the run's raw output file (`<root>/.av1batch/run.out`, UTF-8). That 0 means only that the conversion is under way, not that it will succeed.
   - Tell the user where the log is.
   - The final outcome is the `Result:` line after `=== run start (pid <pid>)` with that PID in the log; earlier runs' lines above it are not this run's.
   - Any other output: read `references/background-run.md` before starting again.

## Report back

Report back in the user's language.

1. Outcome first: files converted, failures and why. A folder run that reaches its end prints `Result: N converted, M skipped, K failed; exit code C`.
   After a stop it adds `, N not started`; in brackets it counts earlier failures not retried, files converted from a source with errors reading it, files converted without that check, and files of 1,000,000 bytes or less left out.
   A run that could not start or was interrupted may have no `Result:` line. Exit codes:
   - 0: no file failed in this run, and none was converted from a source with read errors.
   - 3: at least one file failed (read its `FAIL` line), or results could not be written to `state.tsv` (`WARNING` line), or `--delete-dups` met an error (`Stopping:` line), or a VR group was not gathered for an error (`collect:` line).
     `--find-dups` can write its report and still give 3: it could not read some files, named in its output and left out of the report. `--try` gives 3 when the file could not be converted.
   - 4: no file failed, but a file was converted from a source that gave errors while read, or that could not be checked for them (its `note: errors reading the source` line). `--try` gives 4 when it made the output and the check came out that way.
   - 5: no file failed, but the run stopped for want of free space (its `Stopping:` line): files are left. Make room, or put the originals on another drive (`--backup-dir`, `--archive-dir`), then run the same command again. `--delete-dups` may have deleted copies before the stop.
   - 1: the run could not start (a folder that cannot be listed or written, no encoder, another run on the root, `state.tsv` held by another program).
   - 2: wrong arguments, a root that is no folder, or the top of a drive without `--backup-dir`.
   - 130: interrupted.
2. Then space, keeping these apart, from the run's `Space this run` block in the log:
   - video size reduction (`video size:`, from file sizes);
   - where the originals are (`originals:` deleted, kept in the backup folder, left in place for errors reading the source, or moved to the archive);
   - each drive's free-space change: `expected` is computed from file sizes, `observed` is measured and includes any other writes. Say "not available" where the log does, and do not add numbers from earlier runs.
3. With the default backup on the same drive, the drive has less free space after converting; say so plainly.
4. Then list anything the user should check. Files with a `skip: N video tracks` line were not converted (their originals are untouched).
   `output video ends early`, `picture size changes partway`, `a video stream appears partway`, `an audio track appears partway`, `data that looks like audio appears partway` and `the sound's settings change partway` failures keep the original as it was.
   `an audio track appears partway`: a track with packets was found that the first look did not list, so the output would lack its sound.
   `--retry-failed` gives the same result; offer the copy with sound described in docs/TROUBLESHOOTING.md. Which command depends on the line: `ffmpeg: New audio stream` or `PID ..., from byte ...`.
   When both copy commands for the first (`-c copy`, then `-c:v copy -c:a aac`) fail, keep the original and look at the tracks with the ffprobe command there: a track without `nb_read_packets` had no sound packets.
   Once the user has listened to the original, offer a copy of only the tracks that have packets. If that fails too, or every track has packets, say that av1batch cannot convert this file for now.
   `data that looks like audio appears partway` (or `looks like AAC` in the line above): a guess from the data, so do not call it sound. Have the user play the original first; the copy with sound is only for real sound.
   If it is none, offer the copy without data tracks from docs/TROUBLESHOOTING.md.
   No such line does not prove that all sound is there: audio that the track list does not call audio can still be missed (https://github.com/djtutol/av1batch/issues/108).
   `could not check for audio that appears partway`: not known, so do not say that sound was found. Give the reason in the line (`scrambled`: encrypted audio; `cut off` or `damaged`: a broken packet; the same every time), check the drive, try `--retry-failed` once,
   then look at the file's tracks (the ffprobe command in docs/TROUBLESHOOTING.md) before offering a copy.
   `the sound's settings change partway`: the output would sound otherwise than the original from the time in the line on, so the file was left as it was. `--retry-failed` gives the same result.
   Say what the line says: two different formats (`48000 Hz stereo, and 44100 Hz stereo in the output`) are mostly a change of the sample rate or channel count (from 0:00:00 on, maybe only a damaged first header);
   `other sound or silence` is not always one (damaged headers do it too); `or are given again` (FLV, MP4, after the encode) means that the same settings may only be written twice, and the sound itself may not change.
   Offer the copy with the sound in one setting from docs/TROUBLESHOOTING.md; say that it encodes the sound again and, with `-ac 2`, makes 5.1 stereo. Have the user compare the sound around the time in the line before converting the copy.
   `could not check whether the sound's settings change partway`: not known, so do not say that it changes. Give the reason in the line, check the drive, and try `--retry-failed` once.
   A `WARNING: cannot write <folder>'s names to the disk` line (exit code 3) means the file was converted and moved, but the drive gave an I/O error: tell the user to check that drive before deleting the original from the backup folder.
   VR originals are kept in `<root>_orig`, or on the archive drive given with `--archive-dir`; the user may want to check playback before deleting them.
   Files with a `note: source pixel format ... is not 4:2:0` line were made 4:2:0 (less colour detail): the note comes after the file's `done:` line (`--try`: after its `output:` line). Their originals are in the backup folder.
5. Files with a `note: errors reading the source` line (after `done:`; `--try`: after `output:`), and those a run lists at its start as converted in earlier runs from a source with errors reading it:
   - give the output path and where the original is (its `original:` line);
   - say that parts of the source may be missing from the output, and ask the user to play it before deleting the original or its backup;
   - `could not be checked` means no errors were confirmed either way: report it the same way. The list at the start and the `Result:` count of earlier runs put such files with those that gave errors;
   - for an original that went to the backup, the list says `kept as a backup` from the record made at the time; it does not check that the backup is still there (`originals.tsv` says where it is);
   - a listed path marked `not found at this recorded path` was moved or deleted after the run: say so, and do not guess where it went;
   - the list comes on every run while the file's `state.tsv` row stays, also after the user has deleted the original.
