"""권한 검사, 영상 처리 실행과 이력 저장."""

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import logging
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import cv2
import numpy as np
from PIL import Image

from core import algorithms
from core.algorithms import color_constancy, hair_removal, segmentation
from core.roi import roi_stats
from repositories.base import AlreadyExists, Repository
from services import images, permissions
from services.errors import NotFound, PermissionDenied, ProcessingFailed, StorageError, ValidationError
from services.types import Actor, Roi, RunResult
from storage import files

COLLECTION = "processing_runs"
logger = logging.getLogger("dermapacs")
_repo: Repository | None = None
SETTINGS = {"A1": "color_constancy", "A2": "hair_removal", "A3": "segmentation"}


def configure(repo: Repository | None) -> None:
    global _repo
    _repo = repo


def _repository() -> Repository:
    if _repo is None:
        raise RuntimeError("processing.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def _image_case(repo: Repository, image_id: str) -> tuple[str, dict]:
    image = repo.get("images", image_id)
    case = repo.get("cases", image["case_id"]) if image else None
    if case is None:
        raise NotFound("영상 또는 연결된 케이스를 찾을 수 없습니다.")
    return image["case_id"], case


def _save_result(path, rgb) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        Image.fromarray(rgb).save(temporary_path, format="PNG")
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _apply(rgb, algorithm: str, params: dict):
    if algorithm == "PIPELINE":
        return algorithms.run_pipeline(rgb, params)
    if algorithm == "A1":
        return color_constancy.apply(rgb, **params), None, {}
    if algorithm == "A2":
        result, mask = hair_removal.apply(rgb, **params)
        return result, None, {"hair_area_ratio": float(mask.mean())}
    mask, info = segmentation.apply(rgb, **params)
    result = rgb.copy()
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(result, contours, -1, (0, 220, 255), 2)
    return result, mask, info


def _params(algorithm: str, params: dict) -> dict:
    if not isinstance(params, dict):
        raise ValidationError("알고리즘 설정은 딕셔너리여야 합니다.")
    defaults = algorithms.DEFAULT_PARAMS if algorithm == "PIPELINE" else algorithms.DEFAULT_PARAMS[SETTINGS[algorithm]]
    if set(params) - set(defaults):
        raise ValidationError("지원하지 않는 알고리즘 설정이 있습니다.")
    if algorithm != "PIPELINE":
        return defaults | params
    merged = {}
    for key, fallback in defaults.items():
        override = params.get(key, {})
        if not isinstance(override, dict) or set(override) - set(fallback):
            raise ValidationError("지원하지 않는 파이프라인 설정이 있습니다.")
        merged[key] = fallback | override
    return merged


def _retryable(record: dict) -> bool:
    return record.get("state") == "failed" and record.get("retryable") is True


def run(actor: Actor, image_id: str, algorithm: str, params: dict,
        roi: Roi | None = None) -> RunResult:
    repo = _repository()
    case_id, case = _image_case(repo, image_id)
    permissions.require(actor, "process.run", case)
    if algorithm not in (*SETTINGS, "PIPELINE"):
        raise ValidationError("지원하지 않는 알고리즘입니다.")
    params = _params(algorithm, params)
    if roi is not None and (
        not isinstance(roi, Roi) or any(type(value) is not int for value in asdict(roi).values())
    ):
        raise ValidationError("ROI 좌표와 크기는 정수여야 합니다.")
    rect = asdict(roi) if roi is not None else None
    key = dict(image_id=image_id, algorithm=algorithm, version=algorithms.ALGO_VERSION,
               params=params, roi=rect)
    try:
        encoded = json.dumps(key, sort_keys=True, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise ValidationError("알고리즘 설정에 올바른 값을 입력하세요.") from exc
    run_id = hashlib.sha1(encoded).hexdigest()
    existing = repo.get(COLLECTION, run_id)
    if existing is not None and not _retryable(existing):
        return _existing(run_id, existing)

    rgb = images.load_preview(actor, image_id)
    before = roi_stats(rgb, roi=roi)
    path = files.resolve(f"results/{run_id}.png")
    document = {
        "run_id": run_id, "image_id": image_id, "case_id": case_id,
        "algorithm": algorithm, "algo_version": algorithms.ALGO_VERSION,
        "params": params, "roi": rect, "result_path": files.relative(path),
        "actor_uid": actor.uid, "created_at": datetime.now(timezone.utc), "state": "pending",
    }
    if existing is None:
        try:
            repo.create(COLLECTION, run_id, document)
        except AlreadyExists:
            return _existing(run_id, repo.get(COLLECTION, run_id))
    else:
        def claim_retry(tx: Repository) -> dict | None:
            current = tx.get(COLLECTION, run_id)
            if current is not None and _retryable(current):
                tx.update(COLLECTION, run_id, {**document, "retryable": False, "reason": ""})
                return None
            return current or {"state": "pending"}

        occupied = repo.run_transaction(claim_retry)
        if occupied is not None:
            return _existing(run_id, occupied)

    saving_result = False
    try:
        try:
            result, mask, info = _apply(rgb, algorithm, params)
        except (TypeError, ValueError) as exc:
            raise ValidationError(str(exc)) from exc
        except cv2.error as exc:
            raise ProcessingFailed("선택한 영상에 알고리즘을 적용하지 못했습니다.") from exc
        if info.get("failed"):
            raise ProcessingFailed(info["reason"])
        stats = roi_stats(result, roi=roi, mask=mask if roi is None else None)
        if mask is not None:
            stats["mask_area_ratio"] = float(mask.mean())
        stats["before"] = roi_stats(rgb, mask=mask) if mask is not None and roi is None else before
        saving_result = True
        _save_result(path, result)

        def commit(tx: Repository) -> None:
            _, current_case = _image_case(tx, image_id)
            reason = permissions._deny_reason(actor, "process.run", current_case)
            if reason is not None:
                raise PermissionDenied(reason)
            tx.update(COLLECTION, run_id, {"state": "committed", "roi_stats": stats, "info": info})

        repo.run_transaction(commit)
    except Exception as exc:
        # 저장 요청의 결과가 모호할 수 있으므로 파일이 있으면 정합성 점검에서 확인한다.
        try:
            current = repo.get(COLLECTION, run_id)
            if current is not None and current.get("state") == "committed":
                return _existing(run_id, current)
            if path.exists():
                files.move_to_orphans(path)
            retryable = saving_result or isinstance(exc, (PermissionDenied, StorageError, OSError))
            repo.update(COLLECTION, run_id, {
                "state": "failed", "reason": str(exc), "retryable": retryable,
            })
        except Exception:
            logger.exception("처리 실패 이력 정리 실패 (%s)", run_id)
        if isinstance(exc, (ValidationError, ProcessingFailed, PermissionDenied)):
            raise
        raise StorageError("영상 처리 결과를 저장하지 못했습니다.") from exc
    return RunResult(run_id, result, stats, False)


def _existing(run_id: str, record: dict | None) -> RunResult:
    state = (record or {}).get("state")
    if state == "failed":
        raise ProcessingFailed((record or {}).get("reason") or "같은 설정의 처리에 실패했습니다.")
    if state != "committed":
        raise ProcessingFailed("같은 설정으로 처리 중입니다. 잠시 후 다시 확인하세요.")
    return RunResult(run_id, _load_result(record), record.get("roi_stats") or {}, True)


def _load_result(record: dict):
    try:
        with Image.open(files.resolve(record["result_path"])) as image:
            return np.array(image.convert("RGB"), dtype=np.uint8)
    except (OSError, KeyError) as exc:
        raise StorageError("저장된 처리 결과를 읽을 수 없습니다.") from exc


def get_result(actor: Actor, image_id: str, run_id: str) -> RunResult:
    repo = _repository()
    _, case = _image_case(repo, image_id)
    permissions.require(actor, "image.read", case)
    record = repo.get(COLLECTION, run_id)
    if record is None or record["image_id"] != image_id or record.get("state") != "committed":
        raise NotFound("완료된 처리 결과를 찾을 수 없습니다.")
    return _existing(run_id, record)


def list_runs(actor: Actor, image_id: str) -> list[dict]:
    repo = _repository()
    _, case = _image_case(repo, image_id)
    permissions.require(actor, "image.read", case)
    runs = repo.query(COLLECTION, where=[("image_id", "==", image_id)])
    return sorted(runs, key=lambda item: str(item.get("created_at", "")), reverse=True)


def list_case_images(actor: Actor, case_id: str) -> list[dict]:
    """P5에서 선택할 권한 있는 케이스의 영상 목록."""
    repo = _repository()
    case = repo.get("cases", case_id)
    if case is None:
        raise NotFound("케이스를 찾을 수 없습니다.")
    permissions.require(actor, "image.read", case)
    return repo.query("images", where=[("case_id", "==", case_id)])
