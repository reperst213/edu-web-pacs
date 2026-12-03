"""저장소 공통 동작 테스트. 같은 테스트를 MemoryRepository와 FirestoreRepository에 돌린다.

평소 pytest 에서는 메모리 저장소만 돈다.
실제 Firestore 로도 돌리려면 (읽기·쓰기 몇십 번, 끝나면 지움):
    FIRESTORE_TEST=1 uv run pytest -q tests/test_repository_contract.py
"""
import os
import uuid

import pytest

from repositories.base import AlreadyExists, DocumentNotFound
from repositories.memory_repo import MemoryRepository

BACKENDS = ["memory", "firestore"]


@pytest.fixture(params=BACKENDS)
def repo(request):
    if request.param == "memory":
        yield MemoryRepository()
        return
    if os.getenv("FIRESTORE_TEST") != "1":
        pytest.skip("실제 Firestore 테스트는 FIRESTORE_TEST=1 일 때만")
    from repositories.firestore_repo import FirestoreRepository, _default_client

    db = _default_client()
    prefix = f"test_{uuid.uuid4().hex[:8]}_"  # 실제 데이터와 섞이지 않게
    yield FirestoreRepository(db, prefix=prefix)
    for col in db.collections():  # 테스트가 만든 컬렉션만 지운다
        if col.id.startswith(prefix):
            db.recursive_delete(col)  # 하위 컬렉션(cases/.../events)까지 지운다


# ── get · create · update ─────────────────────────────────

def test_get_missing_is_none(repo):
    assert repo.get("cases", "MC-9999") is None


def test_create_then_get(repo):
    repo.create("cases", "MC-0001", {"_id": "MC-0001", "status": "RECEIVED", "version": 1})
    assert repo.get("cases", "MC-0001") == {"status": "RECEIVED", "version": 1}  # "_id" 안 들어감


def test_create_twice_raises(repo):
    repo.create("cases", "MC-0001", {"status": "RECEIVED"})
    with pytest.raises(AlreadyExists):
        repo.create("cases", "MC-0001", {"status": "ASSIGNED"})
    assert repo.get("cases", "MC-0001") == {"status": "RECEIVED"}


def test_update_changes_only_given_fields(repo):
    repo.create("cases", "MC-0001", {"status": "RECEIVED", "version": 1})
    repo.update("cases", "MC-0001", {"version": 2})
    assert repo.get("cases", "MC-0001") == {"status": "RECEIVED", "version": 2}


def test_update_missing_raises(repo):
    with pytest.raises(DocumentNotFound):
        repo.update("cases", "MC-9999", {"version": 2})


def test_dotted_field_rejected(repo):
    with pytest.raises(ValueError):
        repo.create("cases", "MC-0001", {"roi.x": 1})
    assert repo.get("cases", "MC-0001") is None


# ── query ─────────────────────────────────────────────────

def _five(repo):
    for n in range(1, 6):
        repo.create("t", f"d{n}", {"n": n, "kind": "odd" if n % 2 else "even"})


def test_query_where_and_id(repo):
    _five(repo)
    got = repo.query("t", where=[("kind", "==", "even")])  # where+order_by는 색인이 필요해서 따로
    got.sort(key=lambda d: d["n"])
    assert [d["_id"] for d in got] == ["d2", "d4"]
    assert got[0] == {"_id": "d2", "n": 2, "kind": "even"}


def test_query_in(repo):
    _five(repo)
    got = repo.query("t", where=[("n", "in", [1, 5])])
    assert sorted(d["_id"] for d in got) == ["d1", "d5"]


def test_query_pages(repo):
    _five(repo)
    page1 = repo.query("t", order_by=[("n", "desc")], limit=2)
    page2 = repo.query("t", order_by=[("n", "desc")], limit=2, start_after=page1[-1]["_id"])
    page3 = repo.query("t", order_by=[("n", "desc")], limit=2, start_after=page2[-1]["_id"])
    assert [d["n"] for d in page1 + page2 + page3] == [5, 4, 3, 2, 1]


