# AI·외부 자료 사용 기록

계획서 20.2. PR마다 한 줄씩 추가한다. 보고서 05에 그대로 옮긴다.

| 날짜 | 팀원 | PR | 도구 | 사용 범위 | 직접 수정·검증한 것 |
| --- | --- | --- | --- | --- | --- |
| 11/27 | 팀원 1 | (뼈대 커밋) | Claude | 폴더 구조, 인터페이스 스텁, 템플릿, 설정 파일 초안 | 계획서 18장과 대조, pytest 통과 확인 |
| 11/29 | 팀원 2 | #18 (memory_repo) | Claude | MemoryRepository·테스트 코드 초안, 예외 설계 안내 | 함수별 동작 설명 확인, 로컬에서 uv run pytest 41 passed |
| 11/28 | 팀원 1 | #7 | Claude Code | audit.log()·configure() 구현, 임시 저장소 테스트 초안 | 계획서 18장 인터페이스와 대조, pytest 38 통과 확인 |
| 11/28 | 팀원 1 | #11 | Claude Code | services/auth 구현, 단위 테스트 초안 | 계획서 15장 R3 방식과 대조, 실제 Firebase 없이 pytest 58 통과 확인 |
| 11/28 | 팀원 1 | #13 | Claude Code | create_users.py 구현, 단위 테스트 초안 | 비밀번호가 출력·코드에 남지 않는지 확인, --dry-run 실행, pytest 37 통과 |
| 11/28 | 팀원 1 | #15 | Claude Code | README 서비스 URL·JCloud 접속·배포 순서 초안 | 서버 경로·포트를 작업 문맥과 대조, 비밀값 미포함 확인 |
| 11/28 | 팀원 1 | #9 | Claude Code | permissions.require() 구현, 매트릭스 전수 테스트 초안 | 계획서 18.2 표와 대조, 규칙 하나를 일부러 바꿔 테스트가 실패하는지 확인, pytest 536 통과 |
