# av1batch — English quick start

[한국어 README](README.md) (full reference: options, how it works, troubleshooting)

av1batch converts the videos in a folder (H.264 and similar) to AV1 (`.mkv`) to save disk space. It checks every output before it touches the original, and by default it never deletes an original: it moves it to `<folder>_orig`.

## Quick start (Windows)

Convert one file first, find the output and the original, then run the whole folder. `D:\Videos` stands for your folder. Nothing in these steps deletes an original.

1. Install Python and ffmpeg in PowerShell, then open a **new** PowerShell window.
   ```powershell
   winget install -e --id Python.Python.3.12
   winget install -e --id Gyan.FFmpeg
   ```
2. Get the repository.
   ```powershell
   git clone https://github.com/djtutol/av1batch.git $HOME\av1batch
   cd $HOME\av1batch
   $env:PYTHONUTF8 = 1
   ```
3. Check the encoder. This encodes a generated test picture for half a second; no video of yours is read.
   ```powershell
   python av1batch.py --check-encoder
   ```
   Look for `auto picks: nvenc` or `auto picks: svt`. If both fail, follow the `Fix:` line.
4. See what would be converted. This changes, moves and creates nothing, not even the `D:\Videos\.av1batch` state folder.
   ```powershell
   python av1batch.py D:\Videos --dry-run
   ```
5. Convert one file. The original is moved, not deleted, to the same relative path under `D:\Videos_orig`.
   ```powershell
   python av1batch.py D:\Videos --limit 1
   ```
   `output:` is the converted file and `original:` is where the original went. For example `D:\Videos\sub\clip.mp4` becomes the output `D:\Videos\sub\clip.mkv`, with the original at `D:\Videos_orig\sub\clip.mp4`. Read the `Space this run` block below: while the original is kept on the same drive, free space goes *down* by the output's size.
