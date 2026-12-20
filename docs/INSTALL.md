# 설치

[README](../README.md)

Claude Code 에 설치: `claude plugin marketplace add djtutol/av1batch` 후 `claude plugin install av1batch@av1batch`. Codex CLI 와 첫 시험 변환은 [빠른 시작](#빠른-시작-ai-에게-한-파일-시험-변환-맡기기)을 보세요.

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
   설치한 뒤 Claude Code·Codex CLI 를 새로 시작합니다. 플러그인에 스크립트와 설치 점검 스크립트가 함께 들어 있습니다. 플러그인 대신 skill 만 설치하는 방법(`npx skills add`)과 갱신은 [설치](#플러그인skill-설치와-갱신)에 있습니다.
2. 이렇게 부탁합니다. 경로만 바꿔 그대로 붙여 넣으세요.
   ```text
   D:\Videos\여름 휴가.mp4 파일 하나만 AV1 으로 시험 변환해 줘. 원본과 같은 폴더의 다른 파일은 건드리지 말고, 필요한 프로그램이 없으면 설치하기 전에 먼저 물어봐 줘.
   ```
   AI 는 Python·ffmpeg·ffprobe 를 확인하고(없으면 설치할지 묻기), `--try` 로 그 파일만 변환한 뒤 결과 경로와 크기를 알려 줍니다.
3. 결과를 확인합니다. 변환본은 `D:\Videos\av1batch-trial\여름 휴가.av1.mkv` 에 새로 생기고, 원본은 그 자리에 그대로 있습니다. 재생해 비교한 뒤 `av1batch-trial` 폴더는 지워도 됩니다. 다시 시험하면 `여름 휴가.av1 (2).mkv` 처럼 새 이름으로 만들어 덮어쓰지 않습니다.

그다음 요청 예: `D:\Videos 전체를 변환하면 무엇을 처리할지 먼저 보여 줘` → `변환 시작해 줘, 원본은 지우지 말고` → `변환 어디까지 됐어?`

## 플러그인·skill 설치와 갱신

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
   - `--dry-run`과 `--find-dups`는 시험 인코딩 없이 ffmpeg의 인코더 목록에서 고릅니다. ffmpeg 6.1 이상에서 필요한 기능은 합성한 64×64 그림 한 장으로 검사합니다. `--dry-run`은 정보 손실을 미리 알리려고 영상 파일도 읽습니다. 파일이 많거나 해상도가 높으면 시간이 걸릴 수 있습니다.
   - `--encoder nvenc`·`--encoder svt` 로 정하면 시험 없이 그대로 씁니다. 그 인코더가 ffmpeg 에 없을 때만 바로 종료합니다. 파일이 줄줄이 실패로 기록되지 않게 하기 위해서입니다.
   - 자동 선택이 NVENC 를 고르고 ffmpeg 에 `libsvtav1` 도 있으면, NVENC 인코딩이 ffmpeg 오류로 끝난 파일을 같은 실행 안에서 SVT 로 한 번 더 인코딩합니다(폴더 변환과 `--try` 모두). 로그에 `retrying with libsvtav1 (CPU)` 가 남고, `encoder choice:` 줄 끝에 `a file NVENC cannot encode is tried again with libsvtav1 (CPU)` 가 붙습니다. 출력 검증에서 실패한 파일은 다시 인코딩하지 않습니다. SVT 도 실패하면 전처럼 `fail` 로 기록합니다.
     - 흔한 경우는 4:2:2·4:4:4 원본(캠코더, 화면 녹화, 편집용 중간 파일)입니다. RTX 4060 의 AV1 NVENC 는 둘 다 받지 않았습니다.
     - 이 SVT 재시도는 ffmpeg `-xerror` 를 씁니다. ffmpeg 가 원본 디코딩 오류로 비정상 종료하면 `fail` 로 남기고 원본을 둡니다. 복사하는 스트림(오디오·자막)과 컨테이너의 손상을 모두 검사하지는 않습니다. 직접 준 `--encoder svt` 와 NVENC 인코딩은 이렇게 멈추지 않고, 대신 [원본을 읽다 난 오류](HOW-IT-WORKS.md#원본을-읽다-난-오류)를 따릅니다.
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
6. VR 원본을 다른 드라이브로 옮기려면 `--archive-dir 'E:\Videos_orig'` 를 붙입니다. USB 드라이브처럼 WSL 에 마운트되지 않은 드라이브도 됩니다([원본을 다른 드라이브로 옮기기](ORIGINALS.md#원본을-다른-드라이브로-옮기기---archive-dir)).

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
- `--try` 는 정확히 그 파일 하나만 읽습니다. 폴더의 `--limit 1` 은 대기열(보통 큰 파일부터)을 차례로 처리하다가 변환에 성공한 파일이 1개가 되면 멈춥니다. 건너뛰거나 실패한 파일은 세지 않고, 변환된 파일의 원본은 `_orig` 로 옮깁니다. 그래서 고른 파일을 시험하는 용도가 아닙니다. 폴더 변환은 `av1batch-trial` 폴더 안을 건너뜁니다.
- Linux·WSL·macOS 는 `python3` 와 `/mnt/d/Videos` 같은 경로로 같게 씁니다. 설치는 [환경별 설정](#환경별-설정)을 보세요.
- 스크립트 본체는 `skills/av1batch/scripts/av1batch.py` 입니다. 저장소 폴더의 `av1batch.py` 는 그 스크립트를 같은 인자로 실행만 하므로, 이 문서들의 `python av1batch.py ...` 명령은 저장소 폴더에서 그대로 씁니다.
