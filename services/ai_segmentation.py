"""사전학습 AI 병변 분할 서비스 (권한 검사 · 추론 · 이력 저장 · 전통 A3 비교).

- 기본 영상처리(A1~A3, services/processing.py)와 구분된 AI 분할 task 서비스다.
- 실행 권한: process.run (배정된 검토자 + 검토 중), 조회 권한: image.read.
- 모델 파일: DATA_DIR/models/unet_resnet50_isic2017.onnx (Git 미포함, scripts/download_ai_model.py로 준비).
- 결과 오버레이 PNG는 ai_results/{run_id}.png에 원자적으로 저장하고, 실패 시 orphans/로 옮긴다.
"""
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import uuid

import numpy as np
from PIL import Image

from core import ai_segmentation as ai_core
from core import algorithms
from repositories.base import Repository
from services import audit, images, permissions, processing
from services.errors import NotFound, ProcessingFailed, StorageError, ValidationError
from services.types import Actor
from storage import files

COLLECTION = "ai_runs"
MODEL_REL = f"models/{ai_core.MODEL_FILENAME}"

logger = logging.getLogger("dermapacs")
_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    global _repo
    _repo = repo


def _repository() -> Repository:
    if _repo is None:
        raise RuntimeError("ai_segmentation.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def model_path() -> Path:
    return files.resolve(MODEL_REL)


def model_info() -> dict:
    path = model_path()
    return {
        "model_id": ai_core.MODEL_ID,
        "arch": ai_core.MODEL_ARCH,
        "dataset": ai_core.MODEL_DATASET,
        "license": ai_core.MODEL_LICENSE,
        "version": ai_core.MODEL_VERSION,
        "input_size": ai_core.INPUT_SIZE,
        "url": ai_core.MODEL_URL,
        "path": str(path),
        "available": path.is_file(),
    }


def _image_case(repo: Repository, image_id: str) -> tuple[str, dict]:
    image = repo.get("images", image_id)
    case = repo.get("cases", image["case_id"]) if image else None
    if case is None:
        raise NotFound("영상 또는 연결된 케이스를 찾을 수 없습니다.")
    return image["case_id"], case


def _save_png(path: Path, rgb: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        Image.fromarray(rgb).save(tmp_path, format="PNG")
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _load_png(rel_path: str) -> np.ndarray:
    try:
        with Image.open(files.resolve(rel_path)) as im:
            return np.array(im.convert("RGB"), dtype=np.uint8)
    except (OSError, KeyError) as exc:
        raise StorageError("저장된 AI 분할 결과 영상을 읽을 수 없습니다.") from exc


PREPROCESS_ALGORITHMS = ("A1", "A2")


def _compare_with_a3(rgb: np.ndarray, ai_mask: np.ndarray) -> tuple[dict, np.ndarray | None, np.ndarray | None]:
    """같은 영상에 전통 파이프라인(A1→A2→A3 Otsu)을 돌려 AI 분할·차이 맵과 비교한다."""
    try:
        _, a3_mask, a3_info = algorithms.run_pipeline(rgb)
    except Exception:
        return {"a3_failed": True, "a3_reason": "전통 A3 실행 실패", "a3_area_ratio": 0.0,
                "dice_vs_a3": 0.0, "iou_vs_a3": 0.0, "diff_stats": None}, None, None
    overlap = ai_core.compare_masks(ai_mask, a3_mask)
    a3_overlay = ai_core.render_overlay(rgb, a3_mask, fill_rgb=(0, 180, 235), contour_rgb=(0, 220, 255), alpha=0.18)
    diff_map, diff_stats = ai_core.render_diff_map(rgb, ai_mask, a3_mask)
    return {
        "a3_failed": bool(a3_info.get("failed")),
        "a3_reason": str(a3_info.get("reason") or ""),
        "a3_area_ratio": round(float(a3_mask.mean()), 4),
        "dice_vs_a3": overlap["dice"],
        "iou_vs_a3": overlap["iou"],
        "diff_stats": diff_stats,
    }, a3_overlay, diff_map


def _load_input_rgb(repo: Repository, actor: Actor, image_id: str,
                    source_run_id: str | None) -> tuple[np.ndarray, str]:
    """원본 영상 또는 P5 전처리(A1/A2) 결과 영상을 AI 입력으로 불러온다."""
    if not source_run_id:
        return images.load_preview(actor, image_id), "원본 영상"
    rec = repo.get(processing.COLLECTION, source_run_id)
    if rec is None or rec.get("image_id") != image_id or rec.get("state") != "committed":
        raise NotFound("선택한 전처리 결과를 찾을 수 없습니다.")
    algo = rec.get("algorithm")
    if algo not in PREPROCESS_ALGORITHMS:
        raise ValidationError("AI 입력으로 사용할 수 있는 전처리 결과는 A1(색 보정)·A2(털 제거)입니다.")
    prior = processing.get_result(actor, image_id, source_run_id)
    label = f"{algo} 전처리 ({source_run_id[:8]})"
    return prior.result, label


def run(actor: Actor, image_id: str, threshold: float = ai_core.DEFAULT_THRESHOLD,
        source_run_id: str | None = None) -> dict:
    """사전학습 AI 분할 모델을 실행하고 오버레이·히트맵·차이 맵·ABCD 지표를 저장한다."""
    repo = _repository()
    case_id, case = _image_case(repo, image_id)
    permissions.require(actor, "process.run", case)

    if (not isinstance(threshold, (int, float)) or isinstance(threshold, bool)
            or not ai_core.MIN_THRESHOLD <= float(threshold) <= ai_core.MAX_THRESHOLD):
        raise ValidationError(f"임계값은 {ai_core.MIN_THRESHOLD}~{ai_core.MAX_THRESHOLD} 사이 숫자여야 합니다.")

    mpath = model_path()
    if not mpath.is_file():
        raise StorageError(
            f"사전학습 AI 모델 파일이 없습니다 ({MODEL_REL}). "
            "scripts/download_ai_model.py로 모델을 내려받아 DATA_DIR/models/에 두세요."
        )

    rgb, source_label = _load_input_rgb(repo, actor, image_id, source_run_id)
    try:
        probs, elapsed_ms = ai_core.predict_proba(rgb, mpath)
        mask, metrics = ai_core.postprocess(probs, threshold=float(threshold))
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    except Exception as exc:
        raise ProcessingFailed("AI 병변 분할 모델 추론에 실패했습니다.") from exc

    overlay = ai_core.render_overlay(rgb, mask)
    heatmap = ai_core.render_heatmap(rgb, probs)
    abcd = ai_core.extract_abcd(rgb, mask)
    a3_cmp, a3_overlay, diff_map = _compare_with_a3(rgb, mask)

    run_id = "AI-" + uuid.uuid4().hex[:12]
    result_path = files.resolve(f"ai_results/{run_id}.png")
    heatmap_path = files.resolve(f"ai_results/{run_id}_heat.png")
    diff_path = files.resolve(f"ai_results/{run_id}_diff.png") if diff_map is not None else None
    record = {
        "run_id": run_id,
        "image_id": image_id,
        "case_id": case_id,
        "source_run_id": source_run_id or None,
        "source_label": source_label,
        "model_id": ai_core.MODEL_ID,
        "model_arch": ai_core.MODEL_ARCH,
        "model_version": ai_core.MODEL_VERSION,
        "input_size": ai_core.INPUT_SIZE,
        "inference_ms": elapsed_ms,
        **metrics,
        **a3_cmp,
        "abcd": abcd,
        "result_path": files.relative(result_path),
        "heatmap_path": files.relative(heatmap_path),
        "diff_path": files.relative(diff_path) if diff_path is not None else None,
        "actor_uid": actor.uid,
        "created_at": datetime.now(timezone.utc),
    }

    written: list[Path] = []
    try:
        _save_png(result_path, overlay)
        written.append(result_path)
        _save_png(heatmap_path, heatmap)
        written.append(heatmap_path)
        if diff_path is not None and diff_map is not None:
            _save_png(diff_path, diff_map)
            written.append(diff_path)
        repo.create(COLLECTION, run_id, record)
    except Exception as exc:
        for path in written:
            if path.exists():
                try:
                    files.move_to_orphans(path)
                except Exception:
                    logger.exception("AI 결과 고아 파일 이동 실패 (%s)", path.name)
        raise StorageError("AI 분할 결과를 저장하지 못했습니다.") from exc

    try:
        audit.log(actor, "process.run", f"{COLLECTION}/{run_id}", "allow",
                  reason=f"AI 병변 분할 ({ai_core.MODEL_ID}, {source_label}, thr={metrics['threshold']})")
    except Exception:
        logger.exception("감사 로그 기록 실패 (ai_runs allow, %s)", run_id)

    return {
        **record,
        "overlay": overlay,
        "heatmap": heatmap,
        "diff_map": diff_map,
        "a3_overlay": a3_overlay,
    }


def list_runs(actor: Actor, image_id: str) -> list[dict]:
    """해당 영상의 AI 분할 실행 이력 (최신순)."""
    repo = _repository()
    _, case = _image_case(repo, image_id)
    permissions.require(actor, "image.read", case)
    runs = repo.query(COLLECTION, where=[("image_id", "==", image_id)])
    return sorted(runs, key=lambda item: str(item.get("created_at", "")), reverse=True)


def _optional_png(rel_path: str | None) -> np.ndarray | None:
    if not rel_path:
        return None
    try:
        return _load_png(rel_path)
    except StorageError:
        return None


def get_result(actor: Actor, image_id: str, run_id: str) -> dict:
    """저장된 AI 분할 결과와 오버레이·히트맵·차이 맵을 다시 불러온다."""
    repo = _repository()
    _, case = _image_case(repo, image_id)
    permissions.require(actor, "image.read", case)
    record = repo.get(COLLECTION, run_id)
    if record is None or record.get("image_id") != image_id:
        raise NotFound("저장된 AI 분할 결과를 찾을 수 없습니다.")
    return {
        **record,
        "overlay": _load_png(record["result_path"]),
        "heatmap": _optional_png(record.get("heatmap_path")),
        "diff_map": _optional_png(record.get("diff_path")),
    }
