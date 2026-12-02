"""scripts/seed_demo.py 테스트. 저장소는 MemoryRepository, CSV는 진짜 data_manifest/subset.csv.

영상은 pytest 임시 폴더에 작은 PNG를 만들어 올린다 (파일 이름만 ISIC 이름).
진짜 ISIC DICOM 확인은 DEMO_IMAGES_DIR 환경 변수가 있을 때만 돈다 (사진은 저장소에 없음, Issue #54 남은 확인).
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
from services import audit, cases, images
from storage import files

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)  # 한국 12/1 12시
UIDS = {"registrar": "u-reg", "reviewer": "u-rev", "admin": "u-adm"}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    r = MemoryRepository()
    cases.configure(r)
    audit.configure(r)
    images.configure(r)
    yield r
    cases.configure(None)
    audit.configure(None)
    images.configure(None)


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


# ---------- 영상 ----------

def test_seed_uploads_images_with_isic_labels(repo, photo_dir):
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


def test_images_go_in_before_assignment(repo, photo_dir):
    """배정·검토 중·완료 케이스에도 영상이 있다 = 접수 상태일 때 먼저 올렸다."""
    seed_demo.seed(repo, UIDS, now=NOW, images_dir=photo_dir)
    for case in all_cases(repo):
        assert case["image_count"] >= 8, case["case_id"]


def test_missing_photo_stops_before_writing(repo, photo_dir):
    victim = next(photo_dir.iterdir())
    victim.unlink()
    with pytest.raises(SystemExit, match="사진이 없습니다"):
        seed_demo.seed(repo, UIDS, now=NOW, images_dir=photo_dir)
    assert repo.query("cases") == []
    assert repo.query("images") == []


def test_without_images_dir_makes_cases_only(repo):
    seed_demo.seed(repo, UIDS, now=NOW)
    assert repo.query("images") == []
    assert all(c["image_count"] == 0 for c in all_cases(repo))


@pytest.mark.skipif(not os.getenv("DEMO_IMAGES_DIR"), reason="진짜 ISIC 사진 폴더(DEMO_IMAGES_DIR)가 있을 때만")
def test_real_isic_dicom_first_case(repo):
    """Issue #54 남은 확인: 진짜 ISIC DICOM을 upload_image()로 올려 originals·previews·문서·image_count 확인."""
    plan = seed_demo.load_plan()[:1]  # 1번 케이스 (8-12장)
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
