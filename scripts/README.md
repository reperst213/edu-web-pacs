# scripts

| 파일 | 담당 | 기한 | 내용 |
| --- | --- | --- | --- |
| `create_users.py` | 팀원 1 | 12/1 | 테스트 계정 4개와 users/{uid}.role 생성 |
| `select_subset.py` | 팀원 2 | 12/3 | ISIC 2020에서 약 1,000장 선별 → `data_manifest/subset.csv` (시드 고정) |
| `seed_demo.py` | 팀원 2 | 12/5 | 시연용 모의 케이스 20개 (접수·배정·검토 중·완료 각 5) |
| `build_features.py` | 팀원 4 | 12/9 | 검색 대상 특징 행렬 생성 (팀원 PC에서 실행, 결과만 JCloud로) |
| `reconcile.py` | 팀원 2 | 12/10 | 문서 없는 파일, 파일 없는 문서, 오래된 pending 보고 |
| `backup.py` | 팀원 2 | 12/10 | Firestore 컬렉션 JSON 내보내기 + data 묶기 |

## 백업·복구 절차 (backup.py, 계획서 6.3-5)

백업 묶음 하나(`backup-날짜-시각.tar.gz`)에 Firestore 전체(`firestore.json`, 하위 컬렉션 포함)와
DATA_DIR 파일(`data/`, tmp 제외)이 들어갑니다. 백업 파일은 저장소 밖에 두고 GitHub에 올리지 않습니다.

**백업**
```bash
uv run python scripts/backup.py --out ~/dermapacs-backups
```
`backup.py`는 지난 백업 파일을 지우지 않습니다. 오래된 묶음은 손으로 지웁니다 (README: 최신 2개 유지).

**복구** (빈 Firestore·빈 DATA_DIR에서만 됩니다. 문서나 파일이 하나라도 있으면 멈춥니다)

> ⚠️ **로그인 계정은 백업에 없습니다.** 백업에는 Firestore 문서(users·cases·images 등)와 파일만 들어가고,
> Firebase Authentication의 로그인 계정은 들어가지 않습니다. `users` 문서 ID와 cases의 `registered_by`·`assignee_uid`는
> 로그인 계정의 uid입니다.
>
> - **기본: 같은 Firebase 프로젝트에 복구합니다.** 콘솔에서 Firestore 문서만 비우고 로그인 계정은 그대로 둡니다.
>   uid가 같아서 복구한 케이스의 등록자·담당자가 그대로 맞습니다.
> - **새 프로젝트에 복구하면** `create_users.py`로 만든 계정의 uid가 새로 생겨, 복구한 케이스의 uid와 맞지 않습니다.
>   관리자에게는 모두 보이지만 등록 담당자·검토자에게는 자기 케이스가 보이지 않습니다. 이때는 복구한 데이터를
>   확인용으로만 쓰고, 시연 데이터는 `seed_demo.py`로 다시 넣습니다.

1. `.env`의 `GOOGLE_APPLICATION_CREDENTIALS`(같은 프로젝트면 그대로)와 빈 폴더 `DATA_DIR`을 확인합니다.
2. `uv run python scripts/backup.py --restore ~/dermapacs-backups/backup-YYYYMMDD-HHMMSS.tar.gz`
3. `RESTORE`를 입력하면 복구합니다. 원본(originals)은 다시 읽기 전용으로 바뀝니다.
4. `uv run python scripts/reconcile.py`로 문서·파일이 맞는지 확인합니다 (문제 0건이면 정상).
5. 복합 색인은 백업에 들어가지 않습니다. 같은 프로젝트면 그대로 남아 있고, 새 프로젝트면 `firestore.indexes.json` 대로 콘솔에서 다시 만듭니다.
6. 역할별 테스트 계정으로 로그인해 자기 케이스가 보이는지 확인합니다.
