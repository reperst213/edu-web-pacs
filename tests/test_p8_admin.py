"""P8 관리 화면 테스트 (Streamlit AppTest). 서비스는 진짜, require()만 가짜 (#9 병합 전)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import admin, audit, permissions
from services.errors import PermissionDenied
from services.types import Actor

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "p8_admin.py")
ADMIN = Actor(uid="u-adm", role="admin", email="adm@x.test")
T0 = datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def repo(monkeypatch):
    r = MemoryRepository()

    def fake_require(actor, action, case=None):
        if actor.role != "admin":
            raise PermissionDenied("관리자만 할 수 있습니다.")

    monkeypatch.setattr(permissions, "require", fake_require)
    admin.configure(r)
    audit.configure(r)
    r.create("users", "u-adm", {"email": "adm@x.test", "display_name": "관리자", "role": "admin", "active": True})
    r.create("users", "u-rev", {"email": "rev@x.test", "display_name": "검토자", "role": "reviewer", "active": True})
    for i in range(60):
        r.create("audit_logs", f"log{i:02d}", {
            "actor_uid": "u-rev", "action": "case.read", "target": f"MC-{i:04d}",
            "result": "deny" if i % 3 == 0 else "allow", "reason": "",
            "at": T0 + timedelta(minutes=i)})
    yield r
    admin.configure(None)
    audit.configure(None)


def open_page(actor=ADMIN) -> AppTest:
    at = AppTest.from_file(PAGE, default_timeout=20)
    at.session_state["auth.actor"] = actor
    return at.run()


def table(at, i):
    return at.dataframe[i].value


def test_tabs_and_tables(repo):
    at = open_page()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["사용자 역할", "감사 로그", "배정 · 재오픈"]
    users = table(at, 0)
    assert list(users["이메일"]) == ["adm@x.test", "rev@x.test"]
    assert list(users["역할"]) == ["관리자", "검토자"]
    logs = table(at, 1)
    assert len(logs) == 50
    assert logs["대상"].iloc[0] == "MC-0059"                 # 최신순
    assert logs["시각(KST)"].iloc[0] == "2026-11-29 09:59:00"  # UTC 00:59 → KST


def test_change_role(repo):
    at = open_page()
    form_user = [s for s in at.selectbox if s.label == "사용자"][0]
    assert form_user.options == ["rev@x.test"]  # 자기 자신은 목록에 없음
    [s for s in at.selectbox if s.label == "새 역할"][0].set_value("registrar")
    [b for b in at.button if b.label == "역할 변경"][0].click().run()
    assert not at.exception
    assert repo.get("users", "u-rev")["role"] == "registrar"
    assert list(table(at, 0)["역할"]) == ["관리자", "등록 담당자"]


def test_audit_filter_and_pages(repo):
    at = open_page()
    [s for s in at.selectbox if s.label == "결과"][0].set_value("deny").run()
    assert set(table(at, 1)["결과"]) == {"거부"} and len(table(at, 1)) == 20
    [s for s in at.selectbox if s.label == "결과"][0].set_value("(전체)").run()
    next_btn = [b for b in at.button if b.label == "다음"][0]
    next_btn.click().run()
    assert len(table(at, 1)) == 10
    assert [b for b in at.button if b.label == "다음"][0].disabled
    [b for b in at.button if b.label == "이전"][0].click().run()
    assert len(table(at, 1)) == 50


def test_non_admin_sees_reason_not_data(repo):
    at = open_page(Actor(uid="u-rev", role="reviewer"))
    assert not at.exception
    assert [e.value for e in at.error] == ["관리자만 할 수 있습니다.", "관리자만 할 수 있습니다."]
    assert len(at.dataframe) == 0
