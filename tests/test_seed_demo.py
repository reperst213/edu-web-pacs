"""scripts/seed_demo.py 테스트. 저장소는 MemoryRepository, CSV는 진짜 data_manifest/subset.csv.

영상은 pytest 임시 폴더에 작은 PNG를 만들어 올린다 (파일 이름만 ISIC 이름).
상태 변경은 review.transition()으로 하므로(#80) 상태를 보는 시험은 영상과 사용자 문서(staff)가 필요하다.
진짜 ISIC DICOM 확인은 DEMO_IMAGES_DIR 환경 변수가 있을 때만 돈다 (사진은 저장소에 없음, Issue #54).
"""
import os
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from repositories.memory_repo import MemoryRepository
from scripts import seed_demo
from services import audit, cases, images, processing, reports, review
from services.types import Actor
from storage import files

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)  # 한국 12/1 12시
UIDS = {"registrar": "u-reg", "reviewer": "u-rev", "admin": "u-adm"}
SERVICES = (cases, audit, images, processing, review, reports)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    r = MemoryRepository()
    for service in SERVICES:
        service.configure(r)
    yield r
    for service in SERVICES:
        service.configure(None)


@pytest.fixture
def staff(repo):
    """create_users.py가 만드는 사용자 문서 (T1은 활성 reviewer에게만 배정)."""
    for role, uid in UIDS.items():
        repo.create("users", uid, {"email": seed_demo.EMAILS[role], "role": role, "active": True})


