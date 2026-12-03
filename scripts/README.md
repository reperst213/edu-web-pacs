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

**복구** (새 Firebase 프로젝트·빈 DATA_DIR에서만 됩니다. 문서나 파일이 하나라도 있으면 멈춥니다)
1. 새 프로젝트의 키 경로를 `.env`의 `GOOGLE_APPLICATION_CREDENTIALS`에, 빈 폴더를 `DATA_DIR`에 적습니다.
2. `uv run python scripts/backup.py --restore ~/dermapacs-backups/backup-YYYYMMDD-HHMMSS.tar.gz`
3. `RESTORE`를 입력하면 복구합니다. 원본(originals)은 다시 읽기 전용으로 바뀝니다.
4. `uv run python scripts/reconcile.py`로 문서·파일이 맞는지 확인합니다 (문제 0건이면 정상).
5. 복합 색인은 백업에 들어가지 않으므로 `firestore.indexes.json` 대로 콘솔에서 다시 만듭니다.
