"""services.reports 테스트 (FR-12, #34 1단계: save_draft·get_report). 저장소는 MemoryRepository.

require()는 PR #9 병합 전이라 계획서 18.2 표의 두 줄(note.write, case.read)을 옮긴 가짜를 쓴다.
"""
import copy
from datetime import timedelta

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, permissions, reports
from services.errors import NotFound, PermissionDenied, ValidationError
from services.types import Actor, Status

REG = Actor(uid="u-reg", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
OTHER_REV = Actor(uid="u-rev2", role="reviewer")
ADMIN = Actor(uid="u-admin", role="admin")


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


def plan_rule(actor, action, case):
    mine_reg = case["registered_by"] == actor.uid
    mine_rev = case.get("assignee_uid") == actor.uid
    if action == "note.write":
        return actor.role == "reviewer" and mine_rev and case["status"] == Status.IN_REVIEW.value
    if action == "case.read":
        return (actor.role == "admin" or (actor.role == "registrar" and mine_reg)
                or (actor.role == "reviewer" and mine_rev))
    raise AssertionError(action)


@pytest.fixture
def env(monkeypatch):
    repo = TxRepo()
    calls, logs = [], []

    def fake_require(actor, action, case=None):
        calls.append((actor.uid, action, case["case_id"]))
        if not plan_rule(actor, action, case):
            raise PermissionDenied("권한이 없습니다.")

    def fake_log(actor, action, target, result, reason=""):
        assert not repo.in_tx, "트랜잭션 안에서 audit.log()를 불렀습니다"
        logs.append((actor.uid, action, target, result, reason))

    monkeypatch.setattr(permissions, "require", fake_require)
    monkeypatch.setattr(audit, "log", fake_log)
    reports.configure(repo)
    repo.create("cases", "MC-0001", {
        "case_id": "MC-0001", "registered_by": REG.uid, "assignee_uid": REV.uid,
        "status": Status.IN_REVIEW.value, "version": 3})
    repo.create("processing_runs", "run-a", {"case_id": "MC-0001", "state": "committed"})
    repo.create("processing_runs", "run-b", {"case_id": "MC-0001", "state": "committed"})
    repo.create("processing_runs", "run-pending", {"case_id": "MC-0001", "state": "pending"})
    repo.create("processing_runs", "run-failed", {"case_id": "MC-0001", "state": "failed"})
    repo.create("processing_runs", "run-other", {"case_id": "MC-0002", "state": "committed"})
    yield type("Env", (), {"repo": repo, "calls": calls, "logs": logs})
    reports.configure(None)


def save(actor=REV, findings="경계 불규칙, 색 다양", runs=("run-a",), refs=("ISIC_1",)):
    reports.save_draft(actor, "MC-0001", findings, list(runs), list(refs))


def stored(env):
    return env.repo.get("reports", "MC-0001")


# ── save_draft: 저장 ─────────────────────────────────────

def test_first_save_creates_v1(env):
    save()
    doc = stored(env)
    assert {k: doc[k] for k in ("case_id", "findings", "used_run_ids", "reference_image_ids",
                                "version", "updated_by", "finalized_by", "finalized_at")} == {
        "case_id": "MC-0001", "findings": "경계 불규칙, 색 다양", "used_run_ids": ["run-a"],
        "reference_image_ids": ["ISIC_1"], "version": 1, "updated_by": "u-rev",
        "finalized_by": None, "finalized_at": None}
    assert doc["created_at"] == doc["updated_at"]
    assert doc["updated_at"].utcoffset() == timedelta(0)


def test_second_save_overwrites_and_bumps_version(env):
    save()
    first_created = stored(env)["created_at"]
    save(findings="고친 소견", runs=("run-b", "run-a"), refs=())
    doc = stored(env)
    assert (doc["findings"], doc["used_run_ids"], doc["reference_image_ids"], doc["version"]) == \
        ("고친 소견", ["run-b", "run-a"], [], 2)
    assert doc["created_at"] == first_created


def test_saved_doc_follows_prepare_data_rules(env):
    save()
    doc = stored(env)
    assert "_id" not in doc
    assert not [k for k in doc if "." in k]


def test_strips_findings_and_dedupes_ids_in_order(env):
    save(findings="  소견  \n", runs=("run-b", "run-a", "run-b"), refs=("ISIC_2", " ISIC_1", "ISIC_2"))
    doc = stored(env)
    assert doc["findings"] == "소견"
    assert doc["used_run_ids"] == ["run-b", "run-a"]
    assert doc["reference_image_ids"] == ["ISIC_2", "ISIC_1"]


def test_empty_findings_allowed_as_draft(env):
    reports.save_draft(REV, "MC-0001", "", None, None)
    doc = stored(env)
    assert (doc["findings"], doc["used_run_ids"], doc["reference_image_ids"]) == ("", [], [])


# ── save_draft: 권한·감사 로그 ───────────────────────────

def test_require_first_with_note_write(env):
    save()
    assert env.calls == [("u-rev", "note.write", "MC-0001")]


@pytest.mark.parametrize("actor", [REG, OTHER_REV, ADMIN])
def test_denied_saves_nothing(env, actor):
    with pytest.raises(PermissionDenied):
        save(actor)
    assert stored(env) is None
    assert env.logs == []  # 거부 기록은 require()가 남긴다 (#9)


def test_allow_audit_after_save_outside_transaction(env):
    save()
    save(findings="v2")
    assert env.logs == [
        ("u-rev", "note.write", "reports/MC-0001", "allow", "리포트 초안 저장 (v1)"),
        ("u-rev", "note.write", "reports/MC-0001", "allow", "리포트 초안 저장 (v2)")]


def test_transaction_retry_writes_and_logs_once(env):
    env.repo.retry = True  # Firestore가 충돌로 fn을 다시 실행한 경우
    save()
    assert stored(env)["version"] == 1
    assert len(env.logs) == 1


def test_audit_failure_keeps_saved_draft(env, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("저장소 오류")
    monkeypatch.setattr(audit, "log", broken)
    save()
    assert stored(env)["version"] == 1


# ── save_draft: 상태·잠금 ────────────────────────────────

@pytest.mark.parametrize("status", [Status.RECEIVED, Status.ASSIGNED, Status.NEEDS_REWORK, Status.DONE])
def test_only_in_review(env, monkeypatch, status):
    monkeypatch.setattr(permissions, "require", lambda *a, **k: None)  # require가 놓쳐도
    env.repo.update("cases", "MC-0001", {"status": status.value})
    with pytest.raises(ValidationError, match="검토 중인 케이스"):
        save()
    assert stored(env) is None


def test_status_changed_after_permission_check(env, monkeypatch):
    """require() 통과 직후 T4로 완료된 경우: 트랜잭션 안에서 다시 확인해 막는다."""
    real = permissions.require

    def require_then_finish(actor, action, case=None):
        real(actor, action, case)
        env.repo.update("cases", "MC-0001", {"status": Status.DONE.value})

    monkeypatch.setattr(permissions, "require", require_then_finish)
    with pytest.raises(ValidationError, match="검토 중인 케이스"):
        save()
    assert stored(env) is None and env.logs == []


def test_finalized_report_is_locked(env):
    save()
    env.repo.update("reports", "MC-0001", {"finalized_at": stored(env)["updated_at"],
                                           "finalized_by": "u-rev"})
    with pytest.raises(ValidationError, match="확정된 리포트"):
        save(findings="확정 뒤 수정")
    assert stored(env)["findings"] == "경계 불규칙, 색 다양"


# ── save_draft: 입력 검사 ────────────────────────────────

def test_findings_length_limit(env):
    save(findings="가" * reports.MAX_FINDINGS)
    with pytest.raises(ValidationError, match="5,000자까지"):
        save(findings="가" * (reports.MAX_FINDINGS + 1))
    assert stored(env)["version"] == 1


@pytest.mark.parametrize("findings", [None, 123, ["소견"]])
def test_findings_must_be_text(env, findings):
    with pytest.raises(ValidationError, match="소견은 글자로"):
        reports.save_draft(REV, "MC-0001", findings, [], [])


@pytest.mark.parametrize("run_id,msg", [
    ("run-other", "이 케이스의 처리 이력이 아닙니다"),
    ("run-none", "이 케이스의 처리 이력이 아닙니다"),
    ("run-pending", "끝나지 않았거나 실패한"),
    ("run-failed", "끝나지 않았거나 실패한"),
])
def test_rejects_bad_runs(env, run_id, msg):
    with pytest.raises(ValidationError, match=msg):
        save(runs=("run-a", run_id))
    assert stored(env) is None


@pytest.mark.parametrize("bad", ["ISIC_1", ["ISIC_1", ""], ["ISIC_1", 3]])
def test_rejects_bad_reference_list(env, bad):
    with pytest.raises(ValidationError, match="참고 사례 목록 형식"):
        reports.save_draft(REV, "MC-0001", "소견", [], bad)


def test_reference_limit(env):
    with pytest.raises(ValidationError, match="20개까지"):
        save(refs=[f"ISIC_{i}" for i in range(reports.MAX_REFERENCES + 1)])


def test_unknown_case(env):
    with pytest.raises(NotFound):
        reports.save_draft(REV, "MC-9999", "소견", [], [])
    assert env.calls == []


# ── get_report ───────────────────────────────────────────

def test_get_report_empty_shape_before_save(env):
    got = reports.get_report(REV, "MC-0001")
    assert got == {"case_id": "MC-0001", "findings": "", "used_run_ids": [], "reference_image_ids": [],
                   "version": 0, "updated_by": None, "updated_at": None,
                   "finalized_by": None, "finalized_at": None}
    assert env.calls == [("u-rev", "case.read", "MC-0001")]


@pytest.mark.parametrize("actor", [REG, REV, ADMIN])
def test_get_report_allowed(env, actor):
    save()
    got = reports.get_report(actor, "MC-0001")
    assert (got["findings"], got["version"]) == ("경계 불규칙, 색 다양", 1)


def test_get_report_denied_for_unassigned_reviewer(env):
    with pytest.raises(PermissionDenied):
        reports.get_report(OTHER_REV, "MC-0001")


def test_get_report_does_not_audit(env):
    save()
    reports.get_report(ADMIN, "MC-0001")
    assert len(env.logs) == 1


def test_get_report_unknown_case(env):
    with pytest.raises(NotFound):
        reports.get_report(ADMIN, "MC-9999")


# ── finalize는 아직 ─────────────────────────────────────

def test_finalize_waits_for_transition():
    with pytest.raises(NotImplementedError, match="transition"):
        reports.finalize(REV, "MC-0001")


def test_requires_configure():
    reports.configure(None)
    with pytest.raises(RuntimeError):
        reports.get_report(ADMIN, "MC-0001")