@pytest.fixture
def photo_dir(tmp_path):
    """시연 사진 204장 대신 작은 PNG (이름은 ISIC 그대로, 내용은 장마다 다르게)."""
    folder = tmp_path / "subset"
    folder.mkdir()
    n = 0
    for item in seed_demo.load_plan():
        for img in item["images"]:
            n += 1
            buf = BytesIO()
            Image.new("RGB", (8, 8), (n % 256, n // 256, 77)).save(buf, format="PNG")
            (folder / f"{img['name']}.png").write_bytes(buf.getvalue())
    return folder


@pytest.fixture
def seeded(repo, staff, photo_dir):
    seed_demo.seed(repo, UIDS, now=NOW, images_dir=photo_dir)
    return repo


def all_cases(repo):
    return repo.query("cases", order_by=[("case_id", "asc")])


def test_plan_from_subset_csv():
    plan = seed_demo.load_plan()
    assert [p["demo_case_no"] for p in plan] == list(range(1, 21))
    assert all(8 <= len(p["images"]) <= 12 for p in plan)
    assert sum(len(p["images"]) for p in plan) == 204
    assert all(img["name"].startswith("ISIC_") for p in plan for img in p["images"])
    assert all(p["body_site"] in cases.BODY_SITES for p in plan)
    assert Counter(p["status"].value for p in plan) == {
        "RECEIVED": 5, "ASSIGNED": 5, "IN_REVIEW": 5, "DONE": 5}


# ---------- 상태 (review.transition) ----------

def test_seed_makes_20_cases(repo, staff, photo_dir):
    created = seed_demo.seed(repo, UIDS, now=NOW, images_dir=photo_dir)
    assert created == [f"MC-{n:04d}" for n in range(1, 21)]
    rows = all_cases(repo)
    assert Counter(c["status"] for c in rows) == {"RECEIVED": 5, "ASSIGNED": 5, "IN_REVIEW": 5, "DONE": 5}
    assert all(c["registered_by"] == "u-reg" and c["exam_type"] == "dermoscopy" for c in rows)


def test_assignee_and_version(seeded):
    by_id = {c["case_id"]: c for c in all_cases(seeded)}
    assert by_id["MC-0001"]["assignee_uid"] is None and by_id["MC-0001"]["version"] == 1
    assert by_id["MC-0006"]["assignee_uid"] == "u-rev" and by_id["MC-0006"]["version"] == 2
    assert by_id["MC-0011"]["status"] == "IN_REVIEW" and by_id["MC-0011"]["version"] == 3
    assert by_id["MC-0016"]["status"] == "DONE" and by_id["MC-0016"]["version"] == 4


def test_events_come_from_transition(seeded):
    assert seeded.query("cases/MC-0001/events") == []
    events = sorted(seeded.query("cases/MC-0011/events"), key=lambda e: e["transition"])
    assert [(e["transition"], e["from_status"], e["to_status"], e["actor_uid"]) for e in events] == [
        ("T1", "RECEIVED", "ASSIGNED", "u-adm"), ("T2", "ASSIGNED", "IN_REVIEW", "u-rev")]
    assert events[0]["to_assignee"] == "u-rev"
    assert events[0]["reason"] == seed_demo.REASON_ASSIGN


def test_done_cases_are_processed_and_finalized(seeded):
    """완료 예정(16-20번): 영상 1장 처리(committed) → 소견 → T4, 리포트 확정."""
    for n in range(16, 21):
        case_id = f"MC-{n:04d}"
        runs = seeded.query("processing_runs", where=[("case_id", "==", case_id)])
        assert [r["state"] for r in runs] == ["committed"], n
        report = seeded.get("reports", case_id)
        assert report["findings"].strip() and report["finalized_at"] is not None, n
        assert report["used_run_ids"] == [runs[0]["_id"]], n
        events = sorted(seeded.query(f"cases/{case_id}/events"), key=lambda e: e["transition"])
        assert [e["transition"] for e in events] == ["T1", "T2", "T4"], n
    for n in range(11, 16):  # 검토 중 예정은 처리·리포트 없음
        assert seeded.query("processing_runs", where=[("case_id", "==", f"MC-{n:04d}")]) == [], n
        assert seeded.get("reports", f"MC-{n:04d}") is None, n


def test_without_images_all_stay_received(repo):
    """영상이 없으면 배정할 수 없다 (T1 조건) → 모두 접수, 이벤트 없음."""
    seed_demo.seed(repo, UIDS, now=NOW)
    rows = all_cases(repo)
    assert repo.query("images") == []
    assert all(c["status"] == "RECEIVED" and c["version"] == 1 and c["image_count"] == 0 for c in rows)
    assert all(repo.query(f"cases/{c['case_id']}/events") == [] for c in rows)


def test_registered_dates_spread_over_past_days(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    days = [c["registered_at"].astimezone(seed_demo.KST).date().isoformat() for c in all_cases(repo)]
    assert days[0] == "2026-11-11" and days[-1] == "2026-11-30"
    assert len(set(days)) == 20


def test_search_works_on_seeded_data(seeded):
    found, _ = cases.search_cases(Actor(uid="u-rev", role="reviewer"), {})
    assert len(found) == 15  # 배정 5 + 검토 중 5 + 완료 5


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


# ---------- 영상 ----------

def test_seed_uploads_images_with_isic_labels(repo, staff, photo_dir):
    plan = seed_demo.load_plan()
    seed_demo.seed(repo, UIDS, plan, now=NOW, images_dir=photo_dir)

    docs = repo.query("images")
    assert len(docs) == 204
    by_case = Counter(d["case_id"] for d in docs)
    for n, item in enumerate(plan, start=1):
        case_id = f"MC-{n:04d}"
        assert by_case[case_id] == len(item["images"])
        assert repo.get("cases", case_id)["image_count"] == len(item["images"])

    first = plan[0]["images"][0]
    doc = next(d for d in docs if d["source_name"] == first["name"])
    assert doc["lesion_id"] == first["lesion_id"]
    assert doc["anatom_site"] == first["anatom_site"]
    assert doc["diagnosis_ref"] == first["diagnosis_ref"]
    assert doc["uploaded_by"] == "u-reg"


def test_images_go_in_before_assignment(seeded):
    """배정·검토 중 케이스에도 영상이 있다 = 접수 상태일 때 먼저 올렸다."""
    for case in all_cases(seeded):
        assert case["image_count"] >= 8, case["case_id"]


def test_missing_photo_stops_before_writing(repo, photo_dir):
    victim = next(photo_dir.iterdir())
    victim.unlink()
    with pytest.raises(SystemExit, match="사진이 없습니다"):
        seed_demo.seed(repo, UIDS, now=NOW, images_dir=photo_dir)
    assert repo.query("cases") == []
    assert repo.query("images") == []


@pytest.mark.skipif(not os.getenv("DEMO_IMAGES_DIR"), reason="진짜 ISIC 사진 폴더(DEMO_IMAGES_DIR)가 있을 때만")
def test_real_isic_dicom_first_case(repo):
    """Issue #54 남은 확인: 진짜 ISIC DICOM을 upload_image()로 올려 originals·previews·문서·image_count 확인."""
    plan = seed_demo.load_plan()[:1]  # 1번 케이스 (8-12장, 접수 상태)
    seed_demo.seed(repo, UIDS, plan, now=NOW, images_dir=Path(os.environ["DEMO_IMAGES_DIR"]).expanduser())

    docs = repo.query("images")
    assert len(docs) == len(plan[0]["images"])
    assert repo.get("cases", "MC-0001")["image_count"] == len(docs)
    for doc in docs:
        assert doc["format"] == "dicom"
        assert doc["original_path"].endswith(".dcm")
        assert files.resolve(doc["original_path"]).is_file()
        with Image.open(files.resolve(doc["preview_path"])) as preview:
            assert max(preview.size) <= 1024
        assert doc["dicom_tags"]  # 화면용 태그가 들어 있음
