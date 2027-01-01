# 옵션과 실측

[README](../README.md)

## 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--encoder` | `auto` | `auto`: 시험 인코딩으로 NVENC, 안 되면 SVT. `nvenc`: av1_nvenc 를 시험 없이 사용. `svt`: libsvtav1 (CPU, 비트당 화질은 조금 낫지만 약 4배 느림) |
| `--try 파일` | - | 그 파일 하나만 옆의 `av1batch-trial` 폴더에 새 파일로 변환(`--trial-dir 폴더` 로 다른 곳. `--trial-dir` 는 `--try` 에만 쓰며, 폴더 변환에 주면 종료 코드 2). 원본과 다른 파일은 그대로, 상태 폴더도 만들지 않음. `--dry-run`과 함께 주면 아무것도 쓰지 않고 예상 출력이나 건너뛰는 이유와 주의사항을 표시 |
| `--check-encoder` | 꺼짐 | 두 인코더를 시험 인코딩해 결과, 자동 선택, 고칠 방법을 보여 주고 종료 (폴더 불필요) |
| `--cq` | 38 | av1_nvenc 품질 (0~63, 낮을수록 고화질·대용량) |
| `--nv-preset-4k` / `--nv-preset` | p1 / p2 | 긴 변 2560 이상 / 그 미만 (p1 이 가장 빠름) |
| `--crf` / `--preset` | 30 / 6 | libsvtav1 품질 / 속도 (preset 이 클수록 빠름) |
| `--skip-codec` | `hevc` | 폴더 변환에서 이 코덱을 제외함. `none`이면 HEVC도 대상이 됨. AV1과 동적 HDR은 별도로 건너뜀 |
| `--allow-hdr-loss` | 꺼짐 | Dolby Vision이나 HDR10+ 동적 메타데이터를 잃는다고 알리고 변환을 허용함(`--try` 포함). 폴더에서 HEVC도 변환하려면 `--skip-codec none`을 함께 사용. AV1은 계속 건너뜀 |
| `--max-ratio` | 0.85 | 출력이 원본의 이 비율보다 크면 원본 유지 |
| `--backup-dir` | `<root>_orig` | 원본(삭제하지 않는 경우) 백업 위치. 드라이브 루트를 변환할 때는 꼭 지정 |
| `--delete-original` | 이 버전에서 사용 불가 | 이 버전에서는 꺼져 있음. 붙이면 아무것도 읽거나 바꾸지 않고 안내와 함께 종료 코드 2 로 끝남. 원본은 백업 폴더에서 직접 확인하고 지움([원본을 지우기 전에](ORIGINALS.md#원본을-지우기-전에), [#79](https://github.com/djtutol/av1batch/issues/79)) |
| `--delete-vr-original` | 이 버전에서 사용 불가 | `--delete-original` 과 같이 꺼져 있음 |
| `--archive-dir` | 없음 | 백업된 원본을 옮길 Windows 폴더 (Windows·WSL) |
| `--min-free-gb` | 30 | 변환 폴더 드라이브의 여유 공간이 이보다 작아지면 멈춤(종료 코드 5). 백업 폴더가 다른 드라이브면 다음 원본이 들어갈 자리도 인코딩 전에 확인하고, 없으면 같은 방식으로 멈춤 |
| `--limit` | 0 | 변환에 성공한 파일이 N개가 되면 멈춤 (건너뛰거나 실패한 파일은 세지 않음) |
| `--retry-failed` | 꺼짐 | 실패로 기록된 파일과 영상을 읽지 못했던 파일(`skip_noprobe`)을 다시 시도 |
| `--no-hwdec` | 꺼짐 | NVENC 사용 시에도 CPU 디코딩 |
| `--no-estimate` | 꺼짐 | 샘플 압축률 예측 생략 |
| `--dry-run` | 꺼짐 | 대상 목록과 변환 전에 알 수 있는 [정보 손실](LIMITS.md#시작하기-전에)을 표시. 처음의 파일 수와 크기에는 실행 중 건너뛸 AV1·HEVC(`--skip-codec`)도 들어 있고, 목록 끝에 그 개수와 크기를 알림. 단독 실행은 파일·상태 폴더를 만들거나 바꾸지 않음 |
| `--find-dups` | 꺼짐 | 중복 리포트만 작성. 일부 파일을 읽지 못하면 그 파일을 빼고 리포트를 만든 뒤 종료 코드 3으로 끝날 수 있음 |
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

NVENC와 SVT에 모두 적용되는 설정:

- 키프레임은 약 5초 간격입니다.
- 오디오·자막은 그대로 복사합니다. 단 mov_text 자막은 srt 로 변환합니다.
- 오디오나 자막이 여러 개인데 원본에 기본(default) 표시가 하나도 없으면(TS·AVI 등) 변환본에도 붙이지 않습니다. 이때 어떤 트랙을 자동으로 고르는지는 재생기마다 다릅니다.

## 실측 예 (RTX 40 시리즈 GPU, cq 38)

| 항목 | 결과 |
|---|---|
| 4K60 preset p5 / p2 / p1 | 속도 1.67x / 2.44x / 2.74x, VMAF 94.08 / 93.98 / 93.78, 비트레이트 거의 같음 |
| 4K·VR H.264 용량 | 원본의 35~52% (비트레이트가 낮은 4K 원본은 약 68%) |
| HEVC 원본 | 1080p·8K 는 오히려 커지고(118~228%), 4096x2048 은 약 77% → 기본으로 건너뜀 |
| HEVC 출력 (같은 VMAF) | AV1 대비 크기 1.15~2.1배, 속도 1.04~1.33배 → AV1 사용 |
| 디스크 IO | VR 4096x2048 60fps 를 3배속으로 인코딩하는 데 읽기 10.5 MB/s·쓰기 3.7 MB/s 필요. WSL(9P) 경유 Windows 드라이브 읽기가 약 250 MB/s 라 병목이 아님. ext4 와 Windows 드라이브에서 속도 동일, 다른 드라이브로 복사를 동시에 해도 속도 유지 (NVENC 사용률 94%가 한계) |

## 실행 예

README 그림의 두 편입니다. 저작자와 조건이 분명한 공개 영화를 내려받아 한 폴더에 두고 변환했습니다. 위 실측 표와는 별개의 예이고, 대표값이 아닙니다. 원본의 비트레이트가 높을수록 많이 줄고, 이미 많이 압축된 영상은 적게 줄어듭니다.

| 영화 | 원본 | 변환본 | 비율 | 화질(VMAF) |
|---|---|---|---|---|
| Tears of Steel, 3840x1714, 24 fps, 12분 14초 | H.264 73 Mbps, 6.74 GB | 0.66 GB | 10% | 95.9 |
| Big Buck Bunny, 3840x2160, 30 fps, 10분 35초 | H.264 8 Mbps, 0.63 GB | 0.51 GB | 80% | 97.6 |

- 조건: av1batch 0.4.1, 기본 설정(NVENC, `--cq 38`, 4K preset p1), RTX 4060, 드라이버 621.14, ffmpeg n9.1, Windows 11. CPU 는 4코어만 쓰게 묶었습니다.
- VMAF 는 사람 눈에 원본과 얼마나 비슷하게 보일지 예측한 점수이고, 100 에 가까울수록 비슷합니다. 100 이어도 원본과 같다는 뜻은 아닙니다. 변환본을 원본과 비교했고, `vmaf_4k_v0.6.1` 모델로 두 영상의 프레임을 번호로 맞춰 10프레임마다 한 장씩 잰 평균입니다. 눈으로 본 화질을 보증하지는 않으니 직접 재생해 비교하세요.
- 실제 출력: [example-run.txt](images/example-run.txt). 파일 하나를 `--try` 로 변환한 출력과 폴더 변환 출력입니다. 몇 초마다 나오는 진행 줄(`frame=...`)과 이어진 빈 줄만 뺐습니다. 그림에는 그중 여섯 줄을 옮겼고, 긴 줄은 줄을 나눴습니다.
- 출처와 라이선스: 두 편 모두 [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) 입니다. 이 저장소에는 영상이나 장면 그림을 넣지 않았습니다.
  - Tears of Steel: (CC) Blender Foundation | mango.blender.org. [`tearsofsteel_4k.mov.zip`](https://download.blender.org/demo/movies/ToS/)
  - Big Buck Bunny, Sunflower version: Blender Foundation 2008, Janus Bager Kristensen 2013, http://bbb3d.renderfarming.net. [`bbb_sunflower_2160p_30fps_normal.mp4.zip`](https://download.blender.org/demo/movies/BBB/)
