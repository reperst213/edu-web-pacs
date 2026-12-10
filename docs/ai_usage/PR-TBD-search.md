# PR #(번호) 유사 병변 검색 — 특징 추출·특징 행렬·검색 서비스·P6 (FR-15·16)

- 날짜·팀원: 12/10 · 팀원 4
- 도구: Claude (Claude 앱)
- 범위: `core/features.py` extract(75차원), `scripts/build_features.py features` 명령, `services/search.py`
  (search_similar·select_references·get_search, 제외 규칙, 버전 확인), `pages/p6_similar_search.py`,
  `tests/test_search.py`·`tests/test_build_features.py` 추가. #103 최종 파이프라인(ALGO_VERSION 0.2) 반환값에 맞춤
- 직접 수정·검증한 것: `uv run pytest -q` → (결과 적기). 실제 ISIC DICOM으로 `features`를 돌려 1,073장 중
  분할 실패 수 확인 예정
