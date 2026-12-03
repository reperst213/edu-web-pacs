"""review.transition() 테스트 (계획서 4장). 담당: 팀원 4. 메모리 저장소로 확인한다."""
import copy
import itertools
from datetime import datetime, timedelta, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, review
from services.errors import (ConcurrentUpdate, InvalidTransition, NotFound, PermissionDenied,
                             ValidationError)
from services.types import Actor, Status

ADMIN = Actor(uid="u-admin", role="admin")
REG = Actor(uid="u-reg", role="registrar")
REG2 = Actor(uid="u-reg2", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
REV2 = Actor(uid="u-rev2", role="reviewer")
CASE = "MC-0001"
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def repo():
    r = MemoryRepository()
    audit.configure(r)
    review.configure(r)
    for actor, active in ((REV, True), (REV2, True), (Actor("u-off", "reviewer"), False)):
        r.create("users", actor.uid, {"role": actor.role, "active": active})
    r.create("users", REG.uid, {"role": "registrar", "active": True})
    yield r
    audit.configure(None)
    review.configure(None)


def make_case(repo, status=Status.RECEIVED, assignee=None, version=1, images=1, **extra):
    repo.create("cases", CASE, {"case_id": CASE, "status": status.value, "version": version,
                                "registered_by": REG.uid, "assignee_uid": assignee, **extra})
    for i in range(images):
        repo.create("images", f"IMG-{i}", {"case_id": CASE, "uploaded_at": T0})


def status(repo):
    return repo.get("cases", CASE)["status"]


def events(repo):
    return repo.query(review.events_col(CASE))


def denies(repo):
    return [d for d in repo.query("audit_logs") if d["result"] == "deny"]


# ── 정상 흐름: T1 → T2 → T3 → T5 → T2 → T4 → T6 ──

def test_full_flow(repo):
    make_case(repo)
    v = review.transition(ADMIN, CASE, Status.ASSIGNED, 1, assignee_uid=REV.uid)       # T1
    assert (v, status(repo), repo.get("cases", CASE)["assignee_uid"]) == (2, "ASSIGNED", REV.uid)
    v = review.transition(REV, CASE, Status.IN_REVIEW, v)                                # T2
    v = review.transition(REV, CASE, Status.NEEDS_REWORK, v, "영상 품질 부족")              # T3
    assert repo.get("cases", CASE)["rework_requested_at"] is not None

    repo.create("images", "IMG-new", {"case_id": CASE,
                                      "uploaded_at": datetime.now(timezone.utc) + timedelta(seconds=1)})
    v = review.transition(REG, CASE, Status.ASSIGNED, v)                                 # T5
    assert repo.get("cases", CASE)["assignee_uid"] == REV.uid  # 담당자 유지
    v = review.transition(REV, CASE, Status.IN_REVIEW, v)                                # T2

    repo.create("processing_runs", "run1", {"case_id": CASE, "state": "committed"})
    repo.create("reports", CASE, {"findings": "양성 모반 의심", "version": 1})
    v = review.transition(REV, CASE, Status.DONE, v)                                     # T4
    report = repo.get("reports", CASE)
    assert report["finalized_by"] == REV.uid and report["finalized_at"] is not None

    v = review.transition(ADMIN, CASE, Status.IN_REVIEW, v, "소견 수정 필요")               # T6
    assert v == 8 and status(repo) == "IN_REVIEW"
    assert repo.get("reports", CASE)["finalized_at"] is None
    [rev] = repo.query(f"reports/{CASE}/revisions")
    assert rev["findings"] == "양성 모반 의심" and rev["reason"] == "소견 수정 필요"

    codes = [e["transition"] for e in sorted(events(repo), key=lambda e: e["at"])]
    assert codes == ["T1", "T2", "T3", "T5", "T2", "T4", "T6"]
    assert denies(repo) == []


def test_t7_reassign(repo):
    make_case(repo, Status.ASSIGNED, assignee=REV.uid)
    v = review.transition(ADMIN, CASE, Status.ASSIGNED, 1, "휴가", assignee_uid=REV2.uid)
    assert v == 2 and repo.get("cases", CASE)["assignee_uid"] == REV2.uid
    [e] = events(repo)
    assert (e["transition"], e["from_assignee"], e["to_assignee"]) == ("T7", REV.uid, REV2.uid)


def test_event_fields(repo):
    make_case(repo)
    review.transition(ADMIN, CASE, Status.ASSIGNED, 1, assignee_uid=REV.uid)
    [e] = events(repo)
    assert e["from_status"] == "RECEIVED" and e["to_status"] == "ASSIGNED"
    assert e["actor_uid"] == ADMIN.uid and e["at"].utcoffset() == timedelta(0)


# ── 4장에 없는 전이는 전부 거부 (5×5 = 25쌍 중 7쌍만 허용) ──

ALLOWED = set(review.TRANSITIONS)


@pytest.mark.parametrize("frm,to", [p for p in itertools.product(Status, Status) if p not in ALLOWED])
def test_other_transitions_rejected(repo, frm, to):
    make_case(repo, frm, assignee=REV.uid)
    for actor in (ADMIN, REG, REV):
        with pytest.raises(InvalidTransition):
            review.transition(actor, CASE, to, 1, "사유", assignee_uid=REV2.uid)
    assert status(repo) == frm.value and events(repo) == []
    assert len(denies(repo)) == 3


def test_exactly_seven_transitions():
    assert len(review.TRANSITIONS) == 7


# ── 권한 ──

@pytest.mark.parametrize("frm,to,actor", [
    (Status.RECEIVED, Status.ASSIGNED, REV),       # T1은 관리자만
    (Status.ASSIGNED, Status.IN_REVIEW, REV2),     # 다른 검토자의 T2
    (Status.ASSIGNED, Status.IN_REVIEW, ADMIN),
    (Status.IN_REVIEW, Status.DONE, REG),
    (Status.NEEDS_REWORK, Status.ASSIGNED, REG2),  # 남이 등록한 케이스
    (Status.DONE, Status.IN_REVIEW, REV),          # 재오픈은 관리자만
])
def test_permission_denied(repo, frm, to, actor):
    make_case(repo, frm, assignee=REV.uid)
    with pytest.raises(PermissionDenied):
        review.transition(actor, CASE, to, 1, "사유", assignee_uid=REV2.uid)
    assert status(repo) == frm.value and events(repo) == []
    [d] = denies(repo)
    assert d["actor_uid"] == actor.uid and d["target"] == CASE and d["reason"]


# ── version 충돌 ──

def test_stale_version(repo):
    make_case(repo, Status.ASSIGNED, assignee=REV.uid, version=3)
    with pytest.raises(ConcurrentUpdate):
        review.transition(REV, CASE, Status.IN_REVIEW, 2)
    assert status(repo) == "ASSIGNED" and repo.get("cases", CASE)["version"] == 3


def test_second_of_two_concurrent_requests_fails(repo):
    make_case(repo, Status.ASSIGNED, assignee=REV.uid)
    review.transition(REV, CASE, Status.IN_REVIEW, 1)
    with pytest.raises((ConcurrentUpdate, InvalidTransition)):
        review.transition(REV, CASE, Status.IN_REVIEW, 1)  # 같은 화면에서 한 번 더
    assert len(events(repo)) == 1


# ── 전이 조건 ──

def test_t1_needs_image(repo):
    make_case(repo, images=0)
    with pytest.raises(InvalidTransition, match="영상"):
        review.transition(ADMIN, CASE, Status.ASSIGNED, 1, assignee_uid=REV.uid)


@pytest.mark.parametrize("uid", [None, "u-off", REG.uid, "u-nobody"])
def test_t1_needs_active_reviewer(repo, uid):
    make_case(repo)
    with pytest.raises(ValidationError):
        review.transition(ADMIN, CASE, Status.ASSIGNED, 1, assignee_uid=uid)


def test_t7_needs_different_reviewer_and_reason(repo):
    make_case(repo, Status.ASSIGNED, assignee=REV.uid)
    with pytest.raises(ValidationError):
        review.transition(ADMIN, CASE, Status.ASSIGNED, 1, "사유", assignee_uid=REV.uid)
    with pytest.raises(ValidationError, match="사유"):
        review.transition(ADMIN, CASE, Status.ASSIGNED, 1, "  ", assignee_uid=REV2.uid)


@pytest.mark.parametrize("frm,to,actor", [
    (Status.IN_REVIEW, Status.NEEDS_REWORK, REV),  # T3
    (Status.DONE, Status.IN_REVIEW, ADMIN),        # T6
])
def test_reason_required(repo, frm, to, actor):
    make_case(repo, frm, assignee=REV.uid)
    with pytest.raises(ValidationError, match="사유"):
        review.transition(actor, CASE, to, 1, "")
    assert status(repo) == frm.value


def test_t4_needs_committed_run_and_findings(repo):
    make_case(repo, Status.IN_REVIEW, assignee=REV.uid)
    repo.create("processing_runs", "r-pending", {"case_id": CASE, "state": "pending"})
    repo.create("reports", CASE, {"findings": "소견"})
    with pytest.raises(InvalidTransition, match="처리 이력"):
        review.transition(REV, CASE, Status.DONE, 1)
    repo.create("processing_runs", "r-ok", {"case_id": CASE, "state": "committed"})
    repo.update("reports", CASE, {"findings": "   "})
    with pytest.raises(InvalidTransition, match="소견"):
        review.transition(REV, CASE, Status.DONE, 1)
    repo.update("reports", CASE, {"findings": "소견"})
    assert review.transition(REV, CASE, Status.DONE, 1) == 2


def test_t5_needs_new_image_after_rework(repo):
    make_case(repo, Status.NEEDS_REWORK, assignee=REV.uid, rework_requested_at=T0 + timedelta(hours=1))
    with pytest.raises(InvalidTransition, match="영상"):  # 기존 영상(T0)만 있음
        review.transition(REG, CASE, Status.ASSIGNED, 1)
    repo.create("images", "IMG-new", {"case_id": CASE, "uploaded_at": T0 + timedelta(hours=2)})
    assert review.transition(REG, CASE, Status.ASSIGNED, 1) == 2


# ── 기타 ──

def test_unknown_case(repo):
    with pytest.raises(NotFound):
        review.transition(ADMIN, "MC-9999", Status.ASSIGNED, 1, assignee_uid=REV.uid)


def test_status_as_string(repo):
    make_case(repo, Status.ASSIGNED, assignee=REV.uid)
    assert review.transition(REV, CASE, "IN_REVIEW", 1) == 2


def test_failed_condition_writes_nothing(repo):
    make_case(repo, Status.IN_REVIEW, assignee=REV.uid)
    with pytest.raises(InvalidTransition):
        review.transition(REV, CASE, Status.DONE, 1)
    assert repo.get("cases", CASE)["version"] == 1 and events(repo) == []
    assert repo.get("reports", CASE) is None


def test_audit_failure_does_not_block(repo, monkeypatch):
    make_case(repo, Status.ASSIGNED, assignee=REV.uid)

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(audit, "log", boom)
    assert review.transition(REV, CASE, Status.IN_REVIEW, 1) == 2
    with pytest.raises(InvalidTransition):
        review.transition(REV, CASE, Status.RECEIVED, 2)


def test_allowed_targets(repo):
    case = {"case_id": CASE, "status": "IN_REVIEW", "registered_by": REG.uid, "assignee_uid": REV.uid}
    assert set(review.allowed_targets(REV, case)) == {Status.NEEDS_REWORK, Status.DONE}
    assert review.allowed_targets(REV2, case) == []
    assert review.allowed_targets(ADMIN, {**case, "status": "DONE"}) == [Status.IN_REVIEW]

# ── 트랜잭션 안에서는 저장소만 (#62 리뷰) ──

class TxRepo(MemoryRepository):
    """트랜잭션 중인지 표시하고, retry=True면 Firestore처럼 fn을 한 번 버리고 다시 실행한다."""

    def __init__(self):
        super().__init__()
        self.in_tx = False
        self.retry = False

    def run_transaction(self, fn):
        self.in_tx = True
        try:
            if self.retry:  # 첫 실행은 충돌로 버려진 것처럼: 복사본에 돌리고 결과를 버림
                scratch = MemoryRepository()
                scratch._data = copy.deepcopy(self._data)
                fn(scratch)
            return super().run_transaction(fn)
        finally:
            self.in_tx = False


@pytest.fixture
def tx_repo(monkeypatch):
    r = TxRepo()
    logs = []

    def fake_log(actor, action, target, result, reason=""):
        assert not r.in_tx, "트랜잭션 안에서 audit.log()를 불렀습니다"
        logs.append((action, result))
    monkeypatch.setattr(audit, "log", fake_log)
    review.configure(r)
    r.create("users", REV.uid, {"role": "reviewer", "active": True})
    r.logs = logs
    yield r
    review.configure(None)


@pytest.mark.parametrize("retry", [False, True])
def test_audit_only_outside_transaction(tx_repo, retry):
    tx_repo.retry = retry
    make_case(tx_repo)
    v = review.transition(ADMIN, CASE, Status.ASSIGNED, 1, assignee_uid=REV.uid)   # allow
    v = review.transition(REV, CASE, Status.IN_REVIEW, v)                           # allow
    with pytest.raises(ConcurrentUpdate):
        review.transition(REV, CASE, Status.NEEDS_REWORK, v - 1, "사유")              # deny
    with pytest.raises(InvalidTransition):
        review.transition(REV, CASE, Status.RECEIVED, v)                            # deny
    assert [r for _, r in tx_repo.logs] == ["allow", "allow", "deny", "deny"]
    assert len(events(tx_repo)) == 2  # 다시 실행돼도 이벤트는 한 번만
