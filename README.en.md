# av1batch

[한국어 README](README.md) · full reference in Korean: [all options](docs/OPTIONS.md), [how it works](docs/HOW-IT-WORKS.md), [troubleshooting](docs/TROUBLESHOOTING.md)

av1batch is a Python script, and a skill for Claude Code and Codex CLI, that converts videos to AV1 (`.mkv`) to save disk space. Try one file you pick first; if you like the result, convert the whole folder. It checks every output before it touches an original, and it never deletes one: in this version `--delete-original` is turned off.

Install in Claude Code: `claude plugin marketplace add djtutol/av1batch`, then `claude plugin install av1batch@av1batch`. Codex CLI: `codex plugin marketplace add djtutol/av1batch`, then `codex plugin add av1batch@av1batch`. The rest of the first trial: [Quick start](#quick-start-let-your-ai-try-one-file). It also needs Python 3.8 or later, and ffmpeg with an AV1 encoder.

Without an AI: `git clone https://github.com/djtutol/av1batch.git`, then `python av1batch.py --try "D:\Videos\clip.mp4"` in that folder. It converts only that file, into a new `av1batch-trial` folder beside it; the original stays as it is ([Without an AI](#without-an-ai-windows)).

## Before you start

- **The conversion is lossy.** Each video is encoded again, so the output has a little less quality than the original, and an original that is deleted cannot be brought back. A default run keeps every original in `<folder>_orig`.
- **`--delete-original` is turned off in this version (0.6.1)**, and so is `--delete-vr-original`: a run given either says so and stops with exit code 2 before it reads or changes anything. Every original stays in `<folder>_orig`; check that folder yourself and delete it by hand ([Before you delete originals](#before-you-delete-originals)). Turning it back on is worked on in [#79](https://github.com/djtutol/av1batch/issues/79).
- **Check your players.** Some older TVs, phones, set-top boxes and players cannot play AV1 or MKV. Play a `--try` output on the devices you use first.
- **ffmpeg 6.1 or later** is needed; for HDR sources, 7.1 or later (before 7.1 the HDR10 mastering data is lost). A distribution's ffmpeg is often older (Ubuntu 22.04 has 4.4, Debian 12 has 5.1): use a build from [Linux, WSL and macOS](#linux-wsl-and-macos). With an ffmpeg before 6.1, av1batch stops at the start and says which version it needs.
- **It takes time.** A whole collection can take hours to days. A stopped run resumes where it left off when run again.
- **File types**: `.mp4` `.m4v` `.mov` `.mkv` `.avi` `.wmv` `.flv` `.ts` `.m2ts` `.mpg` `.mpeg` `.webm`. `--delete-dups`, `--find-dups` and `--collect-vr` look only at these too.
  - Other video types (`.mts`, `.m2t`, `.trp`, `.tp`, `.3gp`, `.3g2`, `.asf`, `.ogv`, `.f4v`, `.vob`, `.mxf`, `.rm`, `.rmvb`, `.divx`, `.ogm`, `.m2v`, `.mod`, `.tod`, `.dv`, `.wtv` and so on) are not converted and stay where they are; the dry run, the start of a run and the `Result:` line count them by type (`N video files of types that are not converted: 2 .vob and 1 .mxf`). A type not in this list is not told.
  - The `.vob` of a DVD and the `.mxf` of a camera card are often one video in several files, or have their sound in another file. Converted one by one with `--try` they give pieces or a silent output. Join a DVD into one file with another program first.
- **Information that may change or be lost.** Check the per-file notices in `--dry-run`, during conversion and under `Information changes` at the end of a folder run. Keep the originals if you need this information.
  - Dolby Vision and HDR10+ dynamic metadata trigger a skip with any codec, including in `--try`. To accept this loss, add `--allow-hdr-loss`. For HEVC in a folder also add `--skip-codec none`. AV1 is always skipped.
  - av1batch compares HDR10 mastering and MaxCLL/MaxFALL fields in the source and output. It treats a zero light level as unspecified. The final notice says which fields are present, missing or could not be checked. Exact values are not compared.
  - The output loses transparency (alpha) and data tracks (timecode, GPS). MP4 chapters are copied separately, so their text track alone does not trigger this warning. Embedded closed captions (CEA-608/708) can disappear. There is no deinterlacing, so moving edges may show combing.
  - Depth above 10 bits is reduced. Odd dimensions can change by one pixel depending on the encoder. If they change, the notice gives both sizes. SVT also reports a change from 4:2:2 or 4:4:4 to 4:2:0 after conversion.
  - RGB sources use CPU decoding even with NVENC. Both the RGB to YUV conversion and the output matrix tag use BT.709.
  - AV1 and codecs excluded from a folder run need only the stream check. For candidates, ffprobe also reads the first 16 packets of the main video. If none yields a frame, it tries once more with 300 packets. It can miss later metadata or anything ffprobe does not report.
  - A file with more than one video track (a dashcam's front and rear cameras, multi-angle video) is not converted: it is skipped, and every run says so (`skip: N video tracks: ...`, counted in the `Result:` line). When its first video is AV1 already or of a `--skip-codec` codec (`hevc` by default), it is skipped for that first, with no word on its tracks.
  - A file with an audio track whose codec ffmpeg does not know is not converted: MKV cannot hold that audio, and av1batch does not drop it silently. The dry run, `--try` and every folder run say which track and tag (`skip: ffmpeg does not know the codec of audio track ...`). It is not recorded as done, so a later ffmpeg that knows the codec converts it; a file recorded as failed by 0.5.1 or earlier needs `--retry-failed`.
- **Audio that goes on after the video**: an MKV or WebM with a `DURATION` tag on its video track, and an MP4 or MOV, say where their video ends, so such a file converts. A TS, an MKV without that tag and the like do not, and such a source cannot be told from an output whose video stopped early: when its video ends before the file's length by more than the larger of 1 s and 0.5% of its length, it fails and its original stays where it is.
- **A TS whose video moves to another stream for a while** (a broadcast recording whose video PID changes and comes back): when ffmpeg finds a new video stream partway through the encode, the output would leave that part out, so the file fails and its original stays where it is (`a video stream appears partway`).
- **Audio that first appears partway** (mostly TS, M2TS and MPG): the tracks are listed from the first few MB or seconds of a file. When ffmpeg finds a new audio stream after that during the encode, the output would leave its sound out, so the file fails and its original stays where it is (`an audio track appears partway`). The dry run cannot tell. To convert it with its sound, first make a copy: `ffmpeg -probesize 50M -analyzeduration 36000M -fflags +genpts -i in.ts -map 0:v -map 0:a -c copy copy.mkv`, with `-probesize` well above the byte the message gives. When the message gives a PID instead (`PID 0x101, AAC, from byte 9,190,944`), read the audio from that byte on: `ffmpeg -copyts -fflags +genpts -i in.ts -f mpegts -skip_initial_bytes 9190944 -i in.ts -map 0:v -map "0:a?" -map 1:a -c copy -avoid_negative_ts make_zero copy.mkv`. `could not check for audio that appears partway` means that it is not known whether there is such audio: look at the file's tracks first (`ffprobe` with the same two options).
  - **A TS with data or subtitle tracks is read once more to its end after the encode**, as ffmpeg does not report audio that takes over the PID of such a track or that speaks after a later one. With AAC in it, it was read before the encode already, and that read is used. On a slow disk this takes about as long as reading the file; on a fast one, parsing it can add to that. Audio that the first look did not list and that later is only in the track list, with no sound, fails nothing (a track that is empty from the start still fails with a header error, [#106](https://github.com/djtutol/av1batch/issues/106)). Audio that appears partway and is scrambled, cut off or damaged, so that its content is not known, fails as `could not check`.
  - **`data that looks like audio appears partway`** is a guess: the track list names no codec, and three times the start of a packet (PES) had a frame header of AC-3, AAC, MPEG audio or DTS with a length that fits, so it may be sound. Damaged or repeated data can lead to it too: play the original to see whether there is sound. A data track that a track list calls audio for a moment, with data in it then, fails too, also when that list has another program number than the file's program table (PAT).
  - **Still missed**: audio that the track list does not call audio, when it is very short, not one of those codecs, not aligned to its packets, or listed as data by mistake ([#108](https://github.com/djtutol/av1batch/issues/108)). Listen to an output to its end before you delete the original.
  - **Files converted by 0.5.2 or earlier may lack audio that appears partway, and still be recorded as done** (0.5.2: mainly TS and M2TS with data or subtitle tracks): run `--try` on such originals in `<folder>_orig` with this version, or compare the sound, before deleting them. Up to 0.5.1, check MPG and FLV too.
- **AAC whose sample rate or channel count changes partway** (mostly broadcast TS and M2TS): an MKV holds the settings of AAC once for a track, so the sound after the change may play at the wrong pitch or not at all. When a file has a sign of such a change, its sound is decoded and compared with what the output would have. If they differ, it fails before its encode and its original stays where it is (`the sound's settings change partway`), also when the comparison cannot be finished (`could not check whether the sound's settings change partway`). To convert it, first make a copy with the sound in one setting: `ffmpeg -fflags +genpts -i in.ts -map 0:v -map 0:a -c:v copy -c:a aac -b:a 192k -ar 48000 -ac 2 copy.mkv` (this makes 5.1 stereo; `-ac 6 -b:a 384k` keeps 5.1).
  - For this a TS or M2TS with AAC is read once to its end before the encode (`reading the source first`), and an MPG, AVI or WMV only when its AAC has the settings in each frame (ADTS), an FLV only when its sound is PCM. With a sign of a change, the file is read once or twice more for each such audio track to compare its sound. The dry run does not check it.
  - AC-3, E-AC-3, DTS, MP2, MP3 and AAC as LATM in a TS play right in the output when they change, and convert. AAC in FLV or MP4 whose settings are given again partway, even the same ones, cannot be converted, which shows only after the encode: make the same copy.
  - **Still missed**: a change of one or two frames (about 0.05 s at 44.1 or 48 kHz) after which the sound is right again, as it cannot be told from one damaged header, also when such changes come many times, and a change that the frame headers do not show, such as 24 kHz AAC that becomes HE-AAC, whose high sounds may then be lacking.
  - Do not change an original while it is converted: it is read again when its size or modification time changed, but a change that keeps both cannot be seen.
  - **Files converted by 0.6.0 or earlier may have such wrong sound, and still be recorded as done**: before deleting originals in `<folder>_orig`, look for them with the command in [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md#060까지-변환한-파일-확인하기) (Korean), or run `--try` on them with this version. Both only point to suspects: compare the sound of an output with its original before you delete that, also when nothing is found.
- **What is checked before an original goes**: the output's codec, its video track count, its length and the end of its video track itself (within the larger of 1 s and 0.5% of the source's length; not only the container, which an audio track that goes on makes longer; held to the source's video end where the source gives it, else to the whole file's length), that the picture size did not change partway (ffmpeg would keep the first size throughout: `picture size changes partway`), that no video stream appeared partway (`a video stream appears partway`), its audio, subtitle and attachment counts, bit depth and HDR tags, its frame count (within the larger of 1% and two frames, when the source header gives one; MKV and TS usually do not), and a test decode. Any mismatch fails the file and leaves the original as it was. A check that cannot be made counts as failed: ffmpeg's report that cannot be read (another program holds it), is cut short or gives no picture size (`picture size could not be checked: ...`). When the end of the output's video cannot be read, the run says so (the original is in the backup folder). Only ffmpeg's own lines in its report count, never a title or comment of the source.
- **On the disk first**: the output is written to the disk before its last check, and a backup copied to another drive before the original is removed (Windows `FlushFileBuffers`, Linux `fsync`, macOS `F_FULLFSYNC`). On Linux and macOS the folder of each new name is synced too, as are the folder above a backup folder just made and the folder of `moving.json`; Windows cannot sync a folder (NTFS keeps names in its journal). A file system that does not support a folder sync (`EINVAL`, `ENOTSUP`) is passed over. An I/O error syncing the backup's name fails the file and stops the run, with the original, the backup copy and `moving.json` left. An I/O error syncing the folder of the output's new name leaves the files where they are (the output in its folder, the original in the backup folder, recorded) and says `WARNING: cannot write <folder>'s names to the disk`; the `Result:` line counts it and the run ends with exit code 3. A process that dies or is interrupted never loses both files; after a power cut or a drive pulled out, a device that ignores flush requests (some USB drives) cannot be relied on.
- **Never over another file**: the output takes its name (`<name>.mkv`) only in a way that cannot write over a file: a Windows rename, Linux `renameat2(RENAME_NOREPLACE)`, macOS `renamex_np(RENAME_EXCL)`, else a hard link and then the temp name removed. On a file system with none of these, the file fails and the original stays (`cannot rename without risk of replacing ...`). So a name another file took during the encode is never written over: the file fails and both are kept. A temp name that cannot be removed after the link is left and said. Another program changing the temp output just before it takes its name is a known limit ([#65](https://github.com/djtutol/av1batch/issues/65)).

## Quick start: let your AI try one file

Install the plugin in Claude Code or Codex CLI, pick one video, and ask. Commands are for Windows PowerShell.

1. Add the GitHub repository `djtutol/av1batch` as a marketplace and install the plugin. Run only the lines for the tool you use. Without git, install it first with `winget install -e --id Git.Git` and open a new window.
   ```powershell
   # Claude Code
   claude plugin marketplace add djtutol/av1batch
   claude plugin install av1batch@av1batch

   # Codex CLI
   codex plugin marketplace add djtutol/av1batch
   codex plugin add av1batch@av1batch
   ```
   Then start Claude Code or Codex CLI again. The plugin carries the script and the setup check. To install only the skill (`npx skills add`) and to update, see [Plugin details](#plugin-details).
2. Ask like this; change only the path.
   ```text
   Convert just this one file to AV1 as a trial: D:\Videos\summer trip.mp4. Leave the original and the other files in that folder alone, and ask me before installing anything that is missing.
   ```
   The AI checks Python, ffmpeg and ffprobe (and asks before installing what is missing), converts only that file with `--try`, and tells you where the output is and how big it is.
3. Check the result. The output is a new file, `D:\Videos\av1batch-trial\summer trip.av1.mkv`; the original stays where it was. Play and compare, then delete the `av1batch-trial` folder when you are done. A second trial makes `summer trip.av1 (2).mkv` instead of overwriting.

Next requests: `What would be converted in D:\Videos? Show me first` → `Start converting it, keep the originals` → `How far along is it?`

## Without an AI (Windows)

```powershell
git clone https://github.com/djtutol/av1batch.git $HOME\av1batch   # without git: winget install -e --id Git.Git first
cd $HOME\av1batch
powershell -ExecutionPolicy Bypass -File .\skills\av1batch\scripts\setup-windows.ps1            # check only, changes nothing
powershell -ExecutionPolicy Bypass -File .\skills\av1batch\scripts\setup-windows.ps1 -Install   # install only what is missing, via winget; then open a new window
$env:PYTHONUTF8 = 1
python av1batch.py --try 'D:\Videos\summer trip.mp4'   # just this file; the original and other files stay as they are
python av1batch.py D:\Videos --dry-run                # what a folder run would convert, changes nothing
python av1batch.py D:\Videos                          # the whole folder; originals are moved to D:\Videos_orig
```

- The setup check looks for Python 3.8+, and ffmpeg (with an AV1 encoder) and ffprobe that actually run. Only with `-Install` does it install, and only what is missing (Python 3.12, Gyan.FFmpeg); running it again leaves working tools alone. If it says to run Python as `py -3`, use that instead of `python`.
- `--try` reads exactly that one file. A folder's `--limit 1` is different: it works down the queue (usually largest first) and stops once one file has been converted in place, its original moved to `_orig`. Skipped and failed files do not count, so that file may not be the first in the list. Folder runs leave `av1batch-trial` folders out.
- Linux, WSL and macOS work the same with `python3` and paths such as `/mnt/d/Videos`; to install what it needs there, see [Linux, WSL and macOS](#linux-wsl-and-macos).
- The script itself is `skills/av1batch/scripts/av1batch.py`. The `av1batch.py` in the repository folder only runs it with the same arguments, so the `python av1batch.py ...` commands here work from the repository folder as written.

## Plugin details

Claude Code and Codex CLI use the same skill (`skills/av1batch`) and the same script. The scripts (`av1batch.py`, `setup-windows.ps1`) are in the skill folder, `skills/av1batch/scripts/`, so the copy each tool caches at install time contains them. `SKILL.md` is a short guide (request to command, safety rules, how to report); the details it needs only for some requests (reading progress, restoring an original, duplicates, setup and encoders, background runs) are in `skills/av1batch/references/`, which the cache contains too.

| | Claude Code | Codex CLI |
|---|---|---|
| add the marketplace | `claude plugin marketplace add djtutol/av1batch` | `codex plugin marketplace add djtutol/av1batch` |
| install | `claude plugin install av1batch@av1batch` | `codex plugin add av1batch@av1batch` |
| check | `claude plugin list` | `codex plugin list` |
| update | `claude plugin marketplace update av1batch`, then `claude plugin update av1batch@av1batch` | `codex plugin marketplace upgrade av1batch`, then `codex plugin remove av1batch@av1batch` and `codex plugin add av1batch@av1batch` |
| remove | `claude plugin uninstall av1batch@av1batch` | `codex plugin remove av1batch@av1batch` |

- Manifests: `.claude-plugin/marketplace.json` and `.claude-plugin/plugin.json` (Claude Code), `.agents/plugins/marketplace.json` and `.codex-plugin/plugin.json` (Codex CLI). Tested by adding the GitHub repository `djtutol/av1batch` (Windows, Claude Code 2.1.347, Codex CLI 0.177.3: installed with the two lines above into empty settings folders, then `--try` run with the script in the plugin's cache). Both copy the plugin into a cache at install time (`~/.claude/plugins/cache`, `~/.codex/plugins/cache`) and read that copy, so get a new version with the update commands above and start the CLI again.
- The plugin installs nothing by itself. Missing programs are installed only when you agree, through `setup-windows.ps1 -Install`.
- For development, you can add a cloned repository folder instead (`claude plugin marketplace add <repo folder>`, `codex plugin marketplace add <repo folder>`). After `git pull`:
  - Claude Code reads `skills/` straight from the folder you added: start Claude Code again.
  - Codex CLI reads the copy it made in `~/.codex/plugins/cache` at install time: run `codex plugin remove av1batch@av1batch`, then `codex plugin add av1batch@av1batch`, and start Codex CLI again.
- Only the skill, without the plugin, with the skills CLI (needs Node.js): `npx skills add djtutol/av1batch -g -a claude-code -a codex -y`. It puts the skill folder (script and reference files included) in `~/.agents/skills/av1batch`, where Codex CLI reads it, and a link to it in `~/.claude/skills/av1batch`, where Claude Code reads it: the same places as a link install. The script is found with no environment variable (tested on Windows with skills CLI 1.11.0: installed into an empty home folder, then `--try` run with the script there). Update: `npx skills update -g -y`; remove: `npx skills remove av1batch -g -y`.
- Without the plugin, you can also link or copy the `skills/av1batch` folder into `~/.claude/skills` or `~/.agents/skills` instead ([docs/INSTALL.md](docs/INSTALL.md#플러그인skill-설치와-갱신), in Korean). A copy carries the script in its `scripts/` folder and the reference files in `references/`, and needs no environment variable; copy it again after an update. An `AV1BATCH_SCRIPT` set for an earlier copy still works: the skill uses the script it names (the repository's `av1batch.py` runs the moved script). Remove it to use the copy's own script.
- The progress pane for Claude Code is an experimental, optional extra: `claude plugin install av1-progress@av1batch`, then set the video folder in `/config`. Its text is in Korean only, and how it is set up and what it shows may change or go away in a later version ([#18](https://github.com/djtutol/av1batch/issues/18)).

## Convert a whole folder (Windows)

Once the one-file trial looks good. `D:\Videos` stands for your folder. Nothing in these steps deletes an original.

1. Check the encoder. This encodes a generated test picture for half a second; no video of yours is read.
   ```powershell
   python av1batch.py --check-encoder
   ```
   Look for `auto picks: nvenc` or `auto picks: svt`. If both fail, follow the `Fix:` line.
2. See what would be converted. This changes, moves and creates nothing, not even the `D:\Videos\.av1batch` state folder.
   ```powershell
   python av1batch.py D:\Videos --dry-run
   ```
   Video files of 1,000,000 bytes or less are left out of folder runs. When there are any, a line below the summary says `N video files of 1,000,000 bytes or less left out`; they are not listed. `--try` converts one of them.
3. Convert one file in place. The run works down the queue and stops once one file has been converted; skipped and failed files do not count, so it may not be the first in the list. The original of the converted file is moved, not deleted, to the same relative path under `D:\Videos_orig`. To try one file you pick, use `--try <file>`.
   ```powershell
   python av1batch.py D:\Videos --limit 1
   ```
   `output:` is the converted file and `original:` is where the original went. For example `D:\Videos\sub\clip.mp4` becomes the output `D:\Videos\sub\clip.mkv`, with the original at `D:\Videos_orig\sub\clip.mp4`. Read the `Space this run` block below: while the original is kept on the same drive, free space goes *down* by the output's size.
4. Play the output. To undo, see [Restore an original](#restore-an-original).
5. Run the whole folder in the background. Originals still go to `D:\Videos_orig`.
   ```powershell
   python av1batch.py D:\Videos --detach
   ```
   `--detach` starts the conversion as a background process apart from the terminal and waits until that run holds the folder's lock and has opened its log (the encoder test before that can take a minute or two). Then it prints the PID and where the log (`<folder>\.av1batch\av1batch.log`) and the output file (`<folder>\.av1batch\run.out`) are, and returns 0. That 0 means the conversion is under way, not that it succeeded: the outcome is the last `Result:` line below `=== run start (pid <PID>)` with that PID in the log. The run keeps going when the terminal closes, and a path with spaces needs only one pair of quotes, as in `'D:\My Videos'`. If the run ends before it converts (another run on the folder, no encoder), it shows that output and exit code instead (only that run's lines: a background run starts each line it writes to `run.out` with `[<token>] `, the token in its `=== ... --detach <token>:` header, and writes the line whole once it ends; other runs on the folder write to the same file); if it cannot confirm the start within 5 minutes, it says `Could not confirm that the background run started` and returns 1.
   To free the space, check the outputs, then delete the originals in `D:\Videos_orig` yourself ([Before you delete originals](#before-you-delete-originals)). `--delete-original` is turned off in this version.
   With NVENC and no `--no-hwdec`, `--try` and the default run use GPU decoding for supported non-RGB sources. The GPU passes over some damage the CPU decoder reports. To check a file more before you delete its backup, run `--try <file> --no-hwdec` to see the CPU decode's check too.

- Stop after the current file: `New-Item D:\Videos\.av1batch\STOP`. Resume: run the same command again.
- Progress: `Get-Content D:\Videos\.av1batch\av1batch.log -Tail 20 -Wait`.

Linux, WSL and macOS work the same with `python3` and paths such as `/mnt/d/Videos`; start long runs in the background the same way, `python3 av1batch.py /mnt/d/Videos --detach` (on macOS it also keeps the Mac awake until the run ends). Originals go to `<folder>_orig`; delete them yourself once you have checked the outputs.

## Before you delete originals

In this version (0.6.1) `--delete-original` is turned off: av1batch never deletes an original, it moves each one to `<folder>_orig`. To free the space, delete originals from there yourself, only after these steps. A deleted original cannot be brought back.

1. Trial: `python av1batch.py --try 'D:\Videos\summer trip.mp4'` converts one file; play the output.
2. Default run: `python av1batch.py D:\Videos`. No original is deleted; they are moved to `D:\Videos_orig`.
3. Check: play several of the outputs (`.mkv`) yourself, to the end, and see that the last `Result:` line gives exit code 0 ([Exit codes](#exit-codes-and-the-last-line)).
   Even with exit code 0, look up each source name or `Information changes` in `.av1batch/av1batch.log`. A successful trial saves notices in the output's `.log`. Keep originals when important information is missing or could not be checked.
4. Check `_orig` yourself, then delete by hand: see that each original there has its output, and delete only the originals you are sure of from `D:\Videos_orig`.

A run given `--delete-original` or `--delete-vr-original` reads and changes nothing: it says `turned off in this version` and ends with exit code 2. Turning it back on is worked on in [#79](https://github.com/djtutol/av1batch/issues/79).

A run with `--delete-dups` prints a block of lines at its start, beginning with `WARNING: this run deletes files.`: what it deletes, that this cannot be undone, and what to check first. It asks nothing and goes on. `--dry-run` and `--find-dups` delete nothing and do not print it.

## Restore an original

`<folder>\.av1batch\originals.tsv` records where each original is. Columns: the original's path, `backup`/`archive`/`deleted`/`source`, location, size; with several lines for one file, the **last** one is current. The commands below take only lines whose first column is exactly the given path, check that a file of the recorded size is at the recorded location, move the output aside to `<name>.av1.mkv`, and move the original back. If anything cannot be confirmed, or a target already exists, they stop without overwriting anything. This also works when the original has the output's name (an H.264 `clip.mkv`).

Do not use these commands for an original whose state is `source`: the source gave errors while read, so the original was left at its own path and there is nothing to restore, and its output may have another name such as `<name>.av1.mkv`. The commands go on only when the state is `backup` or `archive`, and otherwise stop without changing anything.

Change only the `$root` and `$rel` lines, then paste the whole block into PowerShell.

```powershell
& {
  $root = 'D:\Videos'        # the converted folder
  $rel  = 'sub/clip.mkv'     # the original's path: first column of state.tsv, / separated
  $list = Join-Path $root '.av1batch\originals.tsv'
  $row  = Get-Content -LiteralPath $list -Encoding UTF8 |
          Where-Object { ($_ -split "`t")[0] -ceq $rel } | Select-Object -Last 1
  $f = @(if ($row) { $row -split "`t" })
  if ($f.Count -lt 4 -or $f[1] -notin 'backup', 'archive' -or -not (Test-Path -LiteralPath $f[2] -PathType Leaf) -or
      (Get-Item -LiteralPath $f[2]).Length -ne [long]$f[3]) { throw "original not confirmed; nothing changed: $row" }
  $orig  = $f[2]
  $dst   = Join-Path $root $rel.Replace('/', '\')
  $out   = [IO.Path]::ChangeExtension($dst, '.mkv')          # the output
  $aside = [IO.Path]::ChangeExtension($dst, '.av1.mkv')
  Rename-Item -LiteralPath $out -NewName (Split-Path $aside -Leaf) -ErrorAction Stop
  Move-Item -LiteralPath $orig -Destination $dst -ErrorAction Stop
  "restored $dst <- $orig (output: $aside)"
}
```

On Linux, WSL and macOS change `root` and `rel`. The recorded location must be a path this system sees (a record made by a WSL run, from WSL; one made in Windows, from PowerShell).

```bash
(
  root=/mnt/d/Videos        # the converted folder
  rel='sub/clip.mkv'        # the original's path: first column of state.tsv, / separated
  row=$(awk -F'\t' -v r="$rel" '$1 == r' "$root/.av1batch/originals.tsv" | tail -n 1)
  where=$(printf '%s\n' "$row" | cut -f2); orig=$(printf '%s\n' "$row" | cut -f3); size=$(printf '%s\n' "$row" | cut -f4)
  if [ -z "$row" ] || { [ "$where" != backup ] && [ "$where" != archive ]; } || [ ! -f "$orig" ] ||
     [ "$(wc -c < "$orig")" -ne "$size" ]; then
    echo "original not confirmed; nothing changed: $row" >&2; exit 1
  fi
  dst="$root/$rel"; out="${dst%.*}.mkv"; aside="${dst%.*}.av1.mkv"
  if [ -e "$aside" ] || ! mv -n "$out" "$aside" || [ -e "$out" ]; then echo "could not move the output aside; nothing moved" >&2; exit 1; fi
  if [ -e "$dst" ] || ! mv -n "$orig" "$dst" || [ -e "$orig" ]; then echo "could not move the original back; the output stays as .av1.mkv" >&2; exit 1; fi
  echo "restored $dst <- $orig (output: $aside)"
)
```

- The restored original stays `done` in `state.tsv`, so a re-run does not convert it again, as long as its row in `state.tsv` is whole (also when its file name holds U+2028, U+2029 or U+0085: `state.tsv` rows are split at LF, CRLF and a lone CR only; after a row with no line break at its end, a new row starts on a new line). Limit: a row an earlier version wrote right after a row with no line break at its end (also one cut right after a U+2028 or the like in a name) is read as one row with it, so its file is not read as `done` and can be converted again; the set-aside `.av1.mkv` is already AV1 and is skipped. Delete it yourself if you do not want it.
- Moved on with `--archive-dir`: the record says `archive` and the full archive path, the same as the log's `archive: <file> -> <path>` line.
- If the archive step could not move it (another file of that name already there, not enough space), the original stays in the backup folder and the record stays `backup` (log: `archive: kept on backup disk`). If a new file took its name meanwhile, the original is kept as `<name>.av1arch-<token>` and the record names that file. A same-named file in the archive folder is then not this original. At its start, the next folder run (not `--dry-run` or `--find-dups`) gives the original its name back if the name is free, and the record follows; of several files set aside from one name, the one the record names gets it first.
- With the backup folder inside the folder converted (`--backup-dir <folder>\BK`, `<folder>\sub\BK`, ...):
  - A folder run leaves these videos out of its input.
    1. Videos under this run's `--backup-dir`, and under this run's `--archive-dir` when it is inside the folder converted, also those whose real location is under one of them once junctions and symbolic links are resolved (a junction `<folder>\Z` to `<folder>\BK`, or `<folder>\BK` itself a junction to another folder).
    2. Videos at a path any row of `originals.tsv` gives as where an original is kept (`backup`) or archived to (`archive`), also those whose real location is that path, and, when that path is a set-aside name (`<name>.av1arch-<token>`), the video at the name without the suffix. A video whose real location cannot be found is left out too.
  - After converting `Media/Trip`, running on `Media` leaves its originals in `Trip_orig`. The scan reads `.av1batch/originals.tsv` in subfolders at every depth, including paths from custom backup and archive runs. It never updates a child record or archives a child's kept original. The same exclusions apply to previews and duplicate searches.
  - When `X/.av1batch` has a missing or empty record or incomplete rows, the run protects the whole sibling `X_orig`. An unpaired `_orig` suffix alone does nothing. If the latest recorded backup or archive is missing or inaccessible, a possible match elsewhere must have both the same original or recorded filename (ignoring case) and the same byte count. A file at the recorded path itself stays protected regardless of size.
  - Look below `left out as kept originals` for examples and the subfolder records involved. A conversion checking subfolder records lists all exclusions in `.av1batch/av1batch.log` and gives the count in `Result:`. If a different video happens to match and its folder contains only new videos without backups or records, run that folder directly. To convert a kept original, copy it under a new name into a separate input folder outside the backup and archive folders and run there.
  - An unreadable subfolder record or a subfolder's `moving.json` stops the run (exit 1), even for a preview. Finish the interrupted move in that subfolder first. The scan does not read records above the input folder. Do not run directly on a backup folder.
  - A video left out is not converted, not deleted by `--delete-original`, never chosen as a copy to delete by `--find-dups` or `--delete-dups`, and not moved by `--collect-vr`: when a run leaves any video out this way, it gathers no VR group at all (`collect: skipped this run (N file(s) left out for safety; ...)` at its start, and `VR collect skipped: ...` in the `Result:` line; `--dry-run` shows the same).
    - Which group that video belongs to is not asked: a video left out changes which copy `--delete-dups` keeps and which files a group still has, so it can change the target folder of another group. With the backup folder inside the folder converted, `--collect-vr` therefore gathers nothing; resolve the videos left out (one way of writing the paths, the backup folder outside) and run again.
    - An output `state.tsv` finds for a file converted twice is not compared or deleted when it is in such a place.
    - When any are left out, the run says so at its start: `N video file(s) left out as kept originals, ...: <the first three names>`.
  - The record is matched by path alone: the file is left out even if its size or modification time differs from the record, or a later row (`archive`, ...) follows for that rel. So a new video put where an old record points, and a plain video that was in this run's backup or archive folder from the start, are left out too.
  - To process such a video again, put it at a path that is both outside this run's backup and archive folders and not in the record: inside them, a name the record does not hold is still left out.
  - The archive folder (`--archive-dir`, and the record's `archive` rows) goes through the same tests as the backup folder (spellings, junctions, a name ending in a space or dots).
  - Paths are compared with Windows' `\\?\C:\...`, `\\.\C:\...` and `\\?\UNC\server\...` taken as the same place as `C:\...` and `\\server\...` (also when `--backup-dir` or the folder is written that way on one side only).
  - A backup folder whose name ends in a space or two dots (`BK `, `BK..`), which only the long form can name, has its videos left out too. With the folder converted written the plain way (`C:\...`), giving `BK` or `BK ` as the backup leaves out the videos of `BK`, `BK ` and `BK..` there; with it written `\\?\...`, giving `BK ` leaves out those of `BK` as well, and giving `BK` leaves out neither `BK ` nor `BK..` (the same for `AR` and `AR ` as `--archive-dir`; checked on Python 3.14, giving `BK ` also on 3.12. Python 3.8 drops the `\\?\` when it resolves the path, so such a folder cannot be given as the backup there).
  - A single trailing dot (`BK.`) is dropped: the name is compared as `BK`.
  - A folder written both as a local drive path (`C:\...`) and as a share of the same PC (`\\localhost\C$\...`, `\\?\UNC\localhost\C$\...`) is not the same place by its path, so folders are also compared by their file number (volume number and file ID): videos in a folder under the root with the number of this run's backup or archive folder are left out, and so is a video in a folder with the number of the folder of a recorded path, under the recorded name.
    - Checked with this PC's administrative share `\\localhost\C$`: the backup folder only as a share, the root only as a share, and the first run's backup as a share with the default backup in the next run, each in both share spellings with `--delete-original`, `--delete-dups` and `--find-dups` (the archive folder only by the input list of `--dry-run`).
    - A folder whose name ends in a space or dots (`BK `, `BK..`) is also read by the path a file in it is opened by (the long form), and the file name is compared apart, so its videos are left out also when the folder converted and that backup folder are written one as a drive path and one as a share (then the backup folder given leaves out that folder's videos only, not the neighbours `BK`, `BK ` and `BK..` named above; but when a `backup` row of `originals.tsv` names the same file name in `BK` or `BK `, and the folder given or the recorded folder is `BK `, the neighbour's video of that name (in `BK` or `BK `) is left out too, as a recorded path is also read by its folder without the trailing space; checked with the root in the long form and the backup folder as a long-form share. Of these, giving `BK` with the record in `BK ` differs from the versions before: one of the two same-named videos used to stay input, and both are left out now).
    - A video reached through a junction or link is also compared, by number, with the folders that hold its real location, so a junction pointing straight to a folder inside the backup or archive folder (`<folder>\J` to `OUT\sub`) is left out too; going up from the real location stops at the folder converted itself (a junction to a folder inside it stays input, as before).
  - A folder whose number cannot be read (missing, no access, a share that cannot be reached, a file system that gives 0) is never taken for another; only the path tests apply to it.
    - A folder on a share that is not found is taken as missing only when the share's root (`\\server\share`) answers when asked again, each time: an earlier answer is not used, as a share can stop answering during a run.
    - A network path or share name error (WinError 53, 67, ...) always counts as a folder that cannot be read.
  - But a run that changes files (one that converts and moves originals to the backup, `--delete-original`, `--delete-dups`) leaves a video out when its folder cannot be told by number from this run's backup or archive folder, or from a folder the record names under the same file name (one of them cannot be read: no access, a share that does not answer; or one volume gives a number by one path and 0 by the other; or one volume read by a drive path on one side and a share on the other gives 0 on both). Such a video is neither converted, nor deleted, nor moved by `--collect-vr` (that run gathers no VR group), and the run says so at its start in one line: `N video file(s) left out: cannot tell whether its folder is <folder>, where originals are kept: ...` (the exit code is unchanged).
    - A run that backs up leaves it out too: converting it would move the original away from the path the record names, where a later run that deletes looks for it.
    - When several folders cannot be told, the line names one and adds `or N other folder(s) (one named for each file)`: the count is of the first folder found for each video, so a video that cannot be told from several folders counts once.
    - When this run's backup or archive folder cannot be read (also when one volume written both ways gives 0 on both sides), every video in the subfolders of the folder converted may be left out this way; videos directly in the folder converted are compared with the record only and stay. Such a run converts next to nothing: when that line shows, write the paths one way and run again.
    - A missing folder (such as a default backup not made yet), another volume, and folders read by one kind of path (both drive paths, or both shares) that give 0 on both sides count as told apart and are compared by path, as before.
    - `--dry-run` and `--find-dups` print this line only when checking subfolder records.
  - Checked with this PC's administrative share `\\localhost\C$`: a backup folder whose name ends in a space or two dots given as a share on one side and as a drive path on the other (both ways, the next run with the same `--backup-dir` and with the default backup), a junction to a folder inside a backup folder outside and inside the folder converted (no record, both ways; the archive folder only by the input list of `--dry-run`), a test that makes reading the backup folder's number by the share fail or give 0 (both ways; also a run that backs up), a test where the share's root answers once and then the recorded folder and the root both raise `FileNotFoundError` (WinError 53 and 67 too; also `--delete-vr-original` and `--collect-vr`; no real server fault was reproduced), and a test that makes every folder number 0 with the folder converted as a drive path and the backup folder as a share (the same `--backup-dir` and the default backup; no real file system without numbers was tried), each with `--delete-original` and `--delete-dups`.
  - Keeping one way of writing the paths is still the safer choice. If they were mixed, check with `--dry-run` and `--find-dups` before a delete option that the backed-up originals are left out (`left out as kept originals`).
  - A file's own number is not compared, so a hard link to an original in the backup folder, kept under the root by another name or in another folder, is input (deleting that name leaves the original in the backup folder).
  - On Windows, when a file name in the record holds a `~` followed directly by a digit (an 8.3 short name, `LONGVI~1.MP4`), each video's short name is read when the input is picked, and the video of that short name in that folder (`LongVideoName.mp4`) is left out too, and so is a video there whose short name cannot be read. Short names (`~1`) recur in other folders, so a run that cannot tell folders apart by number may leave out a video of the same short name in another folder too. On a volume with 8.3 names off nothing changes when the lookup succeeds (it gives the file's own name); when it fails, the video is left out as above. Elsewhere than Windows nothing changes. The check is made once, when the input is picked: a name changed during the run is not followed.
  - Not checked: a share of another PC, a network drive mapped to a drive letter mixed with its share path, a volume GUID path (`\\?\Volume{...}\`) mixed with a drive path. Write such a folder one way only too.
- If `originals.tsv` exists but cannot be read (another program holds it without read sharing, permissions, text that is not UTF-8), the run says `Cannot read <path> (<error>); no video, state.tsv or originals.tsv was changed.` before changing any of those and ends with exit code 1 (`--dry-run` and `--find-dups` too). A converting run (not `--dry-run` or `--find-dups`) still writes its start line to `av1batch.log`; `--find-dups` can create the `logs` folder only. With no such file it goes on with an empty record.
- `<folder>\.av1batch\moving.json` is left by a run stopped while it moved an original into the backup folder. The next run settles it first, by moving files or writing rows and never deleting, so do not delete or edit it by hand. When it cannot be read (held by another program, cut short, another folder's, or this folder moved or renamed), a run that changes files stops with exit code 1 before changing any, and says what to check.
- Limits, where this protection does not hold:
  - Moving or renaming the input folder itself can leave its own record pointing to old absolute paths. Only subfolder records use the name and size fallback. A backup inside the renamed folder could become input or be deleted as a duplicate. Move it outside the folder or specify it with `--backup-dir` before running.
  - Old backups and archives that these checks cannot identify remain input. Examples include an unrecorded custom location and an original whose folder and file name both changed. A duplicate removal run could delete such a file.
  - A trial folder given to `--try` with `--trial-dir` is input to a folder run over a folder that holds it, unless it is named `av1batch-trial`: `--try` leaves no record, so a later folder run cannot know that folder. The trial outputs in it (AV1) are skipped, but another video put there is converted and then deleted with `--delete-original`.
    - A folder run given `--trial-dir` changes nothing, says `--trial-dir goes with --try FILE only; ...` and ends with exit code 2 (it used to ignore the option and convert).
    - Leaving that folder out of the input was not chosen: a later run could only know it from a record `--try` would have to write, and `--try` makes no state folder.
- Before using `--delete-dups`, check that the folder converted holds no earlier backup or archive folder the record does not point to and no trial output folder other than `av1batch-trial`, and move any outside it (one earlier backup folder is also left out when given as `--backup-dir`, one earlier archive folder when given as `--archive-dir`). Keeping the backup and archive folders outside the folder converted is recommended (the default `<folder>_orig` is outside).
- Videos in `<folder>\.av1batch` and `av1batch-trial` were already left out of the input before.
- `deleted` means `--delete-original` of an earlier version removed it; it cannot be restored. Files converted before this record existed: use the log's `original:` line and any `archive:` line after it.
- `source` means the source gave errors while read, so an earlier version left the original at its own path despite `--delete-original`. It is at the recorded location: there is nothing to restore. The output is beside it (`output=` in the `state.tsv` note). The commands above stop on this state.

## Interrupted backup moves

**Do not delete either file or edit or delete `moving.json`.** For MKV the source name may already hold the AV1 output and the backup may be the only original. Reconnect the drives and rerun the same command. Add `--retry-failed` for files marked failed.

- A cross-drive copy reads the original once more to record SHA-256 and records the new copy’s volume and file number. Recovery checks size and hash even when timestamps match. On Windows exFAT a rename can change the file number. Before removing the source name, a backup move from Windows exFAT reads both files again to check them against the original hash. These extra reads take time, especially for large files on slow external drives.
- After a copy failure or Ctrl+C, `Checking interrupted backup` shows the source and backup paths. Wait for the check to finish. If interrupted, rerun the command and keep any listed `.av1partial-<token>` until you verify a complete backup.
- If copying fails, the running process can reclaim space by removing its own verified copy when the original is intact. On Windows it clears the read-only attribute only on that copy. For example, if a player has the original open, other files can still convert. Close the player and rerun with `--retry-failed`.
- After a crash, recovery retains the copy as `.av1partial-<token>` beside the backup and retries. Delete this file only after verifying a complete backup. Empty, partial and complete copies all require the original hash to match, the recorded copy identity, no other hard link and all copied bytes to match the start of the original. Recovery stops if any check fails, including a crash between creating an empty copy and recording its identity.
- If recovery stops, read both `Source` and `Backup`. Only if you verify the original at the source and the backup is a separate file, move the backup to an unused name outside both folders and retry. If the source is absent or holds the output, preserve any unverified backup separately and restore an independently verified original matching the displayed SHA-256 to the empty backup path before retrying.
- Same-volume renames and hard links, like older records, have no original hash. If both names are empty because you moved the original, put it back unchanged at the source or backup path and retry. The original metadata must match exactly, including the file number at the source and the modification time at either path. An AV1 codec alone cannot identify the output. If the record cannot verify the original, keep both files and the record intact. Copy an independently verified original to a fresh input folder and run there with an empty backup folder. This leaves the old folder pending.

## Linux, WSL and macOS

Needed: Python 3.8 or later, git, and ffmpeg with ffprobe. The ffmpeg build must have an AV1 encoder (`libsvtav1`, SVT-AV1 on the CPU, or `av1_nvenc`, NVENC on an NVIDIA RTX 40 series GPU or newer) and the `libdav1d` decoder, which checks each output.

Debian, Ubuntu and WSL (apt):

```bash
sudo apt update
sudo apt install python3 git ffmpeg
```

The distribution's ffmpeg may be older than 6.1 (Ubuntu 22.04 has 4.4, Debian 12 has 5.1; check with `ffmpeg -version`), or lack `libsvtav1` or `av1_nvenc`; Ubuntu 24.04's 6.1 converts, but loses the HDR10 mastering data of HDR sources. If it is older than 6.1, or the check below finds neither encoder, use a static build from [BtbN FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases) instead, and point av1batch at it with `AV1BATCH_FFDIR`:

```bash
mkdir -p ~/ffmpeg && cd ~/ffmpeg
curl -LO https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz
tar xf ffmpeg-master-latest-linux64-gpl.tar.xz --strip-components=1
echo 'export AV1BATCH_FFDIR=$HOME/ffmpeg/bin' >> ~/.bashrc && source ~/.bashrc
```

NVIDIA GPU: on Linux, install the distribution's current driver (Ubuntu: `sudo ubuntu-drivers install`, then reboot). In WSL, install the driver on Windows only, never inside WSL. `nvidia-smi` shows the GPU when it is ready.

macOS (Homebrew):

```bash
brew install python git ffmpeg
```

Macs have no NVENC, so av1batch uses SVT-AV1 there; add `--encoder svt` to skip the test encode.

Check the encoders. With `AV1BATCH_FFDIR` set, run `"$AV1BATCH_FFDIR/ffmpeg"` instead of `ffmpeg`.

```bash
ffmpeg -hide_banner -encoders | grep -E "av1_nvenc|libsvtav1"   # one or both must be listed
ffmpeg -hide_banner -decoders | grep libdav1d                   # must be listed: it checks the outputs
ffprobe -version | head -n 1                                    # ffprobe must run too
```

An encoder in the list may still fail (no GPU, an old driver). Once you have the repository, a test encode tells for sure, in about a second and with no video of yours:

```bash
git clone https://github.com/djtutol/av1batch.git ~/av1batch && cd ~/av1batch
python3 av1batch.py --check-encoder   # 'auto picks: nvenc' or 'auto picks: svt'; exit code 1 when neither works
python3 av1batch.py --try ~/Videos/clip.mp4
```

## Reading the space report

At the end of a run, `Space this run` counts only this run's files and keeps three things apart:

| Line | Meaning | Kind |
|---|---|---|
| `video size: A -> B (C smaller)` | originals minus outputs, wherever the originals went | from file sizes |
| `originals:` | `deleted`, `kept in <backup>`, `left in place` (errors reading the source), or `moved on to <archive>` | checked at the end |
| `drive of ...: expected ..., observed ...` | one line per drive involved (folder, backup, archive); a drive holding several of them is counted once | `expected` from file sizes; `observed` is free space measured at start and end |

Example: 10 GB shrinks to 4 GB. The video is 6 GB smaller, but with the original kept on the same drive the drive has 4 GB *less* free (`expected -4.00 GB`). Deleting the original gives `+6.00 GB`; a backup on another drive gives `+6.00 GB` on the folder's drive and `-10.00 GB` on the backup drive. `observed` also includes anything else written to that drive meanwhile. A drive that cannot be seen from here (an archive drive not mounted in WSL) is shown as `not available`, not guessed.

## Exit codes and the last line

A folder run ends with one line on this run's files (on screen and as the last line of `av1batch.log`):

```
Result: 12 converted, 3 skipped, 1 failed; exit code 3 (see the FAIL lines above)
```

`, N not started` is added when `--limit`, `STOP` or low free space left files undone, `(stopped for want of free space)` too in the last case, `(2 .vob and 1 .mxf not converted: types left out)` for video types that are not converted, `(N with no readable video in earlier runs, not retried: add --retry-failed)` for files recorded as `skip_noprobe`, `(some results only in state.unsaved.tsv, not in state.tsv)` when another program held `state.tsv` to the end, `(N failed in earlier runs, not retried: add --retry-failed)` when files that failed before were left out, `(N converted from a source with errors reading it, original(s) kept)` when such a file was converted in this run, `(N converted without a check for errors reading the source, original(s) kept)` when a file was converted whose check could not be finished, `(N converted in earlier runs from a source with errors reading it, listed at the start)` for those of earlier runs, `(N files of 1,000,000 bytes or less left out)` when small video files were left out, and `(N converted whose folder could not be written to the disk)` after such a warning; several share one pair of brackets, separated by `;`.

| Exit code | Meaning |
|---|---|
| 0 | ran to the end, and in this run no file failed and no file was converted from a source that gave errors while read or could not be checked for them. Skipped files, files left by `--limit` or `STOP` and earlier failures that were not retried still give 0. `--try` gives 0 too when it skips the file with a reason |
| 1 | could not start: a folder that cannot be listed or written, no usable encoder, another run on the same folder, an `--archive-dir` problem, an `originals.tsv` that exists but cannot be read, a `state.tsv` that another program holds and the like. `--check-encoder` gives 1 when no encoder works |
| 2 | wrong options or arguments; a folder that is not there or is a file, or the top of a drive without `--backup-dir` (nothing is made); also `--delete-original` or `--delete-vr-original`, turned off in this version (nothing is read or changed) |
| 3 | at least one file failed in this run (`fail` in `state.tsv`; also a file that is gone or cannot be read), or results could not be written to `state.tsv`, or `--delete-dups` met an error (nothing was converted then), or `--find-dups` could not read some files (its report is written without them; not every read error gives 3), or a VR group was not gathered for an error, or the folder of a converted file could not be written to the disk (an I/O error: `WARNING: cannot write ... to the disk`, the files left where they are). `--try` gives 3 when it could not convert the file |
| 4 | ran to the end with no failed file, but in this run a file was converted from a source that gave errors while read, or whose check for them could not be finished; its original is kept ([Sources that give errors while read](#sources-that-give-errors-while-read)). With a failed file too, 3. `--try` gives 4 when it made the output and the check came out that way |
| 5 | no file failed, but the run stopped before its end for want of free space (`Stopping: ...`). Make room and run the same command again to go on. With a failed file too, 3; 5 comes before 4. `--delete-dups` may have deleted copies before the stop. Where the free space of the backup drive cannot be read, that drive is not checked |
| 130 | interrupted with Ctrl+C |

`--detach` returns 0 once the background run holds the lock and is converting; a run that ends before that gives its own exit code, and a start not confirmed within 5 minutes gives 1. The conversion's outcome is the log's `Result:` line.

## Sources that give errors while read

> What this section says of `--delete-original` (the CPU decode of an original to delete, the strict check before deleting, the original left at its own path) is how that option works once it is turned back on. It is turned off in this version ([#79](https://github.com/djtutol/av1batch/issues/79)): the original of a file whose source gave errors goes to the backup folder like any other, marked `original=backup`.

ffmpeg can finish an encode and exit 0 while leaving out the parts of a source it could not read. A default run compares frame counts only when the source's header gives one (an MKV usually does not), so a shorter output can pass it (`--delete-original` also compares them with the count of its strict check). The check of where the output's video track ends catches an output whose end is missing, not one with a part missing in the middle. So when the **last successful attempt**, the encode that made the output, gave any line ffmpeg wrote at `-loglevel error` while reading or decoding the source, or those lines could not be checked to the end, av1batch does this.

- av1batch counts the lines from ffmpeg's output while it encodes. The same text goes to that file's log in `.av1batch/logs/`, but the check does not open the log again, so another program holding the log open, or removing it, does not change the outcome.
- Encode stopped: if reading ffmpeg's output fails (a pipe read error), that encode attempt is stopped and fails as an ffmpeg error does. ffmpeg is ended, the attempt's temp output is never committed (the next attempt writes over it, or it is removed when the file fails), and the original is not touched; the screen and the log say `reading ffmpeg's messages failed`. The next attempt (CPU decode after GPU decode, SVT after an automatic NVENC) follows if there is one; if every attempt fails, the file is recorded as `fail` (exit code 3) and the run goes on to the next file. It is that attempt that fails: when a next attempt succeeds, the file is handled as any other, with the original deleted or backed up as usual for that attempt's output, and with no other problem the exit code is 0.
- Stopped by a write error: if writing the log file or the terminal fails during an encode (`OSError`, such as a full disk), ffmpeg is ended and waited for, and the run stops at that file with a traceback and exit code 1 (for a write error that happens once). That file's next attempts (CPU decode, SVT) are not made, the files after it are not processed, and the original is not touched. The temp output (`.av1tmp.mkv`) a folder run leaves is removed when the next folder run starts. `--try` leaves the reserved output name (an empty `<name>.av1.mkv`), its temp output (`.av1tmp.mkv`) and its log in the trial folder (`av1batch-trial` by default, or `--trial-dir`), and the next `--try` writes the next free name in that folder (such as `<name>.av1 (2).mkv`).
- Not checked (`unchecked`) is something else: an output was made but whether reading the source gave errors is not known. That is not taken as no errors, and the original is kept as below. There are two cases.
  - The record of the error lines of the encode, or of the strict check below, is incomplete: the note says `note: errors reading the source could not be checked (ffmpeg's messages were not all read; log: ...)`. In the current code an encode whose output could not be read to its end fails as above, so this case is a safeguard for a missing record.
  - The strict check of `--delete-original` (below) ended with a non-zero exit code and no error line: the note says `note: errors reading the source could not be checked (the strict check ended with exit code N and no error line; log: ....check.log)`.
- Lines not counted: those from the encoder and the output side, SVT-AV1's settings (`Svt[info]`), the progress lines, and lines worded exactly as ffmpeg words them when the GPU cannot decode a 10-bit H.264 source and ffmpeg decodes it on the CPU instead: `[h264 @ …] Hardware is lacking required capabilities`, `[h264 @ …] Failed setup for format cuda: hwaccel initialisation returned error.`, and the same `cuarray` line (seen on an RTX 4060 with ffmpeg n9.1). Any other error line in the same log still counts.
- For a file tried again, only the lines of the last attempt, the one that made the output, count. Errors in a failed earlier attempt only (GPU decode, NVENC) do not make this case.
- An original this run deletes or replaces under `--delete-original` is decoded on the CPU instead of the GPU, also when NVENC encodes: the GPU decoder passes over some damage the CPU decoder gives error lines for (an MKV with part of some slices damaged, a TS with its last video packet cut short; seen on an RTX 4060, driver 621.14, ffmpeg n9.1). Only when a file that would have been decoded on the GPU (NVENC, no `--no-hwdec`, a codec the GPU decodes) is moved to the CPU this way does the screen and `.av1batch/av1batch.log` say `CPU decode (--delete-original): the GPU decoder passes over some damage`. Files decoded on the CPU anyway (`--encoder svt`, `--no-hwdec`, MPEG-4 Part 2) get no such line. The default backup, a VR original backed up without `--delete-vr-original`, and `--try` delete no original, so they still decode on the GPU.
  - What changes for sound files: in an independent review's synthetic H.264 and HEVC controls of a fixed resolution (that GPU, ffmpeg n9.1), all 77 pairs with an output had the same video and audio stream hashes as with GPU decode. The whole MKV file's bytes differed in all 77 (container UIDs and the like). An H.264 TS whose resolution changes midway and an MPEG-2 source got a different video stream (with no sign of lower quality).
  - Encode time changed by -3% to +3% for 8-bit H.264 and HEVC (720p to 4K) and by +76% for a 4K 10-bit HEVC file in the implementer's measurements, and by +3.5% for a 720p H.264 file and +83% for 4K 10-bit HEVC in the independent review's (that GPU, a 32-thread CPU). These are the files measured, not an upper limit; a slower CPU can add more.
- An original that `--delete-original` deletes or replaces, from an encode that gave no error line reading the source, has its video stream decoded once more on the CPU, all of it, before the original is deleted (#37). This decode uses `-err_detect explode`, which makes some damage the usual decode passes over without a line (common in synthetic HEVC tests) give error lines. The screen and the log say `strict check (--delete-original): decoding the video once more on the CPU (-err_detect explode)`, then `strict check: <seconds> s, exit code <N>, <M> error lines`, and ffmpeg's messages go to `.av1batch/logs/<file>.check.log`. When a long folder path would make that name longer than 255 bytes (the cap on file names), its front is cut and `~<8-digit hash>` goes before `.check.log`. The encode log (`<file>.log`) keeps the name it had.
  - One error line from this check is handled as the encode's error lines are (below: the output is kept, the original stays at its own path, exit code 4). A check that ends with a non-zero exit code and no error line, or whose messages could not be read to their end, counts as not checked (`could not be checked`, with one of the two notes above). On this damage ffmpeg writes error lines and still exits 0 (seen with synthetic HEVC), so the exit code alone does not decide. Lines left out: those not counted above, and the timestamp line `[null @ …] Application provided invalid, non monotonically increasing dts to muxer in stream …` that this check, which decodes without writing an output, writes after the decoder has dropped a frame. Any other `[null @ …]` line counts as an error line.
  - The encode command is not changed. With `-err_detect explode` in the encode itself, ffmpeg leaves out of the output each frame it reports (in the synthetic samples, 1 to 6 of 120 frames for HEVC, up to 15 for H.264), and 8 MP4 originals, whose header gives a frame count, ended as failed checks (`fail`, exit code 3) instead of converted with the original kept (exit code 4). Four of them, H.264, were converted with the original kept before this check too, from the encode's own error lines. So it decodes apart from the encode.
  - Runs that delete no original (the default backup, a VR original's backup, `--try`), files whose encode already gave error lines, and files whose original stays for a failed output check or the size ratio get no such check.
  - Sound files: in 12 synthetic sound files (H.264 8- and 10-bit, HEVC 8- and 10-bit, MPEG-2, MPEG-4 Part 2, open GOP, 4:4:4, variable frame rate, an MKV with subtitles and an attachment, H.264 and HEVC TS) the check flagged none, and the exit code, the `state.tsv` status, the output's video stream hash and whether the original was deleted were the same as without it (NVENC picked by auto, SVT taking the 4:4:4 file). On real video files, an `-err_detect explode` decode gave no error in 29 clean files decoded to the end (H.264 20, 8-bit HEVC 5, AV1 2, WMV2 2) and in parts of 8 AV1 screen recordings (measured with a decode command with that option, not with av1batch). **10-bit HEVC originals, and originals recorded in HEVC or H.264, were not checked with real files.**
  - If a sound file is flagged by mistake: it is converted, and its original is not deleted but stays at its own path. The screen and the log say `original: kept at <original> (not deleted despite --delete-original: errors reading the source)` and `note: errors reading the source: ffmpeg reported N lines (first: ...; log: ...<file>.check.log)`, `state.tsv` gets `source_errors=N original=source output=<output>`, and with no failed file the exit code is 4. Later runs list it at their start. Play the output, then delete the original yourself.
  - Added time: one more decode of the original's video. The check uses 4 decode threads (`-threads 4`), to leave the CPU less busy. On synthetic 1080p 10-second files (8-bit H.264, 8- and 10-bit HEVC), timing the encode and this check in turn, three times each, the medians put this check at 45% to 73% of the time of an NVENC encode that decodes on the CPU, and 4.5% to 11% of an SVT (preset 6) encode (Ryzen 9 5900XT, 4 decode threads, one at a time). The time and speed of the `done:` line and the time column of `state.tsv` stay the encode's own, as before; the check's time is in the `strict check:` line above and in `check_secs=<seconds>` in the `state.tsv` note. These are the files measured, not an upper limit: a source that is heavy to decode, such as 4K 10-bit HEVC, or a slower CPU can take more.
- The file is still converted, so files with light errors that converted before (broadcast recordings, for example) do not become failures.
- Even with `--delete-original`, its original is neither deleted nor replaced: it stays at its own path. The output is `<name>.mkv`; when the original is an `.mkv` of that name, the output goes to `<name>.av1.mkv` (then `<name>.av1 (2).mkv` and so on), as `--try` names its outputs. `originals.tsv` records `source`.
- An exception: a VR original goes to the backup folder despite `--delete-original` unless `--delete-vr-original` is given, and so it does in this case too, recorded as `original=backup`.
- The default backup and `--archive-dir` move the original as before; the notes below are there so you know before deleting the backup.
- An original left at its own path and its output are not moved by `--collect-vr` (`collect: <file> left in place: ...`) and not deleted as duplicates by `--delete-dups` (`dup: kept <file> ...`), whether left in this run or an earlier one. Other copies with the same content are handled by the usual rules.
- Log: after the file's `done:` line, `note: errors reading the source: ffmpeg reported N lines (first: ...; log: ...)`, or `note: errors reading the source could not be checked (...)`; with `--delete-original` also `original: kept at <original> (not deleted despite --delete-original: errors reading the source)` (`... could not be checked)` when not checked).
- `state.tsv`: status `done`, with `source_errors=<lines, or unchecked> original=<source|backup> output=<output path>` after `out_md5=…` (and `check_secs=<seconds>` after it, when the strict check ran) in the note.
- Outcome: the `Result:` line's brackets get `N converted from a source with errors reading it, original(s) kept`, or for files not checked `N converted without a check for errors reading the source, original(s) kept`, and with no failed file the run ends with exit code 4. `--try` makes the same check, prints the `note:` and ends with 4.
- A later run does not convert the file again (it is `done`) and leaves the original where it is. Every run (`--dry-run` too) lists such files near the start and adds `N converted in earlier runs from a source with errors reading it, listed at the start` to the `Result:` brackets. Earlier runs' files do not change the exit code.
- That list looks at the recorded paths when it is given: a missing output gets `(not found at this recorded path)`, and a missing original left in place `original not found at its recorded path <path>`. It does not look for files moved elsewhere.
- The list comes on every run as long as the file's row is in `state.tsv`: also after you have played the output and deleted the original yourself, when it says the original was not found. No option takes a file off the list.

Not caught (as tested with synthetic videos):

- Damage in streams copied as they are (audio, subtitles, attachments): they are not decoded during the encode, so nothing reaches the log. A 40-second MP4 with only its audio damaged ended `done`. The start, middle and end test decode catches such damage only where it reads.
- Damage that neither the encode's CPU decode nor the `-err_detect explode` decode before deleting gives an error line for. Of 72 synthetic 720p 4-second videos (for each of H.264 8- and 10-bit and HEVC 8- and 10-bit: the last 2/3 of 15 packets at the start, of 15 at the end and of the last packet zeroed, the last 2/3 of a middle packet random, 16 bytes of a middle packet random × MKV, MP4, TS; one whole packet zeroed × MKV, MP4; an MKV with its last 150,000 bytes cut), converted with `--delete-original`, 33 originals were deleted or replaced before this check and 15 after. The 18 more kept are the zeroed HEVC 8- and 10-bit files (start, end, last × three containers). The 15 left are 6 HEVC with a random middle packet (8- and 10-bit × three containers), 6 HEVC with 16 bytes changed (8- and 10-bit × three containers) and 3 10-bit H.264 with 16 bytes changed. Under `--delete-original` such originals are deleted or replaced. These numbers are for this synthetic set, not the chance of losing an original among real files. Not every kind of damage was tried.
- Paths that delete no original (the default backup, a VR original's backup, `--try`) decode a supported codec on the GPU when NVENC encodes, so they do not flag the damage the GPU decoder passes over. The original stays in the backup (with `--try`, where it is) and is not deleted.
- The other way round, a TS recording that starts mid-stream, whose frames before the first keyframe cannot be decoded (`non-existing PPS`, `no frame!`), is caught: those frames are missing from the output, so its original is kept.

## VR originals

A file taken for VR keeps its original in `<root>_orig` even with `--delete-original`; add `--delete-vr-original` to delete those too (both are turned off in this version: every original is moved). A file is VR by either rule:

- Name: a file or folder name below the folder has `VR` standing apart, with no Latin letter or digit before it and no Latin letter after it (`[VR] title.mp4`, `title_VR_.mp4`, `VR\title.mp4`, `title VR180.mp4`; only Latin letters count, so Korean names such as `한글VR영상.mp4`, `VR한글.mp4` and `한글VR.mp4` are VR), or a release code: two Latin letters or more, `VR` and up to two more letters, then `-` and a digit or, without a hyphen, two digits or more (`ABCVR-123`, `ABCVR123`, `xyzvr00123`, `13xyvr00123`, `ABCVRA-123`), or `VR` and one to four letters followed the same way (`VRXY-123`, `VRXY00123`). Case does not matter. `DVR\clip.mp4`, `driver.mp4`, `survival.mp4`, `DVR-123.mp4`, `DVR2023.mp4` and `2VR.mp4` are not VR by name. Taking a file for VR by mistake only keeps its original; missing a VR file deletes its original under `--delete-original`, so code-like names count (`MyDVR-123` is VR too).
- Resolution: 2:1 and 3840 wide or more, or square and 2160 or more.

The log line `VR by name (<name>)` or `VR by resolution (<w>x<h>)` says which rule matched. The VR groups that are run back to back use the name rule only.

## Encoders

- `--encoder auto` (default): at run start, a 0.5 s test encode of a generated picture. NVENC if it works, else SVT-AV1 (CPU, about 4x slower). The choice and the reason go to the log (`encoder choice:`). If neither works it stops and says what to fix.
- `--dry-run` and `--find-dups` choose from ffmpeg's encoder list without a test encode. They check ffmpeg support with one generated 64×64 frame. **A dry run also reads video files** to flag possible information loss. It can take time with many files, especially at high resolutions.
- `--encoder nvenc` or `--encoder svt` is used as given, with no test and no fallback.
- When `auto` picks NVENC and the ffmpeg build also has `libsvtav1`, a file whose NVENC encode ends with an ffmpeg error is encoded again with SVT in the same run, in folder runs and `--try` alike. The log says `retrying with libsvtav1 (CPU)`, and the `encoder choice:` line ends with `a file NVENC cannot encode is tried again with libsvtav1 (CPU)`. A file whose output fails the check is not encoded again; if SVT fails too, the file is recorded as `fail` as before. This SVT retry uses ffmpeg `-xerror`: when ffmpeg ends abnormally on an error decoding the source, the file is recorded as `fail` and its original stays. Damage in copied streams (audio, subtitles) and in the container is not all checked. `--encoder svt` given by the user and NVENC encodes do not stop this way; [Sources that give errors while read](#sources-that-give-errors-while-read) applies to them instead. If the build has no `libsvtav1`, a failed NVENC encode says so and what to do. The usual case is a 4:2:2 or 4:4:4 source (camcorders, screen recordings, editing intermediates): AV1 NVENC on an RTX 4060 refused both.
- SVT encodes 4:2:0 only, so a 4:2:2 or 4:4:4 source becomes 4:2:0: less colour detail, the same bit depth up to 10-bit. This holds for the fallback and for `--encoder svt`. Once such a file is converted (`done`, or a `--try` output), the log says `note: source pixel format <format> is not 4:2:0`; skipped and failed files get no note. Originals are kept in the backup folder by default; if you need their colour detail (for editing), do not use `--delete-original`.
- Hardware: NVIDIA RTX 40 series or newer for AV1 NVENC. RTX 30 and older have no AV1 encoder. AMD (RX 7000 and newer) and Intel (Arc, recent integrated GPUs) have AV1 hardware encoders, but av1batch does not use them yet; on those PCs it converts with SVT on the CPU.
- Audio and subtitles are copied as they are, except that mov_text subtitles become srt. When a source has several audio or subtitle tracks and none is marked default (TS and AVI, for example), the output marks none either. Which track is then picked automatically differs between players.

## Options added for first use

| Option | Default | Meaning |
|---|---|---|
| `--encoder` | `auto` | `auto`, `nvenc` or `svt` (see above) |
| `--try FILE` | - | convert only this file into a new file in an `av1batch-trial` folder beside it (`--trial-dir DIR` for another folder; `--trial-dir` goes with `--try` only, a folder run given it ends with exit code 2); the original and every other file stay as they are, no state folder is made. With `--dry-run` it writes nothing and only shows the output name it would use |
| `--check-encoder` | off | test both encoders, show which one `auto` picks and how to fix a failure, then exit; needs no folder. With an ffmpeg before 6.1 it says `is too old: av1batch needs ffmpeg 6.1 or newer` and exits 1 |
| `--collect-vr` | off | after the last file of a VR group spread over several folders, move the group into one folder. Without it, no file changes folder. Skipped for the whole run when the run leaves any video out for safety (`collect: skipped this run ...`) |
| `--detach` | off | start the conversion in the background, apart from the terminal and session, print its PID and where its log and output file (`<folder>/.av1batch/run.out`) are, and return. On macOS it keeps the Mac awake until the run ends. Not with `--dry-run`, `--find-dups`, `--try` or `--check-encoder` |

## Known limits

These are rare situations; until they are fixed, they can be avoided as below.

- (For when `--delete-original` is turned back on; it is off in this version.) When the backup folder that `originals.tsv` records as a share path briefly reads as missing during a run (while the share itself answers), a `--delete-original` run can lose originals. Do not disconnect or move a share during a run, and do not use `--delete-original` on a folder whose backup folder is on a share path. ([#59](https://github.com/djtutol/av1batch/issues/59))
- Renaming files in the folder converted during a run can move a Windows 8.3 short name (`LONGVI~1.MP4`) to another file, and `--delete-dups` can then delete a file that should be kept. Do not rename files in the folder converted while a run is going on. ([#61](https://github.com/djtutol/av1batch/issues/61))
- When `originals.tsv` records a share path whose folder cannot be read, what `--find-dups` or `--dry-run --delete-dups` shows for deletion can differ from what `--delete-dups` then deletes. Write the paths one way only, all drive paths or all share paths. ([#62](https://github.com/djtutol/av1batch/issues/62))
- On an exFAT drive (common on external disks), `--delete-dups` fails for every file, leaving both. Default backup moves support exFAT. [Interrupted backup moves](#interrupted-backup-moves) with older records may still need manual checks. ([#72](https://github.com/djtutol/av1batch/issues/72))
- Finish a subfolder run before starting a parent run, and vice versa. They have different locks. The input list is picked once and can go out of date during another run. ([#74](https://github.com/djtutol/av1batch/issues/74))
- If another program changes a file being converted (the original, or the temp output `<name>.av1tmp.mkv`) during a run, a damaged output can be recorded as done (and replace an `.mkv` original), or the changed file can be deleted. Do not overwrite or change videos in the folder converted with other programs while a run is going on. ([#65](https://github.com/djtutol/av1batch/issues/65))

## Duplicate search and the folder's lock

- One real run per folder: a second one ends at once with "Another av1batch run is already working on ...". The lock goes by the folder's number (volume number and file ID), so the same folder written by its drive path (`C:\...`) and by a share (`\\localhost\C$\...`) is one lock. When that number cannot be read (a file system that gives none), another run by another path cannot be told, so the run stops with exit code 1 ("Cannot tell whether another av1batch run is working on ...") before it changes any video, `state.tsv` or `originals.tsv` (the `.av1batch\logs` folder may already have been made). The lock file is in the user's temp folder (`TEMP`), so it only stops runs that share that temp folder: runs by another user account, or from another PC by a share, are not stopped. A run's temp outputs have names of their own (`<name>.<lock key>-<run>.av1tmp.mkv`); at its start a run leaves the temp output of another run going on (on a folder above or below) alone, and goes on past one it cannot remove. Before an original moves into the backup folder, the move is written down in `.av1batch\moving.json`; an error or Ctrl+C during the move is settled by where the files are (an original at its path gets no row; one only in the backup folder is recorded or moved back). What cannot be settled then is left there, and the next run settles it before it reads its input (also after the run was killed). Recovery after a crash moves files or writes rows and deletes none. See [interrupted backup moves](#interrupted-backup-moves) for the hash check, partial copies and when a run stops. Do not delete or edit `moving.json` by hand. When it cannot be read (held by another program, cut short, another folder's, or this folder moved or renamed), a run that changes files stops with exit code 1 before changing any (`--dry-run`, and `--find-dups` without `--delete-dups`, still run). A row of `originals.tsv` that cannot be written whole stops the run before its next file. A line that does not end with a line break, or two rows run together, is not read as a row, and every path in it is left out of the input.
- `--find-dups` writes its report (`<folder>\.av1batch\duplicates.tsv`) and ends. It changes no video and does not hold the folder's lock, so it can run while a conversion is going on.
  - Exception, checked once when the search starts: if the report lists deleted copies (result `deleted`), the search takes the lock for an instant to see whether another run is going on. If one is, or the report cannot be read, or the lock cannot be checked (an error opening, locking or letting go of the lock file), it leaves the report as it is and stops with exit code 1, saying which of these it was. Search again after that run ends.
  - A conversion started in that instant can end with "Another av1batch run is already working"; run it again. `--try` takes no lock, so this check never stops it.
  - The check is made only at the start: the report of a `--delete-dups` run that began deleting after the search started can be written over when the search ends. What was deleted stays recorded in `state.tsv` (`dup_deleted`) and `av1batch.log`.
- The search does not look at the videos a folder run leaves out as kept originals (under this run's backup folder and under an archive folder inside the folder converted, at paths `originals.tsv` gives as where an original is kept or archived to, and junction or link paths whose real location is one of those): such a file is not chosen as a copy to remove. When two conversions of the same original are compared (`converted`), an output `state.tsv` finds in such a place is not compared. An original in an earlier backup or archive folder the record does not point to is searched, so with another file of the same bytes it can be deleted as a `same` copy. To check a `converted` copy, the original's MD5 is read from the backup folder as before. When this run leaves any video out for safety (those above, and those whose folder cannot be told), `--delete-dups` deletes nothing in that run: with that video gone from its groups, another copy is kept, and a file that would have been kept (another output, say) could go as a copy in another group. The run says so at its start, `delete-dups: skipped this run (N file(s) left out for safety; run again after they are resolved)`, and in the `Result:` line (`delete-dups skipped: ...`); it still writes the report (`duplicates.tsv`), each copy `kept (delete-dups skipped: ...)`. `--dry-run` shows the same line, and `--find-dups` says `delete-dups: a run with --delete-dups would delete no copy (...)`. Resolve the videos left out and run again.
- The kinds of duplicates and which copy is kept: [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md#중복-파일---find-dups---delete-dups) (in Korean).

All other options are listed in [docs/OPTIONS.md](docs/OPTIONS.md#옵션) (in Korean).
