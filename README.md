# edu-web-pacs (DermaPACS-Edu)

- 저장소: https://github.com/reperst213/edu-web-pacs
- 서비스: http://s.jedutools.io:50076
- 시연 영상: https://drive.google.com/file/d/1uYwnveyykMznognstcTgqmhpd0dEaYYL/view?usp=sharing (3분 30초)

피부경(dermoscopy) 컬러 DICOM을 등록·조회·처리·검토하는 **교육용 웹 PACS**입니다.
특화 기능은 "ROI 특징 기반 유사 병변 검색 + 근거 비교 카드"입니다.
초급프로젝트 PBL Term Project (마감 2026-12-15 23:59).

> **교육용 모의 케이스 · 진단용 아님.** 모든 수치와 검색 결과는 교육용이며 실제 진단이나 임상 성능을 뜻하지 않습니다.

## 팀원

| 번호 | 이름 | 역할 | GitHub |
| --- | --- | --- | --- |
| 팀원 1 | 조은보 (팀장) | 플랫폼 · 권한 · 배포 | [reperst213](https://github.com/reperst213) |
| 팀원 2 | 장수희 | 데이터 · 케이스 · 기록 | [couldbe3](https://github.com/couldbe3) |
| 팀원 3 | 조서린 | 뷰어 · 영상처리 | [seorin-cho](https://github.com/seorin-cho) |
| 팀원 4 | 장민성 | 검토 흐름 · 특화 기능 | [123ontr123-wq](https://github.com/123ontr123-wq) |

## 처음 실행하기

1. 저장소를 clone합니다.
   ```bash
   git clone https://github.com/reperst213/edu-web-pacs.git
   cd edu-web-pacs
   ```
2. uv를 설치합니다 (macOS: `brew install uv` 또는 `curl -LsSf https://astral.sh/uv/install.sh | sh`, Windows: `winget install --id=astral-sh.uv -e`).
3. 의존성을 설치합니다. Python 3.12가 없으면 uv가 내려받습니다.
   ```bash
   uv sync
   ```
4. 설정 파일을 만듭니다.
   ```bash
   cp .env.example .env      # Windows: copy .env.example .env
   ```
   `APP_MODE=local` 그대로 두면 로그인 없이 개발할 수 있습니다.
5. 실행과 테스트를 확인합니다.
   ```bash
   uv run streamlit run app.py   # 브라우저에서 http://localhost:8080
   uv run pytest -q
   ```
   사이드바에서 역할(등록 담당자·검토자·관리자)을 바꾸면 메뉴가 달라집니다.

## 실행·테스트

```bash
uv run streamlit run app.py   # http://localhost:8080 (포트는 .streamlit/config.toml)
uv run pytest -q              # 평소 테스트. 실제 Firestore 테스트는 건너뜀
FIRESTORE_TEST=1 uv run pytest -q tests/test_repository_contract.py   # 실제 Firestore 공통 시험
```

- `APP_MODE=local`: 로그인 없이 사이드바에서 역할을 고르고, 메모리 저장소를 씁니다 (앱을 끄면 사라짐).
- `APP_MODE=firebase`: P0에서 로그인해야 메뉴가 열립니다. `.env`에 `GOOGLE_APPLICATION_CREDENTIALS`(키 전체 경로)와 `FIREBASE_WEB_API_KEY`가 있어야 합니다. 키 경로가 비었거나 틀리면 화면에 원인 문장이 나옵니다.
- `FIRESTORE_TEST=1` 시험은 `test_` 접두어 컬렉션에 쓰고 끝나면 지웁니다. 운영 데이터는 건드리지 않지만, 같은 프로젝트에 쓰므로 필요할 때만 돌립니다.

### 로컬 firebase 모드와 영상 파일

- 로컬 `APP_MODE=firebase`는 서버와 같은 Firestore를 쓰지만, 영상·결과 파일은 서버 `DATA_DIR`(`/srv/dermapacs/data`)에만 있습니다.
  그래서 로컬에서는 케이스·목록·메모는 보이고, 영상을 열면 "원본 파일이 없습니다"가 나오는 것이 정상입니다.
- 영상 표시·처리·뷰어·유사 병변 확인은 배포 주소(http://s.jedutools.io:50076)에서 합니다. 로컬 `DATA_DIR`은 `APP_MODE=local` 개발이나 시드를 직접 넣을 때만 씁니다.

## 설정 (`.env`)

| 항목 | 예 | 설명 |
| --- | --- | --- |
| `APP_MODE` | `local` / `firebase` | local이면 로그인 생략(사이드바에서 역할 선택) + 메모리 저장소 |
| `DEV_ROLE` | `reviewer` | 로컬 모드의 기본 역할 |
| `FIREBASE_WEB_API_KEY` | (팀장에게 1:1로 받음) | Firebase 로그인용 |
| `GOOGLE_APPLICATION_CREDENTIALS` | `/Users/본인계정/.config/edu-web-pacs/sa-이름.json` | 서비스 계정 키 전체 경로 (저장소 밖) |
| `DATA_DIR` | `./data_local` | 원본·결과·특징 파일 위치 |
| `DEPLOY` | `0` / `1` | JCloud에서는 1 (local 모드로 시작되지 않음) |

`.env`, `secrets/`, 데이터 파일은 **절대 커밋하지 않습니다** (`.gitignore`에 있음).
AI 도구 설정(`.claude/settings.json`, `.codex/config.toml`)의 읽기 차단은 실수 방지용이며, 스크립트가 파일을 직접 여는 경우는 막지 못합니다. 키와 `.env` 내용은 AI에 붙여 넣지 않습니다.

### 서비스 계정 키는 저장소 밖에

서비스 계정 키(JSON)가 있으면 데이터베이스 전체를 읽고 쓸 수 있습니다. 그래서 저장소 폴더 **밖**에 둡니다. 저장소 안에 두면 채팅 앱(Claude 앱, ChatGPT 등)에 폴더를 연결할 때 함께 노출될 수 있습니다.

```bash
# Mac (Windows는 C:\Users\본인계정\.config\edu-web-pacs\ 에 둔다)
mkdir -p ~/.config/edu-web-pacs && chmod 700 ~/.config/edu-web-pacs
mv ~/Downloads/<받은키>.json ~/.config/edu-web-pacs/sa-이름.json
chmod 600 ~/.config/edu-web-pacs/sa-이름.json
```

그리고 `.env`의 `GOOGLE_APPLICATION_CREDENTIALS`에 그 **전체 경로**를 적습니다 (`~`는 쓰지 않음).
`secrets/` 폴더는 쓰지 않지만, 실수로 넣어도 Git(`.gitignore`)과 AI 도구(`.claude/settings.json`, `.codex/config.toml`)가 막도록 규칙은 남겨 둡니다.

## 폴더 구조

```text
app.py            진입점 · 역할별 메뉴 (팀원 1)
pages/            화면 P0~P9 (파일 맨 위에 담당자 표시)
ui/               공통 화면 부품 (팀원 1)
services/         서비스 계층 · 권한 검사 · 상태 전이 (공통 타입은 services/types.py)
repositories/     저장소 인터페이스 · Firestore/메모리 구현 (팀원 2)
core/             순수 함수: 영상 입출력, 알고리즘, ROI, 특징 (Firebase·Streamlit 없음)
storage/          파일 저장 규칙 (팀원 2)
scripts/          데이터 선별·시드·특징 생성·정합성 점검·백업
experiments/      알고리즘·특화 기능 비교 실험
tests/            pytest
deploy/           JCloud systemd 서비스 파일
data_manifest/    선별 데이터 목록 CSV (데이터 자체는 팀 드라이브)
docs/             AI 사용 기록, 보고서용 그림
```

## 협업 규칙 (요약)

- 모든 변경은 Issue → 브랜치(`feat/<번호>-<설명>`) → PR → 리뷰 짝 승인 → 병합.
- PR에는 테스트 결과와 AI 사용 내용을 적습니다 (템플릿 있음). `docs/ai_usage/PR-번호.md` 파일을 만듭니다 (견본 `docs/ai_usage/README.md`).
- 남의 담당 파일은 직접 고치지 않고 Issue를 남깁니다.
- `st.session_state` 키 접두어: `auth.`(1), `case.`(2), `viewer.`(3), `review.`·`search.`(4).

## Firebase 설정 (팀원 1)

- Authentication: 이메일/비밀번호 로그인 사용.
- 이메일 가입 기능은 꺼 두었고, 계정은 `scripts/create_users.py`로만 만듭니다.
- Cloud Firestore: 위치 asia-northeast3(서울). 보안 규칙은 `firestore.rules`(전면 거부), 색인은 `firestore.indexes.json`.
- 앱은 서버에서 Admin SDK로만 Firestore에 접근하고, 권한 검사는 `services/permissions.py`가 합니다.
- 복합 색인 15개를 콘솔에 만들어 두었고, `firestore.indexes.json`과 같습니다. 색인을 바꿀 때는 콘솔과 파일을 같이 고칩니다.

| 컬렉션 | 개수 | 필드 (모두 마지막에 정렬 필드) | 쓰는 곳 |
| --- | --- | --- | --- |
| `cases` | 11 | `registered_by` / `assignee_uid` / `status` / `body_site` 조합 + `registered_at` 내림차순 | P1·P2·P8 목록 (`cases.search_cases`) |
| `audit_logs` | 3 | `action` / `result` / `actor_uid` + `at` 내림차순 | P8 감사 로그 필터 |
| `notes` | 1 | `case_id` + `created_at` 오름차순 | 메모 패널 |

색인이 없으면 화면에 `FailedPrecondition`(색인 없음)이 납니다. 백업에는 색인이 들어가지 않으므로 새 프로젝트에 복구할 때는 위 표대로 다시 만듭니다.

### 테스트 계정

테스트 계정은 LMS 제출 정보 참고.

| 역할 | 개수 | 용도 |
| --- | --- | --- |
| 등록 담당자 | 1 | 케이스 등록·보완 재제출 |
| 검토자 | 2 | 배정받아 검토 / 미배정 케이스 접근 거부 시험 |
| 관리자 | 1 | 배정·재오픈·역할 변경·감사 로그 |

비밀번호는 README·코드에 적지 않고 팀장이 1:1로 알려 줍니다. 계정은 팀장이 만듭니다.

```bash
uv run python scripts/create_users.py --dry-run   # 무엇을 만들지만 출력
uv run python scripts/create_users.py             # 비밀번호를 입력받아 Auth 계정 + users/{uid} 생성
```

다시 실행해도 안전합니다 (이미 있는 계정은 비밀번호를 그대로 두고 역할만 맞춤).

## 시연 데이터 넣기 (팀원 2 · 서버에서)

시연용 모의 케이스 20개(사진 204장)를 Firestore와 `DATA_DIR`에 넣습니다. **cases가 비어 있을 때만** 들어가고, 하나라도 있으면 멈춥니다 (번호가 MC-0021부터 이어지는 것을 막음). 테스트 계정(위 `create_users.py`)이 먼저 있어야 합니다.

1. 사진 올리기 (내 PC → 서버). `data_manifest/subset.csv`에서 `demo_case_no`가 1~20인 204장을 `image_name` 그대로(`ISIC_….dcm`) 한 폴더에 모아 둡니다. 서버 접속 정보는 팀장이 1:1로 알려 줍니다.
   - 원본 받기: ISIC 2020 공식 페이지(https://doi.org/10.34970/2020-DS01) Training Data의 "DICOM Corrected (23.0GB)" zip
   - `uv run python scripts/select_subset.py extract --zip <zip> --out <폴더>` → `subset.csv`의 1,260장만 꺼냅니다(시연 204장 포함)
   - 압축을 이미 푼 `train/` 폴더가 있으면 꺼내지 않고 시연 204장만 골라 올립니다:
     ```bash
     python3 -c "import csv; [print(r['image_name'] + '.dcm') for r in csv.DictReader(open('data_manifest/subset.csv', encoding='utf-8')) if r['demo_case_no']]" > demo_files.txt
     rsync -av --files-from=demo_files.txt <train 폴더>/ <서버>:~/demo_photos/
     ```
   ```bash
   rsync -av --progress <사진 폴더>/ <서버>:~/demo_photos/
   ```
2. 무엇을 넣을지 확인 (Firestore 연결·계정·사진 204장을 확인하고 아무것도 쓰지 않음)
   ```bash
   cd /srv/dermapacs/app
   uv run python scripts/seed_demo.py --images-dir ~/demo_photos --dry-run
   ```
3. 넣기
   ```bash
   uv run python scripts/seed_demo.py --images-dir ~/demo_photos
   ```
   상태는 앱과 같은 `review.transition()`으로 바꿉니다. 접수 5 · 배정 5 · 검토 중 5 · 완료 5 (#113)입니다.
4. 정합성 확인 (문제 0건이면 종료 코드 0)
   ```bash
   uv run python scripts/reconcile.py                      # --json 파일경로 로 보고서 저장
   ```
5. 백업 (저장소 밖 폴더만 받음)
   ```bash
   uv run python scripts/backup.py --out ~/dermapacs-backups
   ```
   백업 파일은 서버와 팀장 PC 두 곳에 두고, 지난 파일은 최신 2개만 남깁니다. 다시 넣은 직후와 최종 배포 직전에 백업합니다.

## 유사 병변 검색 데이터 (팀원 4 · PC에서 만들어 서버로)

P6 유사 병변 검색은 미리 만든 검색 대상 썸네일과 특징 파일을 읽습니다. 서버 RAM이 2GB라 서버에서는 만들지 않고, 원본이 있는 PC에서 만들어 결과만 올립니다.

| 파일 | 위치 | 내용 |
|---|---|---|
| 썸네일 | `DATA_DIR/thumbs/{image_name}.jpg` | 검색 대상 1,073장, 긴 변 512px JPEG |
| 특징 파일 | `DATA_DIR/features/search_index.npz` | 75차원 특징 + 메타데이터 + `ALGO_VERSION`·`FEATURE_VERSION` |

- 검색 대상은 `data_manifest/subset.csv`의 1,073장입니다. 분할에 실패한 사진은 특징 파일에 `failed`로 남고 검색에서 빠집니다. 지금 파일(알고리즘 0.2 · 특징 0.1)은 902장이 검색되고 171장이 분할 실패로 빠집니다.
- 순서:
  1. PC에서 원본 `.dcm` 폴더(「시연 데이터 넣기」 1번)로 만듭니다.
     ```bash
     uv run python scripts/build_features.py thumbs   --src <원본 폴더> --out <PC 폴더>/thumbs
     uv run python scripts/build_features.py features --src <원본 폴더> --out <PC 폴더>/features/search_index.npz
     ```
  2. 만든 `thumbs/`, `features/`를 서버 `DATA_DIR`(`/srv/dermapacs/data`) 아래 같은 이름으로 올립니다.
     ```bash
     rsync -av <PC 폴더>/thumbs/ <서버>:/srv/dermapacs/data/thumbs/
     rsync -av <PC 폴더>/features/ <서버>:/srv/dermapacs/data/features/
     ```
- `core/algorithms`의 `ALGO_VERSION`이나 `core/features.py`의 `FEATURE_VERSION`이 바뀌면 `features`를 다시 만들어 올립니다. 버전이 다르면 P6가 "검색 대상 특징 행렬이 다른 버전으로 만들어졌습니다"를 보여 주고 검색하지 않습니다. 파일이 없으면 "검색 대상 특징 행렬이 아직 없습니다"가 나옵니다.

## AI 병변 분할 모델 준비 (사전학습 ONNX)

P9 AI 병변 분할은 기본 영상처리(A1~A3)와 별도로 사전학습 딥러닝 모델(`islemhu/unet-resnet50-isic2017`, MIT License, U-Net · ResNet50, ISIC 2017 학습)을 OpenCV DNN(`cv2.dnn.readNetFromONNX`)으로 추론합니다. 추가 파이썬 패키지(PyTorch 등)가 필요 없고, 모델 파일(약 124MB)만 `DATA_DIR/models/`에 두면 동작합니다.

```bash
uv run python scripts/download_ai_model.py   # DATA_DIR/models/unet_resnet50_isic2017.onnx 내려받기
```

- 모델 파일은 용량 때문에 Git에 커밋하지 않습니다(`data*/`는 `.gitignore`에 포함).
- 파일이 없으면 P9 화면에서 안내 문구와 함께 실행 버튼이 비활성화됩니다.
- 출력 결과는 교육용 참고 분할 마스크이며 실제 진단이나 임상 판정 근거가 아닙니다.

## JCloud 배포 (팀원 1)

| 항목 | 값 |
| --- | --- |
| 서비스 URL | http://s.jedutools.io:50076 (서버 안에서는 8080) |
| 서버 | Ubuntu 24.04 · RAM 2GB(+스왑 1GB) |
| 경로 | 코드 `/srv/dermapacs/app` · 데이터 `/srv/dermapacs/data` · 키 `/srv/dermapacs/secrets/` |

### 접속

SSH 접속 정보(호스트·포트·계정)와 키(`.pem`)는 공개 저장소에 적지 않고 팀장이 1:1로 전달합니다.
키는 저장소 밖에 두고 `chmod 600` 합니다.

### 처음 설치 (한 번만)

```bash
sudo mkdir -p /srv/dermapacs/{app,data,secrets} && sudo chown -R "$USER":"$USER" /srv/dermapacs
chmod 700 /srv/dermapacs/secrets
git clone https://github.com/reperst213/edu-web-pacs.git /srv/dermapacs/app
cd /srv/dermapacs/app && uv sync && uv run pytest -q
# 서버 키를 /srv/dermapacs/secrets/sa-server.json 에 두고 chmod 600 (내 Mac에서 scp로 올림)
```

### 서버 `.env`

`/srv/dermapacs/app/.env`에 아래 항목을 둡니다. 비밀값(API 키)은 README에 적지 않고 팀장에게 1:1로 받습니다.
서버 `.env`는 `.env.example`을 복사하지 말고 새로 작성합니다 (복사하면 `GOOGLE_APPLICATION_CREDENTIALS`가 Mac 예시 경로로 남아 키를 못 찾습니다).

```bash
[ -e .env ] && echo ".env가 이미 있음, 건너뜀" || install -m 600 /dev/null .env   # 없을 때만 빈 파일(권한 600)을 만든 뒤 아래 항목을 적어 넣음
```

```ini
APP_MODE=firebase
DEPLOY=1
GOOGLE_APPLICATION_CREDENTIALS=/srv/dermapacs/secrets/sa-server.json
DATA_DIR=/srv/dermapacs/data
# 팀장에게 1:1로 받은 값을 = 뒤에 붙여 씁니다
FIREBASE_WEB_API_KEY=
```

작성한 뒤 키 파일이 실제로 있는지 확인합니다:

```bash
[ -f "$(grep '^GOOGLE_APPLICATION_CREDENTIALS=' .env | cut -d= -f2-)" ] && echo "키 경로 OK" || echo "키 경로 확인 필요"
```

- systemd가 이 파일을 그대로 읽으므로(`EnvironmentFile`) 줄 끝에 `#` 주석을 붙이지 않고, 주석은 따로 한 줄로 씁니다.
- `DEPLOY=1`이면 `APP_MODE=local`로는 시작되지 않습니다.

### systemd 등록 (한 번만)

`deploy/dermapacs.service`는 계정 `ubuntu`, 앱 경로 `/srv/dermapacs/app` 기준이라 고치지 않고 복사합니다.

```bash
which uv                                   # /home/ubuntu/.local/bin/uv 가 아니면 서비스 파일의 ExecStart 경로를 맞춤
sudo cp deploy/dermapacs.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dermapacs      # 지금 시작 + 재부팅 후 자동 시작
sudo systemctl status dermapacs            # active (running) 확인
curl -sf http://localhost:8080/_stcore/health && echo OK   # 서버 안에서 응답 확인
```

밖에서 http://s.jedutools.io:50076 이 열리는지 보고, `sudo reboot` 뒤에도 자동으로 다시 뜨는지 한 번 확인합니다 (FR-17 완료 조건).
서비스 파일을 고쳤으면 `sudo cp …` 와 `sudo systemctl daemon-reload` 를 다시 하고 `sudo systemctl restart dermapacs` 합니다.

### 재시작

- 앱이 죽으면 systemd가 5초 뒤 다시 띄웁니다 (`Restart=always`, `RestartSec=5`). 재부팅 뒤에도 자동으로 시작합니다 (`enable`).
- 데이터는 Firestore와 `DATA_DIR`(`/srv/dermapacs/data`)에 있으므로 재시작해도 남습니다. 재시작한 뒤 케이스·메모·감사 로그가 그대로 다시 보이는지 확인합니다 (FR-17).
- 손으로 다시 띄울 때: `sudo systemctl restart dermapacs`

### 새 버전 올리기

```bash
cd /srv/dermapacs/app
git fetch --tags && git checkout <배포할 태그 또는 커밋>   # 아래 배포 기록 참고
uv sync && uv run pytest -q               # 테스트가 통과할 때만 재시작
sudo systemctl restart dermapacs
```

### 배포 기록

| 태그 | 커밋 | 내용 |
|---|---|---|
| `v0.1` | 2cf3e26 | M1 (12/5) |
| `v0.2` | 1e85701 | M2 (12/10, #103까지) |
| `v0.3` | 9848a97 | 12/12, #113 시연 데이터 완료 5건까지 |
| `v1.0` | 5592fb7 | 12/13, #114 PACS형 화면까지 |
| (main) | cb12b0d | 12/14, #119 AI 병변 분할(P9). 12/15 ONNX 모델 배치 후 재시작, 제출 시점 서버 |

### 상태·로그

```bash
sudo systemctl status dermapacs
journalctl -u dermapacs -f
```

- `DEPLOY=1`이면 `APP_MODE=local`로는 앱이 시작되지 않습니다. 로그인 없는 로컬 모드를 바깥에 띄워 두지 않습니다.
- RAM이 2GB라 서버에서 특징 행렬 생성 같은 무거운 작업은 하지 않습니다 (팀원 PC에서 만들어 결과만 올림).

## 복구

자세한 절차는 `scripts/README.md` 「백업·복구 절차」를 봅니다.

```bash
uv run python scripts/backup.py --restore ~/dermapacs-backups/backup-YYYYMMDD-HHMMSS.tar.gz
```

- **빈 Firestore·빈 `DATA_DIR`(기본은 같은 프로젝트, 로그인 계정은 백업에 없음)에서만** 복구합니다. 문서나 파일이 하나라도 있으면 아무것도 바꾸지 않고 멈춥니다.
- 복합 색인 15개는 새 프로젝트일 때만 다시 만듭니다 (위 「Firebase 설정」 표).

## 알려진 한계

- **새로고침하면 로그인이 풀립니다.** 로그인 상태를 브라우저 탭의 Streamlit 세션(`st.session_state["auth.session"]`)에만 두고 쿠키에 저장하지 않기 때문입니다. 새로고침하면 P0에서 다시 로그인합니다.
- **HTTP로만 서비스합니다 (HTTPS 아님).** 로그인 비밀번호를 포함한 내용이 암호화되지 않고 오갑니다. 테스트 계정만 쓰고, 다른 곳에서 쓰는 비밀번호는 쓰지 않습니다.

- **케이스 표 첫 클릭이 반응하지 않을 수 있습니다 (#117).** 페이지를 연 직후 작업 목록·케이스 검색 표의 칸을 처음 누르면 케이스가 열리지 않고, 왼쪽 체크박스를 누르거나 한 번 더 누르면 열립니다.
- **ROI가 조정돼도 이유를 따로 안내하지 않습니다.** 너비 0이나 영상 경계 밖 ROI는 화면에서 범위가 제한되지만, 조정된 사유 문구는 나오지 않습니다.
- **동시 변경 시 안내 문구가 덜 정확합니다.** 두 화면에서 같은 케이스 상태를 거의 동시에 바꾸면 한 번만 반영되지만, 나중 요청에는 "다른 사용자가 먼저 변경했습니다" 대신 전이 불가 문구가 나옵니다.
- **접수 정보 수정 화면은 없습니다.** `case.update_intake` 권한 규칙만 있고, 접수 상태 케이스의 검사 구분·부위를 고치는 입력 화면은 만들지 않았습니다.
- **AI 첫 추론은 모델 적재 때문에 더 오래 걸립니다.** 124MB ONNX 모델을 처음 실행할 때 메모리에 올립니다.
- **서버가 저장 도중 꺼지면 원본 파일만 남을 수 있습니다.** `scripts/reconcile.py`가 찾아 보고하지만 자동으로 지우지 않습니다.
- **ROI 수치는 처리용 사본(긴 변 1,024px) 좌표 기준입니다.** 뷰어·유사 병변 검색은 원본이 아니라 처리용 사본(`core/image_io.py`의 `PREVIEW_LONG_SIDE = 1024`)에서 ROI를 고르고 계산하므로, 원본 크기가 1,024px보다 큰 사진의 x·y·너비·높이는 원본 픽셀 값과 다릅니다.

## 데이터 출처와 이용 조건

- ISIC 2020 Challenge Dataset (SIIM-ISIC Melanoma Classification), doi:10.34970/2020-DS01, **CC BY-NC**.
  Rotemberg V. et al., *Scientific Data* 8, 34 (2021).
- 비상업 교육 목적으로만 사용합니다. 선별한 부분집합은 팀 드라이브로만 공유하고 GitHub에는 올리지 않습니다.
- 화면에는 모의 케이스 ID(MC-0001…)만 표시합니다.
- A3 정량 평가(`experiments/`)에는 ISIC 2018 Task 1 영상·정답 마스크 50쌍을 썼습니다 (https://challenge.isic-archive.com/data/ , CC-0 표기). Git에는 올리지 않습니다.
- P9 AI 분할 모델: `islemhu/unet-resnet50-isic2017` (https://huggingface.co/islemhu/unet-resnet50-isic2017 , MIT License).
