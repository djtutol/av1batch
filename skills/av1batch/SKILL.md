---
name: av1batch
description: Convert videos to AV1 with av1batch.py to save disk space - try one file the user names (the original stays untouched), then a whole folder - check its progress, stop or resume it, and find or remove duplicate videos. Use when the user wants to shrink, re-encode or convert a video, a video collection or a folder to AV1, asks how an av1batch run is going, or wants duplicate video files found. Not for editing, cutting or converting to formats other than AV1 MKV.
---

# av1batch

`av1batch.py` converts the videos under a folder to AV1 (`.mkv`), usually largest first: the files of one VR group run back to back, and a group already started comes first.

- Video files of 1,000,000 bytes or less are left out; the dry run and the `Result:` line say how many (`--try` converts one of any size). During the run, HEVC files are skipped unless `--skip-codec` says otherwise.
- It checks each result (codec, duration, track count, frame count, test decode) before it moves or deletes the original.
  It also fails an output whose video track ends before the source's length (`output video ends early`), or whose source changed its picture size partway (`picture size changes partway`): the original stays.
  A check it cannot make fails the file too: ffmpeg's report unreadable, cut short or without a size (`picture size could not be checked`).
  Under `--delete-original`, an MKV or TS source without a frame count in its header has its frames counted by the strict check below and compared with the output's.
  There, no final frame count from that check, or no end of the output's video, fails the file and keeps the original.
  An MKV, MP4 or MOV whose audio goes on after its video converts; a TS whose video ends more than 1 s before its audio fails (its original stays).
- Only `.mp4 .m4v .mov .mkv .avi .wmv .flv .ts .m2ts .mpg .mpeg .webm` are converted; other extensions (`.mts`, `.vob`, `.3gp`, ...) are skipped without a word: tell the user.
- A source with more than one video track (covers not counted) is not converted, since only one track would be kept: every run says `skip: N video tracks: ...` and counts it in the `Result:` line.
  If its first video is AV1 already or of a `--skip-codec` codec, it is skipped for that instead, with no word on its tracks.
