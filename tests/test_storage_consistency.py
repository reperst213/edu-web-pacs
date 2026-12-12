"""저장 일관성 시험 (계획서 6.3, 노션 19.2 팀원 2 12/10 카드). 담당: 팀원 2.

실제 흐름(P3 등록 → images.upload_image → files)으로 데이터를 만들고, 일부러 사고를 낸 뒤
scripts/reconcile.py로 "문서 ↔ 파일"이 맞는지 확인한다. 보고서 「저장 실패 처리」의 근거.

  사고 없이 등록                  → 문제 0, 경고 0
  업로드 중 DB 끊김               → 원본은 orphans로 (경고 1), 문제 0, image_count 그대로
  같은 파일 다시 / 깨진 파일       → 거부, 파일·문서 늘지 않음, 문제 0
  링크 뒤 DB 전에 서버가 죽음      → 자동 처리가 못 하는 경우: reconcile이 "문서 없는 원본"으로 찾아냄
  쓰다 멈춘 tmp 파일              → 10분 지나면 reconcile이 "남은 임시 파일"로 찾아냄
  시연 데이터 전체(seed_demo)      → 문제 0
  백업 → 빈 곳에 복구             → 복구한 곳에서도 문제 0, 문서·파일 수 같음
"""
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from PIL import Image

from repositories.memory_repo import MemoryRepository
from scripts import backup, reconcile, seed_demo
from services import audit, cases, images, processing, reports, review
from services.types import Actor
from storage import files
from ui import case_register

REGISTRAR = Actor(uid="u-reg", role="registrar")
UIDS = {"registrar": "u-reg", "reviewer": "u-rev", "admin": "u-adm"}


def png(n: int) -> bytes:
    """n마다 다른 작은 PNG (같은 n이면 같은 파일)."""
    buf = BytesIO()
    Image.new("RGB", (16, 12), (n % 256, n // 256, 99)).save(buf, format="PNG")
    return buf.getvalue()


SERVICES = (cases, images, audit, processing, review, reports)


def configure(repo):
    for module in SERVICES:
        module.configure(repo)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    r = MemoryRepository()
    configure(r)
    yield r
    for module in SERVICES:
        module.configure(None)


def report(repo, **kw):
    return reconcile.check(repo, files.data_dir(), **kw)


def warnings(rep):
    return sum(len(rep[k]) for k in reconcile.WARNINGS)


def test_normal_registration_is_consistent(repo):
    n = 0
    for _ in range(3):
        uploads = [(f"p{n + i}.png", png(n + i)) for i in range(3)]
        n += 3
        case_id, rows = case_register.register_case(REGISTRAR, "dermoscopy", "torso", uploads)
        assert all(r["결과"] == "성공" for r in rows)
    rep = report(repo)
    assert reconcile.problem_count(rep) == 0 and warnings(rep) == 0
    assert len(repo.query("images")) == 9


def test_db_failure_during_upload_leaves_orphan_only(repo, monkeypatch):
    case_id, _ = case_register.register_case(REGISTRAR, "dermoscopy", "torso", [("ok.png", png(1))])

    real = repo.run_transaction
    calls = {"n": 0}

    def fail_once(fn):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("DB 연결 끊김")
        return real(fn)

    monkeypatch.setattr(repo, "run_transaction", fail_once)
    rows = case_register.upload_files(REGISTRAR, case_id, [("lost.png", png(2)), ("after.png", png(3))])

    assert [r["결과"] for r in rows] == ["실패", "성공"]  # 끊긴 한 장만 실패, 다음 장은 정상
    rep = report(repo)
    assert reconcile.problem_count(rep) == 0
    assert len(rep["orphans"]) == 1  # 계획서 6.3-1: 파일은 orphans로
    assert repo.get("cases", case_id)["image_count"] == 2


def test_rejected_files_change_nothing(repo):
    case_id, _ = case_register.register_case(REGISTRAR, "dermoscopy", "torso", [("a.png", png(1))])
    before = sorted(p.name for p in (files.data_dir() / "originals").iterdir())

    rows = case_register.upload_files(REGISTRAR, case_id, [("again.png", png(1)), ("broken.png", b"not image")])

    assert [r["결과"] for r in rows] == ["실패", "실패"]
    assert sorted(p.name for p in (files.data_dir() / "originals").iterdir()) == before
    assert repo.get("cases", case_id)["image_count"] == 1
    assert reconcile.problem_count(report(repo)) == 0
    assert not any((files.data_dir() / "tmp").iterdir())


def test_crash_between_file_and_db_is_found_by_reconcile(repo):
    """원본을 originals에 건 직후 서버가 꺼져 DB에도 orphans에도 못 간 경우 (자동 처리로는 못 잡음)."""
    case_register.register_case(REGISTRAR, "dermoscopy", "torso", [("a.png", png(1))])
    files.save_original("IMG-0123456789ab", "png", png(2))  # 문서 없이 원본만 남은 상태를 흉내

    rep = report(repo)
    assert rep["originals_without_doc"] == [{"file": "originals/IMG-0123456789ab.png"}]
    assert reconcile.problem_count(rep) == 1


def test_stale_tmp_file_is_found_after_ten_minutes(repo):
    case_register.register_case(REGISTRAR, "dermoscopy", "torso", [("a.png", png(1))])
    stuck = files.data_dir() / "tmp" / "IMG-dead-1234.png"
    stuck.write_bytes(b"half")

    assert reconcile.problem_count(report(repo)) == 0  # 방금 생긴 건 쓰는 중일 수 있음
    later = datetime.now(timezone.utc) + timedelta(minutes=11)
    assert [d["file"] for d in report(repo, now=later)["stale_tmp_files"]] == ["tmp/IMG-dead-1234.png"]


def test_full_demo_seed_is_consistent(repo, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    n = 0
    for item in seed_demo.load_plan():
        for img in item["images"]:
            n += 1
            (photos / f"{img['name']}.png").write_bytes(png(n))

    for role, uid in UIDS.items():  # create_users.py가 만드는 사용자 (T1은 활성 reviewer에게만 배정)
        repo.create("users", uid, {"email": seed_demo.EMAILS[role], "role": role, "active": True})
    seed_demo.seed(repo, UIDS, images_dir=photos)

    rep = report(repo)
    assert reconcile.problem_count(rep) == 0 and warnings(rep) == 0
    assert len(repo.query("images")) == n == 204
    # 상태 변경도 review.transition()으로 (#80): 접수 5 · 배정 5 · 검토 중 5 · 완료 5
    statuses = [c["status"] for c in repo.query("cases")]
    assert statuses.count("RECEIVED") == 5 and statuses.count("DONE") == 5
    assert len(repo.query("processing_runs")) == 5  # 완료 5개의 처리 결과 파일까지 reconcile 문제 0


def test_backup_and_restore_stay_consistent(repo, tmp_path, monkeypatch):
    for i in range(2):
        case_register.register_case(REGISTRAR, "dermoscopy", "torso", [(f"{i}.png", png(i)), (f"{i}b.png", png(i + 50))])
    archive = backup.backup(repo, tmp_path / "backups", files.data_dir())

    new_dir = tmp_path / "restored"
    monkeypatch.setenv("DATA_DIR", str(new_dir))
    new_repo = MemoryRepository()
    backup.restore(new_repo, archive, new_dir)

    rep = reconcile.check(new_repo, new_dir)
    assert reconcile.problem_count(rep) == 0 and warnings(rep) == 0
    assert len(new_repo.query("images")) == len(repo.query("images")) == 4
    assert sorted(os.listdir(new_dir / "originals")) == sorted(os.listdir(tmp_path / "data" / "originals"))
