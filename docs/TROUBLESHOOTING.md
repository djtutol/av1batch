# 문제 해결

[README](../README.md)

| 증상 | 원인과 해결 |
|---|---|
| 영상이 빠지고 `left out as kept originals`가 나옴 | 하위 기록이 가리키는 파일이나 짝이 있는 백업 폴더를 보호합니다. 기록의 보관 경로가 사라졌거나 접근할 수 없으면 이름과 크기가 같은 영상도 빠집니다. 변환 실행의 `.av1batch/av1batch.log`에서 `left out:`을 찾아 하위 기록과 대조하세요. 별도 폴더에 새 영상만 있고 백업이나 기록이 없으면 그 폴더를 직접 실행하세요. [원본 제외 기준](ORIGINALS.md#원본-되돌리기) |
| `Unfinished move in ... moving.json` | 하위 폴더의 백업 이동이 끊겼습니다. 하위 폴더나 상위 폴더의 이름이나 위치가 바뀌었으면 먼저 원래 경로로 되돌리고 드라이브를 연결하세요. 기록을 고치거나 지우지 말고 [하위 폴더에서 이동 복구](ORIGINALS.md#백업-이동이-끊겼을-때)를 먼저 마치세요. |
| `Cannot check`에 보관 경로가 나옴 | 드라이브 연결, 공유 로그인, 읽기 권한을 확인하세요. `Cannot read ... originals.tsv`로 멈추면 기록을 열고 있는 프로그램을 닫고 파일 권한과 UTF-8 인코딩을 확인하세요. |
| `Checking interrupted backup` | 복사 실패나 Ctrl+C 뒤에 원본과 사본을 확인 중입니다. 큰 파일은 오래 걸릴 수 있으니 기다리세요. 중단하면 같은 명령을 다시 실행하고, 표시된 `.av1partial-*`가 남았다면 [온전한 백업을 확인한 뒤에만](ORIGINALS.md#백업-이동이-끊겼을-때) 지우세요. |
| `Stopped at ... moving.json` 또는 `move not settled` | [백업 이동이 끊겼을 때](ORIGINALS.md#백업-이동이-끊겼을-때)를 보고 `Source`와 `Backup`을 각각 확인. MKV의 원본 자리는 AV1 변환본이고 백업이 유일한 원본일 수 있으므로 두 파일과 기록 모두 삭제 금지. 드라이브 연결과 읽기 권한부터 확인. 두 자리가 비었다면 직접 옮겼던 원본을 변경 없이 되돌리고 재실행 |
| `skip: ffmpeg does not know the codec of audio track ...` | 쓰는 ffmpeg가 그 오디오의 코덱을 몰라 MKV에 담을 수 없습니다. 인코더를 바꿔도 같으므로 변환하지 않고 원본을 그대로 둡니다. 0.5.1까지는 재시도 뒤 `Could not write header`로 실패했습니다. 그 오디오를 읽는 다른 프로그램으로 소리를 WAV 등으로 꺼낼 수 있으면, 원본의 영상과 합친 사본을 만들어 변환하세요: `ffmpeg -fflags +genpts -i 원본.avi -i 소리.wav -map 0:v -map 1:a -c:v copy -c:a aac 사본.mkv`. 이 명령은 영상과 새 소리만 담으므로, 원본의 다른 오디오(정상인 것도), 자막, 첨부는 사본에 들어가지 않습니다. 그 소리가 필요 없으면 직접 뺀 사본을 만들 수 있습니다: `ffmpeg -fflags +genpts -i 원본.avi -map 0 -map -0:1 -c copy 사본.mkv`(`-0:1`의 1은 안내에 나온 `stream` 번호). 안내에 트랙이 여럿 나오면 번호마다 되풀이하세요(예: `-map -0:1 -map -0:2`). 하나라도 남으면 `Could not write header`로 실패합니다. 원본은 지우지 마세요. ffmpeg가 나중에 이 코덱을 읽게 되면 다시 실행할 때 변환합니다. 전에 실패로 기록된 파일은 `--retry-failed`를 붙여야 다시 확인합니다. |
| `an audio track appears partway` | 처음 조사에 없던 오디오 트랙이 파일 중간에 나타났습니다. 그대로 변환하면 그 소리가 빠집니다. 변환본은 지우고 원본을 제자리에 그대로 둡니다. 인코더를 바꾸거나 `--retry-failed`로 다시 해도 원본이 같으면 결과도 같습니다. [소리를 담은 사본](#소리가-중간에-나타나는-파일)을 만들어 변환하세요. |
| `data that looks like audio appears partway` | 트랙 목록에 코덱이 적혀 있지 않은 트랙에서 오디오 프레임처럼 보이는 데이터를 찾았습니다. 소리인지는 확실하지 않습니다. 변환본은 지우고 원본을 제자리에 그대로 둡니다. 원본을 재생해 그 부분에 빠질 소리가 있는지 먼저 확인하세요. 소리가 있으면 [소리를 담은 사본](#소리가-중간에-나타나는-파일)을 만들어 변환하세요. 소리가 아니면 `ffmpeg -fflags +genpts -i 원본.ts -map 0:v -map "0:a?" -c copy 사본.mkv`로 데이터 트랙을 뺀 사본을 만들어 변환할 수 있습니다. 이 사본에는 자막도 들어가지 않으니 원본은 남겨 두세요. |
| `could not check for audio that appears partway` | 소리가 있다는 뜻이 아니라, 중간에 새 오디오가 있는지 확인하지 못했다는 뜻입니다. 괄호 안에 이유가 있습니다. 변환본은 지우고 원본을 제자리에 그대로 둡니다. `scrambled`가 있으면 암호화된 소리이고, `cut off`나 `damaged`가 있으면 그 위치의 소리 패킷이 끊기거나 손상돼 소리가 있는지 알 수 없는 것이라, 다시 해도 같습니다. 그 밖에는 드라이브 연결과 읽기 권한을 확인하고 `--retry-failed`로 다시 해 보세요. 그래도 같으면 [트랙 구성을 먼저 확인](#트랙-구성-확인하기)하세요. |
| `the sound's settings change partway` | 소리 설정이 중간에 바뀌거나 다시 적혀 있어, 그대로 변환하면 소리가 달라질 수 있거나 변환되지 않습니다. MKV는 이런 소리의 설정을 한 번만 담기 때문입니다. 원인은 괄호 안을 보고 구분하세요([읽는 법](#소리-설정이-중간에-바뀌는-파일)). 원본은 제자리에 그대로 둡니다. 인코더를 바꾸거나 `--retry-failed`로 다시 해도 결과는 같습니다. 같은 곳의 명령으로 한 가지 설정으로 바꾼 사본을 만들어 변환하세요. |
| `could not check whether the sound's settings change partway` | 소리가 바뀐다는 뜻이 아니라, 바뀌는지 확인하지 못했다는 뜻입니다. 괄호 안에 이유가 있습니다. 원본은 제자리에 그대로 둡니다. 드라이브 연결과 읽기 권한을 확인하고 `--retry-failed`로 다시 해 보세요. 그래도 같으면 원본을 끝까지 재생해 보고, 이상이 없으면 [사본](#소리-설정이-중간에-바뀌는-파일)을 만들어 변환하세요. |
| `not a folder, or it cannot be read: ...` | 적은 폴더가 없거나 파일임. 아무것도 만들지 않고 종료 코드 2 로 끝남. 이름과 드라이브 연결을 확인. 파일 하나는 `--try 파일` 로 변환 |
| `... is the top of a drive, so there is no place beside it for the originals` | 드라이브 루트(`D:\`)에는 옆에 `<폴더>_orig` 를 만들 수 없음. `--backup-dir` 로 원본을 둘 폴더를 정하거나 드라이브 안의 폴더를 지정 |
| `N video files of types that are not converted: ...` | 폴더에 [변환하지 않는 확장자](LIMITS.md#시작하기-전에)의 동영상이 있음. 그 파일은 그대로 있음. 한 파일로 온전한 영상이면 `--try 파일` 로 변환해 볼 수 있음 |
| `FAIL: the file is no longer there ...`, `FAIL: cannot read it (...)`, `FAIL: cannot read video stream (...)` | 그 파일만 실패로 남기고 다음 파일로 감. 옮기거나 지웠는지, 다른 프로그램이 잡고 있는지, 복사나 내려받기가 덜 끝났는지 보고 `--retry-failed` 로 다시 실행. `its size could not be read when the folder was listed` 는 목록을 만들 때 크기를 읽지 못해 그 실행에서 변환하지 않았다는 뜻. 0.5.3까지 `skip_noprobe` 로 기록된 파일도 `--retry-failed` 로 다시 함 |
| `Cannot open ... state.tsv` / `Cannot read ... state.tsv` | 엑셀 등이 `state.tsv` 를 열고 있어 결과를 적을 수 없음. 변환을 시작하지 않았음. 그 프로그램을 닫고 다시 실행 |
| `Cannot list ...`, `Cannot make ...` | 폴더를 열거할 수 없거나 기록 폴더 `.av1batch` 를 만들 수 없음. 변환을 시작하지 않았음. 권한과 드라이브 연결을 확인하고 다시 실행 |
| `Cannot remove ... state.unsaved.tsv` | 그 안의 결과는 `state.tsv` 로 옮겼지만 파일을 지우지 못함. 잡고 있는 프로그램을 닫고 다시 실행 |
| `Stopping: --delete-dups met an error: ...` | 중복을 찾거나 지우다 읽기, 삭제, 기록 오류가 나 더 지우지 않았고 변환도 시작하지 않음(종료 코드 3). 적힌 원인을 없애고 다시 실행. 이미 지운 사본은 `av1batch.log` 에 있음 |
| `WARNING: cannot write ... state.tsv ... Results are kept in state.unsaved.tsv` | 변환 중에 `state.tsv` 가 잠김. 결과를 옆의 `state.unsaved.tsv` 에 적으며 계속하고, 잠금이 풀리면 `state.tsv` 로 옮김. 끝까지 잠겨 있으면 종료 코드 3. `state.unsaved.tsv` 를 지우지 말고, 잡고 있는 프로그램을 닫은 뒤 다시 실행하면 합쳐짐. `... nor ...; the result of ... is not recorded` 가 나오면 두 파일 모두 쓸 수 없어 그 결과가 기록되지 않았고, 실행이 멈춤 |
| `Stopping: only N GB free ...`, 종료 코드 5 | 여유 공간이 모자라 남은 파일을 시작하지 않음. 변환본을 확인한 뒤 백업 폴더의 필요 없는 원본을 지우거나, `--backup-dir`(Windows·WSL 은 `--archive-dir` 도)로 원본을 다른 드라이브에 두고 같은 명령을 다시 실행 |
| 어떤 인코더를 쓸 수 있는지 모름 | `python av1batch.py --check-encoder` 로 확인. 두 인코더의 시험 결과, 자동 선택, 고칠 방법을 보여 줌 |
| `... is too old: av1batch needs ffmpeg 6.1 or newer` | 쓰는 ffmpeg 가 6.1 미만이라 모든 변환이 쓰는 `-enc_time_base:v demux` 를 받지 않음(전에는 인코더 확인은 통과하고 파일마다 `Invalid time base: demux` 로 실패). Windows 는 `winget install -e --id Gyan.FFmpeg`, Linux·WSL 은 BtbN 빌드를 받고 PATH 에 없으면 `AV1BATCH_FFDIR` 지정. HDR 원본은 7.1 이상 |
| `No usable AV1 encoder` | NVENC·SVT 모두 시험 인코딩 실패. 출력의 이유를 보고 `Fix:` 를 따름: libsvtav1 이 든 ffmpeg(Gyan full, BtbN)를 설치하고 PATH 에 없으면 `AV1BATCH_FFDIR` 지정 |
| `... has no av1_nvenc encoder` | `--encoder nvenc` 로 정했는데 쓰는 ffmpeg 에 NVENC AV1 이 없음. BtbN·Gyan 빌드로 바꾸고 `AV1BATCH_FFDIR` 지정, 또는 `--encoder` 를 빼서 자동 선택 |
| 로그에 `Provided device doesn't support required NVENC features` 뒤 `retrying with libsvtav1` | NVENC 가 받지 않는 픽셀 형식(4:2:2·4:4:4)의 원본. 자동 선택이고 ffmpeg 에 `libsvtav1` 이 있으면 그 파일만 SVT 로 다시 인코딩하고, 출력은 4:2:0 이 됨(`note: source pixel format ...`). `libsvtav1` 이 없으면 FAIL 줄 아래 할 일을 알려 줌. `--encoder nvenc` 로 정했으면 대체 없이 `fail` 로 남으므로 `--retry-failed --encoder svt` 로 다시 시도 |
| `Driver does not support the required nvenc API version` / `No capable devices found` | NVIDIA 드라이버가 오래됐거나 GPU 가 AV1 인코딩 미지원(RTX 30 이하). 자동 선택이면 SVT 로 넘어가고 로그의 `encoder choice:` 에 이유가 남음. NVENC 를 쓰려면 드라이버 업데이트 |
| 변환했는데 여유 공간이 줄었음 | 기본 설정은 원본을 같은 드라이브의 `<폴더>_orig` 에 보관하므로 변환본 크기만큼 더 씀. 변환본을 확인한 뒤 `_orig` 를 다른 드라이브로 옮기거나 지우면 확보됨([공간 변화 읽기](USAGE.md#공간-변화-읽기)) |
| `--archive-dir needs Windows PowerShell` | macOS·Linux 에서 `--archive-dir` 사용. `--backup-dir` 로 대신 지정 |
| `Another av1batch run is already working on ...` | 같은 폴더에 대한 실행이 이미 있음(경로를 다르게 적은 실행 포함). 끝나기를 기다리거나 그 실행을 멈춤 |
| `Cannot tell whether another av1batch run is working on ...` | 폴더 번호를 읽을 수 없어 다른 실행을 가릴 수 없음. 영상과 `state.tsv`·`originals.tsv` 는 바꾸지 않았음. 폴더를 읽을 수 있게 하거나, 번호를 주는 파일 시스템(NTFS, ext4 등)의 폴더에서 실행 |
| 로그에 `no new frame for 10 min, ffmpeg killed` | ffmpeg 가 10분 동안 새 프레임을 내지 못해(원본 읽기 멈춤, GPU 드라이버 멈춤 등) 강제 종료함. GPU 디코드였으면 CPU 디코드로 한 번 더 시도하고, 자동 선택으로 NVENC 를 쓰는 실행이고 ffmpeg 에 `libsvtav1` 이 있으면 그다음 SVT 로 한 번 더 시도함. 그래도 안 되면 `fail` 로 기록하고 다음 파일로 넘어감. `--retry-failed` 로 다시 시도 |
| 변환이 갑자기 아주 느려짐 | 다른 프로그램이 GPU(연산·VRAM)를 크게 쓰는 중. `nvidia-smi` 로 확인 |
| Windows 에서 파일명이 `?` 로 보이거나 출력 오류 | `$env:PYTHONUTF8 = 1` 설정 후 실행 |
| 테스트 클립이 길이·프레임 수 검증에서 실패 | `-ss` + `-c copy` 로 잘라낸 클립은 앞부분 프리롤 프레임 때문에 오탐. 처음부터 자르거나 `testsrc2` 등으로 만든 클립 사용 |
| Windows 에서 `ffmpeg.exe` 가 실행되지 않음 | 스마트 앱 컨트롤이 서명 없는 실행 파일을 막는 경우. WSL 에서 Linux 빌드 사용 |

## 소리가 중간에 나타나는 파일

`an audio track appears partway`로 실패한 파일은 소리가 든 사본을 먼저 만들어 변환합니다. 괄호 안의 안내에 따라 명령이 다릅니다.

### `ffmpeg: New audio stream`이라고 나올 때

앞부분을 더 많이 읽게 합니다.

```
ffmpeg -probesize 50M -analyzeduration 36000M -fflags +genpts -i 원본.ts -map 0:v -map 0:a -c copy 사본.mkv
```

- `-probesize`는 안내에 나온 바이트 위치보다 크게 적으세요. `at byte 9,242,456`이면 약 9.2 MB이므로 `50M`(50 MB)이면 넉넉합니다. 그만큼 메모리도 씁니다.
- 명령이 오류로 끝나면 그 사본은 지우고, `-c copy`를 `-c:v copy -c:a aac`로 바꿔 다시 해 보세요. 그래도 오류가 나면 [두 사본 명령이 모두 실패할 때](#두-사본-명령이-모두-실패할-때)를 보세요.
- 사본을 재생해 소리가 나는지 확인한 뒤 `--try`나 폴더 변환으로 변환하세요. 자막과 데이터 트랙은 사본에 들어가지 않으니 원본은 남겨 두세요.

### `PID 0x101, AAC, from byte ...`처럼 나올 때

`data that looks like audio`로 시작하는 안내와 `looks like AAC`는 추정이므로, 원본을 재생해 소리가 있는지 먼저 확인하세요.

데이터 트랙이 쓰던 PID를 이어 쓴 소리 등은 앞부분을 더 읽어도 나오지 않을 수 있습니다. 안내에 나온 바이트 위치부터 소리를 따로 읽어 영상과 합칩니다. `from byte 9,190,944`이면 쉼표를 빼고 두 번째 입력 앞에 적습니다.

```
ffmpeg -copyts -fflags +genpts -i 원본.ts -f mpegts -skip_initial_bytes 9190944 -i 원본.ts -map 0:v -map "0:a?" -map 1:a -c copy -avoid_negative_ts make_zero 사본.mkv
```

- 앞부분을 건너뛰고 읽으므로 `non-existing PPS` 같은 메시지가 나올 수 있습니다. 명령이 오류로 끝나지 않으면 괜찮습니다.
- 처음부터 소리가 있던 파일은 그 소리의 뒷부분이 한 번 더 들어갑니다. 필요한 트랙만 남기려면 `-map 1:a` 대신 `-map 1:a:1`처럼 두 번째 입력의 오디오 번호(0부터)를 적으세요.
- PID가 여럿 나오면 가장 앞선 위치로 먼저 만들고, 빠진 소리가 없는지 확인하세요.
- 사본을 재생해 소리와 영상이 맞는지 확인한 뒤 변환하세요. 자막과 데이터 트랙은 사본에 들어가지 않으니 원본은 남겨 두세요.

### 트랙 구성 확인하기

앞부분을 더 많이 읽어 오디오 트랙을 찾고, 트랙마다 소리 패킷을 세는 명령입니다. 파일을 바꾸지 않습니다. 패킷을 세느라 파일 전체를 읽으므로 큰 파일은 오래 걸릴 수 있습니다. 소리가 늦게 나올 것 같으면 `-probesize`를 늘리세요.

```
ffprobe -v error -probesize 200M -analyzeduration 36000M -count_packets -select_streams a -show_entries stream=index,id,codec_type,codec_name,nb_read_packets -of json 원본.ts
```

맨 바깥의 `streams`만 보세요. 오디오 트랙이 한 번씩 나옵니다. ffmpeg 6.1.1처럼 `programs`도 나오는 버전에서는 그 안에 같은 트랙이 한 번 더 나오니 세지 마세요.

- `nb_read_packets`에 숫자가 있으면 소리 패킷이 있는 트랙입니다. 이런 트랙이 처음부터 들리던 소리보다 많으면 위의 방법으로 사본을 만드세요.
- `nb_read_packets`가 없으면 트랙 목록에는 있지만 소리 패킷을 찾지 못한 트랙입니다.
- `streams`가 비어 있으면 오디오를 찾지 못한 것이고, 위의 사본 명령은 `matches no streams`로 끝납니다. 원본을 재생해 소리가 있는지 확인하세요.

이 명령에도 나오지 않는 소리가 있을 수 있습니다. 데이터 트랙의 PID를 이어 쓴 소리가 그렇습니다. 원본을 재생해 함께 확인하세요.

### 두 사본 명령이 모두 실패할 때

`New audio stream`으로 실패한 파일에, 트랙 목록에만 있고 실제 소리는 없는 오디오가 섞여 있으면 `-c copy`와 `-c:a aac`가 모두 오류로 끝날 수 있습니다. 실패한 사본만 지우고 원본은 그대로 둔 채, 위의 명령으로 트랙 구성을 확인하세요.

- **`nb_read_packets`가 없는 트랙이 있으면**: 원본을 재생해 빠질 소리가 없는지 확인한 뒤, 숫자가 있는 트랙만 골라 사본을 만드세요. `0:1`의 1은 그 트랙의 `index`이고, 트랙이 여럿이면 `-map 0:1 -map 0:2`처럼 이어 적습니다. 숫자가 있는 트랙이 하나도 없으면 `-map 0:1`을 빼세요. 이때 사본에는 소리가 없습니다. `-probesize`는 트랙을 확인할 때와 같은 값을 쓰세요.

  ```
  ffmpeg -probesize 200M -analyzeduration 36000M -fflags +genpts -i 원본.ts -map 0:v -map 0:1 -c copy 사본.mkv
  ```

  사본의 소리를 원본과 비교한 뒤 변환하세요.
- **모든 트랙에 숫자가 있거나 이 명령도 실패하면**: 지금은 av1batch로 이 파일을 변환할 방법이 없습니다. 원본을 그대로 두세요. `--retry-failed`나 다른 인코더로도 결과가 같습니다.

## 소리 설정이 중간에 바뀌는 파일

`the sound's settings change partway` 뒤의 괄호에 달라지기 시작하는 위치와, 그곳에서 원본과 변환본이 어떻게 들리는지가 있습니다.

- `48000 Hz stereo, and 44100 Hz stereo in the output`처럼 두 값이 다르면 대개 샘플레이트나 채널 수가 바뀐 것입니다. 위치가 `0:00:00`이면 첫 프레임의 헤더만 손상된 것일 수도 있습니다.
- `and other sound or silence in the output`은 형식은 같지만 소리가 달라질 수 있다는 뜻입니다. 잠깐 바뀌었다가 돌아온 뒤의 소리가 망가지거나, 첫 프레임이 나머지와 다르거나, 헤더가 많이 손상된 파일에서 나옵니다. `no more sound`는 그 뒤로 한쪽에만 소리가 있다는 뜻입니다.
- `or are given again`은 FLV·MP4의 AAC 설정이 중간에 다시 적혀 있다는 뜻입니다. 값이 같을 수도 있습니다. 소리는 바뀌지 않았어도 ffmpeg가 올바른 MKV를 만들지 못합니다.

어느 쪽이든 소리를 한 가지 설정으로 바꾼 사본을 만들어 변환합니다. 영상은 그대로 복사하고 소리만 다시 인코딩합니다.

```
ffmpeg -fflags +genpts -i 원본.ts -map 0:v -map 0:a -c:v copy -c:a aac -b:a 192k -ar 48000 -ac 2 사본.mkv
```

- `-ar 48000 -ac 2`는 모든 소리를 48 kHz 스테레오로 바꿉니다. 5.1 채널 구간도 2채널로 합쳐집니다. 5.1로 남기려면 `-ac 6 -b:a 384k`로 적으세요. 이때 2채널 구간은 5.1 트랙 안에서 앞쪽 두 채널로만 납니다.
- 소리를 다시 압축하므로 음질이 조금 떨어질 수 있습니다. 모든 오디오 트랙에 적용됩니다.
- 사본을 바뀌는 위치 앞뒤로 재생해 원본과 비교한 뒤 `--try`나 폴더 변환으로 변환하세요. 자막과 데이터 트랙은 사본에 들어가지 않으니 원본은 남겨 두세요.

## 0.6.0까지 변환한 파일 확인하기

0.6.0까지는 AAC 소리의 샘플레이트나 채널 수가 중간에 바뀌는 파일도 성공(`done`)으로 기록할 수 있었습니다. 그런 변환본은 바뀐 뒤의 소리가 다른 높이로 들리거나 나지 않습니다. 새 버전도 이미 `done`인 파일은 다시 보지 않습니다. 원본은 `<폴더>_orig`에 남아 있으니(직접 지우거나 옮기지 않았다면) `_orig`를 비우기 전에 확인하세요.

PowerShell 명령입니다. 소리 설정이 중간에 바뀌는 것으로 보이는 원본의 경로를 보여 줍니다. 파일을 읽기만 하지만, 소리를 끝까지 디코딩하므로 많으면 오래 걸립니다.

```powershell
Get-ChildItem 'D:\Videos_orig' -Recurse -Include *.ts,*.m2ts,*.mpg,*.mpeg,*.flv,*.avi,*.wmv | Where-Object {
  $lines = ffmpeg -hide_banner -nostdin -v verbose -i $_.FullName -map 0:a -f null - 2>&1 | Select-String '(graph_\S*in_\S+) @.*samplerate:'
  $lines.Count -gt @($lines | ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique).Count
} | ForEach-Object { $_.FullName }
```

이 명령은 의심되는 파일을 골라 줄 뿐입니다.

- 나온 파일이 모두 문제인 것은 아닙니다. AC-3처럼 바뀌어도 괜찮은 소리도 나옵니다. 나온 원본을 새 버전으로 `--try` 해 보세요(`--preset 12 --encoder svt`를 붙이면 빠릅니다). 인코딩하기 전에 `the sound's settings change partway`로 실패하면 이전 변환본의 소리가 잘못됐을 수 있습니다. 괄호 안의 위치부터 이전 변환본을 재생해 원본과 비교하고, 원본으로 [사본](#소리-설정이-중간에-바뀌는-파일)을 만들어 다시 변환하세요.
- 나오지 않은 파일이 모두 괜찮은 것도 아닙니다. ffmpeg 버전이나 형식에 따라 바뀌는 것을 표시하지 않을 때가 있고(6.1.1의 WMV 등), 읽지 못한 파일도 따로 알리지 않습니다. 결과가 없거나 `--try`가 성공해도, 원본을 지우기 전에 변환본의 소리를 원본과 비교하세요.

## 0.5.2까지 변환한 파일 확인하기

0.5.2까지 변환한 파일 중에는 중간에 나타난 소리가 빠졌는데도 성공(`done`)으로 기록된 것이 있을 수 있습니다. 새 버전도 이미 `done`인 파일은 다시 보지 않습니다. 원본은 `<폴더>_orig`에 남아 있으니(직접 지우거나 옮기지 않았다면) `_orig`를 비우기 전에 확인하세요.

**0.5.2로 변환한 파일**은 데이터나 자막 트랙이 있는 TS·M2TS를 먼저 보세요. 아래 두 번째 명령부터 하세요.

**0.5.1까지 변환한 파일**은 두 명령을 모두 씁니다.

PowerShell 명령입니다. 파일을 읽기만 하지만, 전체를 읽으므로 많으면 오래 걸립니다. 첫 번째는 중간에 새 오디오가 나타나는 원본의 경로를 보여 줍니다.

```powershell
Get-ChildItem 'D:\Videos_orig' -Recurse -Include *.ts,*.m2ts,*.mpg,*.mpeg,*.flv | Where-Object {
  ffmpeg -hide_banner -nostdin -v warning -i $_.FullName -map 0:v:0 -c copy -f null - 2>&1 | Select-String 'New audio stream'
} | ForEach-Object { $_.FullName }
```

나온 파일은 원본으로 [소리가 든 사본](#소리가-중간에-나타나는-파일)을 만들어 변환하세요.

두 번째는 데이터나 자막 트랙이 있어 소리가 가려졌을 수 있는 TS·M2TS를 보여 줍니다.

```powershell
Get-ChildItem 'D:\Videos_orig' -Recurse -Include *.ts,*.m2ts | Where-Object {
  ffmpeg -hide_banner -nostdin -i $_.FullName -map 0:v:0 -c copy -f null - 2>&1 | Select-String 'New (?!audio|video)\S+ stream', 'Stream #0:.*: (Data|Subtitle|Unknown)'
} | ForEach-Object { $_.FullName }
```

나온 파일이 모두 문제인 것은 아닙니다. 원본을 새 버전으로 `--try` 해 보세요(`--preset 12 --encoder svt`를 붙이면 빠릅니다). `an audio track appears partway`로 실패하면 이전 변환본에 그 소리가 없을 수 있습니다. 이전 변환본의 오디오 트랙을 원본과 비교하세요. `data that looks like audio appears partway`는 소리로 보이는 데이터를 추정한 것이니 원본을 재생해 실제 소리인지 확인하세요.

**목록에 없거나 `--try`에 성공했다고 소리가 모두 남았다는 뜻은 아닙니다.** 트랙 목록이 오디오라고 알리지 않는 소리는 새 버전도 놓칠 수 있습니다([#108](https://github.com/djtutol/av1batch/issues/108)). 원본을 지우기 전에 변환본을 재생해 소리를 원본과 비교하세요.
