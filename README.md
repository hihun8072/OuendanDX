# OuendanDX (`Ouendan 1 in Ouendan 2`)

**한국어** | [English](#english)

*오쓰! 싸워라! 응원단 (Osu! Tatakae! Ouendan)* (1편, `AOSJ`)의 전체 싱글플레이 콘텐츠를 *불타라! 열혈 리듬혼 오쓰! 싸워라! 응원단 2 (Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2)* (2편, `AO2J`) 엔진으로 이식하는 순수 Python ROM 빌더입니다.

> **참고:** 이 저장소에는 원본 게임 ROM이나 저작권이 있는 에셋이 포함되어 있지 않습니다. 사용자가 합법적으로 직접 덤프한 원본 NDS ROM 2종을 입력해 패치 ROM을 생성합니다.

---

## 주요 특징

- **순수 Python 표준 라이브러리:** 외부 패키지 설치 불필요 (**Python 3.10+**).
- **1편 전체 콘텐츠 이식:**
  - 전 15개 스테이지 × 4개 난이도(총 60개 채보) + 튜토리얼 + 방치 데모(`demo00`/`demo01`)
  - 전체 BGM 스트림·히트/컷신/클리어/도움 요청 효과음·엔딩 컷신 주제가·난이도 선택 음성
  - 부트 로고, 타이틀 화면, 스테이지별 인트로/진행/클리어/게임오버 컷신, 챕터 해금 컷신, 엔딩 및 엔드롤
  - 1편 3D 응원단 캐릭터 모델 및 애니메이션, 인게임 노트·콤보·판정·불꽃·컷인 텍스처
  - 1편 숫자 폰트, 메인 메뉴·난이도 선택·스테이지 선택·결과 화면·등급 화면(12등급 체계) UI
  - 1편 감각 복원: 부트 안내 스킵, 무표시 EEPROM 저장, 단방향 오디오 클럭 싱크, 전주 스킵(인트로 스킵) 지원
- **일본어판 / 한국어 패치판 자동 감지:** 입력 `--o1` ROM의 에셋을 분석해 일본어판(`JP`)과 한국어 패치판(`KR`)용 3D/2D HUD 변환을 자동으로 분기합니다.

---

## 요구 사항

- **Python 3.10 이상** (외부 의존성 0개)
- 직접 덤프한 원본 Nintendo DS ROM 2개:
  1. *Osu! Tatakae! Ouendan* (`AOSJ` — 일본어 원본 또는 한국어 패치 적용 ROM)
  2. *Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2* (`AO2J` — 일본어 원본)

### 검증된 입력 ROM

빌더는 입력 ROM의 게임코드(`AOSJ` / `AO2J`)를 필수 검증하며, SHA-256이 아래 검증된 덤프와 다를 경우 경고만 출력하고 빌드를 계속 진행합니다(트림 ROM 및 커스텀 패치 호환).

| 구분 | 게임코드 | 파일 크기 | SHA-1 | SHA-256 |
| --- | :---: | ---: | --- | --- |
| Ouendan 1 (JP) | `AOSJ` | `67,108,864 B` (64 MB) | `f3b94b69e52ec935711521bbe6b7d9f9f3e6a3cb` | `729b8676a150a064cd83a22cf34aeeafc71f0cb90e5ed7a39e1ab87d45bb26db` |
| Ouendan 1 (KR 패치판) | `AOSJ` | `66,878,056 B` (~63.78 MB) | `fac272a4428505931467b740ad953c98ead15224` | `036fa395701878a4e36f118ac4796f6419f428b578756527b475a726d6a9fb31` |
| Ouendan 2 (JP) | `AO2J` | `134,217,728 B` (128 MB) | `aaa518e816fff9d9b878c8a9e0ee242a6cdc8697` | `22c81d400ef0713638ee6d8a6a24a19ab3fcb76239117896c6ea9a5cfa83dd03` |

---

## 사용 방법

### CLI 인자

| 인자 | 설명 | 기본값 |
| --- | --- | --- |
| `--o1` | 응원단 1편 ROM 경로 (`AOSJ`, JP 또는 KR 패치판) | `Osu! Tatakae! Ouendan (J).nds` |
| `--o2` | 응원단 2편 ROM 경로 (`AO2J`, JP) | `Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds` |
| `--output` | 생성할 출력 `.nds` ROM 경로 (상위 폴더 자동 생성) | `Ouendan1_in_Ouendan2.nds` |

### macOS / Linux

```bash
# 일본어판 빌드
python3 tools/build_port.py \
  --o1 "Osu! Tatakae! Ouendan (J).nds" \
  --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" \
  --output "out/Ouendan1_in_Ouendan2.nds"

# 한국어 패치판 빌드 (KR 에셋 자동 감지)
python3 tools/build_port.py \
  --o1 "Osu! Tatakae! Ouendan (K).nds" \
  --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" \
  --output "out/Ouendan1_KR_in_Ouendan2.nds"
```

### Windows (PowerShell / CMD)

```powershell
# 일본어판 빌드 (py -3 또는 python 사용)
py -3 tools/build_port.py --o1 "Osu! Tatakae! Ouendan (J).nds" --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" --output "out/Ouendan1_in_Ouendan2.nds"

# 한국어 패치판 빌드 (KR 에셋 자동 감지)
python tools/build_port.py --o1 "Osu! Tatakae! Ouendan (K).nds" --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" --output "out/Ouendan1_KR_in_Ouendan2.nds"
```

---

## 알려진 제한사항 (Known Limitations)

- **2편 전용 메뉴/UI 일본어 잔존 (KR 빌드):** 옵션, 리플레이, 갤러리, 일시정지/게임오버 버튼 등 2편 고유 메뉴 및 폰트는 일본어 원본이 유지됩니다.
- **난이도 선택 화면 서브 단원:** 난이도 선택 화면의 3D 캐릭터는 리더 단원 단독 구도로 표시되며, 서브 단원 2명 추가는 현재 보류 상태입니다.
- **갤러리 해금 연출 썸네일:** 옵션 > 갤러리의 해금 연출 다시보기 썸네일은 2편 기본 썸네일이 표시됩니다(대성공 풀스크린 CG 메뉴는 비활성화되어 있습니다).
- **월드맵:** 1편 2D 맵 대신 2편 3D 월드맵 구조가 유지됩니다.

---

## 크레딧 및 면책 조항

- **원작:** *Osu! Tatakae! Ouendan* & *Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2* © iNiS / Nintendo.
- **1편 한국어 패치 원작자:** https://nostalgic-shelter.tistory.com/7
- **면책 조항:** 본 프로젝트는 비상업적 팬 제작 도구이며 iNiS 또는 Nintendo와 무관합니다. 본 저장소는 어떠한 게임 ROM이나 저작권 파일도 배포하지 않으며, 사용자가 합법적으로 소유·덤프한 ROM 파일로만 사용해야 합니다.
- **라이선스:** 이 저장소의 빌더 소스 코드는 [MIT License](LICENSE)로 배포됩니다.

---

<a id="english"></a>
# English

**OuendanDX** is a pure-Python ROM builder that ports the full single-player experience of *Osu! Tatakae! Ouendan* (O1, `AOSJ`) onto the *Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2* (O2, `AO2J`) Nintendo DS engine.

> **Note:** No copyrighted game assets or ROMs are included in this repository. You must supply your own legally dumped NDS ROMs.

## Features

- **Zero external dependencies:** Pure Python standard library (**Python 3.10+**).
- **Complete O1 single-player port:**
  - All 15 stages × 4 difficulties (60 charts) + tutorial + attract-mode demos (`demo00`/`demo01`)
  - Full BGM streams, hit/cutscene/clear/help-call SE, ending cutscene theme, and difficulty-select voices
  - Boot logo, title screen, stage intro/mid/clear/game-over cutscenes, chapter unlock cutscenes, ending, and credits
  - O1 3D cheerleader models & animations, gameplay note/combo/judgment/fire/cut-in textures
  - O1 number fonts, main menu, difficulty select, stage select, result screen, and 12-rank screen UI
  - O1-faithful behavior: boot notice skip, silent EEPROM saving, unidirectional audio clock sync, and intro skip
- **Automatic JP / KR localization detection:** Automatically detects JP vs. Korean-patched `--o1` ROMs and applies localized 3D/2D HUD conversions when appropriate.

## Requirements & Verified Input ROMs

- **Python 3.10+** (no third-party packages required)
- Legally dumped `AOSJ` (O1) and `AO2J` (O2) `.nds` ROMs

The builder strictly verifies NDS GameCodes (`AOSJ` for `--o1`, `AO2J` for `--o2`). If a file's SHA-256 differs from the verified dumps below, it prints a warning and continues so trimmed or custom-patched ROMs remain supported.

| ROM | GameCode | Size | SHA-1 | SHA-256 |
| --- | :---: | ---: | --- | --- |
| Ouendan 1 (JP) | `AOSJ` | `67,108,864 B` (64 MB) | `f3b94b69e52ec935711521bbe6b7d9f9f3e6a3cb` | `729b8676a150a064cd83a22cf34aeeafc71f0cb90e5ed7a39e1ab87d45bb26db` |
| Ouendan 1 (KR patch) | `AOSJ` | `66,878,056 B` (~63.78 MB) | `fac272a4428505931467b740ad953c98ead15224` | `036fa395701878a4e36f118ac4796f6419f428b578756527b475a726d6a9fb31` |
| Ouendan 2 (JP) | `AO2J` | `134,217,728 B` (128 MB) | `aaa518e816fff9d9b878c8a9e0ee242a6cdc8697` | `22c81d400ef0713638ee6d8a6a24a19ab3fcb76239117896c6ea9a5cfa83dd03` |

## Usage

### Arguments

- `--o1`: Path to Ouendan 1 ROM (`AOSJ`, JP or KR-patched)
- `--o2`: Path to Ouendan 2 ROM (`AO2J`, JP)
- `--output`: Output `.nds` ROM path (parent directories are created automatically)

### macOS / Linux

```bash
# Japanese build
python3 tools/build_port.py \
  --o1 "Osu! Tatakae! Ouendan (J).nds" \
  --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" \
  --output "out/Ouendan1_in_Ouendan2.nds"

# Korean-patched build (auto-detected from --o1)
python3 tools/build_port.py \
  --o1 "Osu! Tatakae! Ouendan (K).nds" \
  --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" \
  --output "out/Ouendan1_KR_in_Ouendan2.nds"
```

### Windows

```powershell
# Japanese build (using py -3 or python)
py -3 tools/build_port.py --o1 "Osu! Tatakae! Ouendan (J).nds" --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" --output "out/Ouendan1_in_Ouendan2.nds"

# Korean-patched build (auto-detected from --o1)
python tools/build_port.py --o1 "Osu! Tatakae! Ouendan (K).nds" --o2 "Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2 (J).nds" --output "out/Ouendan1_KR_in_Ouendan2.nds"
```

## Known Limitations

- **O2-only menus remain in Japanese (KR builds):** O2-exclusive UI (Options, Replay, Gallery, Pause/Game Over buttons, and system bitmap fonts) remain in Japanese.
- **Difficulty select side cheerleaders:** The difficulty selection screen displays the solo leader 3D model; adding the two side squad members is currently deferred.
- **Gallery unlock cutscene thumbnails:** Gallery interlude replay thumbnails still use O2's default thumbnails (O2 full-screen bonus CG replay is disabled).
- **World map:** Uses the O2 3D world map structure rather than O1's 2D map.

## Credits & Disclaimer

- **Original Games:** *Osu! Tatakae! Ouendan* & *Moero! Nekketsu Rhythm Damashii Osu! Tatakae! Ouendan 2* © iNiS / Nintendo.
- **Ouendan 1 Korean Translation Patch:** https://nostalgic-shelter.tistory.com/7
- **Disclaimer:** This is an unofficial, non-commercial fan tool not affiliated with iNiS or Nintendo. It does not include or distribute any ROMs or copyrighted assets. Use only with your own legally dumped ROMs.
- **License:** Builder source code is licensed under the [MIT License](LICENSE).
