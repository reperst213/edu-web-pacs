"""admin.assign(T1·T7)·reopen(T6)·list_active_reviewers 테스트 (#30). 권한·전이는 진짜, 저장소는 MemoryRepository."""
from datetime import datetime, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from services import admin, audit, reports, review
from services.errors import ConcurrentUpdate, InvalidTransition, PermissionDenied, ValidationError
from services.types import Actor, Status

ADMIN = Actor(uid="u-adm", role="admin")
REG = Actor(uid="u-reg", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
CASE = "MC-0001"
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def repo():
    r = MemoryRepository()
    for svc in (admin, audit, review, reports):
        svc.configure(r)
    for uid, email, role, active in [("u-adm", "adm@x.test", "admin", True),
                                     ("u-rev", "rev@x.test", "reviewer", True),
                                     ("u-rev2", "rev2@x.test", "reviewer", True),
                                     ("u-off", "off@x.test", "reviewer", False),
                                     ("u-reg", "reg@x.test", "registrar", True)]:
        r.create("users", uid, {"email": email, "display_name": uid, "role": role, "active": active})
    yield r
    for svc in (admin, audit, review, reports):
        svc.configure(None)


def make_case(repo, status=Status.RECEIVED, assignee=None, version=1):
    repo.create("cases", CASE, {"case_id": CASE, "status": status.value, "version": version,
                                "registered_by": REG.uid, "assignee_uid": assignee})
    repo.create("images", "IMG-1", {"case_id": CASE, "uploaded_at": T0})


def case(repo):
    return repo.get("cases", CASE)


def events(repo):
    return sorted((e["transition"], e.get("from_assignee"), e.get("to_assignee"), e["reason"])
                  for e in repo.query(review.events_col(CASE)))


def audits(repo, result):
    return [(d["action"], d["target"]) for d in repo.query("audit_logs") if d["result"] == result]


def test_list_active_reviewers_only(repo):
    assert [u["uid"] for u in admin.list_active_reviewers(ADMIN)] == ["u-rev2", "u-rev"]  # 이메일순, 비활성 제외
    with pytest.raises(PermissionDenied):
        admin.list_active_reviewers(REV)


def test_assign_t1(repo):
    make_case(repo)
    assert admin.assign(ADMIN, CASE, "u-rev", expected_version=1) == 2
    assert (case(repo)["status"], case(repo)["assignee_uid"], case(repo)["version"]) == ("ASSIGNED", "u-rev", 2)
    assert events(repo) == [("T1", None, "u-rev", "")]  # 배정 이력
    assert audits(repo, "allow") == [("case.assign", CASE)]


def test_reassign_t7_needs_reason_and_other_reviewer(repo):
    make_case(repo, Status.ASSIGNED, assignee="u-rev", version=3)
    with pytest.raises(ValidationError, match="사유"):
        admin.assign(ADMIN, CASE, "u-rev2", "", expected_version=3)
    with pytest.raises(ValidationError, match="다른 검토자"):
        admin.assign(ADMIN, CASE, "u-rev", "휴가", expected_version=3)
    assert admin.assign(ADMIN, CASE, "u-rev2", "휴가", expected_version=3) == 4
    assert (case(repo)["status"], case(repo)["assignee_uid"]) == ("ASSIGNED", "u-rev2")
    assert events(repo) == [("T7", "u-rev", "u-rev2", "휴가")]


def test_assign_rejects_inactive_or_non_reviewer(repo):
    make_case(repo)
    for uid in ("u-off", "u-reg", "u-nobody"):
        with pytest.raises(ValidationError, match="활성 상태인 검토자"):
            admin.assign(ADMIN, CASE, uid, expected_version=1)
    assert case(repo)["status"] == "RECEIVED" and events(repo) == []


@pytest.mark.parametrize("status", [Status.IN_REVIEW, Status.NEEDS_REWORK, Status.DONE])
def test_assign_from_other_status_is_invalid(repo, status):
    make_case(repo, status, assignee="u-rev")  # NEEDS_REWORK → 배정은 T5(재제출)라 여기로 새면 안 됨
    with pytest.raises(InvalidTransition, match="접수·배정"):
        admin.assign(ADMIN, CASE, "u-rev2", "사유", expected_version=1)
    assert case(repo)["status"] == status.value and events(repo) == []


def test_version_conflict(repo):
    make_case(repo, version=5)
    with pytest.raises(ConcurrentUpdate, match="다른 사용자가 먼저 변경"):
        admin.assign(ADMIN, CASE, "u-rev", expected_version=4)
    assert case(repo)["version"] == 5 and events(repo) == []


def test_only_admin(repo):
    make_case(repo)
    with pytest.raises(PermissionDenied):
        admin.assign(REG, CASE, "u-rev", expected_version=1)
    assert audits(repo, "deny") == [("case.assign", CASE)]


def test_reopen_t6_needs_reason_and_keeps_report_revision(repo):
    make_case(repo, Status.DONE, assignee="u-rev", version=7)
    repo.create("reports", CASE, {"case_id": CASE, "findings": "소견", "version": 2,
                                  "finalized_by": "u-rev", "finalized_at": T0})
    with pytest.raises(ValidationError, match="사유"):
        admin.reopen(ADMIN, CASE, "  ", expected_version=7)
    assert admin.reopen(ADMIN, CASE, "소견 보완", expected_version=7) == 8
    assert case(repo)["status"] == "IN_REVIEW"
    assert events(repo) == [("T6", None, None, "소견 보완")]
    assert repo.get("reports", CASE)["finalized_at"] is None
    assert len(repo.query(reports.revisions_col(CASE))) == 1  # 이전 판 보존


@pytest.mark.parametrize("status", [Status.ASSIGNED, Status.IN_REVIEW, Status.RECEIVED, Status.NEEDS_REWORK])
def test_reopen_only_done(repo, status):
    make_case(repo, status, assignee="u-rev")  # 배정 → 검토 중은 T2(검토 시작)라 여기로 새면 안 됨
    with pytest.raises(InvalidTransition, match="완료"):
        admin.reopen(ADMIN, CASE, "사유", expected_version=1)
    assert case(repo)["status"] == status.value and events(repo) == []


def test_assigned_reviewer_cannot_start_review_through_reopen(repo):
    make_case(repo, Status.ASSIGNED, assignee="u-rev")
    with pytest.raises(PermissionDenied):
        admin.reopen(REV, CASE, "사유", expected_version=1)
    assert case(repo)["status"] == "ASSIGNED" and events(repo) == []
    assert audits(repo, "deny") == [("case.reopen", CASE)]


def test_registrar_cannot_resubmit_through_assign(repo):
    make_case(repo, Status.NEEDS_REWORK, assignee="u-rev")
    with pytest.raises(PermissionDenied):
        admin.assign(REG, CASE, "u-rev", expected_version=1)
    assert case(repo)["status"] == "NEEDS_REWORK" and events(repo) == []
