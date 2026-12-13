"""검색 대상 썸네일 테스트 (담당: 팀원 4). 가짜 DICOM으로 확인한다."""
import numpy as np
from PIL import Image

from scripts.build_features import THUMB_LONG_SIDE, build_thumbs, make_thumbnail, search_ids
from tests.test_image_io import make_dicom


def test_thumbnail_long_side_512_keeps_ratio():
    thumb = make_thumbnail(np.zeros((4000, 6000, 3), dtype=np.uint8))
    assert thumb.size == (THUMB_LONG_SIDE, 341)  # 6000×4000 → 512×341


def test_thumbnail_portrait():
    thumb = make_thumbnail(np.zeros((1000, 600, 3), dtype=np.uint8))
    assert thumb.size == (307, THUMB_LONG_SIDE)


def test_small_image_not_enlarged():
    thumb = make_thumbnail(np.zeros((100, 200, 3), dtype=np.uint8))
    assert thumb.size == (200, 100)


def test_search_ids_only_in_search(tmp_path):
    csv_path = tmp_path / "subset.csv"
    csv_path.write_text("image_name,in_search\nISIC_B,1\nISIC_A,1\nISIC_C,0\n", encoding="utf-8")
    assert search_ids(csv_path) == ["ISIC_A", "ISIC_B"]


def test_real_manifest_has_1073_search_images():
    assert len(search_ids(__import__("pathlib").Path("data_manifest/subset.csv"))) == 1073


def test_build_thumbs(tmp_path):
    src, out = tmp_path / "src", tmp_path / "thumbs"
    src.mkdir()
    pixels = np.zeros((600, 900, 3), dtype=np.uint8)
    pixels[..., 0] = 200
    (src / "ISIC_A.dcm").write_bytes(make_dicom(pixels, "RGB"))
    (src / "ISIC_BAD.dcm").write_bytes(b"not a dicom")

    r = build_thumbs(src, ["ISIC_A", "ISIC_BAD", "ISIC_MISSING"], out)
    assert r["made"] == ["ISIC_A"]
    assert r["missing"] == ["ISIC_MISSING"]
    assert len(r["failed"]) == 1 and r["failed"][0].startswith("ISIC_BAD")

    img = Image.open(out / "ISIC_A.jpg")
    assert img.format == "JPEG" and img.size == (512, 341)
    assert img.getpixel((10, 10))[0] > 180  # 빨간색이 유지된다 (RGB 순서 확인)
    assert not list(out.glob("*.tmp"))  # 임시 파일이 남지 않는다

    # 다시 돌리면 이미 있는 것은 건너뛰고, --force면 다시 만든다
    assert build_thumbs(src, ["ISIC_A"], out)["skipped"] == ["ISIC_A"]
    assert build_thumbs(src, ["ISIC_A"], out, force=True)["made"] == ["ISIC_A"]


def test_failed_save_leaves_no_tmp(tmp_path, monkeypatch):
    src, out = tmp_path / "src", tmp_path / "thumbs"
    src.mkdir()
    (src / "ISIC_A.dcm").write_bytes(make_dicom(np.zeros((20, 30, 3), dtype=np.uint8), "RGB"))

    class Broken:
        def save(self, path, *a, **k):
            open(path, "wb").write(b"half")  # 반쯤 쓰다가
            raise OSError("disk full")       # 실패
    monkeypatch.setattr("scripts.build_features.make_thumbnail", lambda rgb: Broken())
    r = build_thumbs(src, ["ISIC_A"], out)
    assert len(r["failed"]) == 1 and list(out.iterdir()) == []


def test_build_features_writes_versioned_index(tmp_path):
    import cv2

    from core import algorithms, features
    from scripts.build_features import build_features, read_meta
    from services.search import load_index

    src = tmp_path / "src"
    src.mkdir()
    lesion = np.full((600, 800, 3), (225, 180, 160), dtype=np.uint8)
    cv2.circle(lesion, (400, 300), 150, (90, 50, 40), -1)
    (src / "ISIC_A.dcm").write_bytes(make_dicom(lesion, "RGB"))
    (src / "ISIC_B.dcm").write_bytes(make_dicom(np.full((600, 800, 3), 200, np.uint8), "RGB"))
    csv_path = tmp_path / "subset.csv"
    csv_path.write_text("image_name,patient_id,lesion_id,diagnosis,benign_malignant,"
                        "anatom_site_general_challenge,in_search\n"
                        "ISIC_A,IP_1,IL_1,nevus,benign,torso,1\nISIC_B,IP_2,,melanoma,malignant,head/neck,1\n"
                        "ISIC_C,IP_3,IL_3,nevus,benign,torso,1\n", encoding="utf-8")
    ids = search_ids(csv_path)
    out = tmp_path / "features" / "search_index.npz"
    r = build_features(src, ids, read_meta(csv_path, ids), out)
    assert r["ok"] == ["ISIC_A"] and r["seg_failed"] == ["ISIC_B"] and r["missing"] == ["ISIC_C"]

    index = load_index(out)
    assert index["ids"] == ["ISIC_A", "ISIC_B", "ISIC_C"]
    assert index["failed"].tolist() == [False, True, True]
    assert index["X"].shape == (3, features.FEATURE_DIM)
    assert index["algo_version"] == algorithms.ALGO_VERSION
    assert index["meta"]["anatom_site"] == ["torso", "head/neck", "torso"]
    assert not list(out.parent.glob("*.tmp"))
