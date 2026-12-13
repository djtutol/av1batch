# Setup: Python, ffmpeg and the encoder

Read this when `--check-encoder` fails, a program is missing, or the user asks about encoders or GPUs. `<script>` and the Python command are as in `SKILL.md`.

## ffmpeg

- The script uses `$AV1BATCH_FFDIR/ffmpeg` if that variable is set, else `ffmpeg` on PATH.
- It needs `av1_nvenc` (NVIDIA RTX 40 or newer) or `libsvtav1` (any CPU), plus `libdav1d`.

## Check and install on Windows

1. Check: `scripts/setup-windows.ps1` in the folder of `SKILL.md` checks Python, ffmpeg and ffprobe in one go and changes nothing:
   `powershell -ExecutionPolicy Bypass -File <skill folder>\scripts\setup-windows.ps1`
2. It ends with `Missing: ...` (exit 1) or `Everything av1batch needs is here` (exit 0).
3. Install only after the user says yes, by adding `-Install`. It installs through winget only what is missing (Python 3.12, Gyan.FFmpeg).
4. Then the user opens a new terminal.

Elsewhere (Linux, WSL, macOS), point the user to the setup section of the repository README. Never install drivers.

## Encoder choice

- `python3 <script> --check-encoder` takes about a second and reads no video. It test-encodes a generated picture with each of av1batch's two encoders (NVENC, SVT) that the ffmpeg build has, prints `auto picks: nvenc|svt`, and a `Fix:` line when neither works (exit code 1).
- Leave `--encoder` out. The default `auto` does the same test at run start: if NVENC fails it, the run uses SVT when SVT passes (CPU, about 4x slower), logging `encoder choice: ...` with the reason.
- That choice is made once, at run start. In a folder run, a file that later fails with NVENC is recorded as `fail` (`--try` keeps no state file); it is not retried with SVT.
- Pass `--encoder nvenc` or `--encoder svt` only when the user asks for one; it is then used as given, with no test or fallback.
- AMD and Intel GPUs are not used by av1batch; on them it runs SVT on the CPU.
