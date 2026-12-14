"""사전학습 AI 병변 분할(core·services·P9 화면) 테스트."""
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image
import pytest
from streamlit.testing.v1 import AppTest

from core import ai_segmentation as ai_core
from repositories.memory_repo import MemoryRepository
from services import ai_segmentation as ai_svc
from services import audit, auth, cases, images, processing, review
from services.errors import NotFound, PermissionDenied, StorageError, ValidationError
from services.types import Actor, Status
from ui import case_nav

REGISTRAR = Actor(uid="u-reg", role="registrar", email="reg@test")
REVIEWER = Actor(uid="u-rev", role="reviewer", email="rev@test")
OTHER_REV = Actor(uid="u-rev2", role="reviewer", email="rev2@test")
ADMIN = Actor(uid="u-adm", role="admin", email="adm@test")


def _sample_png(size=(160, 160)) -> bytes:
    arr = np.full((size[1], size[0], 3), [215, 175, 160], dtype=np.uint8)
    yy, xx = np.ogrid[:size[1], :size[0]]
    lesion = (xx - size[0] // 2) ** 2 + (yy - size[1] // 2) ** 2 <= (min(size) // 5) ** 2
    arr[lesion] = [95, 45, 35]
    buf = BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    repo = MemoryRepository()
    for mod in (audit, auth, cases, images, processing, review, ai_svc):
        mod.configure(repo)
    repo.create("users", REGISTRAR.uid, {"email": REGISTRAR.email, "role": "registrar", "active": True})
    repo.create("users", REVIEWER.uid, {"email": REVIEWER.email, "role": "reviewer", "active": True})
    repo.create("users", OTHER_REV.uid, {"email": OTHER_REV.email, "role": "reviewer", "active": True})
    repo.create("users", ADMIN.uid, {"email": ADMIN.email, "role": "admin", "active": True})

    case_id = cases.create_case(REGISTRAR, "dermoscopy", "torso")
    image_id = images.upload_image(REGISTRAR, case_id, "sample.png", _sample_png())
    v = review.transition(ADMIN, case_id, Status.ASSIGNED, 1, assignee_uid=REVIEWER.uid)
    review.transition(REVIEWER, case_id, Status.IN_REVIEW, v)

    # 모델 파일 자리표시자 생성 (테스트에서는 predict_proba를 가짜로 바꿔 끼움)
    mpath = tmp_path / "models" / ai_core.MODEL_FILENAME
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_bytes(b"fake-onnx")

    def fake_predict(rgb, model_path):
        h, w = rgb.shape[:2]
        yy, xx = np.ogrid[:h, :w]
        probs = np.where((xx - w // 2) ** 2 + (yy - h // 2) ** 2 <= (min(h, w) // 5) ** 2, 0.92, 0.05).astype(np.float32)
        return probs, 42.5

    monkeypatch.setattr(ai_core, "predict_proba", fake_predict)
    return {"repo": repo, "case_id": case_id, "image_id": image_id, "tmp_path": tmp_path, "model_path": mpath}


# ── core 순수 함수 테스트 ─────────────────────────────────────────

def test_preprocess_shape_dtype_and_normalization():
    rgb = np.full((120, 180, 3), [128, 64, 255], dtype=np.uint8)
    blob = ai_core.preprocess(rgb)
    assert blob.shape == (1, 3, ai_core.INPUT_SIZE, ai_core.INPUT_SIZE)
    assert blob.dtype == np.float32
    assert np.isfinite(blob).all()


def test_preprocess_rejects_bad_inputs():
    with pytest.raises(ValueError):
        ai_core.preprocess(np.zeros((10, 10), dtype=np.uint8))
    with pytest.raises(ValueError):
        ai_core.preprocess(np.zeros((10, 10, 3), dtype=np.float32))


def test_postprocess_metrics_and_failure_flags():
    probs = np.zeros((100, 100), dtype=np.float32)
    probs[35:65, 35:65] = 0.9
    mask, info = ai_core.postprocess(probs, threshold=0.5)
    assert mask.dtype == bool and mask.sum() == 900
    assert info["failed"] is False
    assert 0.08 <= info["area_ratio"] <= 0.10
    assert info["mean_confidence"] == pytest.approx(0.9, abs=1e-3)

    empty_mask, empty_info = ai_core.postprocess(np.zeros((100, 100), dtype=np.float32), threshold=0.5)
    assert not empty_mask.any() and empty_info["failed"] is True

    with pytest.raises(ValueError):
        ai_core.postprocess(probs, threshold=0.95)


def test_render_overlay_preserves_original_rgb():
    rgb = np.full((60, 60, 3), 120, dtype=np.uint8)
    before = rgb.tobytes()
    mask = np.zeros((60, 60), dtype=bool)
    mask[20:40, 20:40] = True
    out = ai_core.render_overlay(rgb, mask)
    assert rgb.tobytes() == before
    assert out.shape == rgb.shape and out.dtype == np.uint8
    assert not np.array_equal(out, rgb)


def test_compare_masks_exact_dice_and_iou():
    a = np.zeros((10, 10), dtype=bool)
    b = np.zeros((10, 10), dtype=bool)
    a[0:4, 0:4] = True  # 16 px
    b[2:6, 0:4] = True  # 16 px, inter=8, union=24
    res = ai_core.compare_masks(a, b)
    assert res["dice"] == pytest.approx(0.5, abs=1e-4)
    assert res["iou"] == pytest.approx(8 / 24, abs=1e-4)


def test_render_heatmap_diff_map_and_extract_abcd():
    rgb = np.full((80, 80, 3), [210, 170, 155], dtype=np.uint8)
    probs = np.zeros((80, 80), dtype=np.float32)
    probs[25:55, 25:55] = 0.9
    rgb[25:55, 25:55] = [90, 45, 35]
    ai_mask = probs >= 0.5
    a3_mask = np.zeros((80, 80), dtype=bool)
    a3_mask[30:60, 30:60] = True

    heat = ai_core.render_heatmap(rgb, probs)
    assert heat.shape == rgb.shape and heat.dtype == np.uint8
    assert not np.array_equal(heat, rgb)

    diff, stats = ai_core.render_diff_map(rgb, ai_mask, a3_mask)
    assert diff.shape == rgb.shape and diff.dtype == np.uint8
    assert stats["both_ratio"] > 0 and stats["ai_only_ratio"] > 0 and stats["a3_only_ratio"] > 0

    abcd = ai_core.extract_abcd(rgb, ai_mask)
    assert abcd is not None
    assert set(abcd) == {"asymmetry", "border_irregularity", "color_variety", "area_ratio"}
    assert 0.0 <= abcd["asymmetry"] <= 1.0
    assert ai_core.extract_abcd(rgb, np.zeros((80, 80), dtype=bool)) is None


# ── 서비스 계층 (권한 · 저장 · 고아 파일 · 이력) ───────────────────

def test_service_run_saves_record_overlay_and_audit(env):
    res = ai_svc.run(REVIEWER, env["image_id"], threshold=0.5)
    assert res["run_id"].startswith("AI-")
    assert res["model_id"] == ai_core.MODEL_ID
    assert res["inference_ms"] == 42.5
    assert res["failed"] is False
    assert res["overlay"].shape[:2] == (160, 160)
    assert res["heatmap"].shape[:2] == (160, 160)
    assert res["diff_map"] is not None and res["diff_map"].shape[:2] == (160, 160)
    assert isinstance(res["abcd"], dict) and "asymmetry" in res["abcd"]
    assert res["source_label"] == "원본 영상"
    assert (env["tmp_path"] / res["result_path"]).is_file()
    assert (env["tmp_path"] / res["heatmap_path"]).is_file()

    # 저장된 결과 재조회 + 목록 확인
    runs = ai_svc.list_runs(REVIEWER, env["image_id"])
    assert len(runs) == 1 and runs[0]["_id"] == res["run_id"]
    loaded = ai_svc.get_result(ADMIN, env["image_id"], res["run_id"])
    assert loaded["overlay"].shape == res["overlay"].shape
    assert loaded["heatmap"].shape == res["heatmap"].shape
    assert loaded["diff_map"].shape == res["diff_map"].shape

    # 감사 로그 allow 확인
    logs = env["repo"].query("audit_logs")
    assert any(log["action"] == "process.run" and log["result"] == "allow" and res["run_id"] in log["target"]
               for log in logs)


def test_service_accepts_p5_preprocess_handoff_and_rejects_a3(env):
    a2_run = processing.run(REVIEWER, env["image_id"], "A2", {})
    ai_res = ai_svc.run(REVIEWER, env["image_id"], threshold=0.5, source_run_id=a2_run.run_id)
    assert ai_res["source_run_id"] == a2_run.run_id
    assert "A2 전처리" in ai_res["source_label"]

    a3_run = processing.run(REVIEWER, env["image_id"], "A3", {})
    with pytest.raises(ValidationError):
        ai_svc.run(REVIEWER, env["image_id"], threshold=0.5, source_run_id=a3_run.run_id)


def test_service_permissions_and_errors(env):
    for bad_actor in (REGISTRAR, OTHER_REV, ADMIN):
        with pytest.raises(PermissionDenied):
            ai_svc.run(bad_actor, env["image_id"])
    with pytest.raises(ValidationError):
        ai_svc.run(REVIEWER, env["image_id"], threshold=0.05)
    with pytest.raises(NotFound):
        ai_svc.run(REVIEWER, "IMG-missing")

    # 모델 파일이 없으면 StorageError
    env["model_path"].unlink()
    with pytest.raises(StorageError):
        ai_svc.run(REVIEWER, env["image_id"])


def test_service_moves_overlay_to_orphans_when_db_create_fails(env, monkeypatch):
    orig_create = env["repo"].create

    def boom(col, doc_id, data):
        if col == ai_svc.COLLECTION:
            raise RuntimeError("db down")
        return orig_create(col, doc_id, data)

    monkeypatch.setattr(env["repo"], "create", boom)
    with pytest.raises(StorageError):
        ai_svc.run(REVIEWER, env["image_id"])
    orphans = list((env["tmp_path"] / "orphans").glob("AI-*.png"))
    assert len(orphans) >= 2


# ── P9 화면 AppTest ───────────────────────────────────────────────

def test_p9_page_runs_ai_segmentation(env):
    page = Path(__file__).resolve().parents[1] / "pages" / "p9_ai_segmentation.py"
    at = AppTest.from_file(page)
    at.session_state["auth.actor"] = REVIEWER
    at.session_state[case_nav.CURRENT] = env["case_id"]
    at.run()
    assert not at.exception
    run_btn = next(b for b in at.button if b.label == "AI 병변 분할 실행")
    run_btn.click().run()
    assert not at.exception
    assert any("AI 분할 결과를 저장했습니다" in s.value for s in at.success)
    assert len(ai_svc.list_runs(REVIEWER, env["image_id"])) == 1


# ── 실제 ONNX 파일이 로컬에 있을 때 실제 추론 검증 ──────────────────

REAL_ONNX = Path(__file__).resolve().parents[1] / "data_local" / "models" / ai_core.MODEL_FILENAME


@pytest.mark.skipif(not REAL_ONNX.is_file(), reason="로컬 ONNX 모델 파일이 있을 때만 실행")
def test_real_onnx_inference_on_synthetic_lesion():
    arr = np.full((256, 256, 3), [215, 175, 160], dtype=np.uint8)
    yy, xx = np.ogrid[:256, :256]
    arr[(xx - 128) ** 2 + (yy - 128) ** 2 <= 45 ** 2] = [80, 35, 30]
    probs, ms = ai_core.predict_proba(arr, REAL_ONNX)
    assert probs.shape == (256, 256) and probs.dtype == np.float32
    assert 0.0 <= float(probs.min()) <= float(probs.max()) <= 1.0
    assert ms > 0