6. Play the output. To undo, see [Restore an original](#restore-an-original).
7. Run the whole folder in its own window. Originals still go to `D:\Videos_orig`.
   ```powershell
   Start-Process python -ArgumentList 'av1batch.py','D:\Videos' `
     -RedirectStandardOutput run_all.out -RedirectStandardError run_all.err -WindowStyle Minimized
   ```
   To free the space, decide yourself once you have checked the outputs: adding `'--delete-original'` to `-ArgumentList` deletes each verified original (VR originals are still kept). This cannot be undone.

- Stop after the current file: `New-Item D:\Videos\.av1batch\STOP`. Resume: run the same command again.
- Progress: `Get-Content D:\Videos\.av1batch\av1batch.log -Tail 20 -Wait`.

Linux, WSL and macOS work the same with `python3` and paths such as `/mnt/d/Videos`; detach long runs with `setsid nohup python3 av1batch.py /mnt/d/Videos > run_all.out 2>&1 &` (macOS: `nohup caffeinate -i python3 ...`). Add `--delete-original` only when you have chosen to.

## Restore an original

`<folder>\.av1batch\originals.tsv` records where each original is. Columns: the original's path, `backup`/`archive`/`deleted`, location, size; with several lines for one file, the **last** one is current. The commands below take only lines whose first column is exactly the given path, check that a file of the recorded size is at the recorded location, move the output aside to `<name>.av1.mkv`, and move the original back. If anything cannot be confirmed, or a target already exists, they stop without overwriting anything. This also works when the original has the output's name (an H.264 `clip.mkv`).

Change only the `$root` and `$rel` lines, then paste the whole block into PowerShell.

```powershell
& {
  $root = 'D:\Videos'        # the converted folder
  $rel  = 'sub/clip.mkv'     # the original's path: first column of state.tsv, / separated
  $list = Join-Path $root '.av1batch\originals.tsv'
  $row  = Get-Content -LiteralPath $list -Encoding UTF8 |
          Where-Object { ($_ -split "`t")[0] -ceq $rel } | Select-Object -Last 1
  $f = @(if ($row) { $row -split "`t" })
  if ($f.Count -lt 4 -or $f[1] -eq 'deleted' -or -not (Test-Path -LiteralPath $f[2] -PathType Leaf) -or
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
  if [ -z "$row" ] || [ "$where" = deleted ] || [ ! -f "$orig" ] || [ "$(wc -c < "$orig")" -ne "$size" ]; then
    echo "original not confirmed; nothing changed: $row" >&2; exit 1
  fi
  dst="$root/$rel"; out="${dst%.*}.mkv"; aside="${dst%.*}.av1.mkv"
  if [ -e "$aside" ] || ! mv -n "$out" "$aside" || [ -e "$out" ]; then echo "could not move the output aside; nothing moved" >&2; exit 1; fi
  if [ -e "$dst" ] || ! mv -n "$orig" "$dst" || [ -e "$orig" ]; then echo "could not move the original back; the output stays as .av1.mkv" >&2; exit 1; fi
  echo "restored $dst <- $orig (output: $aside)"
)
```

- The restored original stays `done` in `state.tsv`, so a re-run does not convert it again; the set-aside `.av1.mkv` is already AV1 and is skipped. Delete it yourself if you do not want it.
- Moved on with `--archive-dir`: the record says `archive` and the full archive path, the same as the log's `archive: <file> -> <path>` line.
- If the archive step could not move it (another file of that name already there, not enough space), the original stays in the backup folder and the record stays `backup` (log: `archive: kept on backup disk`). If a new file took its name meanwhile, the original is kept as `<name>.av1arch-<token>` and the record names that file. A same-named file in the archive folder is then not this original.
- `deleted` means `--delete-original` removed it; it cannot be restored. Files converted before this record existed: use the log's `original:` line and any `archive:` line after it.

## Reading the space report

At the end of a run, `Space this run` counts only this run's files and keeps three things apart:

| Line | Meaning | Kind |
|---|---|---|
| `video size: A -> B (C smaller)` | originals minus outputs, wherever the originals went | from file sizes |
| `originals:` | `deleted`, `kept in <backup>`, or `moved on to <archive>` | checked at the end |
| `drive of ...: expected ..., observed ...` | one line per drive involved (folder, backup, archive); a drive holding several of them is counted once | `expected` from file sizes; `observed` is free space measured at start and end |

Example: 10 GB shrinks to 4 GB. The video is 6 GB smaller, but with the original kept on the same drive the drive has 4 GB *less* free (`expected -4.00 GB`). Deleting the original gives `+6.00 GB`; a backup on another drive gives `+6.00 GB` on the folder's drive and `-10.00 GB` on the backup drive. `observed` also includes anything else written to that drive meanwhile. A drive that cannot be seen from here (an archive drive not mounted in WSL) is shown as `not available`, not guessed.

## Encoders

- `--encoder auto` (default): at run start, a 0.5 s test encode of a generated picture. NVENC if it works, else SVT-AV1 (CPU, about 4x slower). The choice and the reason go to the log (`encoder choice:`). If neither works it stops and says what to fix.
- `--dry-run` and `--find-dups` stay quick: they go by ffmpeg's encoder list, without a test encode.
- `--encoder nvenc` or `--encoder svt` is used as given, with no test and no fallback.
- Hardware: NVIDIA RTX 40 series or newer for AV1 NVENC. RTX 30 and older have no AV1 encoder. AMD (RX 7000 and newer) and Intel (Arc, recent integrated GPUs) have AV1 hardware encoders, but av1batch does not use them yet; on those PCs it converts with SVT on the CPU.

## Options added for first use

| Option | Default | Meaning |
|---|---|---|
| `--encoder` | `auto` | `auto`, `nvenc` or `svt` (see above) |
| `--check-encoder` | off | test both encoders, show which one `auto` picks and how to fix a failure, then exit; needs no folder |
| `--collect-vr` | off | after the last file of a VR group spread over several folders, move the group into one folder. Without it, no file changes folder |

All other options are listed in the [Korean README](README.md#옵션).
