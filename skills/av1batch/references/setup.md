# Setup: Python, ffmpeg and the encoder

Read this when `--check-encoder` fails, a program is missing, or the user asks about encoders or GPUs. `<script>` and the Python command are as in `SKILL.md`.

## ffmpeg

- The script uses `$AV1BATCH_FFDIR/ffmpeg` if that variable is set, else `ffmpeg` on PATH.
- It needs `av1_nvenc` (NVIDIA RTX 40 or newer) or `libsvtav1` (any CPU), plus `libdav1d`.
- It needs ffmpeg 6.1 or newer. For HDR sources prefer 7.1 or newer and check the output notices for missing HDR10 mastering data. Before 6.1, `--check-encoder` and every run stop with `is too old: av1batch needs ffmpeg 6.1 or newer` (exit code 1).
  A distribution's ffmpeg is often older (Ubuntu 22.04: 4.4, Debian 12: 5.1): install a newer build as below (Linux and WSL: a BtbN FFmpeg-Builds release) and point `AV1BATCH_FFDIR` at it.

## Check and install on Windows

1. Check: `scripts/setup-windows.ps1` in the folder of `SKILL.md` checks Python, ffmpeg and ffprobe in one go and changes nothing:
   `powershell -ExecutionPolicy Bypass -File <skill folder>\scripts\setup-windows.ps1`
2. It ends with `Missing: ...` (exit 1) or `Everything av1batch needs is here` (exit 0).
   - The next command it prints (install, or the encoder check) names the files by full path in single quotes, for PowerShell. The line below it, `(in cmd.exe: ...)`, is the same command for cmd.exe, in double quotes. Run the one for the shell in use.
   - cmd.exe expands `%name%` inside double quotes too: a path holding `%name%` of a variable that is set (such as `%USERNAME%` typed as part of a folder name) becomes another path there. For such a path, use the PowerShell line.
3. Install only after the user says yes, by adding `-Install`. It installs through winget only what is missing (Python 3.12, Gyan.FFmpeg).
4. Then the user opens a new terminal.

Elsewhere (Linux, WSL, macOS), point the user to the setup section in the repository: docs/INSTALL.md "환경별 설정" / README.en.md "Linux, WSL and macOS". Never install drivers.

## Encoder choice

- `python3 <script> --check-encoder` takes about a second and reads no video. It test-encodes a generated picture with each of av1batch's two encoders (NVENC, SVT) that the ffmpeg build has, prints `auto picks: nvenc|svt`, and a `Fix:` line when neither works (exit code 1).
- Leave `--encoder` out. The default `auto` does the same test at run start: if NVENC fails it, the run uses SVT when SVT passes (CPU, about 4x slower), logging `encoder choice: ...` with the reason.
- That choice is made once, at run start. When `auto` picks NVENC and the ffmpeg build also has `libsvtav1`, a file whose NVENC encode ends with an ffmpeg error is tried again with SVT in the same run, folder runs and `--try` alike. A file whose output fails the check is not.
  - The log says `retrying with libsvtav1 (CPU)` for that file. The `encoder choice:` line ends with `a file NVENC cannot encode is tried again with libsvtav1 (CPU)` when this is on.
  - The usual case is a 4:2:2 or 4:4:4 source (camcorders, screen recordings, editing intermediates): AV1 NVENC refused both on an RTX 4060.
  - The SVT retry uses ffmpeg `-xerror`: when ffmpeg ends abnormally on an error decoding the source, the file fails and its original stays. Damage in copied streams (audio, subtitles) and in the container is not all checked. `--encoder svt` given by the user and NVENC encodes do not stop this way; for them, errors reading the source keep the original instead (`progress.md` in this folder).
  - If SVT fails too, the file is recorded as `fail` as before (`--try` keeps no state file and exits 3). The `FAIL` line names the last attempt's log; the `state.tsv` note has the ffmpeg exit code and the end of that log.
  - If the build has no `libsvtav1`, a failed NVENC encode says so and what to do: `--check-encoder`, a build with `libsvtav1` in `AV1BATCH_FFDIR`, then `--retry-failed --encoder svt` (`--try`: run it again with `--encoder svt`).
  - Known limit: while the SVT retry runs, the progress pane still shows the failed NVENC attempt's speed and progress.
- SVT (`libsvtav1`) encodes 4:2:0 only, so a 4:2:2 or 4:4:4 source becomes 4:2:0: less colour detail, the same bit depth up to 10-bit. That holds with `--encoder svt` too. Once such a file is converted (`done`, or a `--try` output), the log says `note: source pixel format <format> is not 4:2:0`; a skipped or failed file gets no note, nor does a gray source or one whose pixel format ffprobe does not give.
  - The default keeps the original in the backup folder. If the user needs the colour detail (for editing), tell them before they delete the backup.
- With NVENC, supported sources use GPU decoding except for RGB, which uses the BT.709 conversion on the CPU. (`--delete-original` is turned off in this version; once it is back, a file whose original the run deletes or replaces is decoded on the CPU (the log says `CPU decode (--delete-original): ...` for such a file only), because the GPU decoder passes over some damage the CPU decoder reports. On an RTX 4060 with a 32-thread CPU this changed the encode time of 8-bit H.264 and HEVC by -3% to +3% and of 4K 10-bit HEVC by +76% in the implementer's measurements (+3.5% for 720p H.264 and +83% for 4K 10-bit HEVC in the independent review's): the files measured, not an upper limit; a slower CPU can add more.)
- Under `--delete-original` (turned off in this version), an original to delete or replace whose encode gave no error reading the source is decoded once more on the CPU with `-err_detect explode` before it is deleted (log: `strict check (--delete-original): ...`), with 4 decode threads (`-threads 4`). Its time is logged apart from the encode's (`strict check: <seconds> s, ...`, and `check_secs=` in the `state.tsv` note). On synthetic 1080p 10-second files (8-bit H.264, 8- and 10-bit HEVC; Ryzen 9 5900XT) that took 45-73% of the time of an NVENC encode decoding on the CPU, and 4.5-11% of an SVT preset 6 encode: the files measured, not an upper limit. Runs that keep originals (the default backup) and `--try` do not run it.
- Pass `--encoder nvenc` or `--encoder svt` only when the user asks for one; it is then used as given, with no test or fallback.
- AMD and Intel GPUs are not used by av1batch; on them it runs SVT on the CPU.
