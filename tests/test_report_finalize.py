"""reports.finalize(tx, ...)·reports.reopen(tx, ...) 테스트 (#64).

1) 단위: 확정·잠금·이전 판 보존, 소견 없으면 거부, 트랜잭션 안에서 audit을 부르지 않음
2) #62 비교: review.transition()의 T4·T6이 지금 직접 쓰는 리포트 결과와 이 함수들의 결과가 같은지.
   review.transition()이 아직 스텁이면(#62 병합 전) 건너뛰고, #62가 병합되면 저절로 돈다.
"""
import copy
from datetime import datetime, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, permissions, reports, review
from services.errors import AppError, ValidationError
from services.types import Actor, Status

REG = Actor(uid="u-reg", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
ADMIN = Actor(uid="u-admin", role="admin")
CASE = "MC-0001"
T_DONE = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)
T_REOPEN = datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc)


class TxRepo(MemoryRepository):
    """트랜잭션 중인지 표시한다. 트랜잭션 중 audit.log()가 불리면 테스트가 실패한다."""

    in_tx = False

    def run_transaction(self, fn):
        self.in_tx = True
        try:
            return super().run_transaction(fn)
        finally:
            self.in_tx = False


@pytest.fixture
def repo(monkeypatch):
    r = TxRepo()

    def no_audit_in_tx(*a, **k):
        assert not r.in_tx, "트랜잭션 안에서 audit.log()를 불렀습니다"

    monkeypatch.setattr(audit, "log", no_audit_in_tx)
    r.create("reports", CASE, {"case_id": CASE, "findings": "경계 불규칙", "used_run_ids": ["run-1"],
                               "reference_image_ids": ["ISIC_1"], "version": 2, "updated_by": REV.uid,
                               "updated_at": T_DONE, "finalized_by": None, "finalized_at": None})
    return r


def report(repo):
    return repo.get("reports", CASE)


# ── finalize ─────────────────────────────────────────────

def test_finalize_locks_and_bumps_version(repo):
    v = repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T_DONE))
    doc = report(repo)
    assert v == 3
    assert (doc["finalized_by"], doc["finalized_at"], doc["version"]) == (REV.uid, T_DONE, 3)
    assert doc["findings"] == "경계 불규칙"  # 내용은 그대로


def test_finalize_without_at_uses_now_utc(repo):
    repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE))
    assert report(repo)["finalized_at"].utcoffset().total_seconds() == 0


@pytest.mark.parametrize("findings", ["", "   \n", None])
def test_finalize_rejects_empty_findings_and_rolls_back(repo, findings):
    repo.update("reports", CASE, {"findings": findings})
    before = report(repo)

    def t4(tx):  # transition()처럼 같은 트랜잭션에서 케이스도 바꾸려던 상황
        tx.update("reports", CASE, {"note": "이 쓰기도 취소돼야 함"})
        reports.finalize(tx, REV, CASE, at=T_DONE)

    with pytest.raises(ValidationError, match="리포트 소견"):
        repo.run_transaction(t4)
    assert report(repo) == before


def test_finalize_rejects_missing_report(repo):
    with pytest.raises(ValidationError, match="리포트 소견"):
        repo.run_transaction(lambda tx: reports.finalize(tx, REV, "MC-9999"))
    assert repo.get("reports", "MC-9999") is None


def test_save_draft_is_locked_after_finalize(repo, monkeypatch):
    monkeypatch.setattr(permissions, "require", lambda *a, **k: None)
    reports.configure(repo)
    repo.create("cases", CASE, {"case_id": CASE, "status": Status.IN_REVIEW.value})
    repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T_DONE))
    with pytest.raises(ValidationError, match="확정된 리포트"):
        reports.save_draft(REV, CASE, "확정 뒤 수정", [], [])
    reports.configure(None)


# ── reopen ───────────────────────────────────────────────

def finalized(repo):
    repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T_DONE))
    return report(repo)


def test_reopen_keeps_previous_version_and_unlocks(repo):
    before = finalized(repo)
    rid = repo.run_transaction(
        lambda tx: reports.reopen(tx, ADMIN, CASE, reason="소견 수정 필요", at=T_REOPEN))
    [rev] = repo.query(reports.revisions_col(CASE))
    assert rev["_id"] == rid
    assert {k: v for k, v in rev.items() if k != "_id"} == {
        **before, "archived_at": T_REOPEN, "archived_by": ADMIN.uid, "reason": "소견 수정 필요"}
    doc = report(repo)
    assert (doc["finalized_by"], doc["finalized_at"]) == (None, None)
    assert (doc["findings"], doc["version"]) == (before["findings"], before["version"])


