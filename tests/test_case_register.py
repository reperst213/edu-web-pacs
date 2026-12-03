"""ui/case_register.py 테스트 (P3 처리 부분). 서비스·권한은 진짜, 저장소는 MemoryRepository."""
from io import BytesIO

import pytest
from PIL import Image

from repositories.memory_repo import MemoryRepository
from services import audit, cases, images
from services.errors import PermissionDenied
from services.types import Actor
from ui import case_register

REGISTRAR = Actor(uid="u-reg", role="registrar")
REVIEWER = Actor(uid="u-rev", role="reviewer")


def png(color) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (16, 12), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    r = MemoryRepository()
    for module in (cases, images, audit):
        module.configure(r)
    yield r
    for module in (cases, images, audit):
        module.configure(None)


def test_register_case_with_two_images(repo):
    case_id, rows = case_register.register_case(
        REGISTRAR, "dermoscopy", "torso", [("a.png", png((1, 2, 3))), ("b.png", png((4, 5, 6)))])
    assert case_id == "MC-0001"
    assert [r["결과"] for r in rows] == ["성공", "성공"]
    assert all(r["영상 ID"].startswith("IMG-") for r in rows)
    assert repo.get("cases", case_id)["image_count"] == 2
    assert case_register.count_results(rows) == (2, 0)


def test_bad_file_fails_alone(repo):
    _, rows = case_register.register_case(
        REGISTRAR, "dermoscopy", "torso",
        [("good.png", png((1, 1, 1))), ("broken.png", b"not an image"), ("fake.txt", b"x")])
    assert [r["결과"] for r in rows] == ["성공", "실패", "실패"]
    assert rows[1]["사유"] and rows[2]["사유"]  # 서비스가 준 한국어 사유
    assert case_register.count_results(rows) == (1, 2)


def test_same_file_twice_in_one_batch(repo):
    data = png((9, 9, 9))
    _, rows = case_register.register_case(REGISTRAR, "dermoscopy", "", [("a.png", data), ("copy.png", data)])
    assert [r["결과"] for r in rows] == ["성공", "실패"]
    assert "같은 영상" in rows[1]["사유"]


def test_reviewer_cannot_register(repo):
    with pytest.raises(PermissionDenied):
        case_register.register_case(REVIEWER, "dermoscopy", "torso", [("a.png", png((1, 2, 3)))])
    assert repo.query("cases") == []


def test_add_images_only_while_open(repo):
    case_id, _ = case_register.register_case(REGISTRAR, "dermoscopy", "torso", [])
    repo.update("cases", case_id, {"status": "ASSIGNED"})
    rows = case_register.upload_files(REGISTRAR, case_id, [("late.png", png((7, 7, 7)))])
    assert rows[0]["결과"] == "실패" and "접수 또는 보완 요청" in rows[0]["사유"]


def test_unexpected_error_is_shown_politely(repo, monkeypatch):
    case_id, _ = case_register.register_case(REGISTRAR, "dermoscopy", "torso", [])

    def boom(*args, **kwargs):
        raise RuntimeError("디스크 문제")

    monkeypatch.setattr(images, "upload_image", boom)
    rows = case_register.upload_files(REGISTRAR, case_id, [("a.png", png((1, 1, 1)))])
    assert rows[0]["결과"] == "실패" and rows[0]["사유"] == case_register.UNKNOWN_ERROR
