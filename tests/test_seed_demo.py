"""scripts/seed_demo.py 테스트. 저장소는 MemoryRepository, CSV는 진짜 data_manifest/subset.csv."""
from collections import Counter
from datetime import datetime, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from scripts import seed_demo
from services import audit, cases

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)  # 한국 12/1 12시
UIDS = {"registrar": "u-reg", "reviewer": "u-rev", "admin": "u-adm"}


@pytest.fixture
def repo():
    r = MemoryRepository()
    cases.configure(r)
    audit.configure(r)
    yield r
    cases.configure(None)
    audit.configure(None)


def all_cases(repo):
    return repo.query("cases", order_by=[("case_id", "asc")])


def test_plan_from_subset_csv():
    plan = seed_demo.load_plan()
    assert [p["demo_case_no"] for p in plan] == list(range(1, 21))
    assert all(8 <= len(p["images"]) <= 12 for p in plan)
    assert all(p["body_site"] in cases.BODY_SITES for p in plan)
    assert Counter(p["status"].value for p in plan) == {
        "RECEIVED": 5, "ASSIGNED": 5, "IN_REVIEW": 5, "DONE": 5}


def test_seed_makes_20_cases(repo):
    created = seed_demo.seed(repo, UIDS, now=NOW)
    assert created == [f"MC-{n:04d}" for n in range(1, 21)]
    rows = all_cases(repo)
    assert Counter(c["status"] for c in rows) == {"RECEIVED": 5, "ASSIGNED": 5, "IN_REVIEW": 5, "DONE": 5}
    assert all(c["registered_by"] == "u-reg" and c["exam_type"] == "dermoscopy" for c in rows)


def test_assignee_and_version(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    by_id = {c["case_id"]: c for c in all_cases(repo)}
    assert by_id["MC-0001"]["assignee_uid"] is None and by_id["MC-0001"]["version"] == 1
    assert by_id["MC-0006"]["assignee_uid"] == "u-rev" and by_id["MC-0006"]["version"] == 2
    assert by_id["MC-0011"]["version"] == 3
    assert by_id["MC-0020"]["status"] == "DONE" and by_id["MC-0020"]["version"] == 4


def test_events_follow_status_path(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    assert repo.query("cases/MC-0001/events") == []
    events = repo.query("cases/MC-0016/events", order_by=[("at", "asc")])
    assert [(e["from_status"], e["to_status"]) for e in events] == [
        ("RECEIVED", "ASSIGNED"), ("ASSIGNED", "IN_REVIEW"), ("IN_REVIEW", "DONE")]
    assert [e["actor_uid"] for e in events] == ["u-adm", "u-rev", "u-rev"]


def test_registered_dates_spread_over_past_days(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    days = [c["registered_at"].astimezone(seed_demo.KST).date().isoformat() for c in all_cases(repo)]
    assert days[0] == "2026-11-11" and days[-1] == "2026-11-30"
    assert len(set(days)) == 20


def test_search_works_on_seeded_data(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    from services.types import Actor
    found, _ = cases.search_cases(Actor(uid="u-rev", role="reviewer"), {})
    assert len(found) == 15  # 배정·검토 중·완료


def test_refuses_second_run(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    with pytest.raises(SystemExit, match="이미 케이스가 있습니다"):
        seed_demo.seed(repo, UIDS, now=NOW)


def test_find_uids_by_email(repo):
    for role, uid in UIDS.items():
        repo.create("users", uid, {"email": seed_demo.EMAILS[role], "role": role})
    assert seed_demo.find_uids(repo) == UIDS


def test_find_uids_stops_when_missing(repo):
    repo.create("users", "u-reg", {"email": seed_demo.EMAILS["registrar"], "role": "registrar"})
    with pytest.raises(SystemExit, match="create_users.py를 먼저 실행하세요"):
        seed_demo.find_uids(repo)
