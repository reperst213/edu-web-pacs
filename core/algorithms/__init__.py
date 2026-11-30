"""영상처리 알고리즘 (계획서 7장). 담당: 팀원 3.

A1 color_constancy (Shades of Gray) · A2 hair_removal (Black-hat + inpaint)
· A3 segmentation (Otsu). 모든 함수는 입력 배열을 바꾸지 않고 복사본을 처리한다.
계산 방식을 바꾸면 ALGO_VERSION을 올린다.
"""
import cv2

from .color_constancy import apply as apply_color_constancy
ALGO_VERSION = "0.1"

DEFAULT_PARAMS: dict = {
    "color_constancy": {"p": 6, "gamma": 1.0},
    "hair_removal": {"kernel": 17, "threshold": 10, "inpaint_radius": 5},
    "segmentation": {"blur": 5, "channel": "blue", "morph": 7},
}


def run_pipeline(rgb, params: dict | None = None):
    """A1 색 보정과 임시 Otsu 분할을 실행한다."""
    color_params = DEFAULT_PARAMS["color_constancy"].copy()
    if params is not None:
        color_params.update(params.get("color_constancy", {}))

    corrected = apply_color_constancy(rgb, **color_params)

    # RGB 배열에서 파랑 채널을 꺼낸다.
    blue = corrected[:, :, 2].copy()
    threshold, binary = cv2.threshold(
        blue, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU
    )
    mask = binary != 0

    # 첫 버전에서는 면적 기준으로 분할 실패를 표시한다.
    area_ratio = float(mask.mean())
    failed = area_ratio < 0.01 or area_ratio > 0.80
    info = {
        "threshold": float(threshold),
        "area_ratio": area_ratio,
        "failed": failed,
        "reason": "병변 후보 면적이 허용 범위를 벗어났습니다." if failed else "",
    }
    return corrected, mask, info
