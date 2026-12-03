"""scripts/backup.py 테스트. MemoryRepository + pytest 임시 폴더에서 백업 → 빈 곳에 복구 → 똑같은지 확인."""
import io
import json
import tarfile
from datetime import datetime, timedelta, timezone

import pytest

from repositories.memory_repo import MemoryRepository
from scripts import backup

T0 = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)


def fill(repo: MemoryRepository, data_dir):
    repo.create("users", "u-reg", {"email": "registrar1@dermapacs.test", "role": "registrar", "active": True})
    repo.create("counters", "cases", {"next_number": 3})
    for n in (1, 2):
        case_id = f"MC-{n:04d}"
        repo.create("cases", case_id, {"case_id": case_id, "status": "ASSIGNED", "registered_at": T0,
                                       "assignee_uid": None, "image_count": 1, "tags": ["a", "b"]})
        repo.create(f"cases/{case_id}/events", "seed-1", {"from_status": "RECEIVED", "to_status": "ASSIGNED",
                                                           "at": T0 + timedelta(hours=1)})
    repo.create("images", "IMG-aaaaaaaaaaaa", {"case_id": "MC-0001", "original_path": "originals/IMG-aaaaaaaaaaaa.png",
                                               "dicom_tags": {"Rows": "10"}, "uploaded_at": T0})
    repo.create("reports", "MC-0001", {"findings": "소견", "version": 2})
    repo.create("reports/MC-0001/revisions", "r1", {"findings": "예전 소견", "archived_at": T0})
    for folder, name, data in (("originals", "IMG-aaaaaaaaaaaa.png", b"orig"),
                               ("previews", "IMG-aaaaaaaaaaaa.png", b"prev"),
                               ("features", "feature_index.csv", b"x,y"),
                               ("tmp", "half.part", b"half")):
        (data_dir / folder).mkdir(parents=True, exist_ok=True)
        (data_dir / folder / name).write_bytes(data)


def everything(repo):
    paths = list(backup.COLLECTIONS) + ["cases/MC-0001/events", "cases/MC-0002/events", "reports/MC-0001/revisions"]
    return {p: sorted(repo.query(p), key=lambda d: d["_id"]) for p in paths}


@pytest.fixture
def source(tmp_path):
    repo, data_dir = MemoryRepository(), tmp_path / "data"
    fill(repo, data_dir)
    return repo, data_dir


def test_round_trip_restores_everything(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "backups", data_dir, now=T0)

    new_repo, new_dir = MemoryRepository(), tmp_path / "restored"
    counts = backup.restore(new_repo, archive, new_dir)

    assert everything(new_repo) == everything(repo)  # 날짜 포함 그대로
    assert counts["cases"] == 2 and counts["cases/MC-0001/events"] == 1
    assert (new_dir / "originals" / "IMG-aaaaaaaaaaaa.png").read_bytes() == b"orig"
    assert (new_dir / "features" / "feature_index.csv").read_bytes() == b"x,y"


def test_datetimes_come_back_as_utc_datetime(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "b", data_dir, now=T0)
    new_repo = MemoryRepository()
    backup.restore(new_repo, archive, tmp_path / "r")
    at = new_repo.get("cases", "MC-0001")["registered_at"]
    assert isinstance(at, datetime) and at == T0 and at.utcoffset() == timedelta(0)


def test_tmp_files_are_not_backed_up(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "b", data_dir, now=T0)
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert not any("/data/tmp/" in n for n in names)
    assert "backup-20261203-000000/manifest.json" in names


def test_manifest_counts(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "b", data_dir, now=T0)
    with tarfile.open(archive) as tar:
        manifest = json.load(tar.extractfile("backup-20261203-000000/manifest.json"))
    assert manifest["collections"]["cases"] == 2
    assert manifest["collections"]["reports/MC-0001/revisions"] == 1
    assert manifest["files"] == 3  # tmp 제외


def test_no_half_written_backup_left(source, tmp_path):
    repo, data_dir = source
    out = tmp_path / "b"
    backup.backup(repo, out, data_dir, now=T0)
    assert sorted(p.name for p in out.iterdir()) == ["backup-20261203-000000.tar.gz"]
    with pytest.raises(SystemExit, match="이미 같은 이름"):
        backup.backup(repo, out, data_dir, now=T0)


def test_restore_refuses_non_empty_repo(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "b", data_dir, now=T0)
    busy = MemoryRepository()
    busy.create("cases", "MC-0099", {"status": "RECEIVED"})
    with pytest.raises(SystemExit, match="비어 있지 않습니다"):
        backup.restore(busy, archive, tmp_path / "r")
    assert [d["_id"] for d in busy.query("cases")] == ["MC-0099"]  # 아무것도 안 바뀜


def test_restore_refuses_non_empty_data_dir(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "b", data_dir, now=T0)
    with pytest.raises(SystemExit, match="이미 파일이 있습니다"):
        backup.restore(MemoryRepository(), archive, data_dir)  # 원래 폴더 위에는 복구 안 함


def test_restored_originals_are_read_only(source, tmp_path):
    repo, data_dir = source
    archive = backup.backup(repo, tmp_path / "b", data_dir, now=T0)
    new_dir = tmp_path / "r"
    backup.restore(MemoryRepository(), archive, new_dir)
    assert (new_dir / "originals" / "IMG-aaaaaaaaaaaa.png").stat().st_mode & 0o222 == 0


def test_restore_rejects_path_escape(tmp_path):
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, raw in (("b/firestore.json", b"{}"), ("b/data/../../escape.txt", b"bad")):
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    with pytest.raises(SystemExit, match="위험한 경로"):
        backup.restore(MemoryRepository(), archive, tmp_path / "r")
    assert not (tmp_path / "escape.txt").exists()


def test_empty_project_backs_up_fine(tmp_path):
    archive = backup.backup(MemoryRepository(), tmp_path / "b", tmp_path / "nothing", now=T0)
    counts = backup.restore(MemoryRepository(), archive, tmp_path / "r")
    assert all(n == 0 for n in counts.values())
