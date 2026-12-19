# av1batch

**화질 차이는 작게, 용량 큰 동영상 폴더를 줄여요.**<br>
[English](README.en.md)

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/example-run-dark.svg">
  <img src="docs/images/example-run-light.svg" width="640" alt="4K 공개 영화 두 편을 변환한 결과. 73 Mbps 영화는 6.74 GB에서 0.66 GB로(원본의 10%), 8 Mbps 애니메이션은 0.63 GB에서 0.51 GB로(원본의 80%) 줄었다. 아래는 실제 실행 출력이며, 두 편을 합쳐 7.37 GB에서 1.16 GB가 됐고 원본은 C:\Videos_orig에 그대로 있다.">
</picture>
</p>

공개 영화 두 편(Tears of Steel, Big Buck Bunny, CC BY 3.0)을 RTX 4060에서 변환한 실제 결과예요. 숫자는 변환한 뒤 남은 크기예요. 화질 점수(VMAF, 100에 가까울수록 원본과 비슷하게 보임)는 95.9와 97.6이었어요. 대표값이 아니라 두 편의 예이고, 영상마다 달라요. [조건과 출력 전체](docs/OPTIONS.md#실행-예)

Claude Code와 Codex에 설치해 쓰는 스킬이에요. 동영상을 AV1(MKV)로 다시 인코딩하고, 변환본을 검사한 뒤에만 원본을 보관 폴더로 옮겨요.

## 얼마나 줄어드나요

위 그림과 별도로 잰 실측에서 4K·VR H.264 영상은 **원본의 35~52% 크기**가 됐고, 비트레이트가 낮은 4K 영상은 약 68%였어요. RTX 40 시리즈 GPU에서 기본 화질(`--cq 38`)로 잰 값이에요. 모든 영상이 이만큼 줄지는 않아요. 폴더를 변환할 때는 이미 AV1이나 HEVC인 영상을 건너뛰고, 변환본이 원본의 85%보다 크면 원본을 그대로 둬요. [실측 표](docs/OPTIONS.md#실측-예-rtx-40-시리즈-gpu-cq-38)

## 설치

Claude Code를 쓴다면 터미널에서 두 줄을 실행하고 Claude Code를 새로 시작하세요.

```sh
claude plugin marketplace add djtutol/av1batch
claude plugin install av1batch@av1batch
```

Codex는 이 두 줄이에요.

```sh
codex plugin marketplace add djtutol/av1batch
codex plugin add av1batch@av1batch
```

[갱신과 다른 설치 방법](docs/INSTALL.md#플러그인skill-설치와-갱신) · [AI 없이 쓰기](docs/INSTALL.md#ai-없이-바로-쓰기-windows)

## 쓰는 말

평소 말하듯 부탁하고, 파일 위치를 함께 적으세요.

> 이 영상 하나만 AV1으로 시험 변환해 줘: D:\Videos\여름 휴가.mp4

변환본은 옆의 `av1batch-trial` 폴더에 새로 생기고, 원본은 그대로 있어요. 필요한 프로그램이 없으면 설치할지 먼저 물어봐요.

## 꼭 알아 두세요

- **손실 변환이에요.** 화질이 조금 떨어지고, 원본을 지우면 되돌릴 수 없어요.
- **원본은 지우지 않아요.** 폴더를 변환하면 원본을 `<폴더>_orig`에 보관하고, [되돌릴 수 있어요](docs/ORIGINALS.md#원본-되돌리기). 이 버전(0.4.1)에서는 원본을 지우는 옵션(`--delete-original`)이 꺼져 있어요. 보관하는 동안에는 디스크 여유 공간이 오히려 줄어요. 공간을 늘리려면 [지우기 전에 확인할 것](docs/ORIGINALS.md#원본을-지우기-전에)을 보고, 변환본을 재생해 확인한 원본만 직접 지우세요.
- **오래된 기기에서는 재생하지 못할 수 있어요.** 쓰려는 TV나 휴대전화에서 시험 변환본을 먼저 재생해 보세요.
- **남지 않는 정보가 있어요.** Dolby Vision, HDR10+, 투명 정보, 인터레이스, GPS 같은 데이터 트랙이 있는 원본은 지우지 마세요. [전체 목록](docs/LIMITS.md#시작하기-전에)
- **준비물:** Python 3.8 이상, ffmpeg와 ffprobe 6.1 이상(HDR 영상은 7.1 이상 권장). GPU의 AV1 인코더(NVIDIA RTX 40 시리즈 이상)가 시험을 통과하면 GPU로, 아니면 CPU로 변환해요. CPU는 약 4배 느리고, 큰 폴더는 며칠 걸릴 수 있어요.

## 폴더 전체 변환

시험 변환이 마음에 들면 이 순서로 부탁하세요.

1. `D:\Videos에서 무엇을 변환할지 먼저 보여 줘`: 파일을 바꾸지 않고 목록만 보여 줘요.
2. `한 개만 변환하고 멈춰 줘`: 목록 순서대로 하다가 변환에 성공한 파일이 한 개가 되면 멈추고, 그 원본을 `_orig`로 옮겨요. 건너뛰거나 실패한 파일은 세지 않으니 목록의 첫 파일이 아닐 수 있어요. 파일을 직접 고르려면 위의 시험 변환을 쓰세요.
3. `백그라운드로 전체 변환을 시작해 줘, 원본은 지우지 말고`: 백그라운드(`--detach`)로 시작됐다고 나오면 터미널을 닫아도 계속 돌아요.
4. `변환 어디까지 됐어?`: 진행 상황만 알려 줘요. 멈춘 변환은 `이어서 변환해 줘`라고 해야 다시 시작해요.

명령으로 직접 하는 방법은 [폴더 전체 변환](docs/USAGE.md#폴더-전체-변환-windows)에 있어요.

## 더 알아보기

- [설치](docs/INSTALL.md): Windows, WSL, Linux, macOS 설정과 설치 확인
- [사용법](docs/USAGE.md): 명령, 진행 패널, 결과와 종료 코드 읽기
- [원본 보관과 되돌리기](docs/ORIGINALS.md): VR 원본, 다른 드라이브로 옮기기
- [옵션과 실측](docs/OPTIONS.md) · [동작 상세](docs/HOW-IT-WORKS.md)
- [주의할 점과 알려진 제한](docs/LIMITS.md) · [문제 해결](docs/TROUBLESHOOTING.md) · [변경 기록](CHANGELOG.md)

## 라이선스

MIT 라이선스예요. 전문은 [`LICENSE`](LICENSE)에 있어요.