def test_query_unknown_start_after_is_empty(repo):
    _five(repo)
    assert repo.query("t", order_by=[("n", "asc")], start_after="없는문서") == []


# ── run_transaction ───────────────────────────────────────

def _next_case_id(tx):
    """counters/cases 를 읽고 1 올린다 (읽기 먼저, 쓰기 나중)."""
    counter = tx.get("counters", "cases")
    n = (counter or {}).get("next_number", 1)
    if counter is None:
        tx.create("counters", "cases", {"next_number": n + 1})
    else:
        tx.update("counters", "cases", {"next_number": n + 1})
    return f"MC-{n:04d}"


def test_transaction_counter(repo):
    assert repo.run_transaction(_next_case_id) == "MC-0001"
    assert repo.run_transaction(_next_case_id) == "MC-0002"
    assert repo.get("counters", "cases") == {"next_number": 3}


def test_transaction_rolls_back_on_error(repo):
    repo.create("counters", "cases", {"next_number": 7})

    def fail(tx):
        tx.get("counters", "cases")
        tx.update("counters", "cases", {"next_number": 8})
        raise RuntimeError("중간 실패")

    with pytest.raises(RuntimeError):
        repo.run_transaction(fail)
    assert repo.get("counters", "cases") == {"next_number": 7}  # 바뀌지 않음


def test_transaction_duplicate_create_raises(repo):
    """케이스 번호 발급이 쓰는 경로: 트랜잭션 안 중복 create → AlreadyExists, 값 그대로 (#53 리뷰)."""
    repo.create("cases", "MC-0001", {"status": "RECEIVED"})

    def dup(tx):
        tx.get("cases", "MC-0001")
        tx.create("cases", "MC-0001", {"status": "ASSIGNED"})

    with pytest.raises(AlreadyExists):
        repo.run_transaction(dup)
    assert repo.get("cases", "MC-0001") == {"status": "RECEIVED"}

# ── 하위 컬렉션 경로 (#53 민성 님 리뷰) ─────────────────────

def test_subcollection_path(repo):
    """review.py의 cases/{id}/events, reports.py의 reports/{id}/revisions처럼
    col 자리에 하위 컬렉션 경로를 넣어 쓰는 경우."""
    repo.create("cases", "MC-0001", {"status": "RECEIVED"})
    repo.create("cases", "MC-0002", {"status": "RECEIVED"})
    for n, to in enumerate(["ASSIGNED", "IN_REVIEW", "DONE"], start=1):
        repo.create("cases/MC-0001/events", f"e{n}", {"n": n, "to_status": to})
    repo.create("cases/MC-0002/events", "e1", {"n": 1, "to_status": "ASSIGNED"})

    assert repo.get("cases/MC-0001/events", "e2")["to_status"] == "IN_REVIEW"
    got = repo.query("cases/MC-0001/events", order_by=[("n", "asc")])
    assert [d["_id"] for d in got] == ["e1", "e2", "e3"]  # 다른 케이스 events는 섞이지 않음

    repo.update("cases/MC-0001/events", "e3", {"reason": "확인"})
    assert repo.get("cases/MC-0001/events", "e3")["reason"] == "확인"
    assert repo.get("cases", "MC-0001") == {"status": "RECEIVED"}  # 부모 문서는 그대로 (get은 _id를 붙이지 않음)


def test_subcollection_in_transaction(repo):
    """review.transition()처럼 트랜잭션 안에서 케이스 수정 + events 생성."""
    repo.create("cases", "MC-0001", {"status": "RECEIVED", "version": 1})

    def fn(tx):
        case = tx.get("cases", "MC-0001")
        tx.update("cases", "MC-0001", {"status": "ASSIGNED", "version": case["version"] + 1})
        tx.create("cases/MC-0001/events", "e1", {"to_status": "ASSIGNED"})

    repo.run_transaction(fn)
    assert repo.get("cases", "MC-0001")["version"] == 2
    assert [d["_id"] for d in repo.query("cases/MC-0001/events")] == ["e1"]
