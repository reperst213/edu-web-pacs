"""services.cases.search_cases 테스트 (FR-03). 담당: 팀원 2.

케이스는 MemoryRepository에 직접 넣는다 (create_case 테스트는 test_cases.py).
등록일은 한국 시간으로 정한 뒤 UTC로 바꿔 저장한다 (DB와 같은 방식).
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from repositories.memory_repo import MemoryRepository
from services import cases
from services.errors import ValidationError
from services.types import Actor, Status

KST = ZoneInfo("Asia/Seoul")
REGISTRAR = Actor(uid="dev-registrar", role="registrar")
OTHER_REGISTRAR = Actor(uid="other-registrar", role="registrar")
REVIEWER = Actor(uid="dev-reviewer", role="reviewer")
ADMIN = Actor(uid="dev-admin", role="admin")


def kst(day: int, hour: int = 12) -> datetime:
    """2026-12-{day} {hour}시 (한국) → UTC."""
    return datetime(2026, 12, day, hour, tzinfo=KST).astimezone(timezone.utc)


def add(repo, n, *, status="RECEIVED", by=REGISTRAR.uid, assignee=None, site="torso", at=None):
    case_id = f"MC-{n:04d}"
    repo.create("cases", case_id, {
        "case_id": case_id, "exam_type": "dermoscopy", "body_site": site,
        "registered_by": by, "registered_at": at or kst(1, 9) + timedelta(minutes=n),
        "assignee_uid": assignee, "status": status, "version": 1, "image_count": 0, "is_mock": True})


@pytest.fixture
def repo():
    r = MemoryRepository()
    cases.configure(r)
    yield r
    cases.configure(None)


def ids(result):
    found, _ = result
    return [c["case_id"] for c in found]


def test_admin_sees_all_newest_first(repo):
    for n in (1, 2, 3):
        add(repo, n)
    add(repo, 4, by=OTHER_REGISTRAR.uid)
    assert ids(cases.search_cases(ADMIN, {})) == ["MC-0004", "MC-0003", "MC-0002", "MC-0001"]


def test_registrar_sees_only_own(repo):
    add(repo, 1)
    add(repo, 2, by=OTHER_REGISTRAR.uid)
    assert ids(cases.search_cases(REGISTRAR, {})) == ["MC-0001"]
    assert ids(cases.search_cases(OTHER_REGISTRAR, {})) == ["MC-0002"]


def test_reviewer_sees_only_assigned(repo):
    add(repo, 1, status="ASSIGNED", assignee=REVIEWER.uid)
    add(repo, 2, status="ASSIGNED", assignee="someone-else")
    add(repo, 3)
    assert ids(cases.search_cases(REVIEWER, {})) == ["MC-0001"]


def test_reviewer_cannot_look_at_other_assignee(repo):
    add(repo, 1, status="ASSIGNED", assignee="someone-else")
    assert cases.search_cases(REVIEWER, {"assignee_uid": "someone-else"}) == ([], None)
    assert ids(cases.search_cases(ADMIN, {"assignee_uid": "someone-else"})) == ["MC-0001"]


def test_filter_status_and_site(repo):
    add(repo, 1, status="RECEIVED", site="torso")
    add(repo, 2, status="DONE", site="torso")
    add(repo, 3, status="DONE", site="head/neck")
    assert ids(cases.search_cases(ADMIN, {"status": "DONE"})) == ["MC-0003", "MC-0002"]
    assert ids(cases.search_cases(ADMIN, {"status": "DONE", "body_site": "torso"})) == ["MC-0002"]


def test_unknown_site_is_a_filter_value(repo):
    add(repo, 1, site="")
    add(repo, 2, site="torso")
    assert ids(cases.search_cases(ADMIN, {"body_site": ""})) == ["MC-0001"]   # 부위 미상
    assert len(ids(cases.search_cases(ADMIN, {"body_site": None}))) == 2      # 조건 없음


def test_empty_values_are_ignored(repo):
    add(repo, 1)
    assert ids(cases.search_cases(ADMIN, {"case_id": "", "status": None, "assignee_uid": ""})) == ["MC-0001"]


def test_date_range_uses_korean_days(repo):
    add(repo, 1, at=kst(1, 0))    # 12/1 0시 (UTC로는 11/30)
    add(repo, 2, at=kst(1, 23))   # 12/1 23시
    add(repo, 3, at=kst(2, 0))    # 12/2 0시
    add(repo, 4, at=kst(3, 12))
    one_day = {"date_from": date(2026, 12, 1), "date_to": date(2026, 12, 1)}
    assert ids(cases.search_cases(ADMIN, one_day)) == ["MC-0002", "MC-0001"]
    assert ids(cases.search_cases(ADMIN, {"date_from": date(2026, 12, 2)})) == ["MC-0004", "MC-0003"]
    assert ids(cases.search_cases(ADMIN, {"date_to": date(2026, 12, 2)})) == ["MC-0003", "MC-0002", "MC-0001"]


def test_case_id_exact(repo):
    add(repo, 1)
    add(repo, 2)
    assert ids(cases.search_cases(ADMIN, {"case_id": "mc-0002 "})) == ["MC-0002"]  # 공백·소문자 허용
    assert cases.search_cases(ADMIN, {"case_id": "MC-0099"}) == ([], None)


def test_case_id_respects_scope_and_other_filters(repo):
    add(repo, 1, by=OTHER_REGISTRAR.uid)
    add(repo, 2, status="DONE")
    assert cases.search_cases(REGISTRAR, {"case_id": "MC-0001"}) == ([], None)  # 남의 케이스
    assert cases.search_cases(REGISTRAR, {"case_id": "MC-0002", "status": "RECEIVED"}) == ([], None)
    assert ids(cases.search_cases(REGISTRAR, {"case_id": "MC-0002", "status": "DONE"})) == ["MC-0002"]


def test_pages(repo):
    for n in range(1, 6):
        add(repo, n)
    first, cursor = cases.search_cases(ADMIN, {}, page_size=2)
    assert [c["case_id"] for c in first] == ["MC-0005", "MC-0004"] and cursor == "MC-0004"
    second, cursor = cases.search_cases(ADMIN, {}, page_size=2, cursor=cursor)
    assert [c["case_id"] for c in second] == ["MC-0003", "MC-0002"]
    third, cursor = cases.search_cases(ADMIN, {}, page_size=2, cursor=cursor)
    assert [c["case_id"] for c in third] == ["MC-0001"] and cursor is None


def test_exact_page_has_no_next_cursor(repo):
    for n in range(1, 3):
        add(repo, n)
    found, cursor = cases.search_cases(ADMIN, {}, page_size=2)
    assert len(found) == 2 and cursor is None


def test_results_have_no_internal_id(repo):
    add(repo, 1)
    found, _ = cases.search_cases(ADMIN, {})
    assert "_id" not in found[0]


@pytest.mark.parametrize("filters", [
    {"colour": "red"},
    {"status": "WAITING"},
    {"body_site": "knee"},
    {"date_from": "2026-12-01"},
    {"date_from": date(2026, 12, 5), "date_to": date(2026, 12, 1)},
])
def test_bad_filters(repo, filters):
    with pytest.raises(ValidationError):
        cases.search_cases(ADMIN, filters)


@pytest.mark.parametrize("size", [0, 101, "20"])
def test_bad_page_size(repo, size):
    with pytest.raises(ValidationError):
        cases.search_cases(ADMIN, {}, page_size=size)
