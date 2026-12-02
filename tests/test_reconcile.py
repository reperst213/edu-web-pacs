"""scripts/reconcile.py 테스트. MemoryRepository + pytest 임시 DATA_DIR, 영상은 진짜 upload_image로 올린다."""
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from PIL import Image

from repositories.memory_repo import MemoryRepository
from scripts import reconcile
from services import audit, images
from services.types import Actor
from storage import files

REGISTRAR = Actor(uid="u-reg", role="registrar")
NOW = datetime.now(timezone.utc)


def png(color) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (16, 12), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    r = MemoryRepository()
    images.configure(r)
    audit.configure(r)
    r.create("cases", "MC-0001", {"case_id": "MC-0001", "status": "RECEIVED", "registered_by": "u-reg",
                                  "image_count": 0})
    yield r
    images.configure(None)
    audit.configure(None)


def upload(repo, color=(1, 2, 3)) -> str:
    return images.upload_image(REGISTRAR, "MC-0001", "a.png", png(color))


def run_doc(repo, run_id, state, minutes_ago=0, with_file=False):
    repo.create("processing_runs", run_id, {"case_id": "MC-0001", "state": state,
                                            "result_path": f"results/{run_id}.png",
                                            "created_at": NOW - timedelta(minutes=minutes_ago)})
    if with_file:
        folder = files.data_dir() / "results"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{run_id}.png").write_bytes(b"x")


def test_clean_state_has_no_problems(repo):
    upload(repo)
    run_doc(repo, "run1", "committed", with_file=True)
    report = reconcile.check(repo, now=NOW)
    assert reconcile.problem_count(report) == 0
    assert "정상" in reconcile.format_report(report)


def test_original_without_doc(repo):
    files.save_original("IMG-aaaaaaaaaaaa", "png", b"x")
    report = reconcile.check(repo, now=NOW)
    assert report["originals_without_doc"] == [{"file": "originals/IMG-aaaaaaaaaaaa.png"}]


def test_doc_without_original(repo):
    image_id = upload(repo)
    path = files.resolve(repo.get("images", image_id)["original_path"])
    os.chmod(path, 0o644)
    path.unlink()
    report = reconcile.check(repo, now=NOW)
    assert [d["image_id"] for d in report["docs_without_original"]] == [image_id]


def test_missing_preview_is_only_a_warning(repo):
    image_id = upload(repo)
    files.resolve(repo.get("images", image_id)["preview_path"]).unlink()
    report = reconcile.check(repo, now=NOW)
    assert [d["image_id"] for d in report["docs_without_preview"]] == [image_id]
    assert reconcile.problem_count(report) == 0


def test_image_count_mismatch(repo):
    upload(repo, (1, 1, 1))
    upload(repo, (2, 2, 2))
    repo.update("cases", "MC-0001", {"image_count": 5})
    report = reconcile.check(repo, now=NOW)
    assert report["image_count_mismatch"] == [{"case_id": "MC-0001", "image_count": 5, "images": 2}]


def test_committed_run_without_result_and_result_without_run(repo):
    run_doc(repo, "run1", "committed", with_file=False)
    folder = files.data_dir() / "results"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ghost.png").write_bytes(b"x")
    report = reconcile.check(repo, now=NOW)
    assert [d["run_id"] for d in report["runs_without_result"]] == ["run1"]
    assert report["results_without_run"] == [{"file": "results/ghost.png"}]


def test_stale_pending_only_after_ten_minutes(repo):
    run_doc(repo, "fresh", "pending", minutes_ago=3)
    run_doc(repo, "old", "pending", minutes_ago=15)
    run_doc(repo, "failed", "failed", minutes_ago=60)  # 실패는 정상적으로 끝난 상태
    report = reconcile.check(repo, now=NOW)
    assert [d["run_id"] for d in report["stale_pending_runs"]] == ["old"]


def test_stale_tmp_files(repo):
    tmp = files.data_dir() / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "new.part").write_bytes(b"x")
    old = tmp / "old.part"
    old.write_bytes(b"x")
    old_time = (NOW - timedelta(minutes=30)).timestamp()
    os.utime(old, (old_time, old_time))
    report = reconcile.check(repo, now=NOW)
    assert [d["file"] for d in report["stale_tmp_files"]] == ["tmp/old.part"]


def test_orphans_are_warnings(repo, monkeypatch):
    def broken(fn):
        raise RuntimeError("DB 끊김")
    monkeypatch.setattr(repo, "run_transaction", broken)
    with pytest.raises(Exception):
        upload(repo)
    report = reconcile.check(repo, now=NOW)
    assert len(report["orphans"]) == 1
    assert reconcile.problem_count(report) == 0  # orphans로 옮긴 건 계획대로 처리된 것


def test_check_does_not_change_anything(repo):
    files.save_original("IMG-bbbbbbbbbbbb", "png", b"x")
    before = sorted(p.name for p in (files.data_dir() / "originals").iterdir())
    reconcile.check(repo, now=NOW)
    assert sorted(p.name for p in (files.data_dir() / "originals").iterdir()) == before
    assert repo.query("images") == []


def test_report_text_lists_problems(repo):
    files.save_original("IMG-cccccccccccc", "png", b"x")
    text = reconcile.format_report(reconcile.check(repo, now=NOW))
    assert "❌ 문서 없는 원본: 1건" in text
    assert "originals/IMG-cccccccccccc.png" in text
    assert "문제 1건" in text
