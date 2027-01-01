# 사용법

[README](../README.md)

## 폴더 전체 변환 (Windows)

한 파일 시험이 괜찮았다면 폴더를 이 순서로 변환합니다. 예시의 `D:\Videos` 는 변환할 폴더입니다. 이 순서로는 어떤 원본도 지워지지 않습니다.

1. 인코더를 확인합니다. 실제 영상 없이 1초 안쪽의 시험 인코딩만 합니다.
   ```powershell
   python av1batch.py --check-encoder
   ```
   `auto picks: nvenc` 또는 `auto picks: svt` 가 나오면 됩니다. 둘 다 실패하면 출력의 `Fix:` 를 따르세요([문제 해결](TROUBLESHOOTING.md)).
2. 무엇을 처리할지 봅니다. 파일을 바꾸거나 옮기지 않고, `D:\Videos\.av1batch` 상태 폴더도 만들지 않습니다.
   ```powershell
   python av1batch.py D:\Videos --dry-run
   ```
   각 파일의 앞부분도 읽으므로 파일이 많으면 시간이 걸립니다. `skip: Dolby Vision`이나 `skip: HDR10+`은 기본으로 건너뜁니다. `skip: ffmpeg does not know the codec of audio track ...`는 [변환할 수 없는 오디오](TROUBLESHOOTING.md)가 있어 건너뛴다는 뜻입니다. `Keep the original`은 [변환하면 바뀌거나 사라질 수 있는 정보](LIMITS.md#시작하기-전에)를 알려 줍니다.
3. 한 개만 제자리에서 변환해 봅니다. 대기열 순서대로 처리하다가 변환에 성공한 파일이 1개가 되면 멈춥니다. 건너뛰거나 실패한 파일은 세지 않으므로, 변환되는 파일이 목록의 첫 파일이 아닐 수 있습니다. 변환된 파일의 원본은 지우지 않고 `D:\Videos_orig` 아래 같은 경로로 옮깁니다. 특정 파일 하나만 시험하려면 `--try <파일>` 을 쓰세요.
   ```powershell
   python av1batch.py D:\Videos --limit 1
   ```
   끝에 나오는 `output:` 이 변환본, `original:` 이 옮겨 둔 원본입니다. 예를 들어 `D:\Videos\sub\clip.mp4` 는 변환본 `D:\Videos\sub\clip.mkv`, 원본 `D:\Videos_orig\sub\clip.mp4` 가 됩니다. 마지막의 `Space this run` 은 [공간 변화 읽기](#공간-변화-읽기)를 보세요. 원본을 같은 드라이브에 보관하는 동안에는 여유 공간이 오히려 변환본 크기만큼 줄어듭니다.
4. 변환본을 재생해 봅니다. 마음에 들지 않으면 원본을 되돌립니다. [원본 되돌리기](ORIGINALS.md#원본-되돌리기)를 참고하세요.
5. 괜찮으면 전체를 백그라운드로 돌립니다. 이때도 원본은 `D:\Videos_orig` 로 옮겨질 뿐 지워지지 않습니다.
   ```powershell
   python av1batch.py D:\Videos --detach
   ```
   `--detach` 는 변환을 터미널과 떨어진 백그라운드 프로세스로 띄우고, 그 실행이 폴더의 잠금을 잡고 로그를 열 때까지 기다린 뒤(그 전의 인코더 시험에 1~2분 걸릴 수 있음) PID 와 로그(`<폴더>\.av1batch\av1batch.log`)·출력 파일(`<폴더>\.av1batch\run.out`) 위치를 보여 주고 0 으로 돌아옵니다. 이 0 은 변환이 시작됐다는 뜻이지 변환이 성공했다는 뜻이 아닙니다. 최종 결과는 로그에서 그 PID 의 `=== run start (pid <PID>)` 줄 아래 마지막 `Result:` 줄로 확인합니다. 터미널을 닫아도 계속 돌고, 경로에 공백이 있으면 `'D:\My Videos'` 처럼 따옴표로 한 번만 감싸면 됩니다. 같은 폴더의 다른 실행이 있거나 인코더가 없어 변환 전에 끝나면 그 출력과 종료 코드를 대신 보여 주고(같은 `run.out` 에 쓰는 다른 실행의 줄은 빼고 보여 줍니다. 백그라운드 실행은 `run.out` 의 줄마다 맨 앞에 머리 줄 `=== ... --detach <토큰>:` 의 토큰을 `[<토큰>] ` 으로 붙이고, 줄이 끝날 때 한 줄을 통째로 씁니다), 5분 안에 시작을 확인하지 못하면 `Could not confirm that the background run started` 와 함께 1 로 끝납니다.
   원본을 지워 공간을 확보하려면, 변환본을 확인한 뒤에 `D:\Videos_orig` 의 원본을 직접 지우세요([원본을 지우기 전에](ORIGINALS.md#원본을-지우기-전에)). 이 버전에서는 `--delete-original` 이 꺼져 있습니다.
   NVENC 로 인코딩하고 `--no-hwdec` 가 없으면 `--try` 와 기본 실행은 RGB 원본을 제외하고 GPU 가 디코드하는 코덱을 GPU 로 디코드합니다. GPU 디코더는 CPU 디코더가 오류 줄을 남기는 손상 일부를 오류 없이 지나가므로, 백업을 지우기 전에 더 확인하려면 `--try <파일> --no-hwdec` 로 CPU 디코드 검사를 같이 보세요.

## 처음 사용하기

순서대로 해 보는 것을 권합니다. 아래 예시의 `/mnt/d/Videos` 는 변환할 폴더입니다. Windows 는 `D:\Videos`, macOS 는 `~/Movies/Videos` 처럼 바꾸고, macOS 에서는 `--encoder svt` 를 붙이세요.

```bash
# 0. 고른 파일 하나만 시험 변환. 원본과 다른 파일은 그대로, 결과는 옆의 av1batch-trial 폴더에
python3 av1batch.py --try "/mnt/d/Videos/여름 휴가.mp4"

# 1. 무엇을 어떤 순서로 처리할지만 보기
python3 av1batch.py /mnt/d/Videos --dry-run

# 2. 대기열 순서대로 하다가 변환에 성공한 파일이 1개가 되면 멈춤(첫 파일이 아닐 수 있음). 원본은 지우지 않고 /mnt/d/Videos_orig 로 옮김
python3 av1batch.py /mnt/d/Videos --limit 1

# 3. 결과(.mkv)를 재생해 보고 괜찮으면 전체 실행. 원본은 계속 /mnt/d/Videos_orig 로 옮김
python3 av1batch.py /mnt/d/Videos

# 4. (선택) 공간을 확보하려면: 변환본을 확인한 뒤 /mnt/d/Videos_orig 의 원본을 직접 지움
```

- 4번은 [원본을 지우기 전에](ORIGINALS.md#원본을-지우기-전에)의 순서를 마친 뒤에 하세요. 이 버전에서는 `--delete-original` 이 꺼져 있습니다.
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

### 사용법

| | Claude Code | Codex CLI |
|---|---|---|
| 직접 부르기 | 플러그인: `/av1batch:av1batch D:\Videos 변환해 줘`, 링크: `/av1batch ...` | `/skills` 에서 `av1batch:av1batch` 선택, 또는 `$av1batch` 를 입력해 목록에서 고름 |
| 자동 | "이 폴더 동영상 용량 줄여 줘"처럼 요청하면 설명에 맞을 때 자동으로 사용 | 같음 |

요청 예:

- `D:\Videos 를 AV1 으로 바꾸면 무엇을 처리할지 먼저 보여 줘` → `--dry-run` 결과를 요약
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

## 이어하기와 중지

- 다시 실행하면 `state.tsv` 에 결과가 있는 파일을 건너뛰고 이어서 처리합니다.
- 인코딩 중 끊긴 파일은 처음부터 다시 인코딩하고, 남은 임시 파일은 시작할 때 지웁니다. 위나 아래 폴더에서 도는 다른 실행의 임시 파일과, 다른 프로그램이 열고 있어 지우지 못한 임시 파일은 남기고 계속합니다.
- 실패한 파일은 `--retry-failed` 로 다시 시도합니다.
- 같은 폴더에 대한 실행은 하나만 허용합니다. 두 번째 실행은 바로 종료됩니다. 잠금은 폴더 번호(볼륨 번호와 파일 ID)로 잡으므로 같은 폴더를 드라이브 경로(`C:\...`)와 공유(`\\localhost\C$\...`)로 다르게 적어도 막힙니다. 폴더 번호를 읽을 수 없으면(번호를 주지 않는 파일 시스템 등) 다른 표기의 실행을 가릴 수 없으므로 영상과 `state.tsv`·`originals.tsv` 는 바꾸지 않고 종료 코드 1 로 멈춥니다(`.av1batch\logs` 폴더는 이미 만들어졌을 수 있음). 잠금 파일은 실행한 사용자의 임시 폴더(`TEMP`)에 있으므로, 임시 폴더가 같은 실행끼리만 막습니다. 다른 사용자 계정이나 다른 PC 에서 공유로 같은 폴더를 동시에 실행하는 것은 막지 못합니다. `--dry-run` 과 `--find-dups` 는 예외로, 변환 중에도 실행할 수 있습니다(지운 사본이 적힌 리포트가 있을 때의 확인은 [중복 파일](HOW-IT-WORKS.md#중복-파일---find-dups---delete-dups)).
- 실행 중인지는 Linux/WSL/macOS 에서 `pgrep -af 'av1batch.py'`, Windows 에서 `Get-Process python` 으로 확인합니다.
  - 강제로 끝낼 때는 PID 로 종료하세요. `pkill -f` 는 그 명령을 실행한 셸까지 매칭할 수 있습니다.

## 공간 변화 읽기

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

## 종료 코드와 마지막 줄

폴더 변환은 끝에 이번 실행의 결과를 한 줄로 남깁니다(화면과 `av1batch.log` 의 마지막 줄).

```
Result: 12 converted, 3 skipped, 1 failed; exit code 3 (see the FAIL lines above)
```

`--limit`·`STOP`·여유 공간 부족으로 멈춰 남은 파일이 있으면 `, N not started` 가, 여유 공간 때문이면 `(stopped for want of free space)` 도, 변환하지 않는 확장자의 동영상이 있으면 `(2 .vob and 1 .mxf not converted: types left out)` 처럼 확장자별 개수가, 이전 실행에서 영상을 읽지 못해 이번에 다시 시도하지 않은 파일이 있으면 `(N with no readable video in earlier runs, not retried: add --retry-failed)` 가, 결과 일부를 `state.tsv` 에 적지 못했으면 `(some results only in state.unsaved.tsv, not in state.tsv)` 가, 이전 실행에서 실패해 이번에 다시 시도하지 않은 파일이 있으면 `(N failed in earlier runs, not retried: add --retry-failed)` 가, 원본을 읽다 오류가 난 파일을 변환했으면 `(N converted from a source with errors reading it, original(s) kept)` 가, 그 확인을 끝내지 못한 파일을 변환했으면 `(N converted without a check for errors reading the source, original(s) kept)` 가, 이전 실행에서 그렇게 변환한 파일이 있으면 `(N converted in earlier runs from a source with errors reading it, listed at the start)` 가, 1,000,000 바이트 이하라서 빠진 영상 파일이 있으면 `(N files of 1,000,000 bytes or less left out)` 이, 변환한 파일의 폴더를 디스크에 기록하지 못했으면 `(N converted whose folder could not be written to the disk)` 가 붙습니다. 여럿이면 한 괄호 안에 `;` 로 이어 적습니다.

| 종료 코드 | 뜻 |
|---|---|
| 0 | 끝까지 실행했고 이번 실행에서 실패한 파일도, 원본을 읽다 오류가 났거나 그 확인을 끝내지 못한 파일도 없음. 건너뛴 파일, `--limit`·`STOP` 으로 멈춰서 남은 파일, 다시 시도하지 않은 이전 실패가 있어도 0. `--try` 는 이유를 알리고 건너뛰었을 때도 0 |
| 1 | 시작하지 못함: 열거하거나 쓸 수 없는 폴더, 쓸 수 있는 인코더 없음, 같은 폴더의 다른 실행, `--archive-dir` 조건, 있는데 읽지 못한 `originals.tsv`, 다른 프로그램이 잡고 있어 쓸 수 없는 `state.tsv` 등. `--check-encoder` 는 쓸 수 있는 인코더가 없을 때 1 |
| 2 | 옵션이나 인자가 잘못됨. 폴더가 없거나 파일일 때, `--backup-dir` 없이 드라이브 루트를 줬을 때도 2(아무것도 만들지 않음). 이 버전에서 꺼진 `--delete-original`·`--delete-vr-original` 을 붙였을 때도 2(아무것도 읽거나 바꾸지 않음) |
| 3 | 이번 실행에서 실패한 파일(`state.tsv` 의 `fail`. 사라지거나 읽을 수 없는 파일 포함)이 하나 이상 있음, 또는 결과를 `state.tsv` 에 적지 못함, 또는 `--delete-dups` 가 오류로 멈춤(변환은 시작하지 않음), 또는 `--find-dups` 가 일부 파일을 읽지 못함(그 파일을 빼고 리포트는 만듦. 읽기 오류가 모두 3이 되지는 않음), 또는 오류로 VR 묶음을 모으지 못함, 또는 변환한 파일의 폴더를 디스크에 기록하다 입출력 오류가 남(`WARNING: cannot write ... to the disk`, 파일은 제자리). `--try` 는 그 파일을 변환하지 못했을 때 3 |
| 4 | 끝까지 실행했고 실패한 파일은 없지만, 이번 실행에서 원본을 읽다 오류가 났거나 그 확인을 끝내지 못한 파일을 변환함(원본은 남김, [원본을 읽다 난 오류](HOW-IT-WORKS.md#원본을-읽다-난-오류)). 실패한 파일도 있으면 3. `--try` 는 출력을 만들었지만 같은 판정이었을 때 4 |
| 5 | 실패한 파일은 없지만 여유 공간이 모자라 끝까지 가지 못하고 멈춤(`Stopping: ...`). 공간을 만든 뒤 같은 명령을 다시 실행하면 이어서 함. 실패한 파일도 있으면 3, 코드 4의 경우와 겹치면 5. `--delete-dups` 는 그 전에 사본을 지웠을 수 있음. 백업 드라이브의 여유 공간을 읽지 못하면 그 드라이브는 확인하지 않음 |
| 130 | Ctrl+C 로 중단 |

`--detach` 는 백그라운드 실행이 잠금을 잡고 변환을 시작하면 0 으로 돌아옵니다. 변환 전에 끝난 실행은 그 실행의 종료 코드를, 시작을 5분 안에 확인하지 못하면 1 을 냅니다. 변환의 결과는 로그의 `Result:` 줄에 있습니다.