def test_reopen_revision_follows_prepare_data_rules(repo):
    finalized(repo)
    repo.run_transaction(lambda tx: reports.reopen(tx, ADMIN, CASE, reason="r"))
    rev = repo.get(reports.revisions_col(CASE), repo.query(reports.revisions_col(CASE))[0]["_id"])
    assert "_id" not in rev and not [k for k in rev if "." in k]


@pytest.mark.parametrize("setup", ["not_finalized", "missing"])
def test_reopen_without_finalized_report_does_nothing(repo, setup):
    case_id = CASE if setup == "not_finalized" else "MC-9999"
    before = report(repo)
    assert repo.run_transaction(lambda tx: reports.reopen(tx, ADMIN, case_id, reason="r")) is None
    assert repo.query(reports.revisions_col(case_id)) == []
    assert report(repo) == before


def test_finalize_reopen_finalize_keeps_two_revisions(repo):
    finalized(repo)
    repo.run_transaction(lambda tx: reports.reopen(tx, ADMIN, CASE, reason="1차", at=T_REOPEN))
    repo.update("reports", CASE, {"findings": "고친 소견"})
    repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T_REOPEN))
    repo.run_transaction(lambda tx: reports.reopen(tx, ADMIN, CASE, reason="2차", at=T_REOPEN))
    revs = repo.query(reports.revisions_col(CASE))
    assert sorted((r["reason"], r["findings"], r["version"]) for r in revs) == [
        ("1차", "경계 불규칙", 3), ("2차", "고친 소견", 4)]


def test_save_draft_works_again_after_reopen(repo, monkeypatch):
    monkeypatch.setattr(permissions, "require", lambda *a, **k: None)
    reports.configure(repo)
    repo.create("cases", CASE, {"case_id": CASE, "status": Status.IN_REVIEW.value})
    finalized(repo)
    repo.run_transaction(lambda tx: reports.reopen(tx, ADMIN, CASE, reason="r"))
    reports.save_draft(REV, CASE, "재검토 소견", [], [])
    assert report(repo)["findings"] == "재검토 소견"
    reports.configure(None)


# ── #62 review.transition()과 결과 비교 ───────────────────

HAS_TRANSITION = hasattr(review, "TRANSITIONS")


def _seed(repo):
    """T4·T6이 가능한 케이스 (검토 중, committed 처리 이력, 소견 있는 리포트)."""
    repo.create("users", REV.uid, {"role": "reviewer", "active": True})
    repo.create("cases", CASE, {"case_id": CASE, "registered_by": REG.uid, "assignee_uid": REV.uid,
                                "status": Status.IN_REVIEW.value, "version": 5})
    repo.create("processing_runs", "run-1", {"case_id": CASE, "state": "committed"})


def _strip_id(docs):
    return sorted(({k: v for k, v in d.items() if k != "_id"} for d in docs), key=repr)


@pytest.mark.skipif(not HAS_TRANSITION, reason="review.transition()은 #62 병합 뒤")
def test_same_result_as_transition_t4_t6(repo, monkeypatch):
    # A: #62 transition()이 직접 쓰는 결과
    a = copy.deepcopy(repo)
    _seed(a)
    review.configure(a)
    times = iter([T_DONE, T_REOPEN])
    monkeypatch.setattr(review, "_now", lambda: next(times))
    v = review.transition(REV, CASE, Status.DONE, 5)                       # T4
    review.transition(ADMIN, CASE, Status.IN_REVIEW, v, "소견 수정 필요")    # T6
    review.configure(None)

    # B: 이 PR의 finalize/reopen
    b = copy.deepcopy(repo)
    _seed(b)
    b.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T_DONE))
    after_t4_b = b.get("reports", CASE)
    b.run_transaction(lambda tx: reports.reopen(tx, ADMIN, CASE, reason="소견 수정 필요", at=T_REOPEN))

    assert a.get("reports", CASE) == b.get("reports", CASE)
    assert _strip_id(a.query(reports.revisions_col(CASE))) == _strip_id(b.query(reports.revisions_col(CASE)))
    # T4 직후 판(= revision에 들어간 내용)도 같은지
    [rev_a] = _strip_id(a.query(reports.revisions_col(CASE)))
    assert {k: v for k, v in rev_a.items() if k not in ("archived_at", "archived_by", "reason")} == after_t4_b


