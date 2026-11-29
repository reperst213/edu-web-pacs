"""메모리 저장소 테스트 (담당: 팀원 2)."""
import pytest

from repositories.base import AlreadyExists, DocumentNotFound
from repositories.memory_repo import MemoryRepository


@pytest.fixture
def repo():
    r = MemoryRepository()
    r.create("cases", "MC-0001", {"status": "RECEIVED", "body_site": "torso", "n": 3})
    r.create("cases", "MC-0002", {"status": "ASSIGNED", "body_site": "head/neck", "n": 1})
    r.create("cases", "MC-0003", {"status": "ASSIGNED", "body_site": "torso", "n": 2})
    return r


def test_create_and_get(repo):
    assert repo.get("cases", "MC-0001")["status"] == "RECEIVED"


def test_get_missing_returns_none(repo):
    assert repo.get("cases", "MC-9999") is None
    assert repo.get("no_such_col", "x") is None


def test_create_duplicate_raises(repo):
    with pytest.raises(AlreadyExists):
        repo.create("cases", "MC-0001", {"status": "RECEIVED"})


def test_update_changes_only_given_fields(repo):
    repo.update("cases", "MC-0001", {"status": "ASSIGNED"})
    doc = repo.get("cases", "MC-0001")
    assert doc["status"] == "ASSIGNED"
    assert doc["body_site"] == "torso"


def test_update_missing_raises(repo):
    with pytest.raises(DocumentNotFound):
        repo.update("cases", "MC-9999", {"status": "ASSIGNED"})


def test_get_returns_copy(repo):
    doc = repo.get("cases", "MC-0001")
    doc["status"] = "HACKED"
    assert repo.get("cases", "MC-0001")["status"] == "RECEIVED"


def test_query_where(repo):
    result = repo.query("cases", where=[("status", "==", "ASSIGNED")])
    assert sorted(d["_id"] for d in result) == ["MC-0002", "MC-0003"]


def test_query_two_conditions(repo):
    result = repo.query("cases", where=[("status", "==", "ASSIGNED"), ("body_site", "==", "torso")])
    assert [d["_id"] for d in result] == ["MC-0003"]


def test_query_in(repo):
    result = repo.query("cases", where=[("n", "in", [1, 3])])
    assert sorted(d["_id"] for d in result) == ["MC-0001", "MC-0002"]


def test_query_order_limit_start_after(repo):
    page1 = repo.query("cases", order_by=[("n", "desc")], limit=2)
    assert [d["_id"] for d in page1] == ["MC-0001", "MC-0003"]
    page2 = repo.query("cases", order_by=[("n", "desc")], limit=2, start_after=page1[-1]["_id"])
    assert [d["_id"] for d in page2] == ["MC-0002"]


def test_query_unknown_operator(repo):
    with pytest.raises(ValueError):
        repo.query("cases", where=[("n", "~", 1)])


def test_transaction_rolls_back_on_error(repo):
    def work(r):
        r.update("cases", "MC-0001", {"status": "DONE"})
        raise RuntimeError("중간 실패")

    with pytest.raises(RuntimeError):
        repo.run_transaction(work)
    assert repo.get("cases", "MC-0001")["status"] == "RECEIVED"


def test_transaction_commits_on_success(repo):
    repo.run_transaction(lambda r: r.update("cases", "MC-0001", {"status": "DONE"}))
    assert repo.get("cases", "MC-0001")["status"] == "DONE"