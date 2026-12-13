"""P4 케이스 상세 화면 정리 (디자인 캔버스 "케이스 상세", 12/10). 담당: 팀원 1.

- 담당 검토자·등록자는 uid 대신 이메일, 검사 구분·부위는 한국어
- 영상이 없으면 안내, P5·P6로 가는 버튼은 꺼짐. P7(리포트)로 가는 버튼은 항상 있음
"""
from test_worklist import REG, REV, add, page, repo  # noqa: F401  (repo는 fixture)

from services import auth
from services.types import Status


def _users(repo):
    repo.create("users", REV.uid, {"email": "reviewer1@dermapacs.test", "role": "reviewer", "active": True})
    repo.create("users", REG.uid, {"email": "registrar1@dermapacs.test", "role": "registrar", "active": True})


def texts(at) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_shows_emails_and_korean_labels(repo):
    _users(repo)
    add(repo, "MC-0001", Status.ASSIGNED)
    at = page("pages/p4_case_detail.py", REV, case_id="MC-0001")
    assert not at.exception and not at.error
    body = texts(at)
    assert "reviewer1@dermapacs.test" in body and "registrar1@dermapacs.test" in body
    assert REV.uid not in body and REG.uid not in body
    assert "몸통" in body and "torso" not in body
    assert "배정" in body  # 상태 칩


def test_navigation_buttons(repo):
    add(repo, "MC-0001", Status.ASSIGNED)
    at = page("pages/p4_case_detail.py", REV, case_id="MC-0001")
    buttons = {b.label: b for b in at.button}
    assert {"개요", "뷰어 · 처리", "유사 병변", "리포트"} <= set(buttons)  # 케이스 바 탭 (12/12 PACS형)
    assert buttons["뷰어에서 열기 →"].disabled                             # 영상 없음
    assert not buttons["리포트"].disabled
    assert any("등록된 영상이 없습니다" in c.value for c in at.caption)


def test_user_emails_falls_back_to_uid(repo):
    _users(repo)
    assert auth.user_emails([REV.uid, "u-unknown", None]) == {
        REV.uid: "reviewer1@dermapacs.test", "u-unknown": "u-unknown"}