- A file whose last successful encode gave errors from reading the source (a damaged or cut-short file), or could not be checked for them, is still converted.
  Its original is not deleted or replaced, even with `--delete-original` (a VR original goes to `<root>_orig` unless `--delete-vr-original` is given).
  Under `--delete-original` it stays at its own path (`original=source`): `--collect-vr` does not move that original or its output, and `--delete-dups` does not delete them.
  Only those are protected: an original that went to the backup (default runs, or a VR original without `--delete-vr-original`) is backed up as usual, and `--collect-vr` can move its output.
  If reading ffmpeg's messages fails during an encode (`reading ffmpeg's messages failed`), that attempt is stopped and fails like an ffmpeg error: its output is never committed, the original is not touched, and with no retry left the file is `fail`.
  If a retry succeeds, that retry is what counts: its output is checked and the original deleted or backed up as for any other file.
  With no failed file, the run ends with exit code 4 (a failure gives 3 instead).
  Copied streams (audio, subtitles) are not decoded during the encode, so damage there gives no such error; the output check's test decode can still catch it where it reads.
  The GPU decoder passes over some damage the CPU decoder reports, so an original `--delete-original` deletes or replaces is decoded on the CPU, also on NVENC.
  The log says `CPU decode (--delete-original): ...` only for a file that would have been decoded on the GPU; `--encoder svt` and `--no-hwdec` decode on the CPU anyway.
  An original to delete or replace whose encode gave no such error is decoded once more on the CPU with `-err_detect explode` before it is deleted (log: `strict check (--delete-original): ...`, ffmpeg's messages in `.av1batch/logs/<file>.check.log`).
  It uses 4 decode threads. Its time is apart from the encode's: the line `strict check: <seconds> s, exit code <N>, <M> error lines`, and `check_secs=` in the `state.tsv` note.
  Error lines from that check keep the original at its own path as above (`note: errors reading the source: ... log: ...check.log`, exit code 4).
  So does a check that exits non-zero with no line (`could not be checked (the strict check ended with exit code N and no error line; ...)`). ffmpeg can exit 0 after such errors: the lines decide.
  A sound file flagged by this check is converted and its original kept the same way.
  None was flagged in 12 synthetic sound files, or in real files read apart from av1batch (29 clean files decoded to the end, parts of 8 AV1 screen recordings);
  10-bit HEVC and HEVC or H.264 recordings were not checked with real files.
  Damage that neither decode reports (left in synthetic tests: HEVC with random or 16 changed bytes in a middle packet, 10-bit H.264 with 16 changed bytes) is still not caught: when the original is to be deleted and the file passes the other checks, the original is deleted.
- When `auto` picks NVENC and the ffmpeg build has `libsvtav1`, a file NVENC cannot encode (a 4:2:2 or 4:4:4 source) is tried again with SVT in the same run. SVT makes such a file 4:2:0, and the log says so once it is converted (`references/setup.md`).
  That retry uses ffmpeg `-xerror`: if ffmpeg ends on an error decoding the source, the file fails and its original stays.
- It records progress in `<root>/.av1batch/`, so a stopped run resumes where it left off.
- By default originals are moved to `<root>_orig`, never deleted.
- A folder run leaves out of its input the videos under this run's `--backup-dir` and this run's `--archive-dir`, and the videos at a path `originals.tsv`
  gives as where an original is kept or archived to (`backup` or `archive`, any row, by path alone; for a set-aside name, its name without the suffix too).
  Junction and link paths are resolved: a video whose real location is one of those is left out, and so is one whose real location cannot be found
  (checked: a junction to the backup folder itself, and a backup folder that is itself a junction, with the root and the backup folder written the same way;
  a junction straight to a folder inside the backup or archive folder, also with a drive path and a share mixed and no record row: the folders above its real location are compared by number, up to the root).
  It says so at its start (`N video file(s) left out as kept originals, ...: <first names>`).
  Such a file is not converted, not deleted by `--delete-original`, never chosen as a copy to delete by `--find-dups` or `--delete-dups`,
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
  (a run that backs up, `--delete-original`, `--delete-dups`), which leaves out a video whose folder cannot be told by number from the backup or archive folder or a recorded
  folder of its name (one side unreadable, one volume numbered by one path and 0 by the other, or 0 on both when one is read by a drive path and
  the other by a share), and says so in one line (`N video file(s) left out: cannot tell whether its folder is <folder>, where originals are kept: ...`,
  with `or N other folder(s) (one named for each file)` when there are more: one folder counted for each video); `--dry-run` and `--find-dups` do not show it.
  `--collect-vr` gathers nothing in such a run. A share folder that is not found is missing only if the share's root answers when asked again;
  a network path or share name error (WinError 53, 67) always counts as unreadable.
  If this run's backup or archive folder cannot be read, every video in the subfolders of the root may be left out this way (videos directly in the root
  are compared with the record only): tell the user that the run then converts next to nothing, and to write the paths one way and run again.
  A missing folder, another volume, and folders read by one kind of path with no numbers on either side are told apart by path, as before.
  Still tell the user to keep one way of writing the paths and, when they were mixed, before `--delete-original` or `--delete-dups`,
  to check with `--dry-run` and `--find-dups` that the backed-up originals are left out.
  Not checked: a share of another PC, a mapped network drive mixed with its share path, a volume GUID path: tell the user to write such a folder one way only.
  Windows: a record whose file name holds `~` followed directly by a digit (an 8.3 short name, `LONGVI~1.MP4`) leaves out the video with that short name in that folder
  (`LongVideoName.mp4`), read once when the input is picked, and one there whose short name cannot be read (also where 8.3 names are off);
  where 8.3 names are off and the lookup succeeds, or elsewhere than Windows, nothing changes.
  A run that leaves any video out for safety deletes no copy with `--delete-dups` either
  (`delete-dups: skipped this run (N file(s) left out for safety; ...)`, also in the `Result:` line and shown by `--dry-run`; `--find-dups` says a run would delete none):
  tell the user to resolve them and run again.
  A new video at a path an old record names, or a plain video in this run's backup or archive folder, is left out too:
  to process it again, the user puts it at a path both outside this run's backup and archive folders and named by no record
  (renaming it inside those folders is not enough). Never suggest editing `originals.tsv`.
- An `originals.tsv` that exists but cannot be read (also text that is not UTF-8) stops the run with exit code 1:
  `Cannot read ...; no video, state.tsv or originals.tsv was changed.` A converting run still writes its start line to `av1batch.log`.
- `.av1batch/moving.json` records an original a run was moving into the backup folder. The next run settles it first, by moving files or writing rows, never deleting.
  When it cannot be read or belongs to another folder, or the files are not as it says, a run that changes files stops (exit 1) and says what to check.
  Never suggest deleting or editing `moving.json`; the user follows the message (close what holds it, run on the folder it was written in, or move away the file it names).
- Not protected, as in earlier versions: an earlier backup or archive folder in the root that the record does not point to
  (no `originals.tsv`, a row cut short in its path, or the root moved or renamed since: the record holds old absolute paths),
  and a folder given to `--try` as `--trial-dir` inside the root (unless named `av1batch-trial`): `--try` leaves no record,
  so a folder run cannot know it, and other videos put there are input. `--trial-dir` goes with `--try` only: a folder run given it stops with exit code 2.
  Before adding `--delete-original` or `--delete-dups`, ask the user whether the root holds such an earlier backup, archive or trial folder;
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
- Originals are kept unless the user has explicitly chosen to delete them; long runs keep them too. Get explicit user confirmation before adding any option that deletes:
  - `--delete-original`: deletes verified originals. VR originals are still kept in `<root>_orig` (also when their source gave errors while read), and other originals of files whose source gave errors while read, or could not be checked for them, stay at their own path.
    An original it deletes is decoded on the CPU to check for such errors (slower than GPU decode for 4K 10-bit HEVC), then once more with `-err_detect explode` before it is deleted.
    That second decode takes more time (on synthetic 1080p files, 45-73% of an NVENC encode's time, 4.5-11% of an SVT encode's).
    Damage neither decode gives an error line for is not caught. Say so when asking for the confirmation.
    In the same question, say that the conversion is lossy (each output loses a little quality; a deleted original cannot be brought back) and what an output does not keep:
    Dolby Vision and HDR10+, HDR10 mastering data with ffmpeg before 7.1, transparency (alpha), interlacing (not deinterlaced), data tracks (timecode, GPS) and closed captions,
    depth above 10 bits, 4:2:2 or 4:4:4 colour (made 4:2:0), and RGB colours. Ask whether their videos have any of these, and suggest keeping those originals.
  - `--delete-vr-original`: together with `--delete-original`, deletes VR originals too. On its own it deletes nothing.
  - `--delete-dups`: deletes duplicate copies at run start.
  A run with either option prints a block starting `WARNING: this run deletes files.` (what it deletes, that it cannot be undone, the checks to do first) and goes on without asking: the block is no confirmation, so ask before adding the option.
  The checks it names, which the user should have done before `--delete-original`: a `--try`, a default run, several outputs played to the end, `<root>_orig` deleted by hand.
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
- `--try <file> --dry-run` writes nothing and only shows the file it would make.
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
   - 3: at least one file failed (read its `FAIL` line). `--try` gives 3 when the file could not be converted.
   - 4: no file failed, but a file was converted from a source that gave errors while read, or that could not be checked for them (its `note: errors reading the source` line). `--try` gives 4 when it made the output and the check came out that way.
   - 1: the run could not start (no encoder, another run on the root).
   - 2: wrong arguments.
   - 130: interrupted.
2. Then space, keeping these apart, from the run's `Space this run` block in the log:
   - video size reduction (`video size:`, from file sizes);
   - where the originals are (`originals:` deleted, kept in the backup folder, left in place for errors reading the source, or moved to the archive);
   - each drive's free-space change: `expected` is computed from file sizes, `observed` is measured and includes any other writes. Say "not available" where the log does, and do not add numbers from earlier runs.
3. With the default backup on the same drive, the drive has less free space after converting; say so plainly.
4. Then list anything the user should check. Files with a `skip: N video tracks` line were not converted (their originals are untouched).
   `output video ends early` and `picture size changes partway` failures keep the original as it was. VR originals are kept in `<root>_orig`, or on the archive drive given with `--archive-dir`; the user may want to check playback before deleting them.
   Files with a `note: source pixel format ... is not 4:2:0` line were made 4:2:0 (less colour detail): the note comes after the file's `done:` line (`--try`: after its `output:` line). Their originals are kept unless `--delete-original` was given.
5. Files with a `note: errors reading the source` line (after `done:`; `--try`: after `output:`), and those a run lists at its start as converted in earlier runs from a source with errors reading it:
   - give the output path and where the original is (its `original:` line; under `--delete-original` it stays at its own path);
   - say that parts of the source may be missing from the output, and ask the user to play it before deleting the original or its backup;
   - `could not be checked` means no errors were confirmed either way: report it the same way. The list at the start and the `Result:` count of earlier runs put such files with those that gave errors;
   - for an original that went to the backup, the list says `kept as a backup` from the record made at the time; it does not check that the backup is still there (`originals.tsv` says where it is);
   - a listed path marked `not found at this recorded path` was moved or deleted after the run: say so, and do not guess where it went;
   - the list comes on every run while the file's `state.tsv` row stays, also after the user has deleted the original.
