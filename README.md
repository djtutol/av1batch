# av1batch

**English:** av1batch is a Python script that converts videos to AV1 (`.mkv`) to save disk space. It checks each output before it touches the original, and by default it keeps every original in `<folder>_orig` instead of deleting it.

- Install in Claude Code: `claude plugin marketplace add djtutol/av1batch`, then `claude plugin install av1batch@av1batch`. Codex CLI: `codex plugin marketplace add djtutol/av1batch`, then `codex plugin add av1batch@av1batch`. Without an AI: `git clone https://github.com/djtutol/av1batch.git`. It also needs Python 3.8 or later, and ffmpeg with an AV1 encoder.
- Shortest use: `python av1batch.py --try "D:\Videos\clip.mp4"` converts only that file, into a new `av1batch-trial` folder beside it; the original stays as it is.
- Before you start: AV1 conversion is lossy (each output loses a little quality, and a deleted original cannot be brought back), some older TVs, phones and players cannot play AV1 or MKV, a whole collection can take hours to days, it needs ffmpeg 6.1 or later (7.1 or later for HDR sources), and some things are not kept (Dolby Vision, HDR10+, transparency, interlacing, data tracks and more): [Before you start](README.en.md#before-you-start).
- In this version (0.4.1) `--delete-original` is turned off: a run given it stops at once and changes nothing. Every original stays in `<folder>_orig`; delete that folder yourself once you have checked the outputs ([#79](https://github.com/djtutol/av1batch/issues/79)).
- Full guide in English: [README.en.md](README.en.md)

---

동영상을 AV1(MKV)로 변환해 디스크 용량을 줄이는 Python 스크립트입니다. 먼저 고른 파일 하나만 시험 변환해 보고, 괜찮으면 폴더 전체를 변환합니다. 변환본을 검증한 뒤에만 원본을 옮기며, 기본으로는 원본을 지우지 않습니다.

Claude Code 에 설치: `claude plugin marketplace add djtutol/av1batch` 후 `claude plugin install av1batch@av1batch`. Codex CLI 와 첫 시험 변환은 [빠른 시작](#빠른-시작-ai-에게-한-파일-시험-변환-맡기기)을 보세요.

## 시작하기 전에

- **손실 변환입니다.** 영상을 다시 인코딩하므로 변환본은 원본보다 화질이 조금 떨어지고, 원본을 지운 뒤에는 되돌릴 수 없습니다. 기본 실행은 원본을 `<폴더>_orig` 에 남깁니다.
- **이 버전(0.4.1)에서는 원본을 지우는 옵션(`--delete-original`, `--delete-vr-original`)이 꺼져 있습니다.** 붙이면 아무것도 읽거나 바꾸지 않고 안내와 함께 종료 코드 2 로 끝납니다. 원본은 `<폴더>_orig` 에 남으니, `_orig` 를 직접 확인한 뒤 손으로 지우세요([원본을 지우기 전에](#원본을-지우기-전에)). 다시 켜는 일은 [#79](https://github.com/djtutol/av1batch/issues/79) 에서 진행 중입니다.
- **재생 기기를 확인하세요.** 오래된 TV·휴대전화·셋톱박스·재생기는 AV1 이나 MKV 를 재생하지 못할 수 있습니다. `--try` 로 만든 변환본을 쓰려는 기기에서 먼저 재생해 보세요.
- **ffmpeg 6.1 이상**이 필요합니다. HDR 원본은 7.1 이상을 권합니다(7.1 미만은 HDR10 마스터링 정보를 남기지 못함). 배포판 ffmpeg 은 오래된 경우가 많으니(Ubuntu 22.04 는 4.4, Debian 12 는 5.1) [환경별 설정](#환경별-설정)의 빌드를 쓰세요. 6.1 미만이면 av1batch 가 시작할 때 필요한 버전을 알리고 멈춥니다.
- **오래 걸립니다.** 큰 영상 모음 전체는 몇 시간에서 며칠 걸릴 수 있습니다. 중간에 멈춰도 다시 실행하면 이어서 합니다.
- **처리하는 확장자**: `.mp4` `.m4v` `.mov` `.mkv` `.avi` `.wmv` `.flv` `.ts` `.m2ts` `.mpg` `.mpeg` `.webm`. 그 밖의 확장자(`.mts`, `.vob`, `.3gp` 등)는 따로 알리지 않고 건너뜁니다.
- **남지 않거나 바뀌는 정보**: 아래는 변환본에 남지 않거나 바뀌고, 대부분 av1batch 가 알리지 않습니다. 이런 원본은 지우지 마세요. ([#73](https://github.com/djtutol/av1batch/issues/73))
  - Dolby Vision, HDR10+ 동적 메타데이터
  - ffmpeg 7.1 미만: HDR10 마스터링 정보(MaxCLL 등)
  - 투명(알파) 정보
  - 인터레이스: 디인터레이스하지 않아 움직이는 부분에 빗살이 보일 수 있음
  - 데이터 트랙(타임코드, GPS 등)과 폐쇄 자막(CEA-608/708)
  - 12비트 이상은 10비트로, 4:2:2·4:4:4 는 4:2:0 으로 바뀜
  - RGB 원본의 색(HD 이상에서 색이 달라질 수 있음)
  - 비디오 트랙이 둘 이상인 파일(블랙박스 전·후방, 멀티 앵글)은 변환하지 않고 건너뛰며, 실행할 때마다 알립니다. 첫 비디오가 이미 AV1이거나 `--skip-codec` 코덱(기본 `hevc`)이면 그 이유로 먼저 건너뛰므로 트랙 수 안내는 나오지 않습니다.
- **오디오가 영상보다 긴 파일**: 트랙별 `DURATION` 이 있는 MKV·WebM 과 MP4·MOV 는 원본이 영상의 끝을 적어 두므로 변환됩니다. TS 와 `DURATION` 이 없는 MKV 등은 영상이 중간에 끊긴 변환본과 구별할 수 없어, 영상이 파일 길이보다 1초와 원본 길이의 0.5% 중 큰 값을 넘게 일찍 끝나면 실패로 남기고 원본을 제자리에 둡니다.
- **영상이 중간에 다른 스트림으로 옮겨 가는 TS**(방송 녹화에서 영상 PID 가 잠시 바뀌는 경우): 변환 중에 ffmpeg 가 새 영상 스트림을 만나면 그 구간이 빠진 변환본이 되므로, 실패로 남기고 원본을 제자리에 둡니다(`a video stream appears partway`).

## 빠른 시작: AI 에게 한 파일 시험 변환 맡기기

Claude Code 또는 Codex CLI 에 플러그인을 설치하고, 파일 하나를 골라 부탁합니다. 아래는 Windows PowerShell 기준입니다.

1. GitHub 저장소 `djtutol/av1batch` 를 마켓플레이스로 등록하고 플러그인을 설치합니다. 쓰는 쪽만 실행하면 됩니다. git 이 없으면 먼저 `winget install -e --id Git.Git` 로 설치하고 새 창을 엽니다.
   ```powershell
   # Claude Code
   claude plugin marketplace add djtutol/av1batch
   claude plugin install av1batch@av1batch

   # Codex CLI
   codex plugin marketplace add djtutol/av1batch
   codex plugin add av1batch@av1batch
   ```
   설치한 뒤 Claude Code·Codex CLI 를 새로 시작합니다. 플러그인에 스크립트와 설치 점검 스크립트가 함께 들어 있습니다. 플러그인 대신 skill 만 설치하는 방법(`npx skills add`)과 갱신은 [설치](#설치)에 있습니다.
2. 이렇게 부탁합니다. 경로만 바꿔 그대로 붙여 넣으세요.
   ```text
   D:\Videos\여름 휴가.mp4 파일 하나만 AV1 으로 시험 변환해 줘. 원본과 같은 폴더의 다른 파일은 건드리지 말고, 필요한 프로그램이 없으면 설치하기 전에 먼저 물어봐 줘.
   ```
   AI 는 Python·ffmpeg·ffprobe 를 확인하고(없으면 설치할지 묻기), `--try` 로 그 파일만 변환한 뒤 결과 경로와 크기를 알려 줍니다.
3. 결과를 확인합니다. 변환본은 `D:\Videos\av1batch-trial\여름 휴가.av1.mkv` 에 새로 생기고, 원본은 그 자리에 그대로 있습니다. 재생해 비교한 뒤 `av1batch-trial` 폴더는 지워도 됩니다. 다시 시험하면 `여름 휴가.av1 (2).mkv` 처럼 새 이름으로 만들어 덮어쓰지 않습니다.

그다음 요청 예: `D:\Videos 전체를 변환하면 얼마나 줄어드는지 먼저 보여 줘` → `변환 시작해 줘, 원본은 지우지 말고` → `변환 어디까지 됐어?`

## AI 없이 바로 쓰기 (Windows)

```powershell
git clone https://github.com/djtutol/av1batch.git $HOME\av1batch   # git 이 없으면 먼저 winget install -e --id Git.Git
cd $HOME\av1batch
powershell -ExecutionPolicy Bypass -File .\skills\av1batch\scripts\setup-windows.ps1            # 확인만 함. 아무것도 바꾸지 않음
powershell -ExecutionPolicy Bypass -File .\skills\av1batch\scripts\setup-windows.ps1 -Install   # 없는 것만 winget 으로 설치. 설치 뒤 새 창 열기
$env:PYTHONUTF8 = 1
python av1batch.py --try 'D:\Videos\여름 휴가.mp4'   # 이 파일 하나만. 원본·다른 파일은 그대로
python av1batch.py D:\Videos --dry-run              # 폴더에서 무엇을 변환할지 보기만
python av1batch.py D:\Videos                        # 폴더 전체. 원본은 D:\Videos_orig 로 옮김
```

- 점검 스크립트는 Python 3.8 이상, ffmpeg(AV1 인코더 포함)·ffprobe 가 실제로 실행되는지 봅니다. `-Install` 을 붙였을 때만, 빠진 것(Python 3.12, Gyan.FFmpeg)만 설치합니다. 다시 실행해도 이미 있는 것은 건드리지 않습니다. `python` 대신 `py -3` 로 실행하라고 나오면 그대로 따르세요.
- `--try` 는 정확히 그 파일 하나만 읽습니다. 폴더의 `--limit 1` 은 대기열의 첫 파일(가장 큰 파일)을 골라 제자리에서 변환하고 원본을 `_orig` 로 옮기므로, 고른 파일을 시험하는 용도가 아닙니다. 폴더 변환은 `av1batch-trial` 폴더 안을 건너뜁니다.
- Linux·WSL·macOS 는 `python3` 와 `/mnt/d/Videos` 같은 경로로 같게 씁니다. 설치는 [환경별 설정](#환경별-설정)을 보세요.
- 스크립트 본체는 `skills/av1batch/scripts/av1batch.py` 입니다. 저장소 폴더의 `av1batch.py` 는 그 스크립트를 같은 인자로 실행만 하므로, 이 README 의 `python av1batch.py ...` 명령은 저장소 폴더에서 그대로 씁니다.

## 자세히

- 큰 파일부터 처리하고, 중간에 멈춰도 다시 실행하면 이어서 처리합니다.
- 샘플을 먼저 인코딩해 보고, 용량이 충분히 줄지 않을 파일은 건너뜁니다.
- 변환본의 코덱, 길이, 트랙 수, 프레임 수를 확인하고 실제로 디코딩해 본 뒤에만 원본을 옮깁니다.
- 변환본을 만든 인코딩에서 ffmpeg 가 원본을 읽다가 오류 줄을 남겼거나 그 확인을 끝내지 못한 파일은 변환하되 알립니다([원본을 읽다 난 오류](#원본을-읽다-난-오류)).
- 원본은 지우지 않고 `<폴더>_orig` 로 옮겨 둡니다. 이 버전에서는 원본을 지우는 옵션이 꺼져 있습니다. 다른 드라이브로 옮겨 둘 수도 있습니다.
- 쓸 수 있는 인코더를 짧은 시험 인코딩으로 확인해 NVIDIA GPU(NVENC)나 CPU(SVT-AV1)를 자동으로 고릅니다.
- 끝나면 영상 크기가 줄어든 양과 디스크 여유 공간의 실제 변화를 따로 보여 줍니다.
- 내용이 같은 중복 파일을 찾아 리포트하고, 원하면 하나만 남기고 지웁니다.

### 목차

0. [시작하기 전에](#시작하기-전에)
1. [폴더 전체 변환 (Windows)](#폴더-전체-변환-windows) · [원본을 지우기 전에](#원본을-지우기-전에) · [원본 되돌리기](#원본-되돌리기)
2. [준비물](#준비물)
3. [환경별 설정](#환경별-설정): [Windows](#windows) · [WSL](#wsl-windows-의-linux) · [Linux](#linux) · [macOS](#macos)
4. [설치 확인](#설치-확인)
5. [처음 사용하기](#처음-사용하기)
6. [AI CLI에서 쓰기 (Claude Code / Codex CLI)](#ai-cli에서-쓰기-claude-code--codex-cli)
7. [동작 상세](#동작-상세) · [공간 변화 읽기](#공간-변화-읽기) · [종료 코드](#종료-코드와-마지막-줄)
8. [옵션](#옵션)
9. [실측 예](#실측-예-rtx-40-시리즈-gpu-cq-38)
10. [알려진 제한](#알려진-제한)
11. [문제 해결](#문제-해결)

## 폴더 전체 변환 (Windows)

한 파일 시험이 괜찮았다면 폴더를 이 순서로 변환합니다. 예시의 `D:\Videos` 는 변환할 폴더입니다. 이 순서로는 어떤 원본도 지워지지 않습니다.

1. 인코더를 확인합니다. 실제 영상 없이 1초 안쪽의 시험 인코딩만 합니다.
   ```powershell
   python av1batch.py --check-encoder
   ```
   `auto picks: nvenc` 또는 `auto picks: svt` 가 나오면 됩니다. 둘 다 실패하면 출력의 `Fix:` 를 따르세요([문제 해결](#문제-해결)).
2. 무엇을 처리할지 봅니다. 파일을 바꾸거나 옮기지 않고, `D:\Videos\.av1batch` 상태 폴더도 만들지 않습니다.
   ```powershell
   python av1batch.py D:\Videos --dry-run
   ```
3. 대기열의 첫 파일 하나만 제자리에서 변환해 봅니다. 원본은 지우지 않고 `D:\Videos_orig` 아래 같은 경로로 옮깁니다.
   ```powershell
   python av1batch.py D:\Videos --limit 1
   ```
   끝에 나오는 `output:` 이 변환본, `original:` 이 옮겨 둔 원본입니다. 예를 들어 `D:\Videos\sub\clip.mp4` 는 변환본 `D:\Videos\sub\clip.mkv`, 원본 `D:\Videos_orig\sub\clip.mp4` 가 됩니다. 마지막의 `Space this run` 은 [공간 변화 읽기](#공간-변화-읽기)를 보세요. 원본을 같은 드라이브에 보관하는 동안에는 여유 공간이 오히려 변환본 크기만큼 줄어듭니다.
4. 변환본을 재생해 봅니다. 마음에 들지 않으면 원본을 되돌립니다. 아래 [원본 되돌리기](#원본-되돌리기)를 참고하세요.
5. 괜찮으면 전체를 백그라운드로 돌립니다. 이때도 원본은 `D:\Videos_orig` 로 옮겨질 뿐 지워지지 않습니다.
   ```powershell
   python av1batch.py D:\Videos --detach
   ```
   `--detach` 는 변환을 터미널과 떨어진 백그라운드 프로세스로 띄우고, 그 실행이 폴더의 잠금을 잡고 로그를 열 때까지 기다린 뒤(그 전의 인코더 시험에 1~2분 걸릴 수 있음) PID 와 로그(`<폴더>\.av1batch\av1batch.log`)·출력 파일(`<폴더>\.av1batch\run.out`) 위치를 보여 주고 0 으로 돌아옵니다. 이 0 은 변환이 시작됐다는 뜻이지 변환이 성공했다는 뜻이 아닙니다. 최종 결과는 로그에서 그 PID 의 `=== run start (pid <PID>)` 줄 아래 마지막 `Result:` 줄로 확인합니다. 터미널을 닫아도 계속 돌고, 경로에 공백이 있으면 `'D:\My Videos'` 처럼 따옴표로 한 번만 감싸면 됩니다. 같은 폴더의 다른 실행이 있거나 인코더가 없어 변환 전에 끝나면 그 출력과 종료 코드를 대신 보여 주고(같은 `run.out` 에 쓰는 다른 실행의 줄은 빼고 보여 줍니다. 백그라운드 실행은 `run.out` 의 줄마다 맨 앞에 머리 줄 `=== ... --detach <토큰>:` 의 토큰을 `[<토큰>] ` 으로 붙이고, 줄이 끝날 때 한 줄을 통째로 씁니다), 5분 안에 시작을 확인하지 못하면 `Could not confirm that the background run started` 와 함께 1 로 끝납니다.
   원본을 지워 공간을 확보하려면, 변환본을 확인한 뒤에 `D:\Videos_orig` 의 원본을 직접 지우세요([원본을 지우기 전에](#원본을-지우기-전에)). 이 버전에서는 `--delete-original` 이 꺼져 있습니다.
   NVENC 로 인코딩하고 `--no-hwdec` 가 없으면 `--try` 와 기본 실행은 GPU 가 디코드하는 코덱을 GPU 로 디코드합니다. GPU 디코더는 CPU 디코더가 오류 줄을 남기는 손상 일부를 오류 없이 지나가므로, 백업을 지우기 전에 더 확인하려면 `--try <파일> --no-hwdec` 로 CPU 디코드 검사를 같이 보세요.

### 원본을 지우기 전에

이 버전(0.4.1)에서는 `--delete-original` 이 꺼져 있어, av1batch 는 원본을 지우지 않고 `<폴더>_orig` 로 옮기기만 합니다. 공간을 확보하려면 아래 순서를 마친 뒤 `_orig` 의 원본을 직접 지우세요. 지운 원본은 되돌릴 수 없습니다.

1. 시험 실행: `python av1batch.py --try 'D:\Videos\여름 휴가.mp4'` 로 파일 하나를 변환하고 결과를 재생해 봅니다.
2. 기본 실행: `python av1batch.py D:\Videos` 로 변환합니다. 원본은 지워지지 않고 `D:\Videos_orig` 로 옮겨집니다.
3. 결과 확인: 변환본(`.mkv`) 여러 개를 직접 끝까지 재생해 봅니다. 마지막 `Result:` 줄의 종료 코드가 0 인지도 봅니다([종료 코드](#종료-코드와-마지막-줄)).
4. `_orig` 를 직접 확인한 뒤 지우기: 변환본과 짝이 맞는지 확인하고, 확인이 끝난 원본만 `D:\Videos_orig` 에서 손으로 지웁니다.

`--delete-original`·`--delete-vr-original` 을 붙이면 아무것도 읽거나 바꾸지 않고 `turned off in this version` 안내와 함께 종료 코드 2 로 끝납니다. 다시 켜는 일은 [#79](https://github.com/djtutol/av1batch/issues/79) 에서 진행 중입니다.

`--delete-dups` 를 붙인 실행은 시작할 때 `WARNING: this run deletes files.` 로 시작하는 여러 줄 경고를 출력합니다. 무엇이 지워지는지, 되돌릴 수 없다는 점, 지우기 전에 볼 것을 담고 있습니다. 묻지는 않고 그대로 실행을 계속합니다. `--dry-run`·`--find-dups` 는 아무것도 지우지 않으므로 이 경고를 내지 않습니다.

### 원본 되돌리기

원본이 지금 어디 있는지는 `<폴더>\.av1batch\originals.tsv` 에 적혀 있습니다. 열은 원본의 경로, 상태(`backup`·`archive`·`deleted`·`source`), 원본 위치, 크기이고, 한 파일에 줄이 여러 개면 **마지막 줄**이 지금 위치입니다. 아래 명령은 첫 열이 정확히 같은 줄만 골라 그 위치에 크기가 같은 파일이 있는지 확인한 뒤, 변환본을 `<이름>.av1.mkv` 로 비켜 두고 원본을 제자리로 옮깁니다. 확인되지 않거나 대상에 이미 파일이 있으면 아무것도 덮어쓰지 않고 멈춥니다. 원본이 `clip.mkv` 처럼 변환본과 이름이 같아도 됩니다.

상태가 `source` 인 원본에는 아래 명령을 쓰지 마세요. 원본을 읽다 오류가 나서 원래 경로에 그대로 둔 원본이라 되돌릴 것이 없고, 변환본은 `<이름>.av1.mkv` 같은 다른 이름일 수 있습니다. 아래 명령은 상태가 `backup` 이나 `archive` 일 때만 진행하고, 그 밖에는 아무것도 바꾸지 않고 멈춥니다.

`$root` 와 `$rel` 두 줄만 바꿔 PowerShell 에 통째로 붙여 넣습니다.

```powershell
& {
  $root = 'D:\Videos'        # 변환한 폴더
  $rel  = 'sub/clip.mkv'     # 원본의 경로: state.tsv 첫 열, / 로 구분
  $list = Join-Path $root '.av1batch\originals.tsv'
  $row  = Get-Content -LiteralPath $list -Encoding UTF8 |
          Where-Object { ($_ -split "`t")[0] -ceq $rel } | Select-Object -Last 1
  $f = @(if ($row) { $row -split "`t" })
  if ($f.Count -lt 4 -or $f[1] -notin 'backup', 'archive' -or -not (Test-Path -LiteralPath $f[2] -PathType Leaf) -or
      (Get-Item -LiteralPath $f[2]).Length -ne [long]$f[3]) { throw "원본을 확인하지 못해 아무것도 바꾸지 않음: $row" }
  $orig  = $f[2]
  $dst   = Join-Path $root $rel.Replace('/', '\')
  $out   = [IO.Path]::ChangeExtension($dst, '.mkv')          # 변환본
  $aside = [IO.Path]::ChangeExtension($dst, '.av1.mkv')
  Rename-Item -LiteralPath $out -NewName (Split-Path $aside -Leaf) -ErrorAction Stop
  Move-Item -LiteralPath $orig -Destination $dst -ErrorAction Stop
  "restored $dst <- $orig (output: $aside)"
}
```

Linux·WSL·macOS 에서는 `root` 와 `rel` 만 바꿔 붙여 넣습니다. 기록된 경로가 이 시스템에서 보이는 경로여야 합니다(WSL 실행의 기록은 WSL 에서, Windows 실행의 기록은 PowerShell 에서).

```bash
(
  root=/mnt/d/Videos        # 변환한 폴더
  rel='sub/clip.mkv'        # 원본의 경로: state.tsv 첫 열, / 로 구분
  row=$(awk -F'\t' -v r="$rel" '$1 == r' "$root/.av1batch/originals.tsv" | tail -n 1)
  where=$(printf '%s\n' "$row" | cut -f2); orig=$(printf '%s\n' "$row" | cut -f3); size=$(printf '%s\n' "$row" | cut -f4)
  if [ -z "$row" ] || { [ "$where" != backup ] && [ "$where" != archive ]; } || [ ! -f "$orig" ] ||
     [ "$(wc -c < "$orig")" -ne "$size" ]; then
    echo "원본을 확인하지 못해 아무것도 바꾸지 않음: $row" >&2; exit 1
  fi
  dst="$root/$rel"; out="${dst%.*}.mkv"; aside="${dst%.*}.av1.mkv"
  if [ -e "$aside" ] || ! mv -n "$out" "$aside" || [ -e "$out" ]; then echo "변환본을 비켜 두지 못함: 아무것도 옮기지 않음" >&2; exit 1; fi
  if [ -e "$dst" ] || ! mv -n "$orig" "$dst" || [ -e "$orig" ]; then echo "원본을 옮기지 못함: 변환본은 .av1.mkv 로 비켜 둔 채 남음" >&2; exit 1; fi
  echo "restored $dst <- $orig (output: $aside)"
)
```

- 되돌린 원본은 `state.tsv` 에 `done` 으로 남아 있어 다시 실행해도 변환하지 않습니다. `state.tsv` 의 그 행이 온전할 때의 일입니다. 파일 이름에 U+2028, U+2029, U+0085 가 있어도 같습니다(`state.tsv` 의 행은 LF, CRLF, CR 하나에서만 나눕니다). 줄바꿈 없이 끝난 행 뒤에는 새 행을 새 줄에서 씁니다. 한계: 이전 버전이 줄바꿈 없이 끝난 행(이름의 U+2028 등 바로 뒤에서 끊긴 행 포함) 바로 뒤에 붙여 쓴 행은 앞 행과 한 행으로 읽혀, 그 행의 파일은 `done` 으로 읽히지 않고 다시 변환될 수 있습니다. 비켜 둔 `.av1.mkv` 는 이미 AV1 이라 건너뜁니다. 필요 없으면 직접 지우세요.
- `--archive-dir` 로 옮겨졌으면 기록은 `archive` 와 아카이브 쪽 전체 경로입니다. 로그의 `archive: <파일> -> <경로>` 줄과 같습니다.
- 아카이브에 이름이 같은 다른 파일이 있거나 공간이 모자라 옮기지 못하면 원본은 백업 폴더에 남고 기록도 `backup` 그대로입니다(로그 `archive: kept on backup disk`). 그 사이 새 파일이 원래 이름을 차지했다면 원본은 `<이름>.av1arch-<번호>` 로 남고, 기록도 그 이름입니다. 아카이브 폴더의 같은 이름 파일은 이때 이 원본이 아닙니다. 다음 폴더 변환(`--dry-run`·`--find-dups` 제외)은 시작할 때 원래 이름이 비어 있으면 원본에 이름을 돌려주고 기록도 따라 바꿉니다. 한 이름에서 비켜 둔 파일이 여럿이면 기록이 가리키는 파일이 먼저 이름을 받습니다.
- 백업 폴더가 변환 폴더 안에 있을 때(`--backup-dir <폴더>\BK`, `<폴더>\sub\BK` 등):
  - 폴더 변환은 다음 영상을 입력에서 뺍니다.
    1. 지금의 `--backup-dir` 아래의 영상과, 지금의 `--archive-dir` 가 변환 폴더 안이면 그 아래의 영상. 정션·심볼릭 링크를 풀어 실제 위치가 그 아래인 영상(`<폴더>\Z` 가 `<폴더>\BK` 를 가리키는 정션, `<폴더>\BK` 자신이 다른 폴더를 가리키는 정션)도 뺍니다.
    2. `originals.tsv` 의 어느 행이든 원본의 백업 위치(`backup`)나 보관 위치(`archive`)로 적은 경로의 영상. 실제 위치가 그 경로와 같은 영상과, 그 경로가 비켜 둔 이름(`<이름>.av1arch-<번호>`)이면 원래 이름의 영상도 뺍니다. 실제 위치를 구하지 못한 영상도 뺍니다.
  - 뺀 영상은 변환하지 않고, `--delete-original` 로 지우지 않으며, `--find-dups`·`--delete-dups` 가 지울 사본으로 고르지 않고, `--collect-vr` 로 옮기지 않습니다(그런 영상이 하나라도 있으면 그 실행은 VR 묶음을 하나도 모으지 않음: `collect: skipped this run (N file(s) left out for safety; …)`). `state.tsv` 로 찾은 두 번 변환한 파일의 출력이 뺀 자리에 있어도 비교하지 않고 지우지 않습니다. 뺀 영상이 있으면 시작할 때 `N video file(s) left out as kept originals, … : <앞의 이름 세 개>` 줄로 알립니다.
  - 기록과는 경로로만 맞춥니다: 그 경로의 파일이 기록된 크기나 수정 시각과 달라도, 그 rel 에 뒤의 행(`archive` 등)이 붙었어도 뺍니다. 그래서 낡은 기록이 가리키는 자리에 새로 둔 영상과, 지금의 백업 폴더나 보관 폴더에 처음부터 있던 일반 영상도 빠집니다.
  - 그런 영상을 다시 처리하려면 지금의 백업 폴더와 보관 폴더 밖이면서 기록에 없는 경로에 두세요. 두 조건을 다 맞춰야 합니다: 지금의 백업 폴더나 보관 폴더 안에서는 기록에 없는 이름으로 바꿔도 빠집니다.
  - 보관 폴더(`--archive-dir` 와 기록의 `archive` 행)에도 백업 폴더와 같은 판정(표기, 정션, 이름 끝의 공백과 점)을 씁니다.
  - 경로를 비교할 때 Windows 의 `\\?\C:\…`, `\\.\C:\…`, `\\?\UNC\서버\…` 는 `C:\…`, `\\서버\…` 와 같은 곳으로 봅니다(`--backup-dir` 나 폴더를 한쪽에서만 그렇게 적어도 같은 결과).
  - 확장 표기로만 가리킬 수 있는, 이름 끝에 공백이나 점 두 개가 붙은 백업 폴더(`BK `, `BK..`)도 그 안의 영상을 뺍니다. 변환 폴더를 보통 표기(`C:\…`)로 주면 `BK` 와 `BK ` 중 어느 쪽을 백업으로 지정해도 같은 곳의 `BK`, `BK `, `BK..` 영상이 함께 빠집니다. 변환 폴더를 `\\?\…` 로 주면 `BK ` 를 지정할 때 `BK` 의 영상도 빠지고, `BK` 를 지정할 때 `BK ` 와 `BK..` 의 영상은 빠지지 않습니다(`--archive-dir` 의 `AR`, `AR ` 도 같음. Python 3.14 에서 확인, 앞의 `BK ` 지정은 3.12 에서도 확인. Python 3.8 은 경로를 풀 때 `\\?\` 를 떼어 이런 이름의 폴더를 백업으로 지정하지 못합니다).
  - 이름 끝의 점 하나(`BK.`)는 떼고 `BK` 와 같은 이름으로 비교합니다.
  - 같은 폴더를 로컬 드라이브 경로(`C:\…`)와 그 PC 의 공유 경로(`\\localhost\C$\…`, `\\?\UNC\localhost\C$\…`)로 섞어 쓰면 경로로는 같은 곳으로 알아보지 못하므로, 폴더의 파일 번호(볼륨 번호와 파일 ID)로도 비교합니다: 변환 폴더 안의 폴더 가운데 지금의 백업 폴더나 보관 폴더와 번호가 같은 폴더의 영상, 그리고 기록이 적은 경로의 폴더와 번호가 같은 폴더에 있는 같은 이름의 영상을 뺍니다.
    - 이 PC 의 관리 공유 `\\localhost\C$` 로 확인한 조합: 백업 폴더만 공유 경로, 변환 폴더만 공유 경로, 첫 백업만 공유 경로이고 다음 실행은 기본 백업, 각각 두 공유 표기와 `--delete-original`·`--delete-dups`·`--find-dups`(보관 폴더는 `--dry-run` 의 입력 목록으로만 확인).
    - 이름 끝에 공백이나 점이 있는 폴더(`BK `, `BK..`)는 그 안의 파일을 열 때와 같은 경로(확장 표기)로도 번호를 읽고, 파일 이름은 따로 비교합니다. 그래서 변환 폴더와 그런 백업 폴더를 한쪽은 드라이브 경로, 다른 쪽은 공유로 주어도 그 폴더의 영상이 빠집니다(이때 지정한 백업 폴더로는 그 폴더의 영상만 빠지고, 위에 적은 옆 폴더 `BK`, `BK `, `BK..` 는 빠지지 않습니다. 다만 `originals.tsv` 의 `backup` 행이 `BK` 나 `BK ` 안의 같은 이름을 적었으면, 지정한 폴더와 기록의 폴더 중 하나가 `BK ` 일 때 옆 폴더(`BK` 와 `BK `)의 같은 이름 영상도 빠집니다. 기록의 경로는 끝의 공백을 뗀 폴더로도 번호를 읽기 때문입니다. 확장 표기의 변환 폴더와 확장 공유의 백업 폴더로 확인. 이 가운데 `BK` 를 지정하고 기록이 `BK ` 인 조합은 이 버전 전과 다릅니다: 전에는 두 폴더의 같은 이름 영상 하나가 입력으로 남았고, 지금은 둘 다 빠집니다).
    - 정션이나 링크를 지나는 영상은 그 실제 위치를 담은 폴더들도 번호로 비교하므로, 백업 폴더나 보관 폴더 안의 하위 폴더를 직접 가리키는 정션(`<폴더>\J` → `OUT\sub`)의 영상도 빠집니다. 실제 위치를 따라 올라가다 변환 폴더 자신에 닿으면 그 위는 보지 않습니다(변환 폴더 안을 가리키는 정션의 영상은 전처럼 입력).
  - 번호를 읽지 못하는 폴더(없음, 권한 없음, 연결되지 않는 공유, 번호가 0 인 파일 시스템)는 같은 곳으로 보지 않고 경로 비교만 씁니다.
    - 공유의 폴더가 없다고 나오면 그때마다 그 공유의 루트(`\\서버\공유`)를 다시 읽어, 루트가 응답할 때만 없는 폴더로 봅니다. 실행 중에 공유가 끊길 수 있어 앞의 응답은 쓰지 않습니다.
    - 네트워크 경로나 공유 이름 오류(WinError 53, 67 등)는 루트와 관계없이 읽지 못한 폴더로 봅니다.
  - 다만 파일을 바꾸는 실행(백업으로 옮기며 변환하는 실행, `--delete-original`·`--delete-dups`)에서는, 영상의 폴더를 지금의 백업 폴더나 보관 폴더, 또는 기록이 같은 이름을 적은 폴더와 번호로 가릴 수 없으면(한쪽 폴더를 읽지 못함: 권한 없음, 응답하지 않는 공유. 또는 같은 볼륨인데 한쪽만 번호가 0. 또는 같은 볼륨을 한쪽은 드라이브 경로, 다른 쪽은 공유로 읽었는데 양쪽 모두 번호가 0) 그 영상을 변환하지도 지우지도 `--collect-vr` 로 옮기지도 않고 입력에서 빼며(그 실행은 VR 묶음을 모으지 않음), 시작할 때 `N video file(s) left out: cannot tell whether its folder is <폴더>, where originals are kept: …` 한 줄로 알립니다(종료 코드는 그대로).
    - 백업하는 실행도 빼는 것은, 그 원본을 변환하면 기록이 적은 자리에서 백업 폴더로 옮기게 되고 나중에 지우는 실행은 기록이 적은 자리에서 원본을 찾기 때문입니다.
    - 가릴 수 없는 폴더가 여럿이면 줄에는 하나만 적고 `or N other folder(s) (one named for each file)` 로 나머지 수를 붙입니다. 이 수는 영상마다 처음 찾은 폴더 하나씩을 모아 센 것이라, 한 영상이 여러 폴더와 가릴 수 없어도 그 영상 몫은 하나입니다.
    - 지금의 백업 폴더나 보관 폴더의 번호를 읽지 못하면(같은 볼륨을 섞어 쓰고 양쪽 모두 번호가 0 인 경우도) 변환 폴더 아래 하위 폴더의 영상이 모두 이 줄로 빠질 수 있습니다. 변환 폴더 바로 아래의 영상은 기록과만 비교하므로 남습니다. 그러면 그 실행은 거의 아무것도 변환하지 않으니, 이 줄이 나오면 경로를 한 가지 표기로 고쳐 다시 실행하세요.
    - 없는 폴더(아직 만들지 않은 기본 백업 등), 다른 볼륨, 같은 종류의 경로(둘 다 드라이브 경로, 또는 둘 다 공유)로 읽어 양쪽 모두 번호가 0 인 폴더는 가릴 수 있는 것으로 보고 전처럼 경로로 비교합니다.
    - `--dry-run` 과 `--find-dups` 는 아무것도 바꾸지 않으므로 전과 같고 이 줄을 내지 않습니다.
  - 이 PC 의 관리 공유 `\\localhost\C$` 로 확인한 것: 이름 끝이 공백이나 점 두 개인 백업 폴더를 한쪽은 공유, 다른 쪽은 드라이브 경로로 준 경우(양방향, 다음 실행은 같은 `--backup-dir` 와 기본 백업), 변환 폴더 밖과 안의 백업 폴더 안 하위 폴더를 가리키는 정션(기록 없음, 양방향, 보관 폴더는 `--dry-run` 의 입력 목록으로만), 공유에서 백업 폴더의 번호를 읽을 때 오류나 번호 0 이 나오게 한 시험(양방향. 백업하는 실행도), 공유 루트가 한 번 응답한 뒤 기록된 폴더와 루트가 함께 `FileNotFoundError`(WinError 53, 67 포함)를 내게 한 시험(`--delete-vr-original` 과 `--collect-vr` 도. 실제 서버 장애는 재현하지 않음), 드라이브 경로의 변환 폴더와 공유의 백업 폴더에서 모든 폴더 번호가 0 이 나오게 한 시험(같은 `--backup-dir` 와 기본 백업. 실제 번호 0 파일 시스템은 시험하지 않음), 각각 `--delete-original`·`--delete-dups`.
  - 그래도 경로 표기는 한 가지로 유지하는 편이 안전합니다. 섞어 썼다면 삭제 옵션을 쓰기 전에 `--dry-run` 과 `--find-dups` 로 백업한 원본이 `left out as kept originals` 로 빠지는지 확인하세요.
  - 파일 자신의 번호는 비교하지 않으므로, 백업 폴더의 원본과 하드 링크로 묶인 파일을 다른 이름이나 다른 폴더로 변환 폴더 안에 두면 입력이 됩니다(그 이름을 지워도 백업 폴더의 원본은 남음).
  - Windows 에서 기록의 파일 이름에 `~` 바로 뒤에 숫자가 오는 곳이 있으면(8.3 짧은 이름, `LONGVI~1.MP4`) 입력을 고를 때 각 영상의 짧은 이름을 읽어, 그 폴더에서 짧은 이름이 그 이름인 영상(`LongVideoName.mp4`)도 뺍니다. 짧은 이름을 읽지 못한 영상은 그 폴더에서 뺍니다. 짧은 이름(`~1`)은 다른 폴더에서도 겹치므로, 폴더를 번호로 가릴 수 없는 실행에서는 다른 폴더의 같은 짧은 이름 영상도 빠질 수 있습니다. 8.3 이름이 꺼진 볼륨은 조회가 성공하면(파일 이름을 그대로 돌려줌) 전과 같고, 조회가 실패하면 위처럼 뺍니다. Windows 가 아닌 곳에서는 전과 같습니다. 판정은 입력을 고를 때 한 번 하므로, 실행 중에 바뀐 이름은 따라가지 않습니다.
  - 확인하지 못한 것: 다른 PC 의 공유, 드라이브 문자로 연결한 네트워크 드라이브와 그 공유 경로를 섞어 쓴 경우, 볼륨 GUID 경로(`\\?\Volume{…}\`)와 섞어 쓴 경우. 이런 폴더도 한 가지 방식으로만 적으세요.
- `originals.tsv` 가 있는데 읽지 못하면(다른 프로그램이 읽기를 막는 잠금, 권한, UTF-8 이 아닌 내용) 영상, `state.tsv`, `originals.tsv` 를 바꾸기 전에 `Cannot read <경로> (<오류>); no video, state.tsv or originals.tsv was changed.` 로 알리고 종료 코드 1 로 끝납니다(`--dry-run`·`--find-dups` 도 같음). 변환하는 실행(`--dry-run`·`--find-dups` 가 아닌 실행)은 이때도 `av1batch.log` 에 시작 줄을 쓰고, `--find-dups` 는 `logs` 폴더만 만들 수 있습니다. 파일이 없으면 빈 기록으로 진행합니다.
- `<폴더>\.av1batch\moving.json` 은 원본을 백업 폴더로 옮기던 중 끊긴 실행이 남긴 기록입니다. 다음 실행이 파일을 옮기거나 기록하기만 하고 지우지 않으며 먼저 맞추므로, 손으로 지우거나 고치지 마세요. 이 파일을 읽을 수 없으면(다른 프로그램이 잡고 있음, 잘림, 다른 폴더의 것, 폴더를 옮기거나 이름을 바꿈) 바꾸는 실행은 아무것도 바꾸지 않고 종료 코드 1 로 멈춥니다. 멈출 때 무엇을 확인할지 함께 알립니다.
- 한계, 다음 경우에는 위 보호가 없습니다:
  - 기록이 가리키지 않는 이전 백업 폴더는 지금의 `--backup-dir` 가 아니면 다른 하위 폴더처럼 입력으로 검색되어, `--delete-original` 이면 변환된 뒤 지워지고, 같은 내용의 다른 파일이 있으면 `--delete-dups` 가 그 원본을 사본(`same`)으로 지울 수 있습니다. 기록이 가리키지 않는 경우는 `originals.tsv` 가 없을 때(지웠거나, 그 기록이 생기기 전의 버전으로 변환), 행의 경로가 잘렸을 때, 변환 폴더를 옮기거나 이름을 바꿨을 때(기록은 옛 절대 경로)입니다. 기록이 가리키지 않는 이전 보관 폴더(그 원본의 `archive` 행이 없고 지금의 `--archive-dir` 도 아님)도 같습니다.
  - `--try` 에 `--trial-dir` 로 지정한 시험 폴더는 이름이 `av1batch-trial` 이 아니면 그 폴더를 담은 폴더 변환의 입력입니다: `--try` 는 기록을 남기지 않아 나중의 폴더 변환은 그 폴더를 알 수 없습니다. 그 안의 시험 결과(AV1)는 건너뛰지만, 거기 둔 다른 영상은 `--delete-original` 이면 변환된 뒤 지워집니다.
    - 폴더 변환에 `--trial-dir` 를 함께 주면 아무것도 바꾸지 않고 `--trial-dir goes with --try FILE only; …` 로 알리고 종료 코드 2 로 끝납니다(전에는 그 옵션을 무시하고 변환했습니다).
    - 이 폴더를 입력에서 빼는 쪽은 고르지 않았습니다: 나중의 실행이 알려면 `--try` 가 기록을 남겨야 하는데, `--try` 는 상태 폴더를 만들지 않습니다.
- `--delete-dups` 를 쓰기 전에 변환 폴더 안에 기록이 가리키지 않는 옛 백업 폴더나 보관 폴더, `av1batch-trial` 이 아닌 시험 출력 폴더가 없는지 확인하고, 있으면 변환 폴더 밖으로 옮기세요(옛 백업 폴더 하나라면 그 폴더를 `--backup-dir` 로, 옛 보관 폴더 하나라면 `--archive-dir` 로 지정해도 빠집니다). 백업 폴더와 보관 위치는 변환 폴더 밖에 두기를 권합니다(기본값 `<폴더>_orig` 는 밖입니다).
- `<폴더>\.av1batch` 와 `av1batch-trial` 안의 영상은 이전 버전에서도 입력에서 빠졌습니다.
- `deleted` 는 이전 버전의 `--delete-original` 로 지운 원본이라 되돌릴 수 없습니다. 이 기록 파일이 생기기 전에 변환한 파일은 로그의 `original:` 줄과 그 뒤의 `archive:` 줄로 찾습니다.
- `source` 는 이전 버전에서 원본을 읽다 오류가 나서 `--delete-original` 이어도 원본을 제자리에 둔 경우입니다. 원본은 기록된 위치(원래 경로)에 있으니 되돌릴 것이 없습니다. 변환본은 그 옆에 있습니다(`state.tsv` 메모의 `output=`). 위 명령은 이 상태에서 멈춥니다.

## 준비물

| 항목 | 필요한 것 | 비고 |
|---|---|---|
| Python | 3.8 이상 | 표준 라이브러리만 씀. 추가 설치 패키지 없음 |
| git | 저장소 받기(`git clone`)와 갱신(`git pull`) | Windows `winget install -e --id Git.Git`, Ubuntu·WSL `sudo apt install git`, macOS `brew install git` |
| ffmpeg / ffprobe | 6.1 이상(HDR 원본은 7.1 이상 권장). `av1_nvenc` 또는 `libsvtav1` 인코더, `libdav1d` 디코더가 들어 있는 빌드 | 아래 환경별 설치 참고. 시스템 기본 ffmpeg 에는 `av1_nvenc` 가 없거나 버전이 6.1 미만인 경우가 많음. 6.1 미만이면 `--check-encoder` 와 모든 실행이 `is too old: av1batch needs ffmpeg 6.1 or newer` 로 멈춤 |
| GPU (선택) | AV1 인코딩을 지원하는 NVIDIA GPU (RTX 40 시리즈 이상) + 최신 드라이버 | 없거나 시험 인코딩이 실패하면 자동으로 `svt`(CPU, 약 4배 느림)를 씀. RTX 30 이하는 AV1 하드웨어 인코더가 없음. AMD(RX 7000 이상)·Intel(Arc, 최근 내장 GPU)에도 AV1 하드웨어 인코더가 있지만 av1batch 는 아직 쓰지 않으므로 이 PC 들에서도 `svt` 로 변환 |
| 여유 공간 | 변환 중인 파일 크기만큼 + `--min-free-gb`(기본 30 GB) | 부족하면 자동으로 멈춤. 원본을 같은 드라이브의 `<폴더>_orig` 에 보관하는 기본 설정에서는 변환할수록 여유 공간이 변환본 크기만큼 줄어듦 |
| PowerShell (선택) | `--archive-dir` 를 쓸 때만 | Windows·WSL 전용 |

ffmpeg 위치는 이렇게 정합니다.

1. 환경 변수 `AV1BATCH_FFDIR` 에 폴더를 주면, 그 폴더의 `ffmpeg`·`ffprobe` 를 씁니다.
2. 없으면 PATH 에 있는 것을 씁니다.
3. 기본(`--encoder auto`)은 실행을 시작할 때 생성한 시험 화면을 0.5초 인코딩해 봅니다. NVENC 가 되면 NVENC, 안 되면 SVT 를 쓰고, 고른 인코더와 이유를 로그에 남깁니다. 둘 다 안 되면 할 일을 알려 주고 종료합니다.
   - `--dry-run`·`--find-dups` 는 빠르게 끝나도록 시험 인코딩 없이 ffmpeg 의 인코더 목록으로만 판단합니다. 다만 ffmpeg 가 6.1 이상인지 보려고, 만들어 낸 64x64 그림 한 장을 출력 없이 처리하는 기능 검사를 한 번 합니다(영상 파일은 읽지도 쓰지도 않음).
   - `--encoder nvenc`·`--encoder svt` 로 정하면 시험 없이 그대로 씁니다. 그 인코더가 ffmpeg 에 없을 때만 바로 종료합니다. 파일이 줄줄이 실패로 기록되지 않게 하기 위해서입니다.
   - 자동 선택이 NVENC 를 고르고 ffmpeg 에 `libsvtav1` 도 있으면, NVENC 인코딩이 ffmpeg 오류로 끝난 파일을 같은 실행 안에서 SVT 로 한 번 더 인코딩합니다(폴더 변환과 `--try` 모두). 로그에 `retrying with libsvtav1 (CPU)` 가 남고, `encoder choice:` 줄 끝에 `a file NVENC cannot encode is tried again with libsvtav1 (CPU)` 가 붙습니다. 출력 검증에서 실패한 파일은 다시 인코딩하지 않습니다. SVT 도 실패하면 전처럼 `fail` 로 기록합니다.
     - 흔한 경우는 4:2:2·4:4:4 원본(캠코더, 화면 녹화, 편집용 중간 파일)입니다. RTX 4060 의 AV1 NVENC 는 둘 다 받지 않았습니다.
     - 이 SVT 재시도는 ffmpeg `-xerror` 를 씁니다. ffmpeg 가 원본 디코딩 오류로 비정상 종료하면 `fail` 로 남기고 원본을 둡니다. 복사하는 스트림(오디오·자막)과 컨테이너의 손상을 모두 검사하지는 않습니다. 직접 준 `--encoder svt` 와 NVENC 인코딩은 이렇게 멈추지 않고, 대신 [원본을 읽다 난 오류](#원본을-읽다-난-오류)를 따릅니다.
     - ffmpeg 에 `libsvtav1` 이 없으면 NVENC 가 실패한 파일에 그 사실과 할 일(`--check-encoder` 로 확인, `libsvtav1` 이 든 빌드를 `AV1BATCH_FFDIR` 로 지정, `--retry-failed --encoder svt`)을 한 줄로 알립니다.
     - 알려진 한계: SVT 재시도 중에는 진행 패널이 실패한 NVENC 시도의 속도와 진행률을 보여 줍니다.
4. SVT(`libsvtav1`)는 4:2:0 만 인코딩하므로 4:2:2·4:4:4 원본은 4:2:0 으로 바뀝니다. 색 정보가 줄고, 비트 깊이는 10-bit 까지 그대로입니다. 자동 대체와 `--encoder svt` 모두 그렇습니다. 그런 파일이 변환되면(`done`, `--try` 는 출력이 생긴 뒤) 로그에 `note: source pixel format <형식> is not 4:2:0` 이 남습니다. 건너뛰거나 실패한 파일, 회색조 원본, ffprobe 가 픽셀 형식을 주지 않는 원본에는 남지 않습니다.
   - 기본 설정은 원본을 백업 폴더에 보관합니다. 편집 등으로 원래 색 정보가 필요하면 `_orig` 의 원본을 지우지 말고 보관하세요.

## 환경별 설정

### Windows

PowerShell 에서 진행합니다.

1. Python 과 ffmpeg 를 설치합니다.
   ```powershell
   winget install -e --id Python.Python.3.12
   winget install -e --id Gyan.FFmpeg        # full 빌드: av1_nvenc, libsvtav1, libdav1d 포함
   ```
   winget 대신 [BtbN FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds/releases) 의 `ffmpeg-master-latest-win64-gpl.zip` 을 받아 압축을 풀어도 됩니다. 이 경우 `bin` 폴더를 `AV1BATCH_FFDIR` 로 지정합니다.
2. NVIDIA GPU 가 있으면 [최신 드라이버](https://www.nvidia.com/Download/index.aspx)를 설치합니다.
3. 새 PowerShell 창을 열고 [설치 확인](#설치-확인)을 합니다.
4. 저장소를 받습니다.
   ```powershell
   git clone https://github.com/djtutol/av1batch.git $HOME\av1batch
   cd $HOME\av1batch
   ```
5. 실행합니다.
   ```powershell
   $env:PYTHONUTF8 = 1                                   # 한글·일본어 파일명이 깨지지 않게
   # $env:AV1BATCH_FFDIR = "C:\ffmpeg\bin"               # ffmpeg 가 PATH 에 없을 때만
   python av1batch.py D:\Videos --dry-run
   ```
6. 오래 걸리는 변환은 백그라운드로 돌립니다(`--detach`: 터미널을 닫아도 계속 돌고, PID 와 로그 위치를 보여 준 뒤 바로 돌아옴). 원본은 `D:\Videos_orig` 로 옮겨집니다.
   ```powershell
   python av1batch.py D:\Videos --detach
   ```
   - 원본은 `D:\Videos_orig` 에 남습니다. 지우려면 변환본을 확인한 뒤 직접 지우세요(이 버전에서는 `--delete-original` 이 꺼져 있음).
   - 멈추려면 `New-Item D:\Videos\.av1batch\STOP` 을 실행합니다. 현재 파일까지 처리하고 멈춥니다.
   - 진행 상황은 `Get-Content D:\Videos\.av1batch\av1batch.log -Tail 20 -Wait` 로 봅니다.

> Windows 의 "스마트 앱 컨트롤"이 서명 없는 `ffmpeg.exe` 를 막을 수 있습니다. 이때는 아래 WSL 방식을 쓰세요. Windows 의 D:, E: 드라이브를 그대로 쓸 수 있고, 속도도 같습니다.

### WSL (Windows 의 Linux)

GPU 를 쓸 때 가장 잘 시험된 환경입니다.

1. Windows PowerShell(관리자)에서 WSL 을 설치하고 재부팅합니다.
   ```powershell
   wsl --install -d Ubuntu
   ```
2. NVIDIA 드라이버는 **Windows 쪽에만** 설치합니다. WSL 안에 Linux 용 드라이버를 설치하지 마세요. WSL 터미널에서 `nvidia-smi` 가 GPU 를 보여 주면 됩니다.
3. WSL 터미널에서 Python 을 확인하고 ffmpeg 를 받습니다.
   ```bash
   python3 --version                       # Ubuntu 기본 포함
   mkdir -p ~/ffmpeg && cd ~/ffmpeg
   curl -LO https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz
   tar xf ffmpeg-master-latest-linux64-gpl.tar.xz --strip-components=1
   echo 'export AV1BATCH_FFDIR=$HOME/ffmpeg/bin' >> ~/.bashrc && source ~/.bashrc
   ```
4. [설치 확인](#설치-확인) 후 저장소를 받습니다.
   ```bash
   git clone https://github.com/djtutol/av1batch.git ~/av1batch && cd ~/av1batch
   ```
5. Windows 드라이브는 `/mnt/c`, `/mnt/d` 처럼 보입니다.
   ```bash
   python3 av1batch.py /mnt/d/Videos --dry-run
   # 오래 걸리는 변환: 터미널을 닫아도 계속 돌게 백그라운드로 실행. 원본은 /mnt/d/Videos_orig 로 옮겨짐
   python3 av1batch.py /mnt/d/Videos --detach
   # 원본은 _orig 에 남음. 변환본을 확인한 뒤 직접 지움 (이 버전에서는 --delete-original 이 꺼져 있음)
   ```
6. VR 원본을 다른 드라이브로 옮기려면 `--archive-dir 'E:\Videos_orig'` 를 붙입니다. USB 드라이브처럼 WSL 에 마운트되지 않은 드라이브도 됩니다([원본을 다른 드라이브로 옮기기](#원본을-다른-드라이브로-옮기기---archive-dir)).

### Linux

1. NVIDIA GPU 가 있으면 배포판의 최신 드라이버를 설치합니다. 예를 들어 Ubuntu 는 `sudo ubuntu-drivers install` 후 재부팅합니다. `nvidia-smi` 로 확인합니다.
2. ffmpeg 는 위 WSL 3번과 같은 방법으로 BtbN 정적 빌드를 받습니다.
   - 배포판 패키지(`apt install ffmpeg`)를 쓸 수도 있습니다. 다만 버전이 6.1 미만이거나(Ubuntu 22.04 는 4.4, Debian 12 는 5.1) `av1_nvenc` 나 `libsvtav1` 이 빠져 있을 수 있으니, `ffmpeg -version` 과 [설치 확인](#설치-확인)으로 먼저 확인하세요. Ubuntu 24.04 의 6.1 은 변환은 되지만 HDR 원본의 마스터링 정보를 남기지 못합니다.
3. 실행은 WSL 5번과 같습니다. 경로만 Linux 경로로 줍니다(예: `/srv/videos`).

### macOS

macOS 에는 NVENC 가 없으므로 자동으로 CPU 인코더(SVT)를 씁니다. 아래처럼 `--encoder svt` 를 붙여 시험 인코딩을 건너뛰어도 됩니다.

1. [Homebrew](https://brew.sh) 를 설치한 뒤 Python 과 ffmpeg 를 설치합니다.
   ```bash
   brew install python ffmpeg              # Homebrew ffmpeg 에는 libsvtav1, libdav1d 포함
   ```
2. [설치 확인](#설치-확인) 후 실행합니다.
   ```bash
   git clone https://github.com/djtutol/av1batch.git ~/av1batch && cd ~/av1batch
   python3 av1batch.py ~/Movies/Videos --encoder svt --dry-run
   # 오래 걸리는 변환: 백그라운드로 실행. 끝날 때까지 잠자기 방지(caffeinate)도 함께. 원본은 ~/Movies/Videos_orig 로 옮겨짐
   python3 av1batch.py ~/Movies/Videos --encoder svt --detach
   # 원본은 _orig 에 남음. 변환본을 확인한 뒤 직접 지움 (이 버전에서는 --delete-original 이 꺼져 있음)
   ```
3. 원본 백업을 외장 디스크에 두려면 `--backup-dir /Volumes/<디스크>/Videos_orig` 를 붙입니다. `--archive-dir` 는 Windows 전용입니다.
4. 속도가 너무 느리면 `--preset 8` 처럼 숫자를 올리세요. 빨라지는 대신 용량이 조금 커집니다.

## 설치 확인

같은 터미널에서 아래를 실행해 필요한 항목이 보이는지 확인합니다. `AV1BATCH_FFDIR` 를 썼다면 `ffmpeg` 대신 `$AV1BATCH_FFDIR/ffmpeg` 로 실행합니다.

```bash
ffmpeg -hide_banner -encoders | grep -E "av1_nvenc|libsvtav1"   # 둘 중 하나 이상
ffmpeg -hide_banner -decoders | grep libdav1d                   # 필수 (변환본 검증용)
nvidia-smi                                                      # NVENC 를 쓸 때만
python3 --version                                               # 3.8 이상
```

ffmpeg 가 보여도 드라이버나 GPU 때문에 NVENC 가 실제로는 안 될 수 있습니다. 저장소를 받은 뒤 시험 인코딩으로 확인하세요(1초 안팎, 실제 영상 불필요).

```bash
python3 av1batch.py --check-encoder     # Windows 는 python
```

인코더마다 `test encode OK` 또는 실패 이유를 보여 주고, 자동 선택이 무엇을 고를지(`auto picks:`)와 고칠 방법을 알려 줍니다. 쓸 수 있는 인코더가 있으면 종료 코드 0, 없으면 1 입니다.

Windows PowerShell 에서는 `grep` 대신 `findstr` 을 씁니다. 예: `ffmpeg -hide_banner -encoders | findstr av1`

## 처음 사용하기

순서대로 해 보는 것을 권합니다. 아래 예시의 `/mnt/d/Videos` 는 변환할 폴더입니다. Windows 는 `D:\Videos`, macOS 는 `~/Movies/Videos` 처럼 바꾸고, macOS 에서는 `--encoder svt` 를 붙이세요.

```bash
# 0. 고른 파일 하나만 시험 변환. 원본과 다른 파일은 그대로, 결과는 옆의 av1batch-trial 폴더에
python3 av1batch.py --try "/mnt/d/Videos/여름 휴가.mp4"

# 1. 무엇을 어떤 순서로 처리할지만 보기
python3 av1batch.py /mnt/d/Videos --dry-run

# 2. 대기열의 첫 파일 하나만 제자리 변환. 원본은 지우지 않고 /mnt/d/Videos_orig 로 옮김
python3 av1batch.py /mnt/d/Videos --limit 1

# 3. 결과(.mkv)를 재생해 보고 괜찮으면 전체 실행. 원본은 계속 /mnt/d/Videos_orig 로 옮김
python3 av1batch.py /mnt/d/Videos

# 4. (선택) 공간을 확보하려면: 변환본을 확인한 뒤 /mnt/d/Videos_orig 의 원본을 직접 지움
```

- 4번은 [원본을 지우기 전에](#원본을-지우기-전에)의 순서를 마친 뒤에 하세요. 이 버전에서는 `--delete-original` 이 꺼져 있습니다.
- `--dry-run` 은 영상 파일을 바꾸거나 옮기지 않고, 로그도 쓰지 않습니다.
  - `<폴더>/.av1batch/` 상태 폴더가 없으면 만들지 않습니다. 있으면 `state.tsv` 를 읽기만 합니다.
  - `--delete-dups` 를 함께 주면 지우지는 않고 중복 리포트(`duplicates.tsv`, `hash_cache.json`)만 그 폴더에 씁니다.
  - 인코더는 시험 인코딩 없이 목록으로만 판단해 `encoder choice:` 줄에 보여 줍니다. ffmpeg 버전 확인을 위한 한 프레임 기능 검사(64x64, 출력 없음)만 합니다.
  - 1,000,000 바이트 이하라서 빠지는 영상 파일이 있으면 그 수를 `left out` 줄로 보여 줍니다. 목록에는 나오지 않습니다.
- 진행 기록은 `<폴더>/.av1batch/` 에 남습니다.
  - `av1batch.log`: 처리 기록
  - `state.tsv`: 파일별 결과
  - `logs/`: 파일별 ffmpeg 로그
- 멈추려면 `<폴더>/.av1batch/STOP` 파일을 만듭니다(`touch` 또는 `New-Item`). 현재 파일까지 처리하고 멈춥니다.
- 다시 이어서 하려면 같은 명령을 다시 실행합니다.

## AI CLI에서 쓰기 (Claude Code / Codex CLI)

`skills/av1batch/SKILL.md` 는 Claude Code 와 Codex CLI 가 함께 쓰는 형식의 skill 입니다. `SKILL.md` 는 요청별 명령, 안전 규칙, 보고 형식만 담은 짧은 길잡이이고, 진행 기록 읽기·원본 되돌리기·중복 파일·설치와 인코더·백그라운드 실행의 자세한 내용은 `references/` 의 참고 문서에 있어 해당 요청이 올 때만 읽습니다. 설치해 두면 "D:\Videos 를 AV1 으로 변환해 줘", "변환 얼마나 됐어?", "중복 파일 찾아 줘" 같은 요청을 받았을 때, AI 가 이 스크립트를 안전한 순서로 실행합니다.

- 항상 `--dry-run` 부터 실행합니다.
- `--delete-original`·`--delete-vr-original` 은 이 버전에서 꺼져 있어 쓰지 않습니다. 원본을 지워 달라는 요청에는 기본 실행으로 원본을 `_orig` 에 남기고, 사용자가 변환본을 확인한 뒤 직접 지우도록 안내합니다.
- 중복 사본을 지우는 `--delete-dups` 는 사용자가 확인한 뒤에만 붙입니다.
- 진행 상황은 `state.tsv` 와 로그를 읽어 요약합니다.

### 설치

플러그인으로 설치하는 것이 가장 간단합니다([빠른 시작](#빠른-시작-ai-에게-한-파일-시험-변환-맡기기)). Claude Code 와 Codex CLI 가 같은 skill(`skills/av1batch`)과 같은 스크립트를 씁니다.

| | Claude Code | Codex CLI |
|---|---|---|
| 마켓플레이스 등록 | `claude plugin marketplace add djtutol/av1batch` | `codex plugin marketplace add djtutol/av1batch` |
| 설치 | `claude plugin install av1batch@av1batch` | `codex plugin add av1batch@av1batch` |
| 확인 | `claude plugin list` | `codex plugin list` |
| 갱신 | `claude plugin marketplace update av1batch` 후 `claude plugin update av1batch@av1batch` | `codex plugin marketplace upgrade av1batch` 후 `codex plugin remove av1batch@av1batch`, `codex plugin add av1batch@av1batch` |
| 제거 | `claude plugin uninstall av1batch@av1batch` | `codex plugin remove av1batch@av1batch` |

- 마켓플레이스 정의는 `.claude-plugin/marketplace.json`(Claude Code), `.agents/plugins/marketplace.json`(Codex CLI), 플러그인 정의는 `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` 입니다. 스크립트(`av1batch.py`, `setup-windows.ps1`)는 skill 폴더 안 `skills/av1batch/scripts/` 에, 요청에 따라 읽는 참고 문서는 `skills/av1batch/references/` 에 있어, 설치할 때 복사되는 플러그인 캐시에도 함께 들어갑니다.
- GitHub 저장소(`djtutol/av1batch`)를 등록하는 방법으로 확인했습니다(Windows, Claude Code 2.1.347, Codex CLI 0.177.3. 빈 설정 폴더에서 위 두 줄로 설치하고, 플러그인 캐시 안의 스크립트로 `--try` 까지 실행). 둘 다 설치할 때 플러그인을 캐시(`~/.claude/plugins/cache`, `~/.codex/plugins/cache`)에 복사해 읽으므로, 새 버전은 위 표의 갱신 명령으로 받고 CLI 를 다시 시작합니다.
- 플러그인은 아무것도 자동으로 설치하지 않습니다. 빠진 프로그램은 AI 가 `setup-windows.ps1` 로 확인한 뒤, 사용자가 동의할 때만 `-Install` 로 설치합니다.
- 개발용으로는 받아 둔 저장소 폴더를 등록해도 됩니다(`claude plugin marketplace add <저장소 폴더>`, `codex plugin marketplace add <저장소 폴더>`). 저장소를 `git pull` 로 갱신한 뒤에는:
  - Claude Code: 등록한 저장소 폴더의 `skills/` 를 바로 읽으므로, Claude Code 를 다시 시작하면 새 내용을 씁니다.
  - Codex CLI: 설치할 때 `~/.codex/plugins/cache` 에 복사한 것을 읽으므로, `codex plugin remove av1batch@av1batch` 후 `codex plugin add av1batch@av1batch` 로 다시 설치하고 Codex CLI 를 다시 시작합니다.

플러그인 대신 skill 만 설치하려면 skills CLI 를 씁니다(Node.js 필요).

```bash
npx skills add djtutol/av1batch -g -a claude-code -a codex -y
```

`~/.agents/skills/av1batch`(Codex CLI 가 읽는 곳)에 skill 폴더(스크립트와 참고 문서 포함)를 받고, `~/.claude/skills/av1batch`(Claude Code 가 읽는 곳)에 그 폴더로 가는 링크를 만듭니다. 아래 링크 설치와 같은 자리입니다. 스크립트는 환경 변수 없이 찾습니다(Windows, skills CLI 1.11.0 에서 빈 홈 폴더로 설치해 그 안의 스크립트로 `--try` 까지 확인). 갱신은 `npx skills update -g -y`, 제거는 `npx skills remove av1batch -g -y` 입니다.

플러그인 대신 skill 폴더만 링크해도 됩니다. 저장소를 받은 폴더에서 skill 폴더를 링크합니다. 링크로 두면 `git pull` 만으로 skill 도 함께 갱신되고, AI 가 스크립트 위치를 자동으로 찾습니다.

| | Claude Code | Codex CLI |
|---|---|---|
| 내 모든 프로젝트에서 | `~/.claude/skills/av1batch` | `~/.agents/skills/av1batch` |
| 특정 프로젝트에서만 | `<프로젝트>/.claude/skills/av1batch` | `<프로젝트>/.agents/skills/av1batch` |

Linux / WSL / macOS:

```bash
cd ~/av1batch
mkdir -p ~/.claude/skills ~/.agents/skills
ln -s "$PWD/skills/av1batch" ~/.claude/skills/av1batch     # Claude Code
ln -s "$PWD/skills/av1batch" ~/.agents/skills/av1batch     # Codex CLI
```

Windows (PowerShell, 관리자 권한 없이 되는 폴더 연결):

```powershell
cd $HOME\av1batch
New-Item -ItemType Directory -Force "$HOME\.claude\skills", "$HOME\.agents\skills" | Out-Null
New-Item -ItemType Junction -Path "$HOME\.claude\skills\av1batch" -Target "$PWD\skills\av1batch"   # Claude Code
New-Item -ItemType Junction -Path "$HOME\.agents\skills\av1batch" -Target "$PWD\skills\av1batch"   # Codex CLI
```

링크 대신 `skills/av1batch` 폴더를 복사해도 됩니다. 스크립트가 그 폴더의 `scripts/` 에, 참고 문서가 `references/` 에 함께 들어 있어 환경 변수 없이 동작합니다. 복사본은 `git pull` 로 갱신되지 않으니, 새 버전을 받으면 다시 복사하세요.

전에 `AV1BATCH_SCRIPT` 를 넣어 두었다면 그대로 두어도 됩니다. AI 는 이 변수가 있으면 그 경로의 스크립트를 씁니다. 저장소 폴더의 `av1batch.py` 를 가리키고 있었다면 그 파일이 새 위치의 스크립트를 실행합니다. 복사한 skill 폴더 안의 스크립트를 쓰게 하려면 이 변수를 지우세요.

ffmpeg 를 PATH 가 아닌 곳에 두었다면 `AV1BATCH_FFDIR` 도 같은 방법으로 영구 설정합니다(`~/.bashrc` 또는 `setx`).

### 사용법

| | Claude Code | Codex CLI |
|---|---|---|
| 직접 부르기 | 플러그인: `/av1batch:av1batch D:\Videos 변환해 줘`, 링크: `/av1batch ...` | `/skills` 에서 `av1batch:av1batch` 선택, 또는 `$av1batch` 를 입력해 목록에서 고름 |
| 자동 | "이 폴더 동영상 용량 줄여 줘"처럼 요청하면 설명에 맞을 때 자동으로 사용 | 같음 |

요청 예:

- `D:\Videos 를 AV1 으로 바꾸면 얼마나 줄어들지 먼저 보여 줘` → `--dry-run` 결과를 요약
- `D:\Videos\여름 휴가.mp4 하나만 시험 변환해 줘` → `--try` (원본과 다른 파일은 그대로)
- `전체 변환 시작하고 원본은 지워 줘` → 이 버전에서는 원본 삭제가 꺼져 있다고 알리고, 원본을 `_orig` 에 남기는 기본 실행을 터미널과 분리해 시작한 뒤 확인하고 직접 지우는 방법을 안내
- `변환 어디까지 됐어?` → 로그와 `state.tsv` 를 요약
- `지금 파일 끝나면 멈춰 줘` → `STOP` 파일 생성
- `중복 영상 찾아 줘` → `--find-dups` 리포트를 보여 주고, 지울지 물어봄

설치가 됐는지는 Claude Code 에서 `/skills`(또는 `/av1batch` 입력 시 자동완성), Codex CLI 에서 `/skills` 로 확인합니다. 설치하거나 링크한 뒤에는 CLI 를 다시 시작해야 목록에 나타날 수 있습니다.

### 진행 패널 (Claude Code, 실험 기능)

> **실험 기능입니다.** Claude Code 에서만 쓸 수 있고 화면 문구는 한국어뿐입니다. 설정 방법과 동작은 다음 버전에서 바뀌거나 빠질 수 있습니다([#18](https://github.com/djtutol/av1batch/issues/18)).

`claude-plugin/av1-progress` 는 Claude Code 화면 옆에 변환 진행 상황을 띄우는 선택 플러그인입니다. 변환에는 필요 없습니다. 같은 마켓플레이스에서 `claude plugin install av1-progress@av1batch` 로 설치하고 `/config` 에서 변환 폴더를 정하거나, 아래처럼 설정 파일로 지정합니다. 현재 파일·진행률·속도·현재 파일 완료 예정 시각, 완료 개수, 전체 남은 시간을 5초마다 갱신합니다.

공간 관련 줄은 서로 다른 값을 따로 보여 줍니다.

| 줄 | 뜻 |
|---|---|
| `완료 N개 · 영상 A → B GB (−C GB, %)` | `state.tsv` 에 기록된 모든 실행의 변환 전후 크기 합. 영상이 줄어든 양이며 디스크 여유 공간 변화가 아님 |
| `원본 보관 N개 X GB (같은 드라이브)` · `아카이브 N개` · `위치 확인 불가 N개` · `기록된 위치에 없음 N개` | 변환된 파일의 원본이 지금 어디 있는지, `originals.tsv` 에 기록된 위치를 확인한 결과. 백업 폴더가 실행마다 달라도 각각 셈. 백업에 있는 원본 중 같은 드라이브에 있는 것은 그만큼 공간을 계속 차지함. 드라이브에 접근할 수 없으면(마운트되지 않은 아카이브 등) `위치 확인 불가` 로 셈. 기록이 생기기 전의 변환은 로그에 나온 백업 폴더들에서 찾고, 없으면 `위치 확인 불가` |
| `여유 N GB (지금)` | 변환 폴더 드라이브의 현재 여유 공간(측정값). 백업이 다른 드라이브면 그 드라이브 여유도 표시 |
| `전체 남은 시간` | 마지막 실행의 인코더 설정으로 끝낸 파일에서 잰 속도로 계산. SVT 로 아직 끝낸 파일이 없으면 GPU 속도를 빌려 쓰지 않고 `알 수 없음` 으로 표시 |

`--collect-vr` 로 파일을 옮기면 `state.tsv` 에 `moved from` 줄이 생기지만, 변환 개수와 영상 감소량에는 넣지 않습니다.

설정은 Claude Code 사용자 설정 파일(Windows `%USERPROFILE%\.claude\settings.json`, 그 밖 `~/.claude/settings.json`)에 두 항목을 넣습니다. 이미 있는 `env` 나 `pluginConfigs` 가 있으면 그 안에 항목만 추가합니다.

```jsonc
{
  "env": {
    // 저장소의 플러그인 폴더 (Windows 예: "C:\\Users\\me\\tools\\av1batch\\claude-plugin\\av1-progress")
    "CLAUDE_CODE_PLUGIN_DIRS": "/home/me/tools/av1batch/claude-plugin/av1-progress"
  },
  "pluginConfigs": {
    // av1batch 에 준 변환 폴더를, 이 Claude Code 가 보는 경로로 (Windows "D:\\Videos", WSL "/mnt/d/Videos")
    "av1-progress": { "options": { "root": "/mnt/d/Videos" } }
  }
}
```

한 번만 써 보려면 `claude --plugin-dir <플러그인 폴더>` 로 실행하고, 폴더는 `/config` 에서 정해도 됩니다. Claude Code 를 다시 시작한 뒤:

| 입력 | 동작 |
|---|---|
| `/av1` | 패널 열기 (이때부터 상태를 읽기 시작. 입력하지 않은 세션은 아무것도 하지 않음) |
| `/av1 stop` · `/av1 cancel` | 현재 파일 후 멈춤 예약 · 취소 (`STOP` 파일) |
| `/av1 name` 또는 패널에서 `n` | 파일명 보기/숨기기 |

- 상태는 Python 으로 읽습니다(Windows 는 `python`, 그 밖은 `python3`). 현재 파일 진행률에 ffprobe 를 쓰며, av1batch 와 같이 `AV1BATCH_FFDIR` → PATH 순으로 찾습니다.
- WSL 패널은 Windows 에서 실행한 변환도 `(Windows 실행)` 으로 보여 줍니다. Windows 패널에서 WSL 쪽 실행은 프로세스가 보이지 않아, 로그가 최근 10분 안에 바뀌고 있으면 `(다른 환경에서 실행 중)` 으로 표시합니다. macOS 도 이 로그 기준으로 판단합니다.
- 진행률은 av1batch 가 파일별 로그에 쓴 ffmpeg 진행 줄을 읽기 때문에 몇 분 늦게 따라올 수 있습니다.

## 동작 상세

### 파일별 처리 순서

1,000,000 바이트 이하인 영상 파일은 처리하지 않습니다. 그 수를 `--dry-run` 과 실제 실행의 `N files to process` 줄 아래 `N video files of 1,000,000 bytes or less left out` 줄과 `Result:` 줄에 알립니다. 이전 실행에서 변환한 결과물(`state.tsv` 에 `done` 으로 기록된 원본과 같은 경로의 `.mkv`. `--collect-vr` 로 옮겨진 결과물은 셀 수 있음)과 `state.tsv` 의 마지막 상태가 `done` 이나 `skip_` 으로 시작하는 파일은 세지 않습니다. 이런 파일 하나는 `--try` 로 변환할 수 있습니다.

1. 큰 파일부터 처리합니다. 이미 AV1이거나 `--skip-codec` 코덱(기본 `hevc`)이면 건너뜁니다(첫 비디오 트랙 기준이며, 이때는 트랙 수 안내 없이 건너뜀). 그 밖에 비디오 트랙(커버 제외)이 둘 이상이면 하나만 변환하면 나머지를 잃으므로 변환하지 않고 건너뜁니다(`skip: N video tracks: ...`). `state.tsv` 에 기록하지 않아 실행할 때마다 다시 알리고, `Result:` 줄에도 `N with more than one video track left as ...` 로 셉니다. VR 은 파일명이 같은 계열끼리 묶습니다(확인·정리하기 쉽게):
   - 파일명의 기본 이름(영문자+숫자 부분, 예: `ABC-123A`·`ABC-123_B` → `ABC-123`)이 같으면 폴더가 달라도(`part 1 of 2` / `part 2 of 2` 등) 한 묶음, 기본 이름이 없으면 폴더 단위
   - 일부가 이미 변환된 묶음을 먼저, 나머지 묶음은 가장 큰 파일 차례에 파일명 순으로 이어서 처리
   - 처리 순서만 바꾸며, 기본 실행은 파일을 다른 폴더로 옮기지 않습니다.
   - `--collect-vr` 를 붙이면 묶음의 마지막 파일까지 처리한 뒤 여러 폴더에 흩어진 파일을 한 폴더로 옮깁니다.
     - 대상은 폴더명에 그 기본 이름이 들어간 폴더 중 파일이 가장 많은 곳입니다. 동률이면 첫 파일의 폴더입니다.
     - 대상에 같은 이름이 있으면 옮기지 않고 로그에 남깁니다.
     - 이번 실행이 보호 때문에 입력에서 뺀 영상(백업·보관 폴더나 `originals.tsv` 가 원본 자리로 적은 영상, 폴더를 원본 자리와 가릴 수 없는 영상)이 하나라도 있으면, 그 실행에서는 VR 모으기를 건너뜁니다. 시작할 때 `collect: skipped this run (N file(s) left out for safety; …)` 한 줄로 알리고 마지막 `Result:` 줄에도 `VR collect skipped: …` 를 붙입니다. `--dry-run` 도 같은 판단을 미리 보여 줍니다. 뺀 영상이 어느 묶음인지는 따지지 않습니다: 뺀 영상은 `--delete-dups` 가 남길 사본과 묶음에 남는 파일을 바꿔 다른 묶음의 대상 폴더까지 바꿀 수 있기 때문입니다. 그래서 변환 폴더 안에 백업 폴더를 두면 `--collect-vr` 는 모으지 않습니다. `--delete-dups` 도 같은 경우에 그 실행에서 아무것도 지우지 않습니다(`delete-dups: skipped this run …`). 빠진 영상을 정리한 뒤(경로를 한 표기로 쓰기, 백업 폴더를 변환 폴더 밖으로 옮기기) 다시 실행하세요.
     - 비게 된 폴더는 지웁니다.
2. 5분 이상 영상은 3곳에서 20초씩 샘플을 인코딩해 압축률을 예측합니다. `--max-ratio`+5% 를 넘으면 원본을 그대로 둡니다.
3. `<이름>.<잠금 키>-<실행 번호>.av1tmp.mkv` 로 인코딩합니다(실행마다 다른 이름). GPU 디코딩이 실패하면 CPU 디코딩으로 다시 시도합니다. 자동 선택으로 NVENC 를 쓰는 실행에서 그래도 실패하면, ffmpeg 에 `libsvtav1` 이 있을 때 SVT 로 한 번 더 시도합니다([준비물](#준비물)의 인코더 설명).
4. 다음 항목으로 검증합니다. 하나라도 어긋나면 원본을 그대로 둡니다.
   - AV1 인지
   - 비디오 트랙 수(커버 제외)
   - 재생 길이(±0.5%, 1초 이상 허용)
   - 영상 트랙의 끝 시각: 컨테이너 길이가 아니라 변환본의 영상 트랙 자체가 끝나는 시각. 허용치는 재생 길이와 같이 1초와 원본 길이의 0.5% 중 큰 값입니다. 원본이 영상 트랙의 끝을 적어 두는 MKV·WebM(트랙별 `DURATION` 이 있을 때)과 MP4·MOV 는 원본 영상의 끝과 비교하므로, 오디오가 영상보다 긴 정상 파일도 변환됩니다. TS 나 `DURATION` 이 없는 MKV 처럼 원본이 영상 끝을 적지 않는 파일은 파일 전체 길이와 비교합니다. 그래서 오디오가 끝까지 있어도 영상이 일찍 끝나면 실패하고, 원본 자체의 영상이 오디오보다 그 허용치 넘게 일찍 끝나는 TS 도 실패로 남기고 원본을 둡니다(`output video ends early: ... (or the source's own video ends before its audio ...)`). 변환본 영상의 끝을 읽을 수 없으면 알림만 남깁니다(원본은 백업 폴더에 있음).
   - 화면 크기: 인코딩 중에 원본의 화면 크기가 바뀌면(SD 광고 뒤 HD 본편 등) ffmpeg 는 전체를 처음 크기로 줄여 저장하므로 실패로 남깁니다(`picture size changes partway (720x480 -> 1920x1080)`). ffmpeg 의 보고서(`FFREPORT`)를 임시 폴더에 받아 필터 입력 줄만 줄 단위로 읽고(원본의 제목·주석에 든 문구는 크기로 읽지 않음) 지웁니다. 보고서를 읽을 수 없거나(다른 프로그램이 잡고 있음), 끝까지 쓰이지 않았거나, 그 영상의 크기를 찾지 못하면 확인할 수 없으므로 기본 실행에서도 실패로 남깁니다(`picture size could not be checked: ...`). 보고서 폴더를 지우지 못하면 그 파일 로그에 경로를 남깁니다.
   - 새 영상 스트림: 인코딩 중에 ffmpeg 가 파일 중간에서 새 영상 스트림을 찾으면(같은 보고서의 `New video stream` 줄. 방송 TS 에서 영상 PID 가 잠시 다른 번호로 바뀌었다 돌아오는 경우) 그 구간이 빠진 변환본이 되므로 실패로 남기고 원본을 제자리에 둡니다(`a video stream appears partway`). 이런 파일은 처음 탐색에서 영상 트랙이 하나로 보이고, 변환본의 길이·끝 시각도 원본과 같아 다른 검사로는 잡히지 않습니다.
   - 오디오·자막 트랙 수
   - 첨부파일(MKV 글꼴 등)·커버 이미지 수. 커버는 MKV 규칙에 따라 첨부파일로 옮기고, BMP 등은 PNG 로 바꿉니다.
   - 10-bit 이상 원본이면 출력도 10-bit 인지, HDR·BT.2020 색 태그가 유지됐는지
   - 프레임 수(±1%, 적어도 두 장 허용). 원본 헤더에 프레임 수가 있을 때만 비교합니다(MKV·TS 는 보통 없음).
   - 앞·중간·끝 디코딩
   - 용량 비율(`--max-ratio`, 기본 0.85)
5. 통과하면 `<이름>.mkv` 로 확정하고(수정 시각 보존) 원본을 백업 폴더로 옮깁니다. 확정 직전에 임시 파일이 쓰고 검사한 그 파일 그대로인지(파일 번호, 크기, 수정 시각) 다시 보고, 그 사이 비었거나 바뀌었으면 실패로 남기고 원본을 둡니다. 백업 폴더로 옮긴 원본은 `originals.tsv` 에 기록하고, 기록할 수 없으면 원본을 제자리로 되돌립니다. 옮기기 전에 어느 원본을 어디로 옮기는지 `.av1batch\moving.json` 에 적어 두고, 옮기는 중에 오류가 나거나 Ctrl+C 로 끊기면 파일이 실제로 어디 있는지를 보고 기록과 맞춥니다(원본이 제자리에 있으면 기록하지 않고, 백업 폴더에만 있으면 기록하거나 되돌림). 기록도 되돌리기도 할 수 없으면 `moving.json` 을 남기고, 다음 실행이 입력을 읽기 전에 먼저 맞춥니다(강제 종료로 끊겨도 같음). 맞출 때는 파일을 옮기거나 기록하기만 하고 지우지 않습니다. 원본 자리와 백업 자리에 둘 다 파일이 있거나(정션·공유로 같은 파일인 경우 포함) 백업 자리의 파일이 옮긴 것과 크기·수정 시각이 다르면, 손대지 않고 무엇을 확인할지 알린 뒤 멈춥니다. `moving.json` 은 손으로 지우거나 고치지 않습니다. 이 파일을 읽을 수 없으면(다른 프로그램이 잡고 있음, 잘림, 다른 폴더의 것, 폴더를 옮기거나 이름을 바꿈) 바꾸는 실행은 아무것도 바꾸지 않고 종료 코드 1 로 멈춥니다(`--dry-run`, `--delete-dups` 없는 `--find-dups` 는 계속함). `originals.tsv` 의 행을 끝까지 쓰지 못하면 그 실행은 다음 파일로 가지 않고 멈춥니다. 줄바꿈으로 끝나지 않았거나 두 행이 붙어 형식이 맞지 않는 줄은 행으로 읽지 않고, 그 안의 경로는 모두 입력에서 뺍니다. 변환본을 먼저 확정하므로 프로세스가 중간에 죽거나 Ctrl+C 로 끊겨도 둘 다 잃지 않습니다. 변환본은 마지막 상태 확인 전에, 다른 드라이브로 복사한 백업 사본은 원본을 지우기 전에 디스크에 기록합니다(Windows `FlushFileBuffers`, Linux `fsync`, macOS `F_FULLFSYNC`). Linux·macOS 에서는 새 이름이 생긴 폴더, 새로 만든 백업 폴더가 들어간 상위 폴더, `moving.json` 의 폴더도 기록합니다. Windows 는 폴더를 따로 기록할 수 없어 NTFS 저널에 맡깁니다. 폴더 기록을 지원하지 않는 파일 시스템(`EINVAL`, `ENOTSUP` 등)은 건너뜁니다. 백업 쪽 이름을 기록하다 입출력 오류가 나면 원본과 백업 사본, `moving.json` 을 그대로 두고 그 파일을 실패로 남긴 뒤 실행을 멈춥니다. 확정한 변환본의 폴더를 기록하다 입출력 오류가 나면 파일은 그 자리에 두고(변환본은 원래 폴더, 원본은 백업 폴더에 기록) `WARNING: cannot write <폴더>'s names to the disk` 를 남기며, `Result:` 줄에 따로 세고 종료 코드 3 으로 끝냅니다. 이렇게 해도 정전이나 드라이브 분리 직후의 상태는 장치에 달려 있어, 쓰기 캐시를 비우라는 요청을 지키지 않는 장치(일부 USB 드라이브 등)에서는 보장하지 못합니다. 변환본을 기록하지 못하면 실패로 남기고 원본을 둡니다. 확정할 이름(`<이름>.mkv`)에는 덮어쓰지 않는 방법으로만 확정합니다: Windows 는 이름 바꾸기, Linux 는 `renameat2(RENAME_NOREPLACE)`, macOS 는 `renamex_np(RENAME_EXCL)`, 그것이 안 되면 하드 링크 뒤 임시 이름 지우기. 어느 것도 안 되는 파일 시스템에서는 확정하지 않고 실패로 남기며 원본을 둡니다(`cannot rename without risk of replacing ...`). 그래서 변환하는 동안 그 이름에 다른 파일이 생겼으면 그 파일과 원본을 모두 둔 채 실패로 남깁니다. 하드 링크 뒤 임시 이름을 지우지 못하면 확정한 이름은 두고 남은 임시 이름을 알립니다. 확정 직전에 다른 프로그램이 임시 출력을 바꾸는 경우는 알려진 제한입니다([#65](https://github.com/djtutol/av1batch/issues/65)).

실패하거나 검증을 통과하지 못하면 임시 파일만 지우고 원본은 그대로 둡니다.

### 원본을 읽다 난 오류

> 이 절에서 `--delete-original` 에 관한 설명(지울 원본의 CPU 디코드, 지우기 전의 엄격한 디코드 검사, 원본을 제자리에 남기는 처리)은 그 옵션을 다시 켤 때의 동작입니다. 이 버전에서는 꺼져 있어([#79](https://github.com/djtutol/av1batch/issues/79)), 원본을 읽다 오류가 난 파일의 원본도 다른 파일처럼 백업 폴더로 옮겨지고 `original=backup` 으로 표시됩니다.

ffmpeg 는 원본의 손상된 부분을 읽지 못해도 그 부분을 빼고 인코딩을 끝내며 0 을 돌려줄 수 있습니다. 기본 실행의 프레임 수 비교는 원본 헤더에 프레임 수가 있을 때만 하므로(MKV 는 보통 없음) 짧아진 출력이 검증을 통과할 수 있습니다(`--delete-original` 은 엄격한 디코드 검사가 센 프레임 수와도 비교합니다). 영상 트랙의 끝 시각 비교는 끝부분이 빠진 출력을 잡지만, 중간이 빠진 출력은 잡지 못합니다. 그래서 변환본을 만든 **마지막 성공 시도**의 인코딩에서 ffmpeg 가 원본을 읽거나 디코딩하다 남긴 오류 줄(`-loglevel error`)이 하나라도 있거나, 그 줄을 끝까지 확인하지 못했으면 이렇게 합니다.

- 오류 줄은 av1batch 가 인코딩하는 동안 ffmpeg 의 출력에서 셉니다. 같은 내용이 그 파일 로그(`.av1batch/logs/`)에 남지만, 판정에 로그 파일을 다시 열지 않으므로 다른 프로그램이 로그를 열고 있거나 지워도 판정은 같습니다.
- 변환이 중단됨: ffmpeg 의 출력을 읽다가 실패하면(파이프 읽기 오류) 그 인코딩 시도를 멈추고 ffmpeg 오류와 같은 실패로 칩니다. ffmpeg 를 끝내고, 그 시도의 임시 출력은 확정하지 않으며(다음 시도가 덮어쓰거나 실패로 끝나면 지움), 원본은 건드리지 않습니다. 화면과 로그에 `reading ffmpeg's messages failed` 를 남깁니다. 다음 시도(GPU 디코드 다음의 CPU 디코드, 자동 선택 NVENC 다음의 SVT)가 있으면 이어 가고, 모두 실패하면 `fail`(종료 코드 3)로 남긴 뒤 다음 파일로 넘어갑니다. 실패하는 것은 그 시도입니다. 다음 시도가 성공하면 그 파일은 다른 파일과 같이 처리됩니다: 성공한 시도의 변환본으로 원래의 삭제·백업을 하고, 다른 문제가 없으면 종료 코드는 0 입니다.
- 쓰기 오류로 멈춤: 인코딩하는 동안 로그 파일이나 화면에 쓰다 오류(`OSError`, 디스크가 가득 찬 경우 등)가 나면, ffmpeg 를 끝내고 끝날 때까지 기다린 뒤 실행이 그 파일에서 트레이스백과 종료 코드 1 로 멈춥니다(한 번 난 쓰기 오류의 경우). 그 파일의 다음 시도(CPU 디코드, SVT)는 하지 않고 뒤의 파일은 처리하지 않으며, 원본은 건드리지 않습니다. 폴더 변환이 남긴 임시 출력(`.av1tmp.mkv`)은 다음 폴더 변환이 시작할 때 지웁니다. `--try` 는 예약한 결과 이름(0바이트 `<이름>.av1.mkv`), 임시 출력(`.av1tmp.mkv`), 로그를 시험 폴더(기본 `av1batch-trial`, `--trial-dir` 로 지정)에 남기고, 다음 `--try` 는 그 폴더의 다음 빈 이름(예: `<이름>.av1 (2).mkv`)을 만듭니다.
- 확인하지 못함(`unchecked`)은 이와 다릅니다. 변환본은 생겼는데 원본을 읽다 난 오류가 있었는지 알 수 없을 때로, 오류가 없다고 보지 않고 아래처럼 원본을 남깁니다. 두 경우가 있습니다.
  - 인코딩이나 아래 엄격 검사의 오류 줄 기록이 끝까지 없을 때: 안내는 `note: errors reading the source could not be checked (ffmpeg's messages were not all read; log: ...)` 입니다. 지금 코드에서는 출력을 끝까지 읽지 못한 인코딩이 위처럼 실패로 끝나므로, 이 경우는 기록이 빠졌을 때를 위한 안전장치입니다.
  - `--delete-original` 의 엄격 검사(아래)가 오류 줄 없이 0 이 아닌 종료 코드로 끝났을 때: 안내는 `note: errors reading the source could not be checked (the strict check ended with exit code N and no error line; log: ....check.log)` 입니다.
- 세지 않는 줄: 인코더·출력 쪽 줄, SVT-AV1 의 설정 출력(`Svt[info]`), 진행 줄, 그리고 GPU 가 10-bit H.264 를 디코드하지 못해 ffmpeg 가 CPU 디코드로 넘어갈 때 남기는 정확히 이 문구의 줄들입니다: `[h264 @ …] Hardware is lacking required capabilities`, `[h264 @ …] Failed setup for format cuda: hwaccel initialisation returned error.`, 같은 문구의 `cuarray` 줄(RTX 4060, ffmpeg n9.1 에서 확인). 같은 로그에 다른 오류 줄이 함께 있으면 그 줄은 셉니다.
- 다시 시도한 파일은 변환본을 만든 마지막 시도의 줄만 셉니다. 실패한 앞 시도(GPU 디코드 시도, NVENC 시도)에만 오류가 있었으면 이 경우가 아닙니다.
- `--delete-original` 로 이번 실행이 지우거나 교체할 원본은 NVENC 로 인코딩할 때도 GPU 대신 CPU 로 디코드합니다. GPU 디코더는 CPU 디코더가 오류 줄을 남기는 손상 중 일부(슬라이스 일부가 손상된 MKV, 마지막 영상 패킷이 잘린 TS 등)를 오류 줄 없이 지나가기 때문입니다(RTX 4060, 드라이버 621.14, ffmpeg n9.1 에서 확인). 원래 GPU 로 디코드하던 파일(NVENC 이고 `--no-hwdec` 가 없고 GPU 가 디코드하는 코덱)을 이렇게 CPU 로 바꿀 때만 화면과 `.av1batch/av1batch.log` 에 `CPU decode (--delete-original): the GPU decoder passes over some damage` 를 남깁니다. `--encoder svt`, `--no-hwdec`, MPEG-4 Part 2 처럼 원래 CPU 로 디코드하던 파일에는 이 줄이 없습니다. 기본 백업, `--delete-vr-original` 없이 백업으로 가는 VR 원본, `--try` 는 원본을 지우지 않으므로 전처럼 GPU 로 디코드합니다.
  - 정상 파일에서 바뀌는 것: 독립 검증(위 GPU, ffmpeg n9.1)의 해상도가 고정된 합성 H.264·HEVC 대조군에서 출력이 있는 77쌍 모두 변환본의 영상·오디오 스트림 해시가 GPU 디코드 때와 같았습니다. MKV 파일 전체의 바이트는 컨테이너 UID 등으로 77쌍 모두 달랐습니다. 중간에 해상도가 바뀌는 H.264 TS 와 MPEG-2 입력은 영상 스트림 자체가 달라졌습니다(화질이 나빠진 증거는 없었습니다).
  - 인코딩 시간의 변화는 구현자의 측정에서 8-bit H.264·HEVC(720p~4K)가 -3~+3%, 4K HEVC 10-bit 가 +76% 였고, 독립 검증의 측정에서 720p H.264 가 +3.5%, 4K HEVC 10-bit 가 +83% 였습니다(위 GPU, 32 스레드 CPU). 측정한 파일의 범위이지 상한이 아니며, CPU 가 느리면 더 늘 수 있습니다.
- `--delete-original` 로 지우거나 교체할 원본은, 인코딩에서 원본을 읽다 난 오류 줄이 없으면 원본을 지우기 전에 영상 스트림을 CPU 로 한 번 더 끝까지 디코드합니다(#37). 이번에는 `-err_detect explode` 를 주어, 보통의 디코드가 오류 줄 없이 지나가는 손상(합성 HEVC 에서 많음) 일부도 오류 줄로 남게 합니다. 화면과 로그에 `strict check (--delete-original): decoding the video once more on the CPU (-err_detect explode)` 를, 끝나면 `strict check: <초> s, exit code <N>, <M> error lines` 를 남기고, ffmpeg 의 메시지는 `.av1batch/logs/<파일>.check.log` 에 남깁니다. 폴더 경로가 길어 이 이름이 255바이트(파일 이름의 상한)를 넘으면 앞부분을 자르고 `.check.log` 앞에 `~<8자리 해시>` 를 붙입니다. 인코딩 로그(`<파일>.log`)의 이름은 전과 같습니다.
  - 이 검사가 오류 줄을 하나라도 남기면 인코딩의 오류 줄과 같이 처리합니다(아래: 변환본은 남기고 원본은 제자리, 종료 코드 4). 오류 줄 없이 0 이 아닌 종료 코드로 끝나거나 ffmpeg 의 메시지를 끝까지 읽지 못하면 확인하지 못함(`could not be checked`, 위의 두 안내 중 하나)으로 처리합니다. ffmpeg 는 이 손상에서 오류 줄을 남기고도 종료 코드 0 으로 끝나므로(합성 HEVC 에서 확인) 종료 코드만으로 판정하지 않습니다. 무시하는 줄은 위의 세지 않는 줄과, 출력 없이 디코드하는 이 검사가 디코더가 프레임을 뺀 뒤 남기는 `[null @ …] Application provided invalid, non monotonically increasing dts to muxer in stream …` 타임스탬프 줄입니다. 다른 `[null @ …]` 줄은 오류 줄로 셉니다.
  - 인코딩 명령은 바꾸지 않습니다. `-err_detect explode` 를 인코딩에 직접 넣으면 ffmpeg 가 오류를 낸 프레임을 출력에서 빼서(합성 표본에서 120장 중 HEVC 1~6장, H.264 최대 15장), 프레임 수가 있는 MP4 원본 8개가 변환하고 원본을 남기는 처리(종료 코드 4) 대신 검증 실패(`fail`, 종료 코드 3)로 끝났습니다. 그 가운데 H.264 4개는 이 검사 전에도 인코딩의 오류 줄로 변환하고 원본을 남기던 파일입니다. 그래서 따로 디코드합니다.
  - 원본을 지우지 않는 실행(기본 백업, VR 원본 백업, `--try`)과, 인코딩에서 이미 오류 줄이 나온 파일, 검증 실패나 용량 비율로 원본을 남기는 파일에는 이 검사를 하지 않습니다.
  - 정상 파일에서: 합성 정상 파일 12개(H.264 8·10-bit, HEVC 8·10-bit, MPEG-2, MPEG-4 Part 2, 열린 GOP, 4:4:4, 가변 프레임레이트, 자막과 첨부가 든 MKV, H.264·HEVC TS)에서 이 검사가 잡은 파일은 0개였고, 종료 코드, `state.tsv` 의 상태, 변환본의 영상 스트림 해시, 원본 삭제 여부가 이 검사가 없을 때와 같았습니다(NVENC 자동 선택, 4:4:4 는 SVT 로 대체). 실제 영상 파일에서는 끝까지 디코드한 깨끗한 파일 29개(H.264 20, HEVC 8-bit 5, AV1 2, WMV2 2)와 AV1 화면 녹화 8개의 일부 구간에서 `-err_detect explode` 디코드가 오류를 낸 것이 0건이었습니다(av1batch 가 아닌 같은 옵션의 디코드 명령으로 잰 것). **HEVC 10-bit 원본과 HEVC·H.264 로 녹화한 원본은 실제 파일로 확인하지 못했습니다.**
  - 정상 파일이 잘못 잡히면: 변환은 되고, 원본은 지워지지 않고 제자리에 남습니다. 화면과 로그에 `original: kept at <원본> (not deleted despite --delete-original: errors reading the source)` 와 `note: errors reading the source: ffmpeg reported N lines (first: ...; log: ...<파일>.check.log)` 가 나오고, `state.tsv` 에 `source_errors=N original=source output=<변환본>` 이 남으며, 실패한 파일이 없으면 종료 코드는 4 입니다. 다음 실행부터 시작 부분의 목록에도 나옵니다. 변환본을 재생해 확인한 뒤 원본을 직접 지우면 됩니다.
  - 추가 시간: 원본의 영상을 한 번 더 디코드하는 만큼입니다. 이 검사는 CPU 를 덜 쓰도록 디코드 스레드를 4개로 둡니다(`-threads 4`). 합성 1080p 10초 파일(H.264 8-bit, HEVC 8·10-bit)마다 인코딩과 이 검사를 번갈아 3번씩 잰 중앙값으로, 이 검사는 CPU 디코드를 하는 NVENC 인코딩 시간의 45~73%, SVT(preset 6) 인코딩 시간의 4.5~11% 만큼 걸렸습니다(Ryzen 9 5900XT, 디코드 4 스레드로 하나씩 실행). `done:` 줄의 시간과 처리 속도, `state.tsv` 의 시간 열은 전과 같이 인코딩만의 것이고, 이 검사의 시간은 위의 `strict check:` 줄과 `state.tsv` 메모의 `check_secs=<초>` 에 따로 남습니다. 측정한 파일의 범위이지 상한이 아니며, 4K HEVC 10-bit 처럼 디코드가 무거운 원본이나 느린 CPU 에서는 더 늘 수 있습니다.
- 변환은 그대로 합니다. 가벼운 오류가 있는 방송 녹화본처럼 전부터 변환되던 파일이 실패로 바뀌지 않게 하기 위해서입니다.
- `--delete-original` 이어도 원본을 지우거나 변환본으로 교체하지 않고 제자리에 둡니다. 변환본은 `<이름>.mkv` 이고, 원본도 `.mkv` 라 이름이 겹치면 `--try` 와 같은 규칙으로 `<이름>.av1.mkv`(있으면 `<이름>.av1 (2).mkv` …)에 둡니다. `originals.tsv` 에는 `source` 로 남습니다.
- 예외: VR 원본은 `--delete-vr-original` 이 없으면 `--delete-original` 이어도 원래 백업 폴더로 가므로, 이 경우에도 백업으로 옮기고 `original=backup` 으로 남깁니다.
- 기본 백업과 `--archive-dir` 는 전과 같이 원본을 옮깁니다. 나중에 백업을 지우기 전에 알 수 있도록 아래처럼 표시합니다.
- 제자리에 둔 원본과 그 변환본은 `--collect-vr` 가 옮기지 않고(`collect: <파일> left in place: ...`), `--delete-dups` 가 중복으로 지우지 않습니다(`dup: kept <파일> ...`). 이번 실행과 이전 실행에서 남긴 것 모두 그렇습니다. 같은 내용의 다른 사본은 지금 규칙대로 다룹니다.
- 로그: 그 파일의 `done:` 줄 뒤에 `note: errors reading the source: ffmpeg reported N lines (first: ...; log: ...)` 를 남깁니다. 확인하지 못했으면 `note: errors reading the source could not be checked (...)` 입니다. `--delete-original` 이면 `original: kept at <원본> (not deleted despite --delete-original: errors reading the source)`(확인하지 못했으면 `... could not be checked)`)도 남깁니다.
- `state.tsv`: 상태는 `done` 이고, 메모에 `out_md5=…`(엄격 검사를 했으면 그 뒤에 `check_secs=<초>`) 뒤로 `source_errors=<줄 수, 확인하지 못했으면 unchecked> original=<source|backup> output=<변환본 경로>` 가 붙습니다.
- 결과: `Result:` 줄 괄호에 `N converted from a source with errors reading it, original(s) kept`, 확인하지 못한 파일은 `N converted without a check for errors reading the source, original(s) kept` 가 붙고, 이번 실행에 실패한 파일이 없으면 종료 코드 4 로 끝납니다([종료 코드](#종료-코드와-마지막-줄)). `--try` 도 같은 판정으로 `note:` 를 남기고 4 로 끝납니다.
- 다시 실행하면 그 파일은 `done` 이라 다시 변환하지 않고 원본도 그대로 둡니다. 실행할 때마다(`--dry-run` 포함) 시작 부분에 그런 파일의 목록을 다시 보여 주고, `Result:` 줄 괄호에 `N converted in earlier runs from a source with errors reading it, listed at the start` 를 붙입니다. 이전 실행의 이 경우는 종료 코드에 넣지 않습니다.
- 그 목록은 알릴 때 파일이 기록된 경로에 있는지 확인합니다. 변환본이 없으면 `(not found at this recorded path)`, 제자리에 둔 원본이 없으면 `original not found at its recorded path <경로>` 라고 적습니다. 옮겨진 파일을 찾아 짐작하지는 않습니다.
- 이 목록은 그 파일의 `state.tsv` 기록이 남아 있는 한 실행마다 나옵니다. 변환본을 재생해 확인하고 원본을 직접 지운 뒤에도 계속 나오고, 그때는 원본을 찾지 못했다고 적습니다. 목록에서 빼는 옵션은 없습니다.

잡지 못하는 경우(합성 영상으로 확인한 범위):

- 그대로 복사하는 스트림(오디오, 자막, 첨부)의 손상. 인코딩 중에 디코딩하지 않으므로 로그에 남지 않습니다. 오디오만 손상된 40초 MP4 는 `done` 이었습니다. 앞·중간·끝 디코딩 검증이 손상 위치를 지나면 걸리지만 그 밖은 놓칩니다.
- 인코딩의 CPU 디코드와 지우기 전의 `-err_detect explode` 디코드가 모두 오류 줄을 남기지 않는 손상. 합성 720p 4초 영상 72개(H.264 8·10-bit, HEVC 8·10-bit 마다: 앞·뒤 15개 패킷과 마지막 패킷의 뒤 2/3 를 0 으로, 중간 패킷의 뒤 2/3 를 난수로, 중간 패킷의 16바이트를 난수로 × MKV·MP4·TS, 패킷 하나 전체를 0 으로 × MKV·MP4, MKV 끝 150,000바이트 자르기)를 `--delete-original` 로 변환하니, 원본이 지워지거나 교체된 것이 이 검사 전에는 33개, 뒤에는 15개였습니다. 더 잡은 18개는 HEVC 8·10-bit 의 0 채우기(앞·뒤·마지막 × 3 컨테이너)입니다. 남은 15개는 HEVC 중간 난수 6개(8·10-bit × 3 컨테이너), HEVC 중간 16바이트 변경 6개(8·10-bit × 3 컨테이너), 10-bit H.264 중간 16바이트 변경 3개입니다. 이런 원본은 `--delete-original` 이면 지워지거나 교체됩니다. 이 수치는 이 합성 조합의 것이고 실제 파일에서 원본을 잃을 확률이 아닙니다. 모든 손상 유형을 시험하지는 않았습니다.
- 원본을 지우지 않는 경로(기본 백업, VR 원본 백업, `--try`)는 NVENC 로 인코딩할 때 지원하는 코덱을 GPU 로 디코드하므로, 위의 GPU 디코더가 지나가는 손상은 표시하지 않습니다. 원본은 백업에 남거나(`--try` 는 그대로) 지워지지 않습니다.
- 반대로, 녹화 중간부터 시작해 첫 키프레임 전 프레임을 디코딩하지 못하는 TS 녹화본(`non-existing PPS`, `no frame!`)은 이 경우로 잡힙니다. 그 프레임이 실제로 출력에서 빠지므로 원본을 남깁니다.

### 공간 변화 읽기

실행이 끝나면 `Space this run` 에 이번 실행에서 변환한 파일만 세어 세 가지를 따로 보여 줍니다. 이전 실행의 기록은 섞지 않습니다.

| 줄 | 뜻 | 성격 |
|---|---|---|
| `video size: A -> B (C smaller)` | 원본과 변환본 크기의 차이. 원본을 어디에 두든 같음 | 파일 크기로 계산 |
| `originals:` | 원본이 어디로 갔는지: 지움(`deleted`), 백업 폴더에 보관(`kept in`), 원본을 읽다 오류가 나서 제자리에 둠(`left in place`), `--archive-dir` 로 옮김(`moved on to`) | 끝날 때 확인 |
| `drive of ...: expected ..., observed ...` | 관련 드라이브(변환 폴더, 백업, 아카이브)마다 한 줄. 같은 드라이브는 한 번만 셈 | `expected` 는 파일 크기로 계산한 예상, `observed` 는 시작과 끝의 여유 공간 측정값 |

예를 들어 원본 10 GB 가 4 GB 로 줄어도, 원본을 같은 드라이브의 `<폴더>_orig` 에 보관하면 영상은 6 GB 줄었지만 드라이브 여유 공간은 4 GB 줄어듭니다(`expected -4.00 GB`). 원본을 지우면 `+6.00 GB`, 백업이 다른 드라이브면 변환 폴더 드라이브 `+6.00 GB`, 백업 드라이브 `-10.00 GB` 입니다.

- `observed` 는 그 드라이브에 다른 프로그램이 쓰거나 지운 것, 이전 실행의 백업을 아카이브로 옮긴 것까지 포함합니다. 그래서 `expected` 와 다를 수 있습니다.
- 아카이브 이동이 끝난 뒤에 측정합니다. WSL 에 마운트되지 않은 드라이브처럼 여기서 볼 수 없는 드라이브는 `not available` 로 표시하고 추정하지 않습니다.
- 진행 중 `done:` 줄의 `video size -X GB so far` 도 영상 크기 감소량입니다.

### VR 원본 보존

VR 로 판별한 파일은 `--delete-original` 이어도 원본을 `<root>_orig` 로 옮깁니다. 원본까지 지우려면 `--delete-vr-original` 을 붙입니다(이 버전에서는 두 옵션 모두 꺼져 있어 모든 원본을 옮깁니다). 판별 기준은 다음 둘 중 하나입니다.

- 이름: 변환 폴더 아래 경로의 파일이나 폴더 이름에 `VR` 이 따로 떨어져 있습니다. 앞에 영문자·숫자가 없고 뒤에 영문자가 없어야 합니다(예: `[VR] 제목.mp4`, `제목_VR_.mp4`, `VR\제목.mp4`, `제목 VR180.mp4`). 영문자만 보므로 한글이 붙은 `한글VR영상.mp4`, `VR한글.mp4`, `한글VR.mp4` 도 VR 입니다(띄어 쓰지 않은 한국어 이름의 원본을 남기는 쪽). 또는 품번입니다. 영문자 두 개 이상 + `VR` + 영문자 0~2개 뒤에 `-숫자` 나, 하이픈 없이 숫자 두 자리 이상이 이어지는 이름(`ABCVR-123`, `ABCVR123`, `xyzvr00123`, `13xyvr00123`, `ABCVRA-123`), 그리고 `VR` + 영문자 1~4개 뒤에 같은 것이 이어지는 이름(`VRXY-123`, `VRXY00123`)입니다. 대소문자는 가리지 않습니다. `DVR\clip.mp4`, `driver.mp4`, `survival.mp4`, `DVR-123.mp4`, `DVR2023.mp4`, `2VR.mp4` 는 이름으로는 VR 이 아닙니다. VR 로 잘못 보면 원본이 남아 공간이 덜 줄 뿐이지만, VR 을 놓치면 `--delete-original` 에서 원본이 지워지므로 품번처럼 보이는 이름은 VR 로 봅니다(예: `MyDVR-123` 도 VR).
- 해상도: 2:1 비율에 가로 3840 이상이거나, 2160 이상 정사각형입니다.

로그의 `VR by name (<이름>)` 또는 `VR by resolution (<가로>x<세로>)` 줄이 어느 기준으로 판별했는지 보여 줍니다. [파일별 처리 순서](#파일별-처리-순서)의 VR 묶음은 이름 기준만 씁니다.

### 원본을 다른 드라이브로 옮기기 (`--archive-dir`)

Windows·WSL 전용입니다. `--archive-dir 'E:\Videos_orig'` 를 주면, `<root>_orig` 에 백업된 원본을 다음 파일을 인코딩하는 동안 백그라운드로 그 Windows 폴더(같은 상대 경로)로 옮깁니다.

- 실행 시작 시 남아 있던 백업도 옮기고, 마지막 파일의 백업은 종료 전에 옮깁니다.
- 복사는 Windows PowerShell 이 하므로, 그 드라이브가 WSL 에 마운트돼 있지 않아도 됩니다(USB 드라이브 등).
- `<이름>.av1part` 로 복사 → 크기·수정 시각 확인 → 이름을 바꾼 뒤에야 백업 쪽을 지웁니다.
- 대상에 같은 이름이 있으면 크기·수정 시각이 같을 때만 백업 쪽을 지우고, 다르면 둘 다 그대로 둡니다.
- 대상 여유 공간이 파일 크기 + 20 GB 보다 작거나 드라이브가 없으면 옮기지 않고 백업 폴더에 둡니다.
- macOS·Linux 에서는 `--backup-dir` 로 외장 디스크를 직접 지정하세요.

### 중복 파일 (`--find-dups`, `--delete-dups`)

내용이 같은 동영상을 찾아 `<root>/.av1batch/duplicates.tsv` 에 리포트합니다(종류, MD5, 크기, 남길 파일, 중복 파일, 결과).

- `same`: 크기와 MD5 가 같은 파일
- `converted`: 이미 변환된 파일과 원본이 같은 파일
  - 같은 원본을 두 번 변환한 경우는 MKV 헤더만 달라서 출력끼리는 비교할 수 없습니다.
  - 그래서 원본(`<root>_orig` 또는 `--archive-dir`)의 MD5 로 확인합니다.
- `unconfirmed`: 이름·크기는 같지만 내용이 다르거나 원본을 찾지 못한 경우. 손상된 사본일 수 있어 지우지 않습니다.
- 남길 파일은 변환된 쪽 → 최상위 `VR` 폴더 쪽 → 경로가 얕은 쪽 순으로 고릅니다.
- 폴더 변환이 입력에서 빼는 영상(지금의 백업 폴더와 변환 폴더 안의 보관 폴더 아래, `originals.tsv` 가 원본의 백업 위치나 보관 위치로 적은 파일, 실제 위치가 그 둘인 정션·링크 경로. [원본 되돌리기](#원본-되돌리기)의 "백업 폴더가 변환 폴더 안에 있을 때")은 검색하지 않으므로 `same`·`converted` 에서 지울 사본으로 고르지 않습니다. 두 번 변환한 파일을 원본으로 비교할 때(`converted`) `state.tsv` 로 찾은 출력이 그 자리에 있으면 그 출력은 비교하지 않습니다. 기록이 가리키지 않는 옛 백업 폴더나 보관 폴더의 원본은 검색되므로, 같은 내용의 다른 파일이 있으면 `same` 으로 지워질 수 있습니다. `converted` 를 확인할 때 원본의 MD5 는 전처럼 백업 폴더에서 읽습니다. 이번 실행이 보호 때문에 입력에서 뺀 영상(위의 영상과, 폴더를 가릴 수 없어 뺀 영상)이 하나라도 있으면 `--delete-dups` 는 그 실행에서 아무것도 지우지 않습니다. 뺀 영상이 묶음에서 빠지면 남길 사본이 바뀌어, 그 영상이 없을 때 남았을 파일(다른 변환본 등)이 다른 묶음의 사본으로 지워질 수 있기 때문입니다. 시작할 때 `delete-dups: skipped this run (N file(s) left out for safety; run again after they are resolved)` 한 줄과 Result 줄의 `delete-dups skipped: …` 로 알리고, 검색 보고(`duplicates.tsv`)는 쓰되 사본을 `kept (delete-dups skipped: …)` 로 적습니다. `--dry-run` 은 같은 줄을, `--find-dups` 는 `delete-dups: a run with --delete-dups would delete no copy (…)` 를 보여 줍니다. 빠진 영상을 정리한 뒤 다시 실행하세요.

실행 방식은 다음과 같습니다.

- `--find-dups` 는 리포트만 쓰고 끝냅니다. 영상은 바꾸지 않고 폴더의 잠금도 계속 잡지 않으므로 변환 중에도 실행할 수 있습니다.
  - 예외는 검색을 시작할 때 한 번 확인합니다. 리포트에 지운 사본(결과 `deleted`)이 있으면 다른 실행이 도는지 보려고 잠금을 잠깐 잡았다 놓습니다. 같은 폴더에서 다른 실행이 도는 중이거나, 리포트를 읽지 못하거나 잠금을 확인하지 못하면(잠금 파일을 열거나 잠그거나 놓다가 난 오류), 리포트를 덮어쓰지 않고 종료 코드 1 로 멈춥니다. 다른 실행이 도는 경우와 확인하지 못한 경우는 안내 문장이 다릅니다. 그 실행이 끝난 뒤 다시 찾으세요.
  - 잠금을 잡은 그 순간에 시작한 변환은 "Another av1batch run is already working" 으로 끝날 수 있습니다. 다시 실행하면 됩니다. `--try` 는 잠금을 잡지 않으므로 이 확인에 걸리지 않습니다.
  - 확인은 시작할 때만 합니다. 검색이 시작된 뒤에 사본을 지우기 시작한 `--delete-dups` 실행의 리포트는 검색이 끝날 때 덮일 수 있습니다. 지운 기록은 아래처럼 `state.tsv` 와 `av1batch.log` 에 남습니다.
- `--delete-dups` 는 실행 시작 시 중복 사본을 지우고 `av1batch.log` 와 `state.tsv`(`dup_deleted`)에 남긴 뒤 변환을 이어 갑니다. 두 파일은 덧붙이기만 하므로 나중 검색이 `duplicates.tsv` 를 새로 써도 기록이 남습니다. `state.tsv` 의 `dup_deleted` 행은 지운 사본의 경로·크기와 메모 `same as <남긴 파일>` 을, `av1batch.log` 는 `dup: deleted <사본> (same as <남긴 파일>)` 과 남긴 사본의 `dup: kept ...`(이유 포함)를 적습니다. 지운 사본의 원본 백업(`--archive-dir` 등)은 그대로 둡니다.
- 해시는 `hash_cache.json` 에 저장해 다음 실행에서 다시 계산하지 않습니다.

### 이어하기와 중지

- 다시 실행하면 `state.tsv` 에 결과가 있는 파일을 건너뛰고 이어서 처리합니다.
- 인코딩 중 끊긴 파일은 처음부터 다시 인코딩하고, 남은 임시 파일은 시작할 때 지웁니다. 위나 아래 폴더에서 도는 다른 실행의 임시 파일과, 다른 프로그램이 열고 있어 지우지 못한 임시 파일은 남기고 계속합니다.
- 실패한 파일은 `--retry-failed` 로 다시 시도합니다.
- 같은 폴더에 대한 실행은 하나만 허용합니다. 두 번째 실행은 바로 종료됩니다. 잠금은 폴더 번호(볼륨 번호와 파일 ID)로 잡으므로 같은 폴더를 드라이브 경로(`C:\...`)와 공유(`\\localhost\C$\...`)로 다르게 적어도 막힙니다. 폴더 번호를 읽을 수 없으면(번호를 주지 않는 파일 시스템 등) 다른 표기의 실행을 가릴 수 없으므로 영상과 `state.tsv`·`originals.tsv` 는 바꾸지 않고 종료 코드 1 로 멈춥니다(`.av1batch\logs` 폴더는 이미 만들어졌을 수 있음). 잠금 파일은 실행한 사용자의 임시 폴더(`TEMP`)에 있으므로, 임시 폴더가 같은 실행끼리만 막습니다. 다른 사용자 계정이나 다른 PC 에서 공유로 같은 폴더를 동시에 실행하는 것은 막지 못합니다. `--dry-run` 과 `--find-dups` 는 예외로, 변환 중에도 실행할 수 있습니다(지운 사본이 적힌 리포트가 있을 때의 확인은 [중복 파일](#중복-파일---find-dups---delete-dups)).
- 실행 중인지는 Linux/WSL/macOS 에서 `pgrep -af 'av1batch.py'`, Windows 에서 `Get-Process python` 으로 확인합니다.
  - 강제로 끝낼 때는 PID 로 종료하세요. `pkill -f` 는 그 명령을 실행한 셸까지 매칭할 수 있습니다.

### 종료 코드와 마지막 줄

폴더 변환은 끝에 이번 실행의 결과를 한 줄로 남깁니다(화면과 `av1batch.log` 의 마지막 줄).

```
Result: 12 converted, 3 skipped, 1 failed; exit code 3 (see the FAIL lines above)
```

`--limit`·`STOP`·여유 공간 부족으로 멈춰 남은 파일이 있으면 `, N not started` 가, 이전 실행에서 실패해 이번에 다시 시도하지 않은 파일이 있으면 `(N failed in earlier runs, not retried: add --retry-failed)` 가, 원본을 읽다 오류가 난 파일을 변환했으면 `(N converted from a source with errors reading it, original(s) kept)` 가, 그 확인을 끝내지 못한 파일을 변환했으면 `(N converted without a check for errors reading the source, original(s) kept)` 가, 이전 실행에서 그렇게 변환한 파일이 있으면 `(N converted in earlier runs from a source with errors reading it, listed at the start)` 가, 1,000,000 바이트 이하라서 빠진 영상 파일이 있으면 `(N files of 1,000,000 bytes or less left out)` 이, 변환한 파일의 폴더를 디스크에 기록하지 못했으면 `(N converted whose folder could not be written to the disk)` 가 붙습니다. 여럿이면 한 괄호 안에 `;` 로 이어 적습니다.

| 종료 코드 | 뜻 |
|---|---|
| 0 | 끝까지 실행했고 이번 실행에서 실패한 파일도, 원본을 읽다 오류가 났거나 그 확인을 끝내지 못한 파일도 없음. 건너뛴 파일, 멈춰서 남은 파일, 다시 시도하지 않은 이전 실패가 있어도 0 |
| 1 | 시작하지 못함: 쓸 수 있는 인코더 없음, 같은 폴더의 다른 실행, `--archive-dir` 조건, 있는데 읽지 못한 `originals.tsv` 등. `--check-encoder` 는 쓸 수 있는 인코더가 없을 때 1 |
| 2 | 옵션이나 인자가 잘못됨. 이 버전에서 꺼진 `--delete-original`·`--delete-vr-original` 을 붙였을 때도 2(아무것도 읽거나 바꾸지 않음) |
| 3 | 끝까지 실행했지만 이번 실행에서 실패한 파일(`state.tsv` 의 `fail`)이 하나 이상 있음, 또는 변환한 파일의 폴더를 디스크에 기록하다 입출력 오류가 남(`WARNING: cannot write ... to the disk`, 파일은 제자리). `--try` 는 그 파일을 변환하지 못했을 때 3 |
| 4 | 끝까지 실행했고 실패한 파일은 없지만, 이번 실행에서 원본을 읽다 오류가 났거나 그 확인을 끝내지 못한 파일을 변환함(원본은 남김, [원본을 읽다 난 오류](#원본을-읽다-난-오류)). 실패한 파일도 있으면 3. `--try` 는 출력을 만들었지만 같은 판정이었을 때 4 |
| 130 | Ctrl+C 로 중단 |

`--detach` 는 백그라운드 실행이 잠금을 잡고 변환을 시작하면 0 으로 돌아옵니다. 변환 전에 끝난 실행은 그 실행의 종료 코드를, 시작을 5분 안에 확인하지 못하면 1 을 냅니다. 변환의 결과는 로그의 `Result:` 줄에 있습니다.

## 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--encoder` | `auto` | `auto`: 시험 인코딩으로 NVENC, 안 되면 SVT. `nvenc`: av1_nvenc 를 시험 없이 사용. `svt`: libsvtav1 (CPU, 비트당 화질은 조금 낫지만 약 4배 느림) |
| `--try 파일` | - | 그 파일 하나만 옆의 `av1batch-trial` 폴더에 새 파일로 변환(`--trial-dir 폴더` 로 다른 곳. `--trial-dir` 는 `--try` 에만 쓰며, 폴더 변환에 주면 종료 코드 2). 원본과 다른 파일은 그대로, 상태 폴더도 만들지 않음. `--dry-run` 과 함께 주면 아무것도 쓰지 않고 만들 파일 이름만 보여 줌 |
| `--check-encoder` | 꺼짐 | 두 인코더를 시험 인코딩해 결과, 자동 선택, 고칠 방법을 보여 주고 종료 (폴더 불필요) |
| `--cq` | 38 | av1_nvenc 품질 (0~63, 낮을수록 고화질·대용량) |
| `--nv-preset-4k` / `--nv-preset` | p1 / p2 | 긴 변 2560 이상 / 그 미만 (p1 이 가장 빠름) |
| `--crf` / `--preset` | 30 / 6 | libsvtav1 품질 / 속도 (preset 이 클수록 빠름) |
| `--skip-codec` | `hevc` | 이 코덱 원본은 건드리지 않음. `none` 이면 모두 변환 |
| `--max-ratio` | 0.85 | 출력이 원본의 이 비율보다 크면 원본 유지 |
| `--backup-dir` | `<root>_orig` | 원본(삭제하지 않는 경우) 백업 위치 |
| `--delete-original` | 이 버전에서 사용 불가 | 이 버전에서는 꺼져 있음. 붙이면 아무것도 읽거나 바꾸지 않고 안내와 함께 종료 코드 2 로 끝남. 원본은 백업 폴더에서 직접 확인하고 지움([원본을 지우기 전에](#원본을-지우기-전에), [#79](https://github.com/djtutol/av1batch/issues/79)) |
| `--delete-vr-original` | 이 버전에서 사용 불가 | `--delete-original` 과 같이 꺼져 있음 |
| `--archive-dir` | 없음 | 백업된 원본을 옮길 Windows 폴더 (Windows·WSL) |
| `--min-free-gb` | 30 | 여유 공간이 이보다 작아지면 멈춤 |
| `--limit` | 0 | N개 변환 후 멈춤 (건너뛴 파일은 세지 않음) |
| `--retry-failed` | 꺼짐 | 실패 기록된 파일 다시 시도 |
| `--no-hwdec` | 꺼짐 | NVENC 사용 시에도 CPU 디코딩 |
| `--no-estimate` | 꺼짐 | 샘플 압축률 예측 생략 |
| `--dry-run` | 꺼짐 | 대상 목록만 출력. 파일·상태 폴더를 만들거나 바꾸지 않음 |
| `--find-dups` | 꺼짐 | 중복 리포트만 작성 |
| `--delete-dups` | 꺼짐 | 실행 시작 시 중복 사본 삭제 후 변환 |
| `--collect-vr` | 꺼짐 | 여러 폴더에 흩어진 같은 이름의 VR 묶음을 처리 후 한 폴더로 옮김. 보호 때문에 입력에서 뺀 영상이 있으면 그 실행에서는 건너뜀(`collect: skipped this run …`) |
| `--detach` | 꺼짐 | 변환을 터미널·세션과 떨어진 백그라운드로 띄우고 PID, 로그, 출력 파일(`<폴더>/.av1batch/run.out`) 위치를 보여 준 뒤 바로 돌아옴. macOS 는 끝날 때까지 잠자기 방지. `--dry-run`·`--find-dups`·`--try`·`--check-encoder` 와는 함께 쓰지 않음 |

| 환경 변수 | 설명 |
|---|---|
| `AV1BATCH_FFDIR` | ffmpeg·ffprobe 가 있는 폴더. 없으면 PATH 에서 찾음 |
| `AV1BATCH_SCRIPT` | 선택. skill 이 쓸 `av1batch.py` 를 따로 정할 때 그 전체 경로. 없으면 `SKILL.md` 옆의 `scripts/av1batch.py` 를 씀 |
| `PYTHONUTF8=1` | Windows 에서 파일명 출력이 깨질 때 |

NVENC 공통 설정:

- `-tune hq -rc vbr -cq <cq> -b:v 0 -multipass disabled -rc-lookahead 32 -spatial-aq 1 -temporal-aq 1`
- 키프레임은 약 5초 간격입니다.
- 오디오·자막은 그대로 복사합니다. 단 mov_text 자막은 srt 로 변환합니다.

## 실측 예 (RTX 40 시리즈 GPU, cq 38)

| 항목 | 결과 |
|---|---|
| 4K60 preset p5 / p2 / p1 | 속도 1.67x / 2.44x / 2.74x, VMAF 94.08 / 93.98 / 93.78, 비트레이트 거의 같음 |
| 4K·VR H.264 용량 | 원본의 35~52% (비트레이트가 낮은 4K 원본은 약 68%) |
| HEVC 원본 | 1080p·8K 는 오히려 커지고(118~228%), 4096x2048 은 약 77% → 기본으로 건너뜀 |
| HEVC 출력 (같은 VMAF) | AV1 대비 크기 1.15~2.1배, 속도 1.04~1.33배 → AV1 사용 |
| 디스크 IO | VR 4096x2048 60fps 를 3배속으로 인코딩하는 데 읽기 10.5 MB/s·쓰기 3.7 MB/s 필요. WSL(9P) 경유 Windows 드라이브 읽기가 약 250 MB/s 라 병목이 아님. ext4 와 Windows 드라이브에서 속도 동일, 다른 드라이브로 복사를 동시에 해도 속도 유지 (NVENC 사용률 94%가 한계) |

## 알려진 제한

드물게 생기는 상황이고, 고칠 때까지 아래처럼 피할 수 있습니다.

- 영상이 이름이 공백으로 끝나는 폴더에 있거나, 변환 폴더 안의 정션 때문에 같은 파일이 두 경로로 보이면 실행이 `FileNotFoundError` 로 중간에 끝날 수 있습니다. 원본은 지워지지 않습니다. 폴더 이름 끝에 공백을 두지 말고, 변환 폴더 안에 그 안의 다른 폴더를 가리키는 정션을 두지 마세요. ([#58](https://github.com/djtutol/av1batch/issues/58))
- (`--delete-original` 을 다시 켤 때의 항목. 이 버전에서는 꺼져 있음) 원본 기록(`originals.tsv`)에 공유 폴더 경로로 적힌 백업 폴더가 실행 중에 잠깐 없다고 나오면(공유 자체는 응답하는 경우), `--delete-original` 실행에서 원본을 잃을 수 있습니다. 실행 중에는 공유 폴더 연결을 끊거나 공유 폴더를 옮기지 말고, 백업 폴더를 공유 경로로 둔 변환 폴더에는 `--delete-original` 을 쓰지 마세요. ([#59](https://github.com/djtutol/av1batch/issues/59))
- 실행 중에 변환 폴더의 파일 이름을 바꾸면, Windows 의 8.3 짧은 이름(`LONGVI~1.MP4`)이 다른 파일로 넘어가 `--delete-dups` 가 보존해야 할 파일을 지울 수 있습니다. 실행 중에는 변환 폴더의 파일 이름을 바꾸지 마세요. ([#61](https://github.com/djtutol/av1batch/issues/61))
- 원본 기록이 공유 경로로 적혀 있고 그 폴더를 읽지 못하는 경우, `--find-dups`·`--dry-run --delete-dups` 가 보여 주는 삭제 대상과 실제 `--delete-dups` 가 지우는 파일이 다를 수 있습니다. 경로를 드라이브 경로나 공유 경로 한 가지로만 쓰세요. ([#62](https://github.com/djtutol/av1batch/issues/62))
- exFAT 드라이브(외장 디스크에 흔함)에서는 `--delete-dups` 가 파일마다 실패하고, 둘 다 남습니다. 백업 폴더가 exFAT 인 다른 드라이브면, 원본을 옮기다 끊긴 뒤 다음 실행이 계속 멈출 수 있습니다. 원본은 잃지 않습니다. exFAT 에서는 기본 실행을 쓰고, 백업 폴더는 NTFS 드라이브에 두세요. ([#72](https://github.com/djtutol/av1batch/issues/72))
- 하위 폴더(`D:\Media\Trip`)를 먼저 기본 실행으로 변환한 뒤 상위 폴더(`D:\Media`)를 실행하면, `D:\Media\Trip_orig` 에 보관한 원본도 입력이 되어 다시 변환됩니다. 상위 폴더를 변환하기 전에 하위 폴더의 `_orig` 폴더를 변환 폴더 밖으로 옮기세요. ([#74](https://github.com/djtutol/av1batch/issues/74))
- 실행 중에 다른 프로그램이 변환 중인 파일(원본이나 임시 출력 `<이름>.av1tmp.mkv`)을 바꾸면, 손상된 결과가 완료로 기록되거나(MKV 원본은 그 결과로 바뀜) 바뀐 다른 파일이 지워질 수 있습니다. 실행 중에는 변환 폴더의 영상을 다른 프로그램으로 덮어쓰거나 바꾸지 마세요. ([#65](https://github.com/djtutol/av1batch/issues/65))

## 문제 해결

| 증상 | 원인과 해결 |
|---|---|
| 어떤 인코더를 쓸 수 있는지 모름 | `python av1batch.py --check-encoder` 로 확인. 두 인코더의 시험 결과, 자동 선택, 고칠 방법을 보여 줌 |
| `... is too old: av1batch needs ffmpeg 6.1 or newer` | 쓰는 ffmpeg 가 6.1 미만이라 모든 변환이 쓰는 `-enc_time_base:v demux` 를 받지 않음(전에는 인코더 확인은 통과하고 파일마다 `Invalid time base: demux` 로 실패). Windows 는 `winget install -e --id Gyan.FFmpeg`, Linux·WSL 은 BtbN 빌드를 받고 PATH 에 없으면 `AV1BATCH_FFDIR` 지정. HDR 원본은 7.1 이상 |
| `No usable AV1 encoder` | NVENC·SVT 모두 시험 인코딩 실패. 출력의 이유를 보고 `Fix:` 를 따름: libsvtav1 이 든 ffmpeg(Gyan full, BtbN)를 설치하고 PATH 에 없으면 `AV1BATCH_FFDIR` 지정 |
| `... has no av1_nvenc encoder` | `--encoder nvenc` 로 정했는데 쓰는 ffmpeg 에 NVENC AV1 이 없음. BtbN·Gyan 빌드로 바꾸고 `AV1BATCH_FFDIR` 지정, 또는 `--encoder` 를 빼서 자동 선택 |
| 로그에 `Provided device doesn't support required NVENC features` 뒤 `retrying with libsvtav1` | NVENC 가 받지 않는 픽셀 형식(4:2:2·4:4:4)의 원본. 자동 선택이고 ffmpeg 에 `libsvtav1` 이 있으면 그 파일만 SVT 로 다시 인코딩하고, 출력은 4:2:0 이 됨(`note: source pixel format ...`). `libsvtav1` 이 없으면 FAIL 줄 아래 할 일을 알려 줌. `--encoder nvenc` 로 정했으면 대체 없이 `fail` 로 남으므로 `--retry-failed --encoder svt` 로 다시 시도 |
| `Driver does not support the required nvenc API version` / `No capable devices found` | NVIDIA 드라이버가 오래됐거나 GPU 가 AV1 인코딩 미지원(RTX 30 이하). 자동 선택이면 SVT 로 넘어가고 로그의 `encoder choice:` 에 이유가 남음. NVENC 를 쓰려면 드라이버 업데이트 |
| 변환했는데 여유 공간이 줄었음 | 기본 설정은 원본을 같은 드라이브의 `<폴더>_orig` 에 보관하므로 변환본 크기만큼 더 씀. 변환본을 확인한 뒤 `_orig` 를 다른 드라이브로 옮기거나 지우면 확보됨([공간 변화 읽기](#공간-변화-읽기)) |
| `--archive-dir needs Windows PowerShell` | macOS·Linux 에서 `--archive-dir` 사용. `--backup-dir` 로 대신 지정 |
| `Another av1batch run is already working on ...` | 같은 폴더에 대한 실행이 이미 있음(경로를 다르게 적은 실행 포함). 끝나기를 기다리거나 그 실행을 멈춤 |
| `Cannot tell whether another av1batch run is working on ...` | 폴더 번호를 읽을 수 없어 다른 실행을 가릴 수 없음. 영상과 `state.tsv`·`originals.tsv` 는 바꾸지 않았음. 폴더를 읽을 수 있게 하거나, 번호를 주는 파일 시스템(NTFS, ext4 등)의 폴더에서 실행 |
| 로그에 `no new frame for 10 min, ffmpeg killed` | ffmpeg 가 10분 동안 새 프레임을 내지 못해(원본 읽기 멈춤, GPU 드라이버 멈춤 등) 강제 종료함. GPU 디코드였으면 CPU 디코드로 한 번 더 시도하고, 자동 선택으로 NVENC 를 쓰는 실행이고 ffmpeg 에 `libsvtav1` 이 있으면 그다음 SVT 로 한 번 더 시도함. 그래도 안 되면 `fail` 로 기록하고 다음 파일로 넘어감. `--retry-failed` 로 다시 시도 |
| 변환이 갑자기 아주 느려짐 | 다른 프로그램이 GPU(연산·VRAM)를 크게 쓰는 중. `nvidia-smi` 로 확인 |
| Windows 에서 파일명이 `?` 로 보이거나 출력 오류 | `$env:PYTHONUTF8 = 1` 설정 후 실행 |
| 테스트 클립이 길이·프레임 수 검증에서 실패 | `-ss` + `-c copy` 로 잘라낸 클립은 앞부분 프리롤 프레임 때문에 오탐. 처음부터 자르거나 `testsrc2` 등으로 만든 클립 사용 |
| Windows 에서 `ffmpeg.exe` 가 실행되지 않음 | 스마트 앱 컨트롤이 서명 없는 실행 파일을 막는 경우. WSL 에서 Linux 빌드 사용 |
