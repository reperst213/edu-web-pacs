"""P1 대시보드 화면 테스트 (#60, Streamlit AppTest). 서비스·권한은 진짜, 저장소는 MemoryRepository."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import audit, cases
from services.types import Actor

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "p1_dashboard.py")
ADMIN = Actor(uid="u-adm", role="admin", email="adm@x.test")
REGISTRAR = Actor(uid="u-reg", role="registrar", email="reg@x.test")
REVIEWER = Actor(uid="u-rev", role="reviewer", email="rev@x.test")
T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def add(repo, n, *, status="RECEIVED", by="u-reg", assignee=None):
    case_id = f"MC-{n:04d}"
    repo.create("cases", case_id, {
        "case_id": case_id, "exam_type": "dermoscopy", "body_site": "torso",
        "registered_by": by, "registered_at": T0 + timedelta(minutes=n),
        "assignee_uid": assignee, "status": status, "version": 1, "image_count": 0, "is_mock": True})


@pytest.fixture
def repo():
    r = MemoryRepository()
    cases.configure(r)
    audit.configure(r)
    yield r
    cases.configure(None)
    audit.configure(None)


def open_page(actor=ADMIN) -> AppTest:
    at = AppTest.from_file(PAGE, default_timeout=20)
    if actor is not None:
        at.session_state["auth.actor"] = actor
    return at.run()


def shown_ids(at, i=0) -> list[str]:
    return at.dataframe[i].value["케이스 ID"].tolist()


COUNT = re.compile(r">([^<>]+)</div><div[^>]*><span class=\"dp-mono\"[^>]*>(\d+)</span>")


def metrics(at) -> dict[str, str]:
    """상태별 건수 5칸 (12/12 PACS형: st.metric 대신 색 숫자 칸)."""
    return dict(m for block in at.markdown for m in COUNT.findall(block.value))


def test_needs_login(repo):
    at = open_page(actor=None)
    assert any("로그인" in w.value for w in at.warning)


def test_admin_counts_by_status_and_unassigned_list(repo):
    add(repo, 1)
    add(repo, 2, by="someone-else")
    add(repo, 3, status="ASSIGNED", assignee="u-rev")
    add(repo, 4, status="IN_REVIEW", assignee="u-rev")
    add(repo, 5, status="NEEDS_REWORK", assignee="u-rev")
    add(repo, 6, status="DONE", assignee="u-rev")
    add(repo, 7, status="DONE", assignee="u-rev")
    at = open_page()
    assert not at.exception
    assert metrics(at) == {"접수": "2", "배정": "1", "검토 중": "1", "보완 요청": "1", "완료": "2"}
    assert shown_ids(at) == ["MC-0002", "MC-0001"]  # 미배정 = 접수 상태, 최근 등록순
    assert any("미배정 케이스 (접수 상태) · 2건" in h.value for h in at.subheader)


def test_admin_counts_more_than_one_page(repo):
    for n in range(1, cases.MAX_PAGE_SIZE + 6):
        add(repo, n)
    at = open_page()
    assert metrics(at)["접수"] == str(cases.MAX_PAGE_SIZE + 5)
    assert len(shown_ids(at)) == cases.MAX_PAGE_SIZE + 5


def test_admin_empty(repo):
    at = open_page()
    assert not at.exception
    assert set(metrics(at).values()) == {"0"}
    assert any("해당하는 케이스가 없습니다" in c.value for c in at.caption)


def test_registrar_sees_only_own_not_done(repo):
    add(repo, 1)
    add(repo, 2, status="IN_REVIEW", assignee="u-rev")
    add(repo, 3, status="DONE", assignee="u-rev")
    add(repo, 4, by="someone-else")
    at = open_page(REGISTRAR)
    assert not at.exception
    assert shown_ids(at) == ["MC-0002", "MC-0001"]
    assert len(at.metric) == 0  # 상태별 건수는 관리자만


def test_reviewer_gets_worklist_tabs(repo):  # 검토자 분기는 #63 worklist_tabs
    from services import review
    review.configure(repo)
    try:
        add(repo, 1, status="ASSIGNED", assignee="u-rev")
        at = open_page(REVIEWER)
        assert not at.exception
        assert [t.label for t in at.tabs] == ["처리할 업무 (1)", "완료한 업무 (0)"]
        assert len(at.metric) == 0  # 상태별 건수는 관리자만
    finally:
        review.configure(None)


def test_rows_open_case_without_select_box(repo):
    """'열어 볼 케이스' 선택 상자 대신 행을 누르는 표 (행 클릭 동작은 tests/test_case_nav.py)."""
    add(repo, 1)
    add(repo, 2)
    at = open_page()
    assert not at.exception
    assert not any(s.label == "열어 볼 케이스" for s in at.selectbox)
    assert not any(b.label == "케이스 상세 열기" for b in at.button)
    assert any("행을 누르면" in c.value for c in at.caption)
