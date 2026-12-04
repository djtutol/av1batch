# av1batch

폴더 안의 H.264 등 동영상을 AV1(MKV)로 한꺼번에 변환해 디스크 용량을 줄이는 Python 스크립트입니다. 변환본을 검증한 뒤에만 원본을 옮기거나 지웁니다.

- 큰 파일부터 처리하고, 중간에 멈춰도 다시 실행하면 이어서 처리합니다.
- 샘플을 먼저 인코딩해 보고, 용량이 충분히 줄지 않을 파일은 건너뜁니다.
- 변환본의 코덱, 길이, 트랙 수, 프레임 수를 확인하고 실제로 디코딩해 본 뒤에만 원본을 지웁니다.
- VR 영상 원본은 기본으로 보존합니다. 다른 드라이브로 옮겨 둘 수도 있습니다.
- 내용이 같은 중복 파일을 찾아 리포트하고, 원하면 하나만 남기고 지웁니다.
- Claude Code와 Codex CLI에서 쓸 수 있는 skill이 들어 있습니다([AI CLI에서 쓰기](#ai-cli에서-쓰기-claude-code--codex-cli)).

## 목차

1. [준비물](#준비물)
2. [환경별 설정](#환경별-설정): [Windows](#windows) · [WSL](#wsl-windows-의-linux) · [Linux](#linux) · [macOS](#macos)
3. [설치 확인](#설치-확인)
4. [처음 사용하기](#처음-사용하기)
5. [AI CLI에서 쓰기 (Claude Code / Codex CLI)](#ai-cli에서-쓰기-claude-code--codex-cli)
6. [동작 상세](#동작-상세)
7. [옵션](#옵션)
8. [실측 예](#실측-예-rtx-40-시리즈-gpu-cq-38)
9. [문제 해결](#문제-해결)

## 준비물

| 항목 | 필요한 것 | 비고 |
|---|---|---|
| Python | 3.8 이상 | 표준 라이브러리만 씀. 추가 설치 패키지 없음 |
| ffmpeg / ffprobe | `av1_nvenc` 또는 `libsvtav1` 인코더, `libdav1d` 디코더가 들어 있는 빌드 | 아래 환경별 설치 참고. 시스템 기본 ffmpeg 에는 `av1_nvenc` 가 없는 경우가 많음 |
| GPU (선택) | AV1 인코딩을 지원하는 NVIDIA GPU (RTX 40 시리즈 이상) + 최신 드라이버 | 없으면 `--encoder svt`(CPU, 약 4배 느림). RTX 30 이하, AMD, Intel GPU 는 AV1 하드웨어 인코딩 미지원 → `svt` |
| 여유 공간 | 변환 중인 파일 크기만큼 + `--min-free-gb`(기본 30 GB) | 부족하면 자동으로 멈춤 |
| PowerShell (선택) | `--archive-dir` 를 쓸 때만 | Windows·WSL 전용 |

ffmpeg 위치는 이렇게 정합니다.

1. 환경 변수 `AV1BATCH_FFDIR` 에 폴더를 주면, 그 폴더의 `ffmpeg`·`ffprobe` 를 씁니다.
2. 없으면 PATH 에 있는 것을 씁니다.
3. 고른 인코더가 그 ffmpeg 에 없으면 바로 종료합니다. 파일이 줄줄이 실패로 기록되지 않게 하기 위해서입니다.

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
   git clone <이 저장소 URL> $HOME\av1batch
   cd $HOME\av1batch
   ```
5. 실행합니다.
   ```powershell
   $env:PYTHONUTF8 = 1                                   # 한글·일본어 파일명이 깨지지 않게
   # $env:AV1BATCH_FFDIR = "C:\ffmpeg\bin"               # ffmpeg 가 PATH 에 없을 때만
   python av1batch.py D:\Videos --dry-run
   ```
6. 오래 걸리는 변환은 별도 창에서 돌립니다.
   ```powershell
   Start-Process python -ArgumentList 'av1batch.py','D:\Videos','--delete-original' `
     -RedirectStandardOutput run_all.out -RedirectStandardError run_all.err -WindowStyle Minimized
   ```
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
   git clone <이 저장소 URL> ~/av1batch && cd ~/av1batch
   ```
5. Windows 드라이브는 `/mnt/c`, `/mnt/d` 처럼 보입니다.
   ```bash
   python3 av1batch.py /mnt/d/Videos --dry-run
   # 오래 걸리는 변환: 터미널을 닫아도 계속 돌게 실행
   setsid nohup python3 av1batch.py /mnt/d/Videos --delete-original > run_all.out 2>&1 &
   ```
6. VR 원본을 다른 드라이브로 옮기려면 `--archive-dir 'E:\Videos_orig'` 를 붙입니다. USB 드라이브처럼 WSL 에 마운트되지 않은 드라이브도 됩니다([원본을 다른 드라이브로 옮기기](#원본을-다른-드라이브로-옮기기---archive-dir)).

### Linux

1. NVIDIA GPU 가 있으면 배포판의 최신 드라이버를 설치합니다. 예를 들어 Ubuntu 는 `sudo ubuntu-drivers install` 후 재부팅합니다. `nvidia-smi` 로 확인합니다.
2. ffmpeg 는 위 WSL 3번과 같은 방법으로 BtbN 정적 빌드를 받습니다.
   - 배포판 패키지(`apt install ffmpeg`)를 쓸 수도 있습니다. 다만 `av1_nvenc` 나 `libsvtav1` 이 빠져 있을 수 있으니, [설치 확인](#설치-확인)으로 먼저 확인하세요.
3. 실행은 WSL 5번과 같습니다. 경로만 Linux 경로로 줍니다(예: `/srv/videos`).

### macOS

macOS 에는 NVENC 가 없으므로 CPU 인코더 `--encoder svt` 를 씁니다.

1. [Homebrew](https://brew.sh) 를 설치한 뒤 Python 과 ffmpeg 를 설치합니다.
   ```bash
   brew install python ffmpeg              # Homebrew ffmpeg 에는 libsvtav1, libdav1d 포함
   ```
2. [설치 확인](#설치-확인) 후 실행합니다.
   ```bash
   git clone <이 저장소 URL> ~/av1batch && cd ~/av1batch
   python3 av1batch.py ~/Movies/Videos --encoder svt --dry-run
   # 오래 걸리는 변환: 잠자기 방지(caffeinate) + 터미널 분리
   nohup caffeinate -i python3 av1batch.py ~/Movies/Videos --encoder svt --delete-original > run_all.out 2>&1 &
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

Windows PowerShell 에서는 `grep` 대신 `findstr` 을 씁니다. 예: `ffmpeg -hide_banner -encoders | findstr av1`

## 처음 사용하기

순서대로 해 보는 것을 권합니다. 아래 예시의 `/mnt/d/Videos` 는 변환할 폴더입니다. Windows 는 `D:\Videos`, macOS 는 `~/Movies/Videos` 처럼 바꾸고, macOS 에서는 `--encoder svt` 를 붙이세요.

```bash
# 1. 무엇을 어떤 순서로 처리할지만 보기 (아무것도 바꾸지 않음)
python3 av1batch.py /mnt/d/Videos --dry-run

# 2. 한 개만 변환해 보기. 원본은 지우지 않고 /mnt/d/Videos_orig 로 옮김
python3 av1batch.py /mnt/d/Videos --limit 1

# 3. 결과(.mkv)를 재생해 보고 괜찮으면 전체 실행. 검증을 통과한 원본은 삭제 (VR 원본은 보존)
python3 av1batch.py /mnt/d/Videos --delete-original
```

- 진행 기록은 `<폴더>/.av1batch/` 에 남습니다.
  - `av1batch.log`: 처리 기록
  - `state.tsv`: 파일별 결과
  - `logs/`: 파일별 ffmpeg 로그
- 멈추려면 `<폴더>/.av1batch/STOP` 파일을 만듭니다(`touch` 또는 `New-Item`). 현재 파일까지 처리하고 멈춥니다.
- 다시 이어서 하려면 같은 명령을 다시 실행합니다.

## AI CLI에서 쓰기 (Claude Code / Codex CLI)

`skills/av1batch/SKILL.md` 는 Claude Code 와 Codex CLI 가 함께 쓰는 형식의 skill 입니다. 설치해 두면 "D:\Videos 를 AV1 으로 변환해 줘", "변환 얼마나 됐어?", "중복 파일 찾아 줘" 같은 요청을 받았을 때, AI 가 이 스크립트를 안전한 순서로 실행합니다.

- 항상 `--dry-run` 부터 실행합니다.
- 원본을 지우는 옵션(`--delete-original`, `--delete-vr-original`, `--delete-dups`)은 사용자가 확인한 뒤에만 붙입니다.
- 진행 상황은 `state.tsv` 와 로그를 읽어 요약합니다.

### 설치

저장소를 받은 폴더에서 skill 폴더를 링크합니다. 링크로 두면 `git pull` 만으로 skill 도 함께 갱신되고, AI 가 스크립트 위치를 자동으로 찾습니다.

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

링크 대신 폴더를 복사해도 됩니다. 이 경우 AI 가 스크립트를 찾을 수 있도록 `AV1BATCH_SCRIPT` 환경 변수에 `av1batch.py` 의 전체 경로를 넣어 두세요.

예: `export AV1BATCH_SCRIPT=~/av1batch/av1batch.py`, Windows 는 `setx AV1BATCH_SCRIPT "%USERPROFILE%\av1batch\av1batch.py"`

ffmpeg 를 PATH 가 아닌 곳에 두었다면 `AV1BATCH_FFDIR` 도 같은 방법으로 영구 설정합니다(`~/.bashrc` 또는 `setx`).

### 사용법

| | Claude Code | Codex CLI |
|---|---|---|
| 직접 부르기 | `/av1batch D:\Videos 변환해 줘` | `$av1batch D:\Videos 변환해 줘` 또는 `/skills` 에서 선택 |
| 자동 | "이 폴더 동영상 용량 줄여 줘"처럼 요청하면 설명에 맞을 때 자동으로 사용 | 같음 |

요청 예:

- `D:\Videos 를 AV1 으로 바꾸면 얼마나 줄어들지 먼저 보여 줘` → `--dry-run` 결과를 요약
- `한 개만 시험 변환해 줘` → `--limit 1`
- `전체 변환 시작하고 원본은 지워 줘` → 확인을 받은 뒤 `--delete-original` 로 터미널과 분리해 실행
- `변환 어디까지 됐어?` → 로그와 `state.tsv` 를 요약
- `지금 파일 끝나면 멈춰 줘` → `STOP` 파일 생성
- `중복 영상 찾아 줘` → `--find-dups` 리포트를 보여 주고, 지울지 물어봄

설치가 됐는지는 Claude Code 에서 `/skills`(또는 `/av1batch` 입력 시 자동완성), Codex CLI 에서 `/skills` 로 확인합니다. 설치하거나 링크한 뒤에는 CLI 를 다시 시작해야 목록에 나타날 수 있습니다.

### 진행 패널 (Claude Code)

`claude-plugin/av1-progress` 는 Claude Code 화면 옆에 변환 진행 상황을 띄우는 플러그인입니다. 현재 파일·진행률·속도·현재 파일 완료 예정 시각, 완료 개수와 확보한 용량, 전체 남은 시간을 5초마다 갱신합니다.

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

1. 큰 파일부터 처리합니다. 이미 AV1이거나 `--skip-codec` 코덱(기본 `hevc`)이면 건너뜁니다. VR 은 파일명이 같은 계열끼리 묶습니다(확인·정리하기 쉽게):
   - 파일명의 기본 이름(영문자+숫자 부분, 예: `ABC-123A`·`ABC-123_B` → `ABC-123`)이 같으면 폴더가 달라도(`part 1 of 2` / `part 2 of 2` 등) 한 묶음, 기본 이름이 없으면 폴더 단위
   - 일부가 이미 변환된 묶음을 먼저, 나머지 묶음은 가장 큰 파일 차례에 파일명 순으로 이어서 처리
   - 묶음의 마지막 파일까지 처리하면 여러 폴더에 흩어진 파일을 한 폴더로 옮깁니다.
     - 대상은 폴더명에 그 기본 이름이 들어간 폴더 중 파일이 가장 많은 곳입니다. 동률이면 첫 파일의 폴더입니다.
     - 대상에 같은 이름이 있으면 옮기지 않고 로그에 남깁니다.
     - 비게 된 폴더는 지웁니다.
2. 5분 이상 영상은 3곳에서 20초씩 샘플을 인코딩해 압축률을 예측합니다. `--max-ratio`+5% 를 넘으면 원본을 그대로 둡니다.
3. `<이름>.av1tmp.mkv` 로 인코딩합니다. GPU 디코딩이 실패하면 CPU 디코딩으로 다시 시도합니다.
4. 다음 항목으로 검증합니다. 하나라도 어긋나면 원본을 그대로 둡니다.
   - AV1 인지
   - 재생 길이(±0.5%)
   - 오디오·자막 트랙 수
   - 첨부파일(MKV 글꼴 등)·커버 이미지 수. 커버는 MKV 규칙에 따라 첨부파일로 옮기고, BMP 등은 PNG 로 바꿉니다.
   - 10-bit 이상 원본이면 출력도 10-bit 인지, HDR·BT.2020 색 태그가 유지됐는지
   - 프레임 수(±1%)
   - 앞·중간·끝 디코딩
   - 용량 비율(`--max-ratio`, 기본 0.85)
5. 통과하면 `<이름>.mkv` 로 확정하고(수정 시각 보존) 원본을 옮기거나 지웁니다. 변환본을 먼저 확정하므로 중간에 죽어도 둘 다 잃지 않습니다.

실패하거나 검증을 통과하지 못하면 임시 파일만 지우고 원본은 그대로 둡니다.

### VR 원본 보존

VR 로 판별한 파일은 `--delete-original` 이어도 원본을 `<root>_orig` 로 옮깁니다. 판별 기준은 경로에 `vr` 이 들어 있거나, 2:1 비율에 가로 3840 이상이거나, 2160 이상 정사각형인 경우입니다. 원본까지 지우려면 `--delete-vr-original` 을 붙입니다.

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

실행 방식은 다음과 같습니다.

- `--find-dups` 는 리포트만 쓰고 끝냅니다. 읽기만 하므로 변환 중에도 실행할 수 있습니다.
- `--delete-dups` 는 실행 시작 시 중복 사본을 지우고 `av1batch.log` 와 `state.tsv`(`dup_deleted`)에 남긴 뒤 변환을 이어 갑니다. 지운 사본의 원본 백업(`--archive-dir` 등)은 그대로 둡니다.
- 해시는 `hash_cache.json` 에 저장해 다음 실행에서 다시 계산하지 않습니다.

### 이어하기와 중지

- 다시 실행하면 `state.tsv` 에 결과가 있는 파일을 건너뛰고 이어서 처리합니다.
- 인코딩 중 끊긴 파일은 처음부터 다시 인코딩하고, 남은 임시 파일은 시작할 때 지웁니다.
- 실패한 파일은 `--retry-failed` 로 다시 시도합니다.
- 같은 폴더에 대한 실행은 하나만 허용합니다. 두 번째 실행은 바로 종료됩니다. `--dry-run` 과 `--find-dups` 는 예외로, 변환 중에도 실행할 수 있습니다.
- 실행 중인지는 Linux/WSL/macOS 에서 `pgrep -af 'av1batch.py'`, Windows 에서 `Get-Process python` 으로 확인합니다.
  - 강제로 끝낼 때는 PID 로 종료하세요. `pkill -f` 는 그 명령을 실행한 셸까지 매칭할 수 있습니다.

## 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--encoder` | `nvenc` | `svt` 는 libsvtav1 (CPU, 비트당 화질은 조금 낫지만 약 4배 느림) |
| `--cq` | 38 | av1_nvenc 품질 (0~63, 낮을수록 고화질·대용량) |
| `--nv-preset-4k` / `--nv-preset` | p1 / p2 | 긴 변 2560 이상 / 그 미만 (p1 이 가장 빠름) |
| `--crf` / `--preset` | 30 / 6 | libsvtav1 품질 / 속도 (preset 이 클수록 빠름) |
| `--skip-codec` | `hevc` | 이 코덱 원본은 건드리지 않음. `none` 이면 모두 변환 |
| `--max-ratio` | 0.85 | 출력이 원본의 이 비율보다 크면 원본 유지 |
| `--backup-dir` | `<root>_orig` | 원본(삭제하지 않는 경우) 백업 위치 |
| `--delete-original` | 꺼짐 | 검증 통과 시 원본 삭제 (VR 제외) |
| `--delete-vr-original` | 꺼짐 | VR 원본도 삭제 |
| `--archive-dir` | 없음 | 백업된 원본을 옮길 Windows 폴더 (Windows·WSL) |
| `--min-free-gb` | 30 | 여유 공간이 이보다 작아지면 멈춤 |
| `--limit` | 0 | N개 변환 후 멈춤 (건너뛴 파일은 세지 않음) |
| `--retry-failed` | 꺼짐 | 실패 기록된 파일 다시 시도 |
| `--no-hwdec` | 꺼짐 | NVENC 사용 시에도 CPU 디코딩 |
| `--no-estimate` | 꺼짐 | 샘플 압축률 예측 생략 |
| `--dry-run` | 꺼짐 | 대상 목록만 출력 |
| `--find-dups` | 꺼짐 | 중복 리포트만 작성 |
| `--delete-dups` | 꺼짐 | 실행 시작 시 중복 사본 삭제 후 변환 |

| 환경 변수 | 설명 |
|---|---|
| `AV1BATCH_FFDIR` | ffmpeg·ffprobe 가 있는 폴더. 없으면 PATH 에서 찾음 |
| `AV1BATCH_SCRIPT` | skill 을 링크가 아닌 복사로 설치했을 때 `av1batch.py` 의 전체 경로 |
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

## 문제 해결

| 증상 | 원인과 해결 |
|---|---|
| `... has no av1_nvenc encoder` | 쓰는 ffmpeg 에 NVENC AV1 이 없음. BtbN·Gyan 빌드로 바꾸고 `AV1BATCH_FFDIR` 지정, 또는 `--encoder svt` |
| `Driver does not support the required nvenc API version` / `No capable devices found` | NVIDIA 드라이버가 오래됐거나 GPU 가 AV1 인코딩 미지원(RTX 30 이하). 드라이버 업데이트 또는 `--encoder svt` |
| `--archive-dir needs Windows PowerShell` | macOS·Linux 에서 `--archive-dir` 사용. `--backup-dir` 로 대신 지정 |
| `Another av1batch run is already working on ...` | 같은 폴더에 대한 실행이 이미 있음. 끝나기를 기다리거나 그 실행을 멈춤 |
| 로그에 `no new frame for 10 min, ffmpeg killed` | ffmpeg 가 10분 동안 새 프레임을 내지 못해(원본 읽기 멈춤, GPU 드라이버 멈춤 등) 강제 종료함. GPU 디코드였으면 CPU 디코드로 한 번 더 시도하고, 그래도 안 되면 `fail` 로 기록하고 다음 파일로 넘어감. `--retry-failed` 로 다시 시도 |
| 변환이 갑자기 아주 느려짐 | 다른 프로그램이 GPU(연산·VRAM)를 크게 쓰는 중. `nvidia-smi` 로 확인 |
| Windows 에서 파일명이 `?` 로 보이거나 출력 오류 | `$env:PYTHONUTF8 = 1` 설정 후 실행 |
| 테스트 클립이 길이·프레임 수 검증에서 실패 | `-ss` + `-c copy` 로 잘라낸 클립은 앞부분 프리롤 프레임 때문에 오탐. 처음부터 자르거나 `testsrc2` 등으로 만든 클립 사용 |
| Windows 에서 `ffmpeg.exe` 가 실행되지 않음 | 스마트 앱 컨트롤이 서명 없는 실행 파일을 막는 경우. WSL 에서 Linux 빌드 사용 |
