"""services.images 테스트 (FR-02, 계획서 6.2·6.3). 담당: 팀원 2.

- 진짜 파일은 pytest가 만든 임시 폴더(DATA_DIR=tmp_path)에만 쓴다.
- 저장소는 MemoryRepository, audit.log는 기록만 하는 가짜로 바꾼다.
- 영상은 Pillow로 그 자리에서 만든다 (DICOM 읽기는 test_image_io.py에서 확인함).
"""
import os
import stat
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from repositories.memory_repo import MemoryRepository
from services import audit, images
from services.errors import (DuplicateImage, NotFound, PermissionDenied,
                             StorageError, ValidationError)
from services.types import Actor, Status
from storage import files

REGISTRAR = Actor(uid="dev-registrar", role="registrar")
OTHER_REGISTRAR = Actor(uid="other-registrar", role="registrar")
REVIEWER = Actor(uid="dev-reviewer", role="reviewer")
ADMIN = Actor(uid="dev-admin", role="admin")


def make_png(width=2000, height=1500, color=(200, 120, 90)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def make_jpeg(width=800, height=600) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), (90, 60, 40)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def logs(monkeypatch):
    calls = []
    monkeypatch.setattr(audit, "log", lambda actor, action, target, result, **kw: calls.append((action, target, result)))
    return calls


@pytest.fixture
def repo(tmp_path, monkeypatch, logs):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    r = MemoryRepository()
    images.configure(r)
    r.create("cases", "MC-0001", {"case_id": "MC-0001", "status": Status.RECEIVED.value,
                                  "registered_by": REGISTRAR.uid, "assignee_uid": REVIEWER.uid,
                                  "image_count": 0, "version": 1})
    yield r
    images.configure(None)


def saved_files(folder: str) -> list[str]:
    path = files.data_dir() / folder
    return sorted(p.name for p in path.iterdir()) if path.exists() else []


# ---------- upload_image ----------

def test_upload_png_saves_everything(repo, logs):
    data = make_png()
    image_id = images.upload_image(REGISTRAR, "MC-0001", "lesion.png", data)

    assert image_id.startswith("IMG-") and len(image_id) == 4 + 12
    doc = repo.get("images", image_id)
    assert doc["case_id"] == "MC-0001"
    assert doc["format"] == "png" and (doc["width"], doc["height"]) == (2000, 1500)
    assert doc["source_name"] == "lesion"
    assert doc["lesion_id"] is None and doc["anatom_site"] is None and doc["diagnosis_ref"] is None
    assert doc["uploaded_by"] == REGISTRAR.uid
    assert doc["original_path"] == f"originals/{image_id}.png"
    assert repo.get("cases", "MC-0001")["image_count"] == 1

    original = files.resolve(doc["original_path"])
    assert original.read_bytes() == data
    assert stat.S_IMODE(original.stat().st_mode) == 0o444
    assert saved_files("previews") == [f"{image_id}.png"]
    assert saved_files("tmp") == []  # 찌꺼기 없음
    assert logs == [("image.upload", f"images/{image_id}", "allow")]


def test_upload_jpeg_uses_jpg_extension(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "photo.jpeg", make_jpeg())
    assert saved_files("originals") == [f"{image_id}.jpg"]


def test_same_file_twice_is_duplicate(repo):
    data = make_png()
    images.upload_image(REGISTRAR, "MC-0001", "a.png", data)
    with pytest.raises(DuplicateImage):
        images.upload_image(REGISTRAR, "MC-0001", "b.png", data)
    assert repo.get("cases", "MC-0001")["image_count"] == 1
    assert len(saved_files("originals")) == 1


def test_same_file_in_other_case_is_duplicate(repo):
    repo.create("cases", "MC-0002", {"case_id": "MC-0002", "status": Status.RECEIVED.value,
                                     "registered_by": REGISTRAR.uid, "image_count": 0})
    data = make_png()
    images.upload_image(REGISTRAR, "MC-0001", "a.png", data)
    with pytest.raises(DuplicateImage):
        images.upload_image(REGISTRAR, "MC-0002", "a.png", data)
    assert repo.get("cases", "MC-0002")["image_count"] == 0


