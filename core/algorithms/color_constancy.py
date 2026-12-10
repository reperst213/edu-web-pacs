"""A1 색 항상성 보정: Shades of Gray (Minkowski p-norm). 담당: 팀원 3 · 기한 12/3.

파라미터: p 1~8 (기본 6, p=1이면 Gray-world), gamma 1.0~2.2.
"""
import numpy as np


def apply(rgb, p: int = 6, gamma: float = 1.0):
    """RGB 사진의 채널별 색 치우침을 보정한다."""
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.size == 0:
        raise ValueError("비어 있지 않은 RGB 영상이 필요합니다.")
    if rgb.dtype != np.uint8:
        raise ValueError("RGB 영상의 자료형은 uint8이어야 합니다.")
    if not 1 <= p <= 8:
        raise ValueError("p는 1 이상 8 이하여야 합니다.")
    if not 1.0 <= gamma <= 2.2:
        raise ValueError("gamma는 1.0 이상 2.2 이하여야 합니다.")

    # 픽셀을 0~1 범위로 바꿔 계산한다.
    pixels = rgb.astype(np.float64) / 255.0
    linear = pixels ** gamma

    # 높이와 너비 방향으로 평균을 내어 R, G, B의 조명을 각각 추정한다.
    illuminant = np.mean(linear ** p, axis=(0, 1)) ** (1.0 / p)

    # 값이 전부 0인 채널은 그대로 두어 0으로 나누는 일을 막는다.
    gains = np.ones(3)
    present = illuminant > 0
    if np.any(present):
        reference = illuminant[present].mean()
        gains[present] = reference / illuminant[present]

    corrected = np.clip(linear * gains, 0.0, 1.0) ** (1.0 / gamma)
    return np.rint(corrected * 255.0).astype(np.uint8)
