"""사전학습 AI 병변 분할 (U-Net + ResNet50, ISIC 2017 ONNX).

- 모델 출처: https://huggingface.co/islemhu/unet-resnet50-isic2017 (MIT License)
- 입력: RGB uint8 (H, W, 3) → 256×256 리사이즈 → [0, 1] → ImageNet 정규화 → NCHW float32
- 출력: logits (1, 1, 256, 256) → sigmoid → 원본 크기 확률 맵 → threshold 이상 불리언 마스크
- 추론 엔진: OpenCV DNN (cv2.dnn.readNetFromONNX) — 추가 패키지 없이 CPU에서 동작한다.
- 이 모듈은 Firebase·Streamlit을 모르는 순수 함수 계층이다.
"""
from pathlib import Path
import threading
import time

import cv2
import numpy as np

from core import features

MODEL_ID = "islemhu/unet-resnet50-isic2017"
MODEL_ARCH = "U-Net (ResNet50 encoder)"
MODEL_DATASET = "ISIC 2017 Part 1"
MODEL_LICENSE = "MIT"
MODEL_VERSION = "1.0"
MODEL_FILENAME = "unet_resnet50_isic2017.onnx"
MODEL_URL = "https://huggingface.co/islemhu/unet-resnet50-isic2017/resolve/main/model.onnx"

INPUT_SIZE = 256
DEFAULT_THRESHOLD = 0.5
MIN_THRESHOLD = 0.1
MAX_THRESHOLD = 0.9

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

_net_lock = threading.Lock()
_net_cache: dict = {}