def test_two_different_files_count_two(repo):
    images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png(color=(1, 2, 3)))
    images.upload_image(REGISTRAR, "MC-0001", "b.png", make_png(color=(4, 5, 6)))
    assert repo.get("cases", "MC-0001")["image_count"] == 2


def test_reviewer_cannot_upload(repo, logs):
    with pytest.raises(PermissionDenied):
        images.upload_image(REVIEWER, "MC-0001", "a.png", make_png())
    assert saved_files("originals") == []
    assert ("image.upload", "images/", "allow") not in logs


@pytest.mark.parametrize("status", [Status.ASSIGNED, Status.IN_REVIEW, Status.DONE])
def test_upload_only_when_received_or_rework(repo, status):
    repo.update("cases", "MC-0001", {"status": status.value})
    with pytest.raises(ValidationError):
        images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    assert saved_files("originals") == []


def test_upload_allowed_when_needs_rework(repo):
    repo.update("cases", "MC-0001", {"status": Status.NEEDS_REWORK.value})
    images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    assert repo.get("cases", "MC-0001")["image_count"] == 1


def test_bad_file_saves_nothing(repo):
    with pytest.raises(ValidationError):
        images.upload_image(REGISTRAR, "MC-0001", "fake.png", b"not an image")
    assert saved_files("originals") == [] and saved_files("tmp") == []
    assert repo.get("cases", "MC-0001")["image_count"] == 0


def test_unknown_case(repo):
    with pytest.raises(NotFound):
        images.upload_image(REGISTRAR, "MC-9999", "a.png", make_png())


def test_db_failure_moves_original_to_orphans(repo, monkeypatch, logs):
    def broken(fn):
        raise RuntimeError("DB 연결 끊김")
    monkeypatch.setattr(repo, "run_transaction", broken)

    with pytest.raises(StorageError):
        images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    assert saved_files("originals") == []
    assert len(saved_files("orphans")) == 1
    assert saved_files("previews") == []
    assert logs == []  # 실패했으니 allow 없음


def test_not_configured():
    images.configure(None)
    with pytest.raises(RuntimeError):
        images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())


# ---------- load_preview ----------

def test_load_preview_shape(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png(2000, 1500))
    preview = images.load_preview(REGISTRAR, image_id)
    assert preview.dtype == np.uint8 and preview.shape == (768, 1024, 3)


def test_load_preview_small_image_unchanged(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "a.jpg", make_jpeg(800, 600))
    assert images.load_preview(REGISTRAR, image_id).shape == (600, 800, 3)


