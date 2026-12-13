"""유사 병변 검색: 특징 추출, 특징 행렬, 검색·제외·참고 사례 선택 (팀원 4)."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from core import algorithms, features
from repositories.memory_repo import MemoryRepository
from services import bootstrap, cases, reports, search
from services.errors import PermissionDenied, ProcessingFailed, StorageError, ValidationError
from services.types import Actor, Roi, Status
from storage import files

REGISTER = Actor("registrar", "registrar")
REVIEW = Actor("reviewer", "reviewer")
ADMIN = Actor("admin", "admin")


def lesion_photo(size=256, radius=60, color=(90, 50, 40), center=None, ellipse=1.0):
    """밝은 피부 바탕에 어두운 병변 하나."""
    rgb = np.full((size, size, 3), (225, 180, 160), dtype=np.uint8)
    c = center or (size // 2, size // 2)
    cv2.ellipse(rgb, c, (radius, int(radius * ellipse)), 0, 0, 360, color, -1)
    return rgb


# ── core.features ───────────────────────────────────────────────

def test_extract_returns_75_float32_and_round_lesion_is_symmetric():
    result, mask, info = algorithms.run_pipeline(lesion_photo())
    assert not info["failed"]
    v = features.extract(result, mask)
    assert v.shape == (features.FEATURE_DIM,) and v.dtype == np.float32
    assert len(features.NAMES) == features.FEATURE_DIM
    assert v[features.GROUPS["hist"]].sum() == pytest.approx(1.0, abs=1e-5)
    assert 0 <= v[6] <= 1
    assert v[71] == pytest.approx(mask.mean(), abs=1e-6)
    assert v[72] < 0.1 and v[73] < 0.1 and v[74] < 0.2


def test_elongated_lesion_is_less_compact_than_circle():
    circle = features.extract(*algorithms.run_pipeline(lesion_photo())[:2])
    blob = np.zeros((200, 200), bool)
    cv2.fillPoly(blob.view(np.uint8), [np.array([[20, 100], [100, 20], [110, 90], [180, 100],
                                                  [100, 180], [90, 110]])], 1)
    star = features.extract(lesion_photo(200), blob)
    assert star[74] > circle[74]


def test_extract_rejects_bad_inputs():
    rgb = lesion_photo(64)
    with pytest.raises(ValueError):
        features.extract(rgb, np.zeros((64, 64), bool))
    with pytest.raises(ValueError):
        features.extract(rgb, np.ones((32, 32), bool))
    with pytest.raises(ValueError):
        features.extract(rgb.astype(np.float32), np.ones((64, 64), bool))


# ── 특징 행렬 + 검색 ────────────────────────────────────────────

CORPUS = {  # 이름: (사진, patient_id, lesion_id, diagnosis)
    "ISIC_A": (lesion_photo(radius=60), "IP_Q", "IL_1", "nevus"),            # 질의와 같은 환자 → 제외
    "ISIC_B": (lesion_photo(radius=58), "IP_2", "IL_Q", "nevus"),            # 같은 병변 → 제외
    "ISIC_C": (lesion_photo(radius=62), "IP_3", "IL_3", "melanoma"),         # 공식 중복 쌍 → 제외
    "ISIC_D": (lesion_photo(radius=61), "IP_4", "IL_4", "nevus"),            # 가장 비슷
    "ISIC_E": (lesion_photo(radius=90, color=(150, 90, 70), ellipse=0.5), "IP_5", "IL_5", "unknown"),
    "ISIC_F": (lesion_photo(radius=40, color=(60, 40, 40)), "IP_6", "IL_6", "melanoma"),
    "ISIC_G": (np.full((256, 256, 3), 200, np.uint8), "IP_7", "IL_7", "nevus"),  # 분할 실패 → 제외
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    subset = tmp_path / "subset.csv"
    subset.write_text("image_name,patient_id,lesion_id,diagnosis\nISIC_Q,IP_Q,IL_Q,nevus\n", encoding="utf-8")
    dup = tmp_path / "dup.csv"
    dup.write_text("image_name_1,image_name_2\nISIC_C,ISIC_Q\n", encoding="utf-8")
    monkeypatch.setattr(search, "SUBSET_CSV", subset)
    monkeypatch.setattr(search, "DUPLICATES_CSV", dup)
    search._index_cache.clear()

    ids, rows, failed, reasons = [], [], [], []
    meta = {k: [] for k in search.META_FIELDS}
    for name, (rgb, patient, lesion, diagnosis) in CORPUS.items():
        result, mask, info = algorithms.run_pipeline(rgb)
        ids.append(name)
        failed.append(info["failed"])
        reasons.append(info["reason"])
        rows.append(np.zeros(75, np.float32) if info["failed"] else features.extract(result, mask))
        for k, v in zip(search.META_FIELDS, (patient, lesion, diagnosis, "benign", "torso")):
            meta[k].append(v)
    search.save_index(files.resolve(search.INDEX_REL), ids, np.vstack(rows), failed, reasons, meta)

    repo = MemoryRepository()
    bootstrap.configure_services(repo)
    try:
        case_id = cases.create_case(REGISTER, "dermoscopy", "torso")
        image_id = "IMG-query"
        files.save_preview(image_id, lesion_photo(radius=60))
        repo.create("images", image_id, {"image_id": image_id, "case_id": case_id, "source_name": "ISIC_Q",
                                         "lesion_id": None, "preview_path": f"previews/{image_id}.png",
                                         "original_path": "originals/none.dcm"})
        repo.update("cases", case_id, {"status": Status.IN_REVIEW.value, "assignee_uid": REVIEW.uid})
        yield repo, case_id, image_id
    finally:
        bootstrap.configure_services(None)
        search._index_cache.clear()


def test_index_round_trip_keeps_versions(env):
    index = search.load_index()
    assert index["ids"] == list(CORPUS)
    assert index["algo_version"] == algorithms.ALGO_VERSION == "0.2"
    assert index["feature_version"] == features.FEATURE_VERSION
    assert index["failed"].tolist() == [False] * 6 + [True]


def test_search_excludes_patient_lesion_duplicate_and_failed(env):
    repo, case_id, image_id = env
    result = search.search_similar(REVIEW, image_id, k=5)
    names = [item["image_name"] for item in result.items]
    assert not {"ISIC_A", "ISIC_B", "ISIC_C", "ISIC_G"} & set(names)
    assert names[0] == "ISIC_D" and len(names) == 3
    assert result.excluded_count == 4
    distances = [item["distance"] for item in result.items]
    assert distances == sorted(distances)
    record = repo.get("search_runs", result.search_id)
    assert record["case_id"] == case_id and record["algo_version"] == "0.2"
    assert [i["image_name"] for i in record["items"]] == names
    assert any(log["action"] == "search.run" and log["result"] == "allow"
               for log in repo.query("audit_logs"))


def test_weights_change_the_ranking_inputs(env):
    _, _, image_id = env
    shape_only = search.search_similar(REVIEW, image_id, weights=(0, 0, 1), k=3)
    for item in shape_only.items:
        assert item["distance"] == pytest.approx(item["parts"]["shape"], abs=1e-3)


def test_roi_search_and_validation(env):
    _, _, image_id = env
    result = search.search_similar(REVIEW, image_id, roi=Roi(48, 48, 160, 160), k=2)
    assert len(result.items) == 2
    with pytest.raises(ValidationError):
        search.search_similar(REVIEW, image_id, roi=Roi(0, 0, 32, 32))
    with pytest.raises(ValidationError):
        search.search_similar(REVIEW, image_id, roi=Roi(200, 200, 100, 100))
    for bad in ((0, 0, 0), (1, -1, 1), (1, 1), ("a", 1, 1)):
        with pytest.raises(ValidationError):
            search.search_similar(REVIEW, image_id, weights=bad)
    with pytest.raises(ValidationError):
        search.search_similar(REVIEW, image_id, k=0)


def test_failed_query_segmentation_is_reported(env):
    _, _, image_id = env
    files.save_preview(image_id, np.full((256, 256, 3), 200, np.uint8))
    with pytest.raises(ProcessingFailed, match="분할에 실패"):
        search.search_similar(REVIEW, image_id)


def test_version_mismatch_and_missing_index(env, monkeypatch):
    _, _, image_id = env
    monkeypatch.setattr(algorithms, "ALGO_VERSION", "0.3")
    with pytest.raises(StorageError, match="다른 버전"):
        search.search_similar(REVIEW, image_id)
    monkeypatch.setattr(algorithms, "ALGO_VERSION", "0.2")
    files.resolve(search.INDEX_REL).unlink()
    with pytest.raises(StorageError, match="아직 없습니다"):
        search.search_similar(REVIEW, image_id)


def test_permissions(env):
    repo, _, image_id = env
    with pytest.raises(PermissionDenied):
        search.search_similar(Actor("other", "reviewer"), image_id)
    with pytest.raises(PermissionDenied):
        search.search_similar(REGISTER, image_id)
    assert search.search_similar(ADMIN, image_id, k=1).items


def test_select_references_adds_to_report_and_admin_cannot(env):
    repo, case_id, image_id = env
    result = search.search_similar(REVIEW, image_id, k=3)
    first, second = result.items[0]["image_name"], result.items[1]["image_name"]
    search.select_references(REVIEW, result.search_id, [first])
    search.select_references(REVIEW, result.search_id, [first, second])
    assert reports.get_report(REVIEW, case_id)["reference_image_ids"] == [first, second]
    assert repo.get("search_runs", result.search_id)["selected_ids"] == [first, second]
    with pytest.raises(ValidationError):
        search.select_references(REVIEW, result.search_id, ["ISIC_A"])
    with pytest.raises(PermissionDenied):
        search.select_references(ADMIN, result.search_id, [first])


def test_p6_page_runs_search(env, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from ui import common

    _, case_id, _ = env
    monkeypatch.setattr(common, "require_actor", lambda: REVIEW)
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "pages/p6_similar_search.py",
                            default_timeout=30)
    app.query_params["case_id"] = case_id
    app.run()
    assert not app.exception
    next(b for b in app.button if b.label == "검색").click().run()
    assert not app.exception and not app.error
    assert any("비교 카드" in s.value for s in app.subheader)
    app.checkbox(key=next(c.key for c in app.checkbox if c.label == "참고 사례로 고르기")).check().run()
    next(b for b in app.button if "리포트 참고 사례" in b.label).click().run()
    assert not app.exception and app.success
    assert len(reports.get_report(REVIEW, case_id)["reference_image_ids"]) == 1


def test_saved_search_has_only_plain_python_values(env):
    """Firestore는 NumPy 숫자·배열을 저장하지 못한다."""
    repo, _, image_id = env
    record = repo.get("search_runs", search.search_similar(REVIEW, image_id, k=2).search_id)

    def walk(value):
        if isinstance(value, dict):
            return all(walk(v) for v in value.values())
        if isinstance(value, list):
            return all(walk(v) for v in value)
        return not isinstance(value, np.generic | np.ndarray)

    assert walk(record)
