"""P2 케이스 검색 화면 테스트 (Streamlit AppTest). 서비스·권한은 진짜, 저장소는 MemoryRepository."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import admin, audit, cases
from services.types import Actor

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "p2_case_search.py")
ADMIN = Actor(uid="u-adm", role="admin", email="adm@x.test")
REGISTRAR = Actor(uid="u-reg", role="registrar", email="reg@x.test")
REVIEWER = Actor(uid="u-rev", role="reviewer", email="rev@x.test")
T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def add(repo, n, *, status="RECEIVED", by="u-reg", assignee=None, site="torso"):
    case_id = f"MC-{n:04d}"
    repo.create("cases", case_id, {
        "case_id": case_id, "exam_type": "dermoscopy", "body_site": site,
        "registered_by": by, "registered_at": T0 + timedelta(minutes=n),
        "assignee_uid": assignee, "status": status, "version": 1, "image_count": 0, "is_mock": True})


@pytest.fixture
def repo():
    r = MemoryRepository()
    cases.configure(r)
    admin.configure(r)
    audit.configure(r)
    r.create("users", "u-adm", {"email": "adm@x.test", "display_name": "관리자", "role": "admin", "active": True})
    r.create("users", "u-rev", {"email": "rev@x.test", "display_name": "검토자 한", "role": "reviewer", "active": True})
    yield r
    cases.configure(None)
    admin.configure(None)
    audit.configure(None)


def open_page(actor=ADMIN) -> AppTest:
    at = AppTest.from_file(PAGE, default_timeout=20)
    if actor is not None:
        at.session_state["auth.actor"] = actor
    return at.run()


def shown_ids(at) -> list[str]:
    return at.dataframe[0].value["케이스 ID"].tolist()


def button(at, label):
    return next(b for b in at.button if b.label == label)


def selectbox(at, label):
    return next(s for s in at.selectbox if s.label == label)


def test_needs_login(repo):
    at = open_page(actor=None)
    assert any("로그인" in w.value for w in at.warning)


def test_admin_sees_all_newest_first(repo):
    add(repo, 1)
    add(repo, 2, by="someone-else")
    at = open_page()
    assert not at.exception
    assert shown_ids(at) == ["MC-0002", "MC-0001"]


def test_registrar_sees_only_own(repo):
    add(repo, 1)
    add(repo, 2, by="someone-else")
    at = open_page(REGISTRAR)
    assert shown_ids(at) == ["MC-0001"]
    assert all(s.label != "담당자" for s in at.selectbox)  # 담당자 필터는 관리자만


def test_reviewer_sees_assigned_as_me(repo):
    add(repo, 1, status="ASSIGNED", assignee="u-rev")
    add(repo, 2)
    at = open_page(REVIEWER)
    assert shown_ids(at) == ["MC-0001"]
    assert at.dataframe[0].value["담당자"].tolist() == ["나"]


def test_labels_in_korean(repo):
    add(repo, 1, status="ASSIGNED", assignee="u-rev", site="head/neck")
    row = open_page().dataframe[0].value.iloc[0]
    assert row["상태"] == "배정"
    assert row["부위"] == "머리·목"
    assert row["검사 구분"] == "피부경"
    assert row["담당자"] == "검토자 한"
    assert row["등록일"] == "2026-12-01 09:01"  # UTC 0:01 → 한국 9:01


def test_filter_by_status(repo):
    add(repo, 1, status="RECEIVED")
    add(repo, 2, status="DONE")
    at = open_page()
    selectbox(at, "상태").set_value("DONE")
    button(at, "검색").click()
    at.run()
    assert shown_ids(at) == ["MC-0002"]


def test_filter_by_case_id(repo):
    add(repo, 1)
    add(repo, 2)
    at = open_page()
    next(t for t in at.text_input if t.label == "케이스 ID").set_value("mc-0001")
    button(at, "검색").click()
    at.run()
    assert shown_ids(at) == ["MC-0001"]


def test_no_result_message(repo):
    at = open_page()
    assert any("조건에 맞는 케이스가 없습니다" in i.value for i in at.info)


def test_pages_next_and_previous(repo):
    for n in range(1, 26):
        add(repo, n)
    at = open_page()
    assert len(shown_ids(at)) == 20 and shown_ids(at)[0] == "MC-0025"
    assert button(at, "◀ 이전").disabled

    button(at, "다음 ▶").click()
    at.run()
    assert shown_ids(at) == ["MC-0005", "MC-0004", "MC-0003", "MC-0002", "MC-0001"]
    assert button(at, "다음 ▶").disabled

    button(at, "◀ 이전").click()
    at.run()
    assert shown_ids(at)[0] == "MC-0025"


def test_rows_open_case_without_select_box(repo):
    """12/12 PACS형(#110): 결과 표의 행을 누르면 연다. '열어 볼 케이스' 선택 상자·버튼은 없다.
    행 클릭 동작 자체는 tests/test_case_nav.py."""
    add(repo, 1)
    at = open_page()
    assert not at.exception
    assert not any(s.label == "열어 볼 케이스" for s in at.selectbox)
    assert not any(b.label == "케이스 상세 열기" for b in at.button)
    assert any("행을 누르면" in c.value for c in at.caption)
