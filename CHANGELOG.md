# 변경 기록

av1batch 의 버전별 변경 내용입니다. 버전은 `.claude-plugin/plugin.json` 의 `version` 과 같습니다. 진행 패널 플러그인(`claude-plugin/av1-progress`)은 자체 버전을 따로 씁니다. 항목 끝의 괄호는 근거가 되는 커밋, PR, 이슈입니다.

## Unreleased

### 추가

- GitHub Actions 로 PR 과 main push 마다 `tests/` 를 실행합니다. Windows(Python 3.8, 3.12)와 Ubuntu(Python 3.8)에서 돌고, 실제 ffmpeg 로 하는 시험 변환 테스트도 포함합니다. (#8)
- 이 변경 기록(`CHANGELOG.md`)을 추가했습니다. (#8)
- MIT 라이선스(`LICENSE`)를 추가하고, Claude Code 플러그인 매니페스트(`av1batch`, `av1-progress`)에 `license` 를 적었습니다. (#8)
- `--detach`: 폴더 변환을 터미널·세션과 떨어진 백그라운드로 다시 띄웁니다. 그 실행이 폴더의 잠금을 잡고 로그를 열면 PID, 로그, 출력 파일(`.av1batch/run.out`) 위치를 보여 주고 0 으로 돌아옵니다. 그 전에 끝나면 그 실행의 출력과 종료 코드를 돌려줍니다. macOS 에서는 끝날 때까지 잠자기를 막습니다. SKILL.md 와 README 의 운영체제별 분리 실행 명령(`nohup`, `setsid`, `caffeinate`, `Start-Process`)을 이 옵션 하나로 바꿨고, Windows 에서 공백이 있는 경로가 둘로 갈리던 문제도 함께 없어졌습니다. (PR #20, #10)
- 폴더 변환 끝에 이번 실행의 결과를 한 줄로 남깁니다: `Result: N converted, M skipped, K failed; exit code C`. (PR #20, #9)
- VR 로 판별하면 그 이유를 로그에 `VR by name (...)` 또는 `VR by resolution (...)` 로 남깁니다. (PR #20, #17)

### 변경

- `av1batch.py` 와 `setup-windows.ps1` 을 skill 폴더 안 `skills/av1batch/scripts/` 로 옮겼습니다. `skills/av1batch` 폴더만 복사한 설치(`npx skills add`, 직접 복사)에서도 `AV1BATCH_SCRIPT` 없이 스크립트를 찾습니다. `SKILL.md` 는 자기 옆의 `scripts/av1batch.py` 를 쓰고, `AV1BATCH_SCRIPT` 가 있으면 전처럼 그 경로를 먼저 씁니다. 저장소 루트의 `av1batch.py` 는 옮긴 스크립트를 같은 인자로 실행하는 얇은 실행 파일로 남아, 저장소 폴더에서 `python av1batch.py ...` 와 루트의 `av1batch.py` 를 가리키는 `AV1BATCH_SCRIPT` 가 그대로 동작합니다. 점검 스크립트는 루트에 남기지 않았으므로 `.\skills\av1batch\scripts\setup-windows.ps1` 로 실행합니다. (#11)
- 이번 실행에서 실패한 파일이 하나라도 있으면 종료 코드 3 으로 끝납니다. 전에는 실패가 있어도 0 이었습니다. 종료 코드의 뜻(0, 1, 2, 3, 4, 130)을 README 와 SKILL.md 에 적었습니다. (PR #20, #9)
- `--try` 가 파일을 변환하지 못하면 1 대신 3 으로 끝납니다. 1 은 시작하지 못한 경우로만 씁니다. (PR #20, #9)
- `skills/av1batch/SKILL.md` 를 짧은 길잡이로 줄였습니다. 요청→명령 표, 안전 규칙(폴더는 `--dry-run` 먼저, 원본을 지우는 옵션은 사용자 확인 뒤 등), 보고 형식, 참고 문서 표만 남기고, 해당 요청이 올 때만 필요한 내용은 `skills/av1batch/references/` 의 `setup.md`(ffmpeg·설치·인코더 선택), `progress.md`(로그·`state.tsv`), `originals.md`(`originals.tsv`·원본 되돌리기), `duplicates.md`, `background-run.md`(`--detach` 의 다른 결과)로 옮겼습니다. 참고 문서마다 언제 읽을지를 `SKILL.md` 표에 적었고, 긴 문단은 항목으로 나눴습니다. 지시와 규칙은 빠진 것 없이 옮겼고, 본문의 가장 긴 줄은 1174자에서 300자 안쪽이 됐습니다. 실제 동작과 달랐던 설명도 함께 고쳤습니다: `state.tsv` 는 결과마다 행을 덧붙이므로 경로별 마지막 행은 기록된 최신 상태이고, 변환 수와 감소량은 `moved from ` 이 아닌 `done` 행으로 셉니다. `--find-dups` 는 영상은 바꾸지 않지만 보고서와 해시 캐시를 씁니다. 변환 중에 돌린 검색 결과는 잠정적이므로, 지울지 정할 때는 변환이 끝난 뒤 다시 검색합니다. `--limit` 은 변환에 성공한 파일 수를 셉니다. `--delete-vr-original` 은 `--delete-original` 과 함께 써야 합니다. 인코더 자동 선택은 실행을 시작할 때 한 번만 합니다. (#15)
- VR 이름 판별을 경로의 `vr` 부분 문자열에서, 따로 떨어진 `VR`(`[VR] …`, `_VR_`, `VR180`, 한글이 붙은 `한글VR영상` 포함)과 품번(`ABCVR-123`, `ABCVR123`, `sivr00123`, `VRKM-123`)으로 바꿨습니다. `DVR`, `driver`, `survival`, `DVR-123` 은 더 이상 VR 이 아닙니다. 해상도 조건은 그대로입니다. 그만큼 자동으로 원본을 보존하는 범위가 좁아져, 단어 안에 VR 이 묻힌 이름은 해상도 조건에도 맞지 않으면 `--delete-original` 에서 원본이 지워집니다. (PR #20, #17)

### 수정

- `--encoder auto` 가 NVENC 를 고른 실행에서 NVENC 가 받지 않는 4:2:2·4:4:4 원본이 `fail`(종료 코드 3)로 끝나던 문제. 이제 NVENC 인코딩이 ffmpeg 오류로 끝난 파일은 같은 실행 안에서 SVT 로 한 번 더 인코딩합니다(ffmpeg 에 `libsvtav1` 이 있을 때, 폴더 변환과 `--try` 모두). 로그에 `retrying with libsvtav1 (CPU)` 를 남기고, `encoder choice:` 줄에 이 대체를 적습니다. `--encoder nvenc` 로 정한 실행은 전처럼 대체하지 않습니다. SVT 는 4:2:0 만 인코딩하므로 그런 원본의 출력은 4:2:0 이 되고(색 정보가 줄고 비트 깊이는 10-bit 까지 유지), 이는 `--encoder svt` 에서도 전부터 같았습니다. 이제 그런 4:2:2·4:4:4 원본이 변환되면(`done`, `--try` 는 출력이 생긴 뒤) 로그에 `note: source pixel format ... is not 4:2:0` 을 남깁니다. 이 SVT 재시도는 ffmpeg `-xerror` 를 씁니다. ffmpeg 가 원본 디코딩 오류로 비정상 종료하면 `fail` 로 남기고 원본을 둡니다. 복사하는 스트림(오디오·자막)과 컨테이너의 손상을 모두 검사하지는 않습니다. ffmpeg 에 `libsvtav1` 이 없으면 NVENC 가 실패한 파일에 그 사실과 할 일(`--check-encoder`, `--retry-failed --encoder svt`)을 알립니다. 다시 시도한 인코딩이 실패하면 `FAIL` 줄이 마지막 시도의 로그(`.cpu.log`, `.svt.log`)를 가리키고, `state.tsv` 의 메모는 종료 코드와 그 로그의 끝부분입니다. (#28)
- 원본 헤더에 프레임 수가 없는 입력(MKV 등)에서 영상이 손상돼 일부가 빠진 출력이 `done` 으로 기록되고, `--delete-original` 이면 원본이 그 출력으로 교체되던 문제. `--encoder svt` 직접 지정과 NVENC 경로가 해당했습니다(자동 대체 SVT 는 위 `-xerror` 로 처리). 이제 변환본을 만든 마지막 성공 시도의 인코딩에서 ffmpeg 가 원본을 읽거나 디코딩하다 남긴 오류 줄이 있거나 그 줄을 끝까지 확인하지 못했으면, 변환은 하되 `--delete-original` 이어도 원본을 지우거나 교체하지 않고 제자리에 둡니다(VR 원본은 `--delete-vr-original` 이 없으면 전처럼 백업으로 갑니다). 오류 줄은 인코딩하는 동안 ffmpeg 의 출력에서 세므로 로그 파일을 다시 열지 못해도 판정이 바뀌지 않습니다. GPU 가 정상 10-bit H.264 를 디코드하지 못해 CPU 디코드로 넘어갈 때 ffmpeg 가 남기는 정해진 문구의 줄(`Hardware is lacking required capabilities`, `Failed setup for format cuda/cuarray: hwaccel initialisation returned error.`)은 세지 않습니다. 원본이 `.mkv` 라 이름이 겹치면 변환본은 `--try` 와 같은 규칙으로 `<이름>.av1.mkv` 가 됩니다. 기본 백업과 `--archive-dir` 는 전처럼 원본을 옮깁니다. 이 경우 로그에 `note: errors reading the source`(확인하지 못했으면 `... could not be checked`), `state.tsv` 의 `done` 메모에 `source_errors=… original=… output=…`, `originals.tsv` 에 `source`(제자리에 둔 경우), `Result:` 줄 괄호에 그 수를 남기고, 실패한 파일이 없으면 새 종료 코드 4 로 끝납니다. `--try` 도 같은 판정으로 알리고 4 로 끝납니다. 제자리에 둔 원본과 그 변환본은 `--collect-vr` 가 옮기지 않고 `--delete-dups` 가 지우지 않습니다. 다시 실행하면 그 파일을 변환하지 않고, 실행마다 시작 부분에 목록을 다시 보여 주며 기록된 경로에 파일이 없으면 그렇다고 적습니다. 진행 패널은 제자리에 둔 원본을 보관된 원본으로 셉니다. README 의 원본 되돌리기 명령은 `backup`·`archive` 기록에서만 진행합니다. 복사하는 스트림(오디오·자막)의 손상은 인코딩 중 디코딩하지 않으므로 잡지 못하고, GPU 디코드에서는 오류 줄을 남기지 않는 손상도 있습니다. (#31)
- NVENC 로 인코딩하는 실행(`--encoder auto` 가 NVENC 를 고르면 기본)에서 GPU 디코더가 오류 줄 없이 지나가는 손상(슬라이스 일부가 손상된 MKV, 마지막 영상 패킷이 잘린 TS 등)이 있는 원본을 `--delete-original` 이 변환본으로 교체하거나 지우던 문제. 이제 이번 실행이 지우거나 교체할 원본(VR 원본은 `--delete-vr-original` 이 있을 때만)은 NVENC 인코딩에서도 GPU 대신 CPU 로 디코드하고, 원래 GPU 로 디코드하던 파일이면 화면과 `av1batch.log` 에 `CPU decode (--delete-original): ...` 줄을 남깁니다(`--encoder svt`, `--no-hwdec`, MPEG-4 Part 2 처럼 원래 CPU 로 디코드하던 파일에는 없음). CPU 디코더가 오류 줄을 남기면 위 #31 과 같이 변환은 하되 원본을 제자리에 두고 `source_errors`, `originals.tsv` 의 `source`, 종료 코드 4, 다음 실행의 목록으로 알립니다. 원본을 지우지 않는 기본 백업, VR 원본 백업, `--try` 는 전처럼 GPU 로 디코드합니다. 독립 검증의 해상도가 고정된 합성 H.264·HEVC 대조군에서 정상 파일 변환본의 영상·오디오 스트림 해시는 출력이 있는 77쌍 모두 GPU 디코드 때와 같았고 MKV 파일 전체의 바이트는 77쌍 모두 달랐습니다(컨테이너 UID 등). 중간에 해상도가 바뀌는 H.264 TS 와 MPEG-2 입력은 영상 스트림 자체가 달라졌습니다(화질이 나빠진 증거는 없음). 인코딩 시간은 8-bit H.264·HEVC 에서 -3~+3% 바뀌고 4K HEVC 10-bit 에서 76%(독립 검증의 다른 측정에서 83%) 늘었습니다(RTX 4060, 드라이버 621.14, ffmpeg n9.1, 32 스레드 CPU). README 의 원본 삭제 안내 옆에 이 측정값으로 가는 링크와, `--try` 와 기본 백업은 GPU 로 디코드하므로 그 종료 코드 0 이 삭제 실행의 결과를 미리 보여 주지 않는다는 주의(지우기 전에는 `--try <파일> --no-hwdec`)를 붙였습니다. CPU 디코더도 오류 줄을 남기지 않는 손상(합성 영상 185개 중 52개, 대부분 HEVC)은 여전히 잡지 못하고 원본이 지워집니다. ffmpeg 의 `-err_detect`, `-xerror`, `-max_error_rate`, `h264_cuvid` 등은 GPU 디코드에서 이 손상을 드러내지 못했습니다. 실제 GPU 테스트는 정상 MKV 가 제자리에서 변환본으로 바뀌는 것도 확인합니다. (#34, #38)
- Windows 에서 Ctrl+C 로 중단하면 1 로 끝나고 임시 출력(`.av1tmp.mkv`)과 `--try` 의 0바이트 결과 파일이 남던 문제. 이제 130 으로 끝나고 둘 다 지웁니다. 남은 경우(`--try` 의 표지 추출 중 중단)는 아래 #21 항목입니다. (PR #20)
- 표지 그림(attached_pic)이 든 파일을 `--try` 로 변환할 때 표지를 추출하는 도중 Ctrl+C 로 중단하면 0바이트 결과 파일과 임시 출력(그리고 빈 로그)이 남고, 다시 실행하면 `<이름>.av1 (2).mkv` 가 되던 문제. 이제 표지는 결과 이름을 예약하기 전에 임시 폴더로 추출하므로, 그때 중단하면 130 으로 끝나고 이 실행은 `av1batch-trial` 폴더에 아무 파일도 만들지 않습니다(같은 이름의 기존 파일은 그대로). 다시 실행하면 `<이름>.av1.mkv` 가 됩니다. 폴더 변환은 이 시점에 결과 이름을 예약하지 않고 임시 출력도 아직 없어, 원본 옆에 파일이 남지 않는 것을 테스트로 확인했습니다(바꾸지 않음). (#21)
- 1,000,000 바이트 이하인 영상 파일이 아무 표시 없이 폴더 변환에서 빠지던 문제. 기준은 그대로 두고, `--dry-run` 과 실제 실행이 `N files to process` 줄 아래에 `N video files of 1,000,000 bytes or less left out` 줄을, `Result:` 줄 괄호 안에 `N files of 1,000,000 bytes or less left out` 을 남깁니다. `state.tsv` 에 `done` 으로 기록된 원본과 같은 경로의 `.mkv` 출력과 마지막 상태가 `done` 이나 `skip_` 으로 시작하는 파일은 세지 않습니다(`--collect-vr` 로 옮겨진 출력은 셀 수 있습니다). 기준을 옵션으로 바꾸는 일은 하지 않았습니다. (#27)
- `--delete-dups` 실행이 도는 중에 같은 폴더에서 `--find-dups`(또는 `--dry-run --delete-dups`)를 돌리면 지운 사본이 적힌 `duplicates.tsv` 가 새 리포트로 덮어써지던 문제. 이제 리포트에 지운 사본(결과 `deleted`)이 있고 다른 실행이 그 폴더의 잠금을 잡고 있으면, 검색은 리포트를 그대로 두고 종료 코드 1 로 멈춥니다. 잠금을 확인하려고 잠깐 잡았다 놓으므로, 바로 그 순간 시작한 실행은 "Another av1batch run" 으로 끝날 수 있습니다. 리포트에 지운 사본이 없으면(삭제 없이 변환만 하는 중) 전처럼 잠정 리포트를 씁니다. 무엇을 지우고 무엇을 남겼는지는 전부터 덧붙이기만 하는 `state.tsv`(`dup_deleted` 행, 메모 `same as <남긴 파일>`)와 `av1batch.log`(`dup: deleted ...`, `dup: kept ...`)에 남았습니다. 리포트가 새로 써져도 이 기록이 남는다는 것을 README 와 `references/duplicates.md`, `references/progress.md` 에 적었습니다. (#29)
- 같은 폴더에서 두 실행이 겹치면 `--detach` 의 실패 화면에 다른 실행의 PID 와 `Result: … exit code 0` 줄이 섞여 나와, 실패한 실행이 성공한 것처럼 읽히던 문제. 이제 `--detach` 가 띄운 백그라운드 실행은 `run.out` 에 쓰는 줄마다(파이썬이 쓰는 화면 출력과 오류 메시지) 머리 줄의 토큰을 `[<토큰>] ` 으로 붙이고, 실패 화면은 그 토큰이 붙은 줄만 태그를 떼고 보여 줍니다. 두 실행의 줄은 전처럼 모두 `run.out` 에 남습니다. 그 토큰이 붙은 줄이 하나도 없으면 그렇다고 적습니다. `av1batch.log` 는 바뀌지 않습니다. (#22)
- `setup-windows.ps1` 이 출력한 다음 명령(설치 명령, 인코더 점검 명령)을 PowerShell 에 붙여 넣으면, 경로에 `$이름` 이나 백틱이 있을 때 PowerShell 이 그것을 변수와 이스케이프로 읽어 다른 경로가 되던 문제. 이제 PowerShell 용 명령은 경로를 작은따옴표로 감싸고 경로 안의 작은따옴표(PowerShell 이 따옴표로 읽는 둥근 따옴표 포함)는 두 번 씁니다. 작은따옴표는 cmd.exe 에서 인용 부호가 아니므로, 그 아래 줄에 cmd.exe 용 같은 명령을 전처럼 큰따옴표로 `(in cmd.exe: ...)` 로 함께 출력합니다. (#25)
- 백업 위치에 같은 이름의 파일이 있어 실패로 기록한 파일의 로그 줄이 `skip:` 으로 남던 문제. 이제 `FAIL:` 입니다. (PR #20)

## 0.3.0 - 2026-12-11

`0.3.0` 은 매니페스트에 처음 적힌 버전입니다(fb2d54e). 그 전에는 버전 번호, 태그, 릴리스 기록이 없으므로 첫 커밋(014f633, 2026-11-13)부터 PR #7 병합(837ac9b, 2026-12-11)까지를 이 항목에 모았습니다.

### 추가

- 동영상 폴더를 AV1(MKV)로 일괄 변환하는 `av1batch.py` 와 Claude Code·Codex CLI 용 스킬(`skills/av1batch`)을 처음 올렸습니다. NVENC·SVT-AV1 인코딩, 샘플로 압축률 미리 예측, 변환 결과를 검증한 뒤에만 원본 이동·삭제(VR 원본 보존), 백업 원본을 다른 드라이브로 옮기기, VR 파일명 기준 묶음 처리, 중복 파일 보고·삭제, `state.tsv` 로 이어하기, STOP 파일로 중지를 지원합니다. Windows·WSL·Linux·macOS 에서 실행합니다. (014f633)
- MKV 첨부파일(글꼴 등)과 커버를 옮기고, 검증에 첨부파일·커버 수, 10-bit 이상 유지, HDR·BT.2020 색 태그 유지를 더했습니다. (d25d45d)
- 현재 파일, 진행률, 남은 시간을 보여 주는 Claude Code 진행 패널 플러그인 `av1-progress` 를 추가했습니다. Windows·WSL·Linux 에서 동작합니다. (2b114d1)
- `--encoder auto`(기본)는 생성한 시험 화면을 짧게 인코딩해 NVENC 를 고르고, 안 되면 SVT 를 고르며, 이유를 로그에 남깁니다. `--check-encoder` 로 진단합니다. (52b5d23, PR #7, #4)
- 실행 끝의 공간 보고에서 영상 크기 감소량, 원본의 행방(삭제·보관·아카이브), 드라이브별 여유 공간 변화(예상과 측정값)를 따로 보여 줍니다. 진행 패널도 같은 구분으로 표시합니다. (52b5d23, 70dc846, PR #7, #2)
- 변환마다 원본 위치를 `.av1batch/originals.tsv` 에 남기고, 아카이브 결과를 따라 갱신합니다. README 에 이 기록을 읽어 원본을 되돌리는 PowerShell·sh 명령을 실었습니다. (70dc846, f44d859, f07eb96, PR #7)
- `--try FILE`: 고른 파일 하나만 옆의 `av1batch-trial` 폴더에 새 이름으로 시험 변환합니다. 원본과 기존 파일은 건드리지 않고, `--dry-run` 과 함께 쓰면 아무것도 쓰지 않습니다. (fb2d54e, f07eb96, PR #7, #3)
- `setup-windows.ps1`: Python 3.8 이상, ffmpeg(AV1 인코더 포함)·ffprobe 가 실행되는지 점검하고, `-Install` 을 줄 때만 빠진 것을 winget 으로 설치합니다. (fb2d54e, f07eb96, PR #7)
- 저장소를 Claude Code·Codex CLI 플러그인으로 설치할 수 있게 매니페스트(`.claude-plugin`, `.codex-plugin`, `.agents/plugins`)를 추가했습니다. (fb2d54e, PR #7)
- 한·영 README 첫 화면에 원본을 보존하는 빠른 시작을 실었습니다. (52b5d23, fb2d54e, PR #7, #3)

### 변경

- VR 묶음의 폴더 이동은 `--collect-vr` 를 줄 때만 합니다. (52b5d23, PR #7, #3)
- `--dry-run` 은 상태 폴더를 만들지 않습니다. (52b5d23, PR #7)
- 원본 이동용 PowerShell 의 제한 시간을 6시간 고정에서 파일 크기 기준으로 바꿨습니다. 처음에는 크기 ÷ 10 MB/s + 10분이었고(5ecf469), 복사한 뒤 다시 읽어 확인하게 되면서 복사와 재확인을 각각 10 MB/s 로 잡아 2 × 크기 ÷ 10 MB/s + 10분이 됐습니다(06d73d2).

### 수정

- PowerShell 호출이 응답 없이 멈추면 실행 전체가 막히던 문제. (5ecf469)
- 멈춘 ffmpeg 를 기다리기만 하던 문제. 진행 줄의 프레임 번호가 10분 동안 그대로면 종료하고 다음 파일로 넘어갑니다. (ded3d8a)
- 헤더 프레임레이트가 29 인 29.97fps 원본에서 프레임 약 3%가 버려지던 문제. (5d93f3e)
- Windows 에서 하위 폴더 파일의 경로 키가 어긋나 첫 인코딩에서 멈추던 문제. (d25d45d)
- 진행 패널이 실행 중인 변환을 멈춘 것으로 보이고 파일 진행률을 읽지 못하던 문제. (20337aa)
- Windows 에서 읽기 전용 원본을 지우지 못해 실행이 멈추던 문제. (7c8877a)
- 백업·보관·중복 삭제에서 파일을 잃을 수 있던 경우들: 기존 백업 덮어쓰기, `--archive-dir` 와 `--backup-dir` 가 같은 폴더일 때, 중복 검사 중인 파일 자신을 결과로 잡던 문제, 백업 이동 경합, 이름만 같은 중복 판정, 하위 junction 보관. (8d17f8b, eb28ad1)
- 출력 이름 변경이 실패하면 원본이 백업에만 남던 문제. 원본을 제자리로 되돌리고 실패로 기록합니다. (41b67c2)
- 삭제는 검사한 바로 그 파일일 때만 하고, 중복 삭제 직전에는 캐시가 아니라 파일을 다시 읽어 확인합니다. 두 번 변환된 출력도 기록된 결과임을 확인한 뒤에만 하나를 지웁니다. (06d73d2, 314f42a, 2d21170)
- 한국어 Windows(CP949 기본 환경)에서 ffmpeg·ffprobe 출력을 읽지 못하던 문제. (f07eb96, PR #7)
