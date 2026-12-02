"""P3 케이스 등록 화면 테스트 (Streamlit AppTest).

AppTest는 파일 업로드 칸을 누를 수 없어서, 업로드 처리는 tests/test_case_register.py에서 확인한다.
여기서는 역할별로 무엇이 보이는지, 기존 케이스 목록, 파일 없이 누른 경우를 본다.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import audit, cases, images
from services.types import Actor

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "p3_case_register.py")
REGISTRAR = Actor(uid="u-reg", role="registrar")
REVIEWER = Actor(uid="u-rev", role="reviewer")
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def add(repo, n, *, status="RECEIVED", by="u-reg"):
    case_id = f"MC-{n:04d}"
    repo.create("cases", case_id, {
        "case_id": case_id, "exam_type": "dermoscopy", "body_site": "torso", "registered_by": by,
        "registered_at": T0 + timedelta(minutes=n), "assignee_uid": None, "status": status,
        "version": 1, "image_count": 3, "is_mock": True})


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    r = MemoryRepository()
    for module in (cases, images, audit):
        module.configure(r)
    yield r
    for module in (cases, images, audit):
        module.configure(None)


def open_page(actor=REGISTRAR) -> AppTest:
    at = AppTest.from_file(PAGE, default_timeout=20)
    if actor is not None:
        at.session_state["auth.actor"] = actor
    return at.run()


def test_needs_login(repo):
    at = open_page(actor=None)
    assert any("로그인" in w.value for w in at.warning)


def test_reviewer_sees_no_form(repo):
    at = open_page(REVIEWER)
    assert not at.exception
    assert any("등록 담당자와 관리자만" in i.value for i in at.info)
    assert len(at.selectbox) == 0


def test_registrar_sees_exam_fields_in_korean(repo):
    at = open_page()
    assert not at.exception
    exam = next(s for s in at.selectbox if s.label == "검사 구분")
    site = next(s for s in at.selectbox if s.label == "부위")
    assert "피부경" in exam.options and "임상 사진" in exam.options
    assert "몸통" in site.options and "부위 미상" in site.options


def test_submit_without_files_warns(repo):
    at = open_page()
    next(b for b in at.button if b.label == "케이스 등록").click()
    at.run()
    assert any("하나 이상" in w.value for w in at.warning)
    assert repo.query("cases") == []  # 케이스를 만들지 않음


def test_add_tab_lists_only_my_open_cases(repo):
    add(repo, 1)                              # 내 접수 → 보임
    add(repo, 2, status="NEEDS_REWORK")       # 내 보완 요청 → 보임
    add(repo, 3, status="ASSIGNED")           # 배정 → 안 보임
    add(repo, 4, by="someone-else")           # 남의 케이스 → 안 보임
    at = open_page()
    box = next(s for s in at.selectbox if s.label == "케이스")
    shown = " ".join(box.options)
    assert "MC-0001" in shown and "MC-0002" in shown
    assert "MC-0003" not in shown and "MC-0004" not in shown
    assert "보완 요청" in shown


def test_add_tab_empty_message(repo):
    at = open_page()
    assert any("올릴 수 있는 케이스" in i.value for i in at.info)