def test_load_preview_rebuilds_missing_file(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    files.resolve(f"previews/{image_id}.png").unlink()
    preview = images.load_preview(REGISTRAR, image_id)
    assert preview.shape == (768, 1024, 3)
    assert saved_files("previews") == [f"{image_id}.png"]


def test_load_preview_permissions(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    images.load_preview(REVIEWER, image_id)  # 배정된 검토자
    images.load_preview(ADMIN, image_id)
    with pytest.raises(PermissionDenied):
        images.load_preview(OTHER_REGISTRAR, image_id)  # 남이 등록한 케이스


def test_load_preview_unknown_image(repo):
    with pytest.raises(NotFound):
        images.load_preview(ADMIN, "IMG-000000000000")


def test_reading_is_not_logged(repo, logs):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    logs.clear()
    images.load_preview(REGISTRAR, image_id)
    images.get_tags(REGISTRAR, image_id)
    assert logs == []


# ---------- get_tags ----------

def test_get_tags_png(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "lesion.png", make_png(2000, 1500))
    tags = images.get_tags(REGISTRAR, image_id)
    assert tags["형식"] == "PNG"
    assert tags["원본 이름"] == "lesion"
    assert tags["크기"] == "2000×1500"
    assert tags["용량"].endswith("MB")


def test_get_tags_permissions(repo):
    image_id = images.upload_image(REGISTRAR, "MC-0001", "a.png", make_png())
    with pytest.raises(PermissionDenied):
        images.get_tags(OTHER_REGISTRAR, image_id)


# ---------- storage.files ----------

def test_save_original_never_overwrites(repo):
    files.save_original("IMG-aaaaaaaaaaaa", "png", b"first")
    with pytest.raises(FileExistsError):
        files.save_original("IMG-aaaaaaaaaaaa", "png", b"second")
    assert files.resolve("originals/IMG-aaaaaaaaaaaa.png").read_bytes() == b"first"
    assert saved_files("tmp") == []


def test_move_to_orphans_keeps_both_when_name_taken(repo):
    first = files.save_original("IMG-bbbbbbbbbbbb", "png", b"1")
    files.move_to_orphans(first)
    second = files.save_original("IMG-bbbbbbbbbbbb", "png", b"2")
    files.move_to_orphans(second)
    assert len(saved_files("orphans")) == 2


# ---------- DICOM 업로드 (#54 남은 확인) ----------

def make_dicom(pixels: np.ndarray, photometric: str) -> bytes:
    """test_image_io.make_dicom과 같은 방법으로 작은 가짜 DICOM을 만든다."""
    pytest.importorskip("pydicom")
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.Modality = "XC"
    ds.Rows, ds.Columns = pixels.shape[:2]
    ds.SamplesPerPixel = 3
    ds.PhotometricInterpretation = photometric
    ds.PlanarConfiguration = 0
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 8, 8, 7, 0
    ds.PixelData = pixels.astype(np.uint8).tobytes()
    buf = BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def test_upload_dicom_saves_everything(repo, logs):
    pixels = np.zeros((40, 60, 3), dtype=np.uint8)
    pixels[...] = (200, 120, 90)
    data = make_dicom(pixels, "RGB")
    image_id = images.upload_image(REGISTRAR, "MC-0001", "ISIC_demo.dcm", data)

    doc = repo.get("images", image_id)
    assert doc["format"] == "dicom" and (doc["width"], doc["height"]) == (60, 40)
    assert doc["source_name"] == "ISIC_demo"
    assert doc["dicom_tags"]["Modality"] == "XC"
    assert doc["original_path"] == f"originals/{image_id}.dcm"
    assert doc["uploaded_at"].tzinfo is not None  # T5 비교용: 시간대 있는 UTC (#53 리뷰)
    assert repo.get("cases", "MC-0001")["image_count"] == 1

    original = files.resolve(doc["original_path"])
    assert original.read_bytes() == data
    assert stat.S_IMODE(original.stat().st_mode) == 0o444
    assert saved_files("previews") == [f"{image_id}.png"]
    assert saved_files("tmp") == []
    assert logs == [("image.upload", f"images/{image_id}", "allow")]


def test_upload_ybr_dicom_preview_is_rgb(repo):
    pixels = np.zeros((40, 60, 3), dtype=np.uint8)
    pixels[...] = (76, 85, 255)  # YBR로 적은 "빨강" (ISIC DICOM은 YBR_FULL_422)
    image_id = images.upload_image(REGISTRAR, "MC-0001", "red.dcm", make_dicom(pixels, "YBR_FULL"))

    r, g, b = (int(v) for v in images.load_preview(REGISTRAR, image_id)[0, 0])
    assert r > 200 and g < 60 and b < 60


def test_get_tags_dicom(repo):
    pixels = np.zeros((40, 60, 3), dtype=np.uint8)
    image_id = images.upload_image(REGISTRAR, "MC-0001", "ISIC_demo.dcm", make_dicom(pixels, "RGB"))
    tags = images.get_tags(REGISTRAR, image_id)
    assert tags["형식"] == "DICOM"
    assert tags["원본 이름"] == "ISIC_demo"
    assert tags["크기"] == "60×40"
    assert tags["Modality"] == "XC"
