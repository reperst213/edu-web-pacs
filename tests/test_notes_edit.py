"""services.notes.edit_note 테스트 (#33 2단계). 저장소는 MemoryRepository, require()는 진짜(#9).

트랜잭션 중에 audit.log()가 불리면 실패하는 저장소로 돌린다.
"""
import copy
from datetime import datetime, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, notes
from services.errors import NotFound, PermissionDenied, ValidationError
from services.types import Actor, Status

REG = Actor(uid="u-reg", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
REV2 = Actor(uid="u-rev2", role="reviewer")
ADMIN = Actor(uid="u-admin", role="admin")
CASE = "MC-0001"
T0 = datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc)


class TxRepo(MemoryRepository):
    in_tx = False
    retry = False

    def run_transaction(self, fn):
        self.in_tx = True
        try:
            if self.retry:  # Firestore처럼 첫 실행을 버리고 다시 실행
                scratch = MemoryRepository()
                scratch._data = copy.deepcopy(self._data)
                fn(scratch)
            return super().run_transaction(fn)
        finally:
            self.in_tx = False


@pytest.fixture
def repo(monkeypatch):
    r = TxRepo()
    real_log = audit.log

    def log_outside_tx(*a, **k):
        assert not r.in_tx, "트랜잭션 안에서 audit.log()를 불렀습니다"
        real_log(*a, **k)

    monkeypatch.setattr(audit, "log", log_outside_tx)
    notes.configure(r)
    audit.configure(r)
    r.create("cases", CASE, {"case_id": CASE, "registered_by": REG.uid, "assignee_uid": REV.uid,
                             "status": Status.IN_REVIEW.value, "version": 3})
    r.create("notes", "n1", {"case_id": CASE, "image_id": None, "run_id": None, "author_uid": REV.uid,
                             "body": "처음 메모", "created_at": T0, "updated_at": T0})
    yield r
    notes.configure(None)
    audit.configure(None)


def note(repo):
    return repo.get("notes", "n1")


def revisions(repo):
    return repo.query(notes.revisions_col("n1"))


def logs(repo):
    return [(d["actor_uid"], d["action"], d["target"], d["result"], d["reason"])
            for d in repo.query("audit_logs")]


def set_status(repo, status):
    repo.update("cases", CASE, {"status": status.value})


# ── 정상 ─────────────────────────────────────────────────

def test_edit_saves_and_keeps_previous_version(repo):
    notes.edit_note(REV, "n1", "  고친 메모  ")
    doc = note(repo)
    assert doc["body"] == "고친 메모"
    assert doc["created_at"] == T0 and doc["updated_at"] > T0
    [rev] = revisions(repo)
    assert (rev["body"], rev["updated_at"], rev["archived_by"]) == ("처음 메모", T0, REV.uid)
    assert rev["archived_at"] == doc["updated_at"]


def test_edit_twice_keeps_every_previous_version(repo):
    notes.edit_note(REV, "n1", "둘째")
    notes.edit_note(REV, "n1", "셋째")
    assert note(repo)["body"] == "셋째"
    assert sorted(r["body"] for r in revisions(repo)) == ["둘째", "처음 메모"]


def test_allow_audit_after_save(repo):
    notes.edit_note(REV, "n1", "고친 메모")
    assert logs(repo) == [(REV.uid, "note.write", f"{CASE}/n1", "allow", "메모 수정")]


def test_same_body_is_noop(repo):
    notes.edit_note(REV, "n1", " 처음 메모 ")
    assert revisions(repo) == [] and logs(repo) == []
    assert note(repo)["updated_at"] == T0


def test_transaction_retry_keeps_one_revision_and_one_log(repo):
    repo.retry = True
    notes.edit_note(REV, "n1", "고친 메모")
    assert len(revisions(repo)) == 1 and len(logs(repo)) == 1


def test_revision_follows_prepare_data_rules(repo):
    notes.edit_note(REV, "n1", "고친 메모")
    rid = revisions(repo)[0]["_id"]
    rev = repo.get(notes.revisions_col("n1"), rid)
    assert "_id" not in rev and not [k for k in rev if "." in k]


