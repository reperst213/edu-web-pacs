"""A3 병변 분할: Otsu, 형태학 정리, 중앙 연결 성분."""

import cv2
import numpy as np


def apply(rgb, blur: int = 5, channel: str = "blue", morph: int = 7):
    """불리언 마스크와 분할 판정 정보를 반환한다."""
    if type(blur) is not int or blur not in range(3, 12, 2):
        raise ValueError("블러 커널은 3~11의 홀수여야 합니다.")
    if type(morph) is not int or not 3 <= morph <= 15:
        raise ValueError("형태학 커널은 3~15의 정수여야 합니다.")
    if channel not in ("blue", "L*"):
        raise ValueError("분할 채널은 blue 또는 L*이어야 합니다.")

    plane = rgb[:, :, 2] if channel == "blue" else cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)[:, :, 0]
    smoothed = cv2.GaussianBlur(plane, (blur, blur), 0)
    threshold, binary = cv2.threshold(smoothed, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    element = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (morph, morph))
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, element)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, element)
    count, labels, stats, centers = cv2.connectedComponentsWithStats(binary)
    height, width = plane.shape
    mask = np.zeros_like(plane, dtype=bool)
    if count > 1:
        center = labels[height // 2, width // 2]
        if center == 0:
            center = min(
                range(1, count),
                key=lambda i: (
                    (centers[i, 0] - (width - 1) / 2) ** 2
                    + (centers[i, 1] - (height - 1) / 2) ** 2,
                    -stats[i, cv2.CC_STAT_AREA],
                ),
            )
        mask = labels == center

    area = float(mask.mean())
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    edge_ratio = 0.0
    if contours:
        x, y = contours[0][:, 0].T
        edge_ratio = float(((x == 0) | (x == width - 1) | (y == 0) | (y == height - 1)).mean())

    reason = ""
    if not 0.01 <= area <= 0.80:
        reason = "병변 후보 면적이 허용 범위를 벗어났습니다."
    elif edge_ratio >= 0.50:
        reason = "병변 후보 윤곽의 절반 이상이 영상 가장자리에 닿았습니다."
    return mask, {
        "threshold": float(threshold), "area_ratio": area,
        "edge_ratio": edge_ratio, "failed": bool(reason), "reason": reason,
    }
