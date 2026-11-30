"""review.worklist()·list_events()·load_case() 와 P1·P4 화면 테스트 (FR-10). 담당: 팀원 4."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import audit, bootstrap, review
from services.errors import NotFound, PermissionDenied
from services.types import Actor, Status
from ui import review_panels

ADMIN = Actor(uid="u-admin", role="admin")
REG = Actor(uid="u-reg", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
REV2 = Actor(uid="u-rev2", role="reviewer")
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def repo():
    r = MemoryRepository()
    bootstrap.configure_services(r)
    yield r
    bootstrap.configure_services(None)


def add(repo, case_id, status, assignee=REV.uid, registered_by=REG.uid, day=0, updated=0):
    repo.create("cases", case_id, {
        "case_id": case_id, "status": status.value, "version": 1, "assignee_uid": assignee,
        "registered_by": registered_by, "registered_at": T0 + timedelta(days=day),
        "updated_at": T0 + timedelta(days=updated), "body_site": "torso", "image_count": 1})


def ids(cases):
    return [c["case_id"] for c in cases]


def test_reviewer_sees_only_own_cases_split(repo):
    add(repo, "MC-0001", Status.IN_REVIEW, day=2)
    add(repo, "MC-0002", Status.ASSIGNED, day=1)
    add(repo, "MC-0003", Status.NEEDS_REWORK, day=3)
    add(repo, "MC-0004", Status.DONE, updated=1)
    add(repo, "MC-0005", Status.DONE, updated=5)
    add(repo, "MC-0006", Status.ASSIGNED, assignee=REV2.uid)   # 남의 것
    add(repo, "MC-0007", Status.RECEIVED, assignee=None)
    w = review.worklist(REV)
    assert ids(w["todo"]) == ["MC-0002", "MC-0001", "MC-0003"]  # 오래된 순
    assert ids(w["done"]) == ["MC-0005", "MC-0004"]             # 최근 완료 순


def test_worklist_writes_no_deny_logs(repo):
    add(repo, "MC-0001", Status.ASSIGNED, assignee=REV2.uid)
    review.worklist(REV)
    assert repo.query("audit_logs") == []


def test_registrar_and_admin(repo):
    add(repo, "MC-0001", Status.RECEIVED, assignee=None)
    add(repo, "MC-0002", Status.DONE)
    add(repo, "MC-0003", Status.ASSIGNED, registered_by="u-other")
    assert ids(review.worklist(REG)["todo"]) == ["MC-0001"]
    assert ids(review.worklist(REG)["done"]) == ["MC-0002"]
    assert set(ids(review.worklist(ADMIN)["todo"])) == {"MC-0001", "MC-0003"}


def test_empty(repo):
    assert review.worklist(REV) == {"todo": [], "done": []}


def test_list_events_in_order_and_permission(repo):
    add(repo, "MC-0001", Status.ASSIGNED)
    v = review.transition(REV, "MC-0001", Status.IN_REVIEW, 1)
    review.transition(REV, "MC-0001", Status.NEEDS_REWORK, v, "흐림")
    events = review.list_events(REV, "MC-0001")
    assert [e["transition"] for e in events] == ["T2", "T3"]
    with pytest.raises(PermissionDenied):
        review.list_events(REV2, "MC-0001")
    with pytest.raises(NotFound):
        review.load_case(ADMIN, "MC-9999")


# ── 화면 (Streamlit AppTest) ──

STATUS_BUTTONS = set(review_panels.BUTTONS.values())


def status_buttons(at):
    return sorted(b.label for b in at.button if b.label in STATUS_BUTTONS)  # 메모 패널 버튼은 빼고


def page(path, actor, **query):
    at = AppTest.from_file(str(ROOT / path), default_timeout=10)
    at.session_state["auth.actor"] = actor
    for k, v in query.items():
        at.query_params[k] = v
    return at.run()


def test_p1_reviewer_tabs(repo):
    add(repo, "MC-0001", Status.ASSIGNED)
    add(repo, "MC-0002", Status.DONE)
    at = page("pages/p1_dashboard.py", REV)
    assert not at.exception
    assert [t.label for t in at.tabs] == ["처리할 업무 (1)", "완료한 업무 (1)"]


def test_p4_shows_only_allowed_button_and_changes_status(repo):
    add(repo, "MC-0001", Status.ASSIGNED)
    at = page("pages/p4_case_detail.py", REV, case_id="MC-0001")
    assert not at.exception and not at.error
    assert status_buttons(at) == ["검토 시작"]
    [start] = [b for b in at.button if b.label == "검토 시작"]
    start.click().run()
    assert repo.get("cases", "MC-0001")["status"] == "IN_REVIEW"
    assert "검토 중" in at.success[0].value
    assert status_buttons(at) == ["검토 완료", "보완 요청"]


def test_p4_other_reviewer_denied(repo):
    add(repo, "MC-0001", Status.ASSIGNED)
    at = page("pages/p4_case_detail.py", REV2, case_id="MC-0001")
    assert at.error and "배정된 검토자" in at.error[0].value
    assert status_buttons(at) == []


def test_p4_reason_required_shows_error(repo):
    add(repo, "MC-0001", Status.IN_REVIEW)
    at = page("pages/p4_case_detail.py", REV, case_id="MC-0001")
    [rework] = [b for b in at.button if b.label == "보완 요청"]
    rework.click().run()
    assert any("사유" in e.value for e in at.error)
    assert repo.get("cases", "MC-0001")["status"] == "IN_REVIEW"