def test_other_notes_unchanged(repo):
    repo.create("notes", "n2", {"case_id": CASE, "author_uid": REV.uid, "body": "다른 메모",
                                "created_at": T0, "updated_at": T0})
    notes.edit_note(REV, "n1", "고친 메모")
    assert repo.get("notes", "n2")["body"] == "다른 메모"
    assert repo.query(notes.revisions_col("n2")) == []


# ── 권한 ─────────────────────────────────────────────────

@pytest.mark.parametrize("actor", [REG, REV2, ADMIN])
def test_not_assigned_reviewer_denied_by_require(repo, actor):
    with pytest.raises(PermissionDenied):
        notes.edit_note(actor, "n1", "고친 메모")
    assert note(repo)["body"] == "처음 메모" and revisions(repo) == []
    assert [(l[0], l[1], l[3]) for l in logs(repo)] == [(actor.uid, "note.write", "deny")]


def test_only_author_can_edit(repo):
    """배정된 검토자라도 남이 쓴 메모는 못 고친다 (담당자가 바뀐 경우 등)."""
    repo.update("notes", "n1", {"author_uid": "u-old-reviewer"})
    with pytest.raises(PermissionDenied, match="본인이 쓴 메모만"):
        notes.edit_note(REV, "n1", "고친 메모")
    assert note(repo)["body"] == "처음 메모" and revisions(repo) == []
    assert logs(repo) == [(REV.uid, "note.write", f"{CASE}/n1", "deny", "본인이 쓴 메모만 고칠 수 있습니다.")]


# ── 상태 ─────────────────────────────────────────────────

def test_done_case_rejected(repo, monkeypatch):
    # require()도 막지만(검토 중이 아님), 서비스가 따로 완료 문장을 보여 주는지 본다
    from services import permissions
    monkeypatch.setattr(permissions, "require", lambda *a, **k: None)
    set_status(repo, Status.DONE)
    with pytest.raises(ValidationError, match="완료된 케이스의 메모는 고칠 수 없습니다"):
        notes.edit_note(REV, "n1", "고친 메모")
    assert note(repo)["body"] == "처음 메모" and revisions(repo) == []


@pytest.mark.parametrize("status", [Status.RECEIVED, Status.ASSIGNED, Status.NEEDS_REWORK])
def test_not_in_review_rejected(repo, monkeypatch, status):
    from services import permissions
    monkeypatch.setattr(permissions, "require", lambda *a, **k: None)
    set_status(repo, status)
    with pytest.raises(ValidationError, match="검토 중인 케이스의 메모만"):
        notes.edit_note(REV, "n1", "고친 메모")


def test_done_case_denied_by_real_require_too(repo):
    set_status(repo, Status.DONE)
    with pytest.raises(PermissionDenied):
        notes.edit_note(REV, "n1", "고친 메모")
    assert revisions(repo) == []


def test_case_finished_between_check_and_save(repo, monkeypatch):
    """require() 통과 직후 T4로 완료된 경우: 트랜잭션 안에서 다시 확인해 막는다."""
    from services import permissions
    real = permissions.require

    def require_then_finish(actor, action, case=None):
        real(actor, action, case)
        set_status(repo, Status.DONE)

    monkeypatch.setattr(permissions, "require", require_then_finish)
    with pytest.raises(ValidationError, match="완료된 케이스"):
        notes.edit_note(REV, "n1", "고친 메모")
    assert note(repo)["body"] == "처음 메모" and revisions(repo) == [] and logs(repo) == []


# ── 입력 ─────────────────────────────────────────────────

@pytest.mark.parametrize("body", ["", "  ", None])
def test_empty_body_rejected(repo, body):
    with pytest.raises(ValidationError, match="메모 내용을 입력"):
        notes.edit_note(REV, "n1", body)
    assert revisions(repo) == []


def test_length_limit(repo):
    with pytest.raises(ValidationError, match="2,000자까지"):
        notes.edit_note(REV, "n1", "가" * (notes.MAX_LENGTH + 1))
    notes.edit_note(REV, "n1", "가" * notes.MAX_LENGTH)
    assert len(note(repo)["body"]) == notes.MAX_LENGTH


def test_unknown_note(repo):
    with pytest.raises(NotFound, match="메모를 찾을 수 없습니다"):
        notes.edit_note(REV, "n-none", "고친 메모")
    assert logs(repo) == []
