"""A1 색 보정 → A2 털 제거 → A3 병변 분할."""

from . import color_constancy, hair_removal, segmentation

ALGO_VERSION = "0.2"

DEFAULT_PARAMS: dict = {
    "color_constancy": {"p": 6, "gamma": 1.0},
    "hair_removal": {"kernel": 17, "threshold": 10, "inpaint_radius": 5},
    "segmentation": {"blur": 5, "channel": "blue", "morph": 7},
}


def run_pipeline(rgb, params: dict | None = None):
    """처리 RGB, 병변 마스크와 분할 판정 정보를 반환한다."""
    params = params or {}
    color = DEFAULT_PARAMS["color_constancy"] | params.get("color_constancy", {})
    hair = DEFAULT_PARAMS["hair_removal"] | params.get("hair_removal", {})
    segment = DEFAULT_PARAMS["segmentation"] | params.get("segmentation", {})
    corrected = color_constancy.apply(rgb, **color)
    result, hair_mask = hair_removal.apply(corrected, **hair)
    mask, info = segmentation.apply(result, **segment)
    info["hair_area_ratio"] = float(hair_mask.mean())
    return result, mask, info
