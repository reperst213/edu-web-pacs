"""P8 관리 화면 테스트 (Streamlit AppTest). 서비스는 진짜, require()만 가짜 (#9 병합 전)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import admin, audit, cases, permissions, reports, review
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
    for svc in (admin, audit, cases, review, reports):
        svc.configure(r)
    r.create("users", "u-adm", {"email": "adm@x.test", "display_name": "관리자", "role": "admin", "active": True})
    r.create("users", "u-rev", {"email": "rev@x.test", "display_name": "검토자", "role": "reviewer", "active": True})
    for i in range(60):
        r.create("audit_logs", f"log{i:02d}", {
            "actor_uid": "u-rev", "action": "case.read", "target": f"MC-{i:04d}",
            "result": "deny" if i % 3 == 0 else "allow", "reason": "",
            "at": T0 + timedelta(minutes=i)})
    yield r
    for svc in (admin, audit, cases, review, reports):
        svc.configure(None)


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


def test_audit_user_column_shows_email(repo):
    repo.create("audit_logs", "log-gone", {"actor_uid": "u-gone", "action": "case.read", "target": "MC-9999",
                                           "result": "deny", "reason": "", "at": T0 + timedelta(hours=2)})
    at = open_page()
    logs = table(at, 1)
    assert logs["사용자"].iloc[0] == "u-gone"        # users에 없으면 uid 그대로
    assert set(logs["사용자"].iloc[1:]) == {"rev@x.test"}  # u-rev → 이메일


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


def test_audit_user_filter_is_select_by_email(repo):
    at = open_page()
    box = next(s for s in at.selectbox if s.key == "auth.audit_user")  # 역할 폼의 "사용자"와 구분
    assert box.label == "사용자" and box.options == ["(전체)", "adm@x.test", "rev@x.test"]  # 표시는 이메일
    assert not any(t.label == "사용자 uid" for t in at.text_input)
    box.set_value("u-rev").run()                                    # 넘기는 값은 uid
    logs = table(at, 1)
    assert set(logs["사용자"]) == {"rev@x.test"} and len(logs) == 50
    next(s for s in at.selectbox if s.key == "auth.audit_user").set_value("u-adm").run()
    assert any(c.value == "기록이 없습니다." for c in at.caption)
    next(s for s in at.selectbox if s.key == "auth.audit_user").set_value("(전체)").run()
    assert len(table(at, 1)) == 50


def test_non_admin_sees_reason_not_data(repo):
    at = open_page(Actor(uid="u-rev", role="reviewer"))
    assert not at.exception
    assert [e.value for e in at.error] == ["관리자만 할 수 있습니다."] * 3  # 역할·감사 로그·배정 탭
    assert len(at.dataframe) == 0


# ── 배정 · 재오픈 (#30) ────────────────────────────────────

def add_case(repo, n, status, assignee=None, version=1):
    case_id = f"MC-{n:04d}"
    repo.create("cases", case_id, {
        "case_id": case_id, "exam_type": "dermoscopy", "body_site": "torso", "registered_by": "u-reg",
        "registered_at": T0 + timedelta(minutes=n), "assignee_uid": assignee, "status": status,
        "version": version, "image_count": 1, "is_mock": True})
    repo.create("images", f"IMG-{n}", {"case_id": case_id, "uploaded_at": T0})
    return case_id


def form_button(at, label):
    return next(b for b in at.button if b.label == label)


def test_assign_tab_assigns_with_version_read_on_open(repo):
    repo.create("users", "u-off", {"email": "off@x.test", "display_name": "쉬는 검토자",
                                   "role": "reviewer", "active": False})
    add_case(repo, 1, "RECEIVED", version=4)
    at = open_page()
    assert not at.exception
    reviewer_box = next(s for s in at.selectbox if s.label == "검토자")
    assert reviewer_box.options == ["검토자 (rev@x.test)"]  # 활성 검토자만
    form_button(at, "배정").click().run()
    assert not at.exception and not at.error
    c = repo.get("cases", "MC-0001")
    assert (c["status"], c["assignee_uid"], c["version"]) == ("ASSIGNED", "u-rev", 5)


def test_reassign_needs_reason(repo):
    repo.create("users", "u-rev2", {"email": "rev2@x.test", "display_name": "검토자2",
                                    "role": "reviewer", "active": True})
    add_case(repo, 1, "ASSIGNED", assignee="u-rev")
    at = open_page()
    next(s for s in at.selectbox if s.label == "새 검토자").select("u-rev2")
    form_button(at, "재배정").click().run()
    assert any("사유" in e.value for e in at.error)
    assert repo.get("cases", "MC-0001")["assignee_uid"] == "u-rev"
    next(t for t in at.text_input if t.label == "재배정 사유 (필수)").input("휴가")
    next(s for s in at.selectbox if s.label == "새 검토자").select("u-rev2")
    form_button(at, "재배정").click().run()
    assert not at.error
    assert repo.get("cases", "MC-0001")["assignee_uid"] == "u-rev2"


def test_reopen(repo):
    add_case(repo, 1, "DONE", assignee="u-rev", version=6)
    at = open_page()
    next(t for t in at.text_input if t.label == "재오픈 사유 (필수)").input("소견 보완")
    form_button(at, "재오픈").click().run()
    assert not at.exception and not at.error
    assert repo.get("cases", "MC-0001")["status"] == "IN_REVIEW"


def test_conflict_shows_notice_and_reloads(repo):
    add_case(repo, 1, "RECEIVED", version=1)
    at = open_page()
    repo.update("cases", "MC-0001", {"version": 2})  # 화면을 연 뒤 다른 사람이 바꿈
    form_button(at, "배정").click().run()
    assert not at.exception
    assert any("다른 사용자가 먼저 변경" in w.value and "새로 읽었습니다" in w.value for w in at.warning)
    assert repo.get("cases", "MC-0001")["status"] == "RECEIVED"
    form_button(at, "배정").click().run()  # 새로 읽은 version(2)으로 다시
    assert repo.get("cases", "MC-0001")["status"] == "ASSIGNED"


def test_empty_sections(repo):
    at = open_page()
    assert not at.exception
    captions = [c.value for c in at.caption]
    assert "접수 상태인 케이스가 없습니다." in captions and "완료 상태인 케이스가 없습니다." in captions


# ── 성공하면 입력칸 비우기 · 같은 역할 안내 (12/8 점검 5·6번) ──────────

def text_input(at, label):
    return next(t for t in at.text_input if t.label == label)


def test_reason_kept_on_error_and_cleared_on_success(repo):
    repo.create("users", "u-rev2", {"email": "rev2@x.test", "display_name": "검토자2",
                                    "role": "reviewer", "active": True})
    add_case(repo, 1, "ASSIGNED", assignee="u-rev")
    add_case(repo, 2, "ASSIGNED", assignee="u-rev")
    at = open_page()
    text_input(at, "재배정 사유 (필수)").input("휴가")
    next(s for s in at.selectbox if s.label == "새 검토자").select("u-rev")
    form_button(at, "재배정").click().run()                    # 같은 검토자 → 거부
    assert any("다른 검토자" in e.value for e in at.error)
    assert text_input(at, "재배정 사유 (필수)").value == "휴가"  # 실패하면 남아 있음
    next(s for s in at.selectbox if s.label == "새 검토자").select("u-rev2")
    form_button(at, "재배정").click().run()
    assert not at.error
    assert text_input(at, "재배정 사유 (필수)").value == ""     # 성공하면 비움


def test_assign_memo_cleared_on_success(repo):
    for n in (1, 2):
        add_case(repo, n, "RECEIVED")
    at = open_page()
    text_input(at, "메모 (선택)").input("첫 배정")
    form_button(at, "배정").click().run()
    assert not at.error and text_input(at, "메모 (선택)").value == ""


def test_reopen_reason_cleared_on_success(repo):
    for n in (1, 2):
        add_case(repo, n, "DONE", assignee="u-rev")
    at = open_page()
    text_input(at, "재오픈 사유 (필수)").input("소견 보완")
    form_button(at, "재오픈").click().run()
    assert not at.error and text_input(at, "재오픈 사유 (필수)").value == ""


def test_same_role_says_nothing_changed(repo):
    at = open_page()
    [s for s in at.selectbox if s.label == "새 역할"][0].set_value("reviewer")  # u-rev는 이미 검토자
    [b for b in at.button if b.label == "역할 변경"][0].click().run()
    assert not at.exception and not at.toast
    assert any("바뀐 것이 없습니다" in i.value for i in at.info)
    assert repo.get("users", "u-rev")["role"] == "reviewer"
    assert not any(d["action"] == "user.manage" for d in repo.query("audit_logs"))
    assert len(at.dataframe) >= 2  # 감사 로그 탭도 그대로 그려짐
