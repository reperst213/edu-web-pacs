"""services.admin 테스트: 사용자 목록·역할 변경 (#48). 저장소는 MemoryRepository.

require()는 PR #9 병합 전이라 계획서 18.2 표의 해당 줄(user.manage = admin)만 옮긴 가짜를 쓴다.
"""
import pytest

from repositories.memory_repo import MemoryRepository
from services import admin, audit, permissions
from services.errors import NotFound, PermissionDenied, ValidationError
from services.types import Actor

ADMIN = Actor(uid="u-adm", role="admin")
REV = Actor(uid="u-rev", role="reviewer")
REG = Actor(uid="u-reg", role="registrar")


@pytest.fixture
def env(monkeypatch):
    repo = MemoryRepository()
    calls = []

    def fake_require(actor, action, case=None):
        calls.append((actor.uid, action))
        if action in ("user.manage", "audit.read") and actor.role != "admin":
            raise PermissionDenied("관리자만 할 수 있습니다.")

    monkeypatch.setattr(permissions, "require", fake_require)
    admin.configure(repo)
    audit.configure(repo)
    for uid, email, role in [("u-adm", "adm@x.test", "admin"), ("u-rev", "rev@x.test", "reviewer"),
                             ("u-reg", "reg@x.test", "registrar")]:
        repo.create("users", uid, {"email": email, "display_name": uid, "role": role, "active": True})
    yield type("Env", (), {"repo": repo, "calls": calls})
    admin.configure(None)
    audit.configure(None)


def audit_rows(env):
    return [(d["actor_uid"], d["action"], d["target"], d["result"], d["reason"])
            for d in env.repo.query("audit_logs")]


# ── list_users ───────────────────────────────────────────

def test_list_users_sorted_by_email(env):
    users = admin.list_users(ADMIN)
    assert [u["email"] for u in users] == ["adm@x.test", "reg@x.test", "rev@x.test"]
    assert users[0] == {"uid": "u-adm", "email": "adm@x.test", "display_name": "u-adm",
                        "role": "admin", "active": True}
    assert env.calls == [("u-adm", "user.manage")]


@pytest.mark.parametrize("actor", [REV, REG])
def test_list_users_admin_only(env, actor):
    with pytest.raises(PermissionDenied):
        admin.list_users(actor)


def test_list_users_does_not_audit(env):
    admin.list_users(ADMIN)
    assert audit_rows(env) == []


# ── set_role ─────────────────────────────────────────────

def test_set_role_saves_and_audits(env):
    admin.set_role(ADMIN, "u-rev", "registrar")
    assert env.repo.get("users", "u-rev")["role"] == "registrar"
    assert env.calls == [("u-adm", "user.manage")]
    assert audit_rows(env) == [
        ("u-adm", "user.manage", "users/u-rev", "allow", "역할 변경: 검토자 → 등록 담당자")]


@pytest.mark.parametrize("actor", [REV, REG])
def test_set_role_admin_only(env, actor):
    with pytest.raises(PermissionDenied):
        admin.set_role(actor, "u-reg", "admin")
    assert env.repo.get("users", "u-reg")["role"] == "registrar"
    assert audit_rows(env) == []


@pytest.mark.parametrize("role", ["superuser", "", None, "Admin"])
def test_set_role_rejects_unknown_role(env, role):
    with pytest.raises(ValidationError, match="알 수 없는 역할"):
        admin.set_role(ADMIN, "u-rev", role)
    assert env.repo.get("users", "u-rev")["role"] == "reviewer"


def test_set_role_cannot_change_self(env):
    with pytest.raises(ValidationError, match="자기 역할"):
        admin.set_role(ADMIN, "u-adm", "reviewer")
    assert env.repo.get("users", "u-adm")["role"] == "admin"


def test_set_role_unknown_user(env):
    with pytest.raises(NotFound):
        admin.set_role(ADMIN, "u-none", "reviewer")


def test_set_role_same_role_is_noop(env):
    admin.set_role(ADMIN, "u-rev", "reviewer")
    assert audit_rows(env) == []


def test_set_role_keeps_other_fields(env):
    admin.set_role(ADMIN, "u-rev", "admin")
    doc = env.repo.get("users", "u-rev")
    assert (doc["email"], doc["active"], doc["role"]) == ("rev@x.test", True, "admin")


def test_audit_failure_keeps_role_change(env, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("저장소 오류")
    monkeypatch.setattr(audit, "log", broken)
    admin.set_role(ADMIN, "u-rev", "admin")
    assert env.repo.get("users", "u-rev")["role"] == "admin"


def test_assign_and_reopen_wait_for_transition():
    with pytest.raises(NotImplementedError, match="#31"):
        admin.assign(ADMIN, "MC-0001", "u-rev")
    with pytest.raises(NotImplementedError, match="#31"):
        admin.reopen(ADMIN, "MC-0001", "사유")