@pytest.mark.skipif(not HAS_TRANSITION, reason="review.transition()은 #62 병합 뒤")
def test_empty_findings_rejected_by_both(repo, monkeypatch):
    """둘 다 거부하고 아무것도 바꾸지 않는다. 예외 종류는 다르다:
    #62 transition()은 InvalidTransition(상태 조건), finalize()는 ValidationError(#64 요청).
    호출부를 바꿀 때 transition()이 finalize()의 AppError를 _Rejected로 감싸 deny 기록을 남겨야 한다."""
    repo.update("reports", CASE, {"findings": "  "})
    a, b = copy.deepcopy(repo), copy.deepcopy(repo)
    _seed(a), _seed(b)
    review.configure(a)
    with pytest.raises(AppError) as ea:
        review.transition(REV, CASE, Status.DONE, 5)
    review.configure(None)
    with pytest.raises(ValidationError):
        b.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T_DONE))
    assert type(ea.value).__name__ == "InvalidTransition"
    assert a.get("reports", CASE) == b.get("reports", CASE) == repo.get("reports", CASE)
    assert a.get("cases", CASE)["status"] == Status.IN_REVIEW.value


# ── #64 호출부 교체: transition()의 T4·T6이 finalize/reopen을 부른다 ──────

def test_t4_t6_call_finalize_and_reopen(repo, monkeypatch):
    _seed(repo)
    review.configure(repo)
    calls = []
    real_finalize, real_reopen = reports.finalize, reports.reopen

    def spy_finalize(tx, actor, case_id, *, at=None):
        calls.append(("finalize", actor.uid, case_id, at))
        return real_finalize(tx, actor, case_id, at=at)

    def spy_reopen(tx, actor, case_id, *, reason="", at=None):
        calls.append(("reopen", actor.uid, case_id, reason, at))
        return real_reopen(tx, actor, case_id, reason=reason, at=at)

    monkeypatch.setattr(reports, "finalize", spy_finalize)
    monkeypatch.setattr(reports, "reopen", spy_reopen)
    times = iter([T_DONE, T_REOPEN])
    monkeypatch.setattr(review, "_now", lambda: next(times))
    try:
        v = review.transition(REV, CASE, Status.DONE, 5)
        assert report(repo)["finalized_at"] == T_DONE
        review.transition(ADMIN, CASE, Status.IN_REVIEW, v, "소견 수정 필요")
    finally:
        review.configure(None)
    assert calls == [("finalize", REV.uid, CASE, T_DONE),
                     ("reopen", ADMIN.uid, CASE, "소견 수정 필요", T_REOPEN)]
    assert report(repo)["finalized_at"] is None
    assert len(repo.query(reports.revisions_col(CASE))) == 1


def _snapshot(repo):
    return (copy.deepcopy(repo.get("cases", CASE)), copy.deepcopy(report(repo)),
            repo.query(review.events_col(CASE)))


def _deny_logs(monkeypatch, repo):
    logs = []

    def log(actor, action, target, result, reason=""):
        assert not repo.in_tx, "트랜잭션 안에서 audit.log()를 불렀습니다"
        logs.append((action, result, reason))
    monkeypatch.setattr(audit, "log", log)
    return logs


def test_t4_with_empty_findings_cancels_whole_transition(repo, monkeypatch):
    _seed(repo)
    repo.update("reports", CASE, {"findings": "   "})
    review.configure(repo)
    logs = _deny_logs(monkeypatch, repo)
    before = _snapshot(repo)
    try:
        with pytest.raises(AppError, match="소견"):
            review.transition(REV, CASE, Status.DONE, 5)
    finally:
        review.configure(None)
    assert _snapshot(repo) == before  # 케이스 상태·version, 리포트, events 모두 그대로
    assert before[0]["status"] == Status.IN_REVIEW.value and before[2] == []
    assert [(a, r) for a, r, _ in logs] == [("review.complete", "deny")]


def test_t4_rolled_back_when_finalize_fails_after_writing(repo, monkeypatch):
    """finalize()가 리포트를 쓴 뒤 실패해도 케이스·events·리포트가 모두 취소되고 deny로 남는다."""
    _seed(repo)
    review.configure(repo)
    logs = _deny_logs(monkeypatch, repo)
    real_finalize = reports.finalize

    def finalize_then_fail(tx, actor, case_id, *, at=None):
        real_finalize(tx, actor, case_id, at=at)
        raise ValidationError("확정 중 실패")
    monkeypatch.setattr(reports, "finalize", finalize_then_fail)
    before = _snapshot(repo)
    try:
        with pytest.raises(ValidationError, match="확정 중 실패"):
            review.transition(REV, CASE, Status.DONE, 5)
    finally:
        review.configure(None)
    assert _snapshot(repo) == before
    assert report(repo)["finalized_at"] is None
    assert logs == [("review.complete", "deny", "확정 중 실패")]
