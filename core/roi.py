"""ROI 좌표 검사와 RGB·Lab 채널 통계 계산."""

import cv2
import numpy as np

from services.errors import ValidationError

MIN_ROI_SIZE = 8
HISTOGRAM_BINS = 32


def roi_stats(rgb, roi=None, mask=None) -> dict:
    """선택된 픽셀의 RGB·Lab 통계와 영상 전체 대비 마스크 면적을 반환한다."""
    if (
        not isinstance(rgb, np.ndarray)
        or rgb.ndim != 3
        or rgb.shape[2] != 3
        or rgb.size == 0
        or rgb.dtype != np.uint8
    ):
        raise ValidationError("비어 있지 않은 uint8 RGB 영상이 필요합니다.")

    height, width = rgb.shape[:2]
    x, y, w, h = 0, 0, width, height

    if roi is not None:
        x, y, w, h = roi.x, roi.y, roi.w, roi.h
        if any(type(value) is not int for value in (x, y, w, h)):
            raise ValidationError("ROI 좌표와 크기는 정수여야 합니다.")
        if w < MIN_ROI_SIZE or h < MIN_ROI_SIZE:
            raise ValidationError("ROI의 너비와 높이는 각각 8px 이상이어야 합니다.")
        if x < 0 or y < 0 or x + w > width or y + h > height:
            raise ValidationError("ROI가 영상 범위를 벗어났습니다.")

    region = rgb[y : y + h, x : x + w]
    mask_area_ratio = None

    if mask is None:
        selected = region.reshape(-1, 3)
    else:
        if (
            not isinstance(mask, np.ndarray)
            or mask.shape != (height, width)
            or mask.dtype != np.bool_
        ):
            raise ValidationError("마스크는 영상과 같은 높이·너비의 bool 배열이어야 합니다.")
        mask_area_ratio = float(mask.mean())
        selected = region[mask[y : y + h, x : x + w]]

    if selected.size == 0:
        raise ValidationError("선택 영역에 통계를 계산할 픽셀이 없습니다.")

    lab = cv2.cvtColor(
        selected.reshape(-1, 1, 3).astype(np.float32) / 255.0,
        cv2.COLOR_RGB2LAB,
    ).reshape(-1, 3)

    result = {
        "roi": {"x": x, "y": y, "w": w, "h": h},
        "mask_area_ratio": mask_area_ratio,
    }
    for space, pixels, channels, ranges in (
        ("rgb", selected, ("R", "G", "B"), ((0, 256),) * 3),
        ("lab", lab, ("L", "a", "b"), ((0, 100), (-128, 128), (-128, 128))),
    ):
        result[space] = {}
        for index, (channel, value_range) in enumerate(zip(channels, ranges)):
            values = pixels[:, index]
            counts, edges = np.histogram(
                values, bins=HISTOGRAM_BINS, range=value_range
            )
            result[space][channel] = {
                "mean": float(values.mean()),
                "var": float(values.var()),
                "std": float(values.std()),
                "hist": {"counts": counts.tolist(), "edges": edges.tolist()},
            }

    return result
