"""services.notes 테스트 (FR-11, M1 범위). 저장소는 MemoryRepository.

require()는 PR #9가 아직 병합 전이라, 계획서 18.2 표의 해당 두 줄(note.write, case.read)만
그대로 옮긴 가짜로 바꿔 끼운다. 어떤 action·case로 불렀는지도 기록해서 확인한다.
"""
from datetime import timedelta

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, notes, permissions
from services.errors import NotFound, PermissionDenied, ValidationError
from services.types import Actor, Status

REG = Actor(uid="u-reg", role="registrar")
REV = Actor(uid="u-rev", role="reviewer")
OTHER_REV = Actor(uid="u-rev2", role="reviewer")
ADMIN = Actor(uid="u-admin", role="admin")


def plan_rule(actor, action, case):
    """계획서 18.2: note.write = reviewer(본인 배정 + 검토 중),
    case.read = registrar(본인 등록) · reviewer(본인 배정) · admin."""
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
    repo = MemoryRepository()
    calls = []

    def fake_require(actor, action, case=None):
        calls.append((actor.uid, action, case["case_id"]))
        if not plan_rule(actor, action, case):
            raise PermissionDenied("권한이 없습니다.")

    monkeypatch.setattr(permissions, "require", fake_require)
    notes.configure(repo)
    audit.configure(repo)
    repo.create("cases", "MC-0001", {
        "case_id": "MC-0001", "registered_by": REG.uid, "assignee_uid": REV.uid,
        "status": Status.IN_REVIEW.value, "version": 3})
    repo.create("images", "IMG-aaa", {"case_id": "MC-0001"})
    repo.create("images", "IMG-other", {"case_id": "MC-0002"})
    repo.create("processing_runs", "run-1", {"case_id": "MC-0001", "image_id": "IMG-aaa"})
    yield type("Env", (), {"repo": repo, "calls": calls})
    notes.configure(None)
    audit.configure(None)


def set_status(env, status: Status):
    env.repo.update("cases", "MC-0001", {"status": status.value})


def audit_rows(env):
    return [(d["actor_uid"], d["action"], d["target"], d["result"])
            for d in env.repo.query("audit_logs")]


# ── add_note ─────────────────────────────────────────────

def test_add_note_saves_fields(env):
    nid = notes.add_note(REV, "MC-0001", "  경계가 불규칙함  ", image_id="IMG-aaa", run_id="run-1")
    doc = env.repo.get("notes", nid)
    assert {k: doc[k] for k in ("case_id", "image_id", "run_id", "author_uid", "body")} == {
        "case_id": "MC-0001", "image_id": "IMG-aaa", "run_id": "run-1",
        "author_uid": "u-rev", "body": "경계가 불규칙함"}
    assert doc["created_at"] == doc["updated_at"]
    assert doc["created_at"].utcoffset() == timedelta(0)


def test_add_note_checks_permission_first(env):
    notes.add_note(REV, "MC-0001", "메모")
    assert env.calls == [("u-rev", "note.write", "MC-0001")]


def test_add_note_writes_allow_audit_after_save(env):
    nid = notes.add_note(REV, "MC-0001", "메모")
    assert audit_rows(env) == [("u-rev", "note.write", f"MC-0001/{nid}", "allow")]


@pytest.mark.parametrize("actor", [REG, OTHER_REV, ADMIN])
def test_add_note_denied_saves_nothing(env, actor):
    with pytest.raises(PermissionDenied):
        notes.add_note(actor, "MC-0001", "메모")
    assert env.repo.query("notes") == []
    assert audit_rows(env) == []  # 거부 기록은 require()가 남긴다 (#9)


@pytest.mark.parametrize("status", [Status.RECEIVED, Status.ASSIGNED,
                                    Status.NEEDS_REWORK, Status.DONE])
def test_add_note_only_in_review(env, monkeypatch, status):
    # require()가 상태를 놓쳐도 서비스가 한 번 더 막는지 본다
    monkeypatch.setattr(permissions, "require", lambda *a, **k: None)
    set_status(env, status)
    with pytest.raises(ValidationError, match="검토 중인 케이스"):
        notes.add_note(REV, "MC-0001", "메모")
    assert env.repo.query("notes") == []


@pytest.mark.parametrize("body", ["", "   ", "\n\t", None])
def test_add_note_rejects_empty(env, body):
    with pytest.raises(ValidationError, match="메모 내용을 입력"):
        notes.add_note(REV, "MC-0001", body)
    assert env.repo.query("notes") == []


def test_add_note_length_limit(env):
    notes.add_note(REV, "MC-0001", "가" * notes.MAX_LENGTH)
    with pytest.raises(ValidationError, match="2,000자까지"):
        notes.add_note(REV, "MC-0001", "가" * (notes.MAX_LENGTH + 1))
    assert len(env.repo.query("notes")) == 1


@pytest.mark.parametrize("kwargs", [
    {"image_id": "IMG-other"},   # 다른 케이스의 영상
    {"image_id": "IMG-none"},    # 없는 영상
    {"run_id": "run-none"},      # 없는 처리 이력
])
def test_add_note_rejects_foreign_links(env, kwargs):
    with pytest.raises(ValidationError, match="이 케이스의"):
        notes.add_note(REV, "MC-0001", "메모", **kwargs)
    assert env.repo.query("notes") == []


def test_add_note_unknown_case(env):
    with pytest.raises(NotFound):
        notes.add_note(REV, "MC-9999", "메모")
    assert env.calls == []


def test_audit_failure_keeps_saved_note(env, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("저장소 오류")
    monkeypatch.setattr(audit, "log", broken)
    nid = notes.add_note(REV, "MC-0001", "메모")
    assert env.repo.get("notes", nid)["body"] == "메모"


def test_requires_configure(env):
    notes.configure(None)
    with pytest.raises(RuntimeError):
        notes.add_note(REV, "MC-0001", "메모")


# ── list_notes ───────────────────────────────────────────

def test_list_notes_oldest_first_with_note_id(env):
    a = notes.add_note(REV, "MC-0001", "첫째")
    b = notes.add_note(REV, "MC-0001", "둘째")
    env.repo.create("notes", "x", {"case_id": "MC-0002", "body": "다른 케이스",
                                   "created_at": env.repo.get("notes", a)["created_at"]})
    got = notes.list_notes(REV, "MC-0001")
    assert [(n["note_id"], n["body"]) for n in got] == [(a, "첫째"), (b, "둘째")]
    assert all("_id" not in n for n in got)


@pytest.mark.parametrize("actor", [REG, REV, ADMIN])
def test_list_notes_allowed(env, actor):
    notes.add_note(REV, "MC-0001", "메모")
    assert len(notes.list_notes(actor, "MC-0001")) == 1
    assert env.calls[-1] == (actor.uid, "case.read", "MC-0001")


def test_list_notes_denied_for_unassigned_reviewer(env):
    with pytest.raises(PermissionDenied):
        notes.list_notes(OTHER_REV, "MC-0001")


def test_list_notes_does_not_audit(env):
    nid = notes.add_note(REV, "MC-0001", "메모")
    notes.list_notes(ADMIN, "MC-0001")
    assert audit_rows(env) == [("u-rev", "note.write", f"MC-0001/{nid}", "allow")]


def test_list_notes_unknown_case(env):
    with pytest.raises(NotFound):
        notes.list_notes(ADMIN, "MC-9999")
