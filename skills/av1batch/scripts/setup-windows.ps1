<#
.SYNOPSIS
  Checks what av1batch needs on Windows: Python 3.8+, and ffmpeg + ffprobe with an AV1 encoder.
.DESCRIPTION
  Without -Install it only checks and changes nothing. With -Install it installs, through winget,
  only what the check found missing (Python 3.12, Gyan.FFmpeg); things that already work are left
  alone, so running it again is safe. Exit code 0 when everything is usable, 1 otherwise.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File "<folder of this file>\setup-windows.ps1"
  powershell -ExecutionPolicy Bypass -File "<folder of this file>\setup-windows.ps1" -Install
  From the repository folder, <folder of this file> is .\skills\av1batch\scripts.
#>
param([switch]$Install)

$ErrorActionPreference = 'Continue'
$winget = if ($env:AV1BATCH_WINGET) { $env:AV1BATCH_WINGET } else { 'winget' }  # tests point this at a stand-in
# the commands printed below name this file and av1batch.py beside it by full path, quoted, so they work
# as printed from any folder (the repository's, or a copy of the skill folder alone). For PowerShell, in single
# quotes: in double quotes PowerShell reads $name and a backtick in a path as a variable and an escape (#25); a
# quote in the path is doubled (also the curly ones PowerShell takes for quotes). A second line gives each command
# for cmd.exe, where single quotes do not quote: in double quotes, as before
function ConvertTo-PsQuoted($path) {
    "'" + [System.Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($path) + "'"
}
$av1batchFile = Join-Path $PSScriptRoot 'av1batch.py'
$selfPath = ConvertTo-PsQuoted $PSCommandPath
$av1batchPath = ConvertTo-PsQuoted $av1batchFile
$selfPathCmd = "`"$PSCommandPath`""
$av1batchPathCmd = "`"$av1batchFile`""

function Find-Python {
    # the Microsoft Store "python" stub only prints a hint, so each candidate must actually run; every
    # candidate is tried, so an old 'python' does not hide a good 'py -3'
    $old = $null
    foreach ($line in 'python', 'py -3', 'python3') {
        $c = $line.Split(' ')
        if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
        $pre = @($c | Select-Object -Skip 1)
        # (no Select-Object -First here: stopping the pipeline early kills python and loses its exit code)
        $v = @(& $c[0] @pre -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null)[0]
        if ($LASTEXITCODE -eq 0 -and "$v" -match '^(\d+)\.(\d+)$') {
            $ok = ([int]$Matches[1] -gt 3) -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 8)
            $found = [pscustomobject]@{ Command = $line; Version = "$v"; Ok = $ok }
            if ($ok) { return $found }
            if (-not $old) { $old = $found }
        }
    }
    return $old  # only too old ones (or none) run
}

function Find-Tool($name) {
    # same order as av1batch.py: the folder in AV1BATCH_FFDIR, else PATH
    if ($env:AV1BATCH_FFDIR) {
        foreach ($ext in '.exe', '.cmd', '.bat', '') {
            $p = Join-Path $env:AV1BATCH_FFDIR ($name + $ext)
            if (Test-Path -LiteralPath $p -PathType Leaf) { return $p }
        }
    }
    $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { return $cmd.Source }
    return $null
}

function Test-Tools {
    $r = [ordered]@{}
    $py = Find-Python
    $script:Run = if ($py -and $py.Ok) { $py.Command } else { 'python' }
    $r.Python = if ($py -and $py.Ok) { "OK    Python $($py.Version) (run it as: $($py.Command))" }
                elseif ($py) { "OLD   Python $($py.Version) is below 3.8" } else { $null }
    $ff = Find-Tool 'ffmpeg'; $fp = Find-Tool 'ffprobe'
    $r.FFprobe = if ($fp -and (& $fp -hide_banner -version 2>$null) -and $LASTEXITCODE -eq 0) { "OK    ffprobe: $fp" } else { $null }
    $r.FFmpeg = $null
    if ($ff) {
        $enc = (& $ff -hide_banner -encoders 2>$null) -join "`n"
        if ($LASTEXITCODE -ne 0) { $r.FFmpeg = $null }
        else {
            $have = @('av1_nvenc', 'libsvtav1') | Where-Object { $enc -match " $_ " }
            $r.FFmpeg = if ($have) { "OK    ffmpeg: $ff (AV1 encoders: $($have -join ', '))" }
                        else { "NOAV1 ffmpeg: $ff has neither av1_nvenc nor libsvtav1" }
        }
    }
    return $r
}

function Show($r) {
    foreach ($k in $r.Keys) {
        $v = $r[$k]
        if (-not $v) { $v = "MISSING $k (or it does not run)" }
        Write-Output "  $v"
    }
}

function Test-Good($r) {
    # each check by name: a missing one is $null, and piping $null values through a filter loses them
    foreach ($k in @($r.Keys)) { if (-not $r[$k] -or -not $r[$k].StartsWith('OK')) { return $false } }
    return $true
}

Write-Output 'av1batch setup check'
$r = Test-Tools
Show $r
$need = @()
if (-not ($r.Python -and $r.Python.StartsWith('OK'))) { $need += 'Python.Python.3.12' }
if (-not ($r.FFmpeg -and $r.FFmpeg.StartsWith('OK')) -or -not $r.FFprobe) { $need += 'Gyan.FFmpeg' }

if (-not $need) {
    Write-Output "Everything av1batch needs is here. Next: $script:Run $av1batchPath --check-encoder"
    Write-Output "  (in cmd.exe: $script:Run $av1batchPathCmd --check-encoder)"
    exit 0
}
if (-not $Install) {
    Write-Output "Missing: $($need -join ', '). Nothing was changed."
    Write-Output "To install only these with winget, run:  powershell -ExecutionPolicy Bypass -File $selfPath -Install"
    Write-Output "  (in cmd.exe: powershell -ExecutionPolicy Bypass -File $selfPathCmd -Install)"
    exit 1
}
if (-not (Get-Command $winget -ErrorAction SilentlyContinue)) {
    Write-Output 'winget is not available. Install "App Installer" from the Microsoft Store, or install Python and ffmpeg by hand (see docs/INSTALL.md in the repository).'
    exit 1
}
foreach ($id in $need) {
    Write-Output "Installing $id with winget..."
    & $winget install -e --id $id --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) { Write-Output "  winget exit code $LASTEXITCODE for $id" }
}
# pick up the PATH entries the installers added, without needing a new window
$env:Path = $env:Path + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
Write-Output 'After installing:'
$r = Test-Tools
Show $r
if (Test-Good $r) {
    Write-Output "Done. Open a new PowerShell window so other programs see the new PATH, then: $script:Run $av1batchPath --check-encoder"
    Write-Output "  (in cmd.exe: $script:Run $av1batchPathCmd --check-encoder)"
    exit 0
}
if ($r.FFmpeg -and $r.FFmpeg.StartsWith('NOAV1')) {
    Write-Output 'An older ffmpeg without AV1 comes first on PATH. Set AV1BATCH_FFDIR to the folder of the new ffmpeg.exe (winget puts it under %LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg_*\ffmpeg-*\bin).'
}
else { Write-Output 'Still missing something; open a new PowerShell window and run this check again.' }
exit 1
