"""services.audit.list_logs 테스트 (#48). 관리자만, 최신순, 필터, 페이지 넘기기."""
from datetime import datetime, timedelta, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from services import audit, permissions
from services.errors import PermissionDenied
from services.types import Actor

ADMIN = Actor(uid="u-adm", role="admin")
REV = Actor(uid="u-rev", role="reviewer")
T0 = datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def repo(monkeypatch):
    r = MemoryRepository()

    def fake_require(actor, action, case=None):
        assert action == "audit.read"
        if actor.role != "admin":
            raise PermissionDenied("관리자만 할 수 있습니다.")

    monkeypatch.setattr(permissions, "require", fake_require)
    audit.configure(r)
    # 5분 간격으로 7건: 짝수는 u-rev의 case.read deny, 홀수는 u-adm의 user.manage allow
    for i in range(7):
        r.create("audit_logs", f"log{i}", {
            "actor_uid": "u-rev" if i % 2 == 0 else "u-adm",
            "action": "case.read" if i % 2 == 0 else "user.manage",
            "target": f"T{i}", "result": "deny" if i % 2 == 0 else "allow",
            "reason": "", "at": T0 + timedelta(minutes=5 * i)})
    yield r
    audit.configure(None)


def ids(rows):
    return [r["log_id"] for r in rows]


def test_newest_first_with_log_id(repo):
    rows, cursor = audit.list_logs(ADMIN)
    assert ids(rows) == ["log6", "log5", "log4", "log3", "log2", "log1", "log0"]
    assert cursor is None
    assert "_id" not in rows[0] and rows[0]["target"] == "T6"


def test_reviewer_cannot_read(repo):
    with pytest.raises(PermissionDenied):
        audit.list_logs(REV)


@pytest.mark.parametrize("kwargs,expected", [
    ({"action": "user.manage"}, ["log5", "log3", "log1"]),
    ({"result": "deny"}, ["log6", "log4", "log2", "log0"]),
    ({"actor_uid": "u-rev", "result": "deny"}, ["log6", "log4", "log2", "log0"]),
    ({"actor_uid": "u-rev", "result": "allow"}, []),
])
def test_filters(repo, kwargs, expected):
    rows, _ = audit.list_logs(ADMIN, **kwargs)
    assert ids(rows) == expected


def test_pages(repo):
    p1, c1 = audit.list_logs(ADMIN, limit=3)
    p2, c2 = audit.list_logs(ADMIN, limit=3, start_after=c1)
    p3, c3 = audit.list_logs(ADMIN, limit=3, start_after=c2)
    assert (ids(p1), ids(p2), ids(p3)) == (["log6", "log5", "log4"], ["log3", "log2", "log1"], ["log0"])
    assert (c1, c2, c3) == ("log4", "log1", None)


def test_exact_page_has_no_next(repo):
    rows, cursor = audit.list_logs(ADMIN, limit=7)
    assert len(rows) == 7 and cursor is None


def test_unknown_result_filter(repo):
    with pytest.raises(ValueError):
        audit.list_logs(ADMIN, result="ok")


def test_reading_is_not_logged(repo):
    audit.list_logs(ADMIN)
    assert len(repo.query("audit_logs")) == 7