def preprocess(rgb: np.ndarray) -> np.ndarray:
    """RGB uint8 영상을 ONNX 입력 텐서 (1, 3, 256, 256) float32로 변환한다."""
    if not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.size == 0:
        raise ValueError("비어 있지 않은 RGB 영상이 필요합니다.")
    if rgb.dtype != np.uint8:
        raise ValueError("RGB 영상의 자료형은 uint8이어야 합니다.")
    resized = cv2.resize(rgb, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
    normalized = (resized - IMAGENET_MEAN) / IMAGENET_STD
    return np.transpose(normalized, (2, 0, 1))[None, ...].astype(np.float32)


def _load_net(model_path: Path):
    """ONNX 모델을 읽어 캐시한다 (파일이 바뀌면 다시 읽음)."""
    stat = model_path.stat()
    key = (str(model_path), stat.st_mtime_ns, stat.st_size)
    if _net_cache.get("key") != key:
        net = cv2.dnn.readNetFromONNX(str(model_path))
        _net_cache.clear()
        _net_cache.update(key=key, net=net)
    return _net_cache["net"]


def predict_proba(rgb: np.ndarray, model_path: Path) -> tuple[np.ndarray, float]:
    """사전학습 ONNX 모델로 픽셀별 병변 확률 맵 (H, W) float32와 추론 시간(ms)을 반환한다."""
    h, w = rgb.shape[:2]
    blob = preprocess(rgb)
    with _net_lock:
        net = _load_net(Path(model_path))
        t0 = time.perf_counter()
        net.setInput(blob)
        logits = net.forward()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    logits_2d = np.squeeze(logits).astype(np.float32)
    probs_small = 1.0 / (1.0 + np.exp(-np.clip(logits_2d, -30.0, 30.0)))
    probs = cv2.resize(probs_small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    return probs, round(elapsed_ms, 1)


def postprocess(probs: np.ndarray, threshold: float = DEFAULT_THRESHOLD) -> tuple[np.ndarray, dict]:
    """확률 맵에 임계값을 적용해 불리언 마스크와 분할 요약 지표를 반환한다."""
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool) or not MIN_THRESHOLD <= float(threshold) <= MAX_THRESHOLD:
        raise ValueError(f"임계값은 {MIN_THRESHOLD} 이상 {MAX_THRESHOLD} 이하여야 합니다.")
    if probs.ndim != 2 or probs.size == 0:
        raise ValueError("확률 맵은 비어 있지 않은 2차원 배열이어야 합니다.")

    mask = probs >= float(threshold)
    height, width = mask.shape
    area = float(mask.mean())
    max_prob = float(probs.max())
    mean_conf = float(probs[mask].mean()) if mask.any() else 0.0

    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    edge_ratio = 0.0
    if contours:
        pts = np.concatenate(contours, axis=0)[:, 0, :]
        x, y = pts[:, 0], pts[:, 1]
        edge_ratio = float(((x == 0) | (x == width - 1) | (y == 0) | (y == height - 1)).mean())

    reason = ""
    if area < 0.005:
        reason = "AI 모델이 뚜렷한 병변 영역을 찾지 못했습니다 (면적 0.5% 미만)."
    elif area > 0.85:
        reason = "AI 분할 마스크가 화면 대부분을 차지합니다 (면적 85% 초과)."
    elif edge_ratio >= 0.50:
        reason = "AI 분할 윤곽의 절반 이상이 영상 가장자리에 닿았습니다."

    return mask, {
        "threshold": round(float(threshold), 2),
        "area_ratio": round(area, 4),
        "edge_ratio": round(edge_ratio, 4),
        "mean_confidence": round(mean_conf, 4),
        "max_prob": round(max_prob, 4),
        "failed": bool(reason),
        "reason": reason,
    }


def render_overlay(rgb: np.ndarray, mask: np.ndarray,
                   fill_rgb: tuple[int, int, int] = (46, 204, 113),
                   contour_rgb: tuple[int, int, int] = (46, 230, 130),
                   alpha: float = 0.25) -> np.ndarray:
    """원본을 변경하지 않고 마스크 반투명 음영과 윤곽선을 그린 RGB 복사본을 반환한다."""
    out = rgb.copy()
    if mask is not None and mask.any():
        blended = out.astype(np.float32)
        blended[mask] = blended[mask] * (1.0 - alpha) + np.array(fill_rgb, dtype=np.float32) * alpha
        out = np.clip(blended, 0, 255).astype(np.uint8)
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(out, contours, -1, contour_rgb, 2)
    return out


def compare_masks(mask_a: np.ndarray, mask_b: np.ndarray) -> dict:
    """두 불리언 마스크 사이의 Dice·IoU 일치도를 계산한다."""
    inter = int(np.logical_and(mask_a, mask_b).sum())
    union = int(np.logical_or(mask_a, mask_b).sum())
    total = int(mask_a.sum()) + int(mask_b.sum())
    return {
        "dice": round(2.0 * inter / total, 4) if total else 0.0,
        "iou": round(inter / union, 4) if union else 0.0,
    }


def render_heatmap(rgb: np.ndarray, probs: np.ndarray, alpha: float = 0.62) -> np.ndarray:
    """픽셀별 병변 확률 맵(0~1)을 TURBO 컬러맵으로 합성한 RGB 복사본을 반환한다."""
    prob_u8 = np.clip(probs * 255.0, 0, 255).astype(np.uint8)
    heat_bgr = cv2.applyColorMap(prob_u8, cv2.COLORMAP_TURBO)
    heat_rgb = cv2.cvtColor(heat_bgr, cv2.COLOR_BGR2RGB).astype(np.float32)
    # 배경(저확률)은 원본을 살리고 병변 확신 구간일수록 히트맵을 진하게 합성한다.
    weight = np.clip((probs - 0.05) / 0.65, 0.0, 1.0)[..., None] * float(alpha)
    blended = rgb.astype(np.float32) * (1.0 - weight) + heat_rgb * weight
    return np.clip(blended, 0, 255).astype(np.uint8)


def render_diff_map(rgb: np.ndarray, ai_mask: np.ndarray, a3_mask: np.ndarray,
                    alpha: float = 0.48) -> tuple[np.ndarray, dict]:
    """AI 분할과 전통 A3(Otsu) 마스크의 일치/차이 영역을 색상으로 구분해 반환한다.

    - 초록: AI·A3 일치 영역
    - 파랑: AI만 추가 포착한 영역
    - 빨강: 전통 A3만 포착한 영역
    """
    both = np.logical_and(ai_mask, a3_mask)
    ai_only = np.logical_and(ai_mask, ~a3_mask)
    a3_only = np.logical_and(~ai_mask, a3_mask)

    blended = rgb.astype(np.float32)
    for region, color in (
        (both, np.array((46, 204, 113), dtype=np.float32)),
        (ai_only, np.array((56, 189, 248), dtype=np.float32)),
        (a3_only, np.array((244, 63, 94), dtype=np.float32)),
    ):
        if region.any():
            blended[region] = blended[region] * (1.0 - alpha) + color * alpha
    out = np.clip(blended, 0, 255).astype(np.uint8)
    if ai_mask.any():
        contours, _ = cv2.findContours(ai_mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(out, contours, -1, (220, 255, 240), 1)
    return out, {
        "both_ratio": round(float(both.mean()), 4),
        "ai_only_ratio": round(float(ai_only.mean()), 4),
        "a3_only_ratio": round(float(a3_only.mean()), 4),
    }


def extract_abcd(rgb: np.ndarray, mask: np.ndarray) -> dict | None:
    """AI 분할 마스크로부터 교육용 ABCD 형태·색 지표(core.features 재사용)를 계산한다."""
    if mask is None or int(mask.sum()) < features.MIN_MASK_PIXELS:
        return None
    try:
        vec = features.extract(rgb, mask)
    except ValueError:
        return None
    idx = {name: i for i, name in enumerate(features.NAMES)}
    asym = 0.5 * (float(vec[idx["asymmetry_major"]]) + float(vec[idx["asymmetry_minor"]]))
    return {
        "asymmetry": round(asym, 3),
        "border_irregularity": round(float(vec[idx["border_irregularity"]]), 3),
        "color_variety": round(float(vec[idx["color_variety"]]), 3),
        "area_ratio": round(float(vec[idx["area_ratio"]]), 4),
    }
