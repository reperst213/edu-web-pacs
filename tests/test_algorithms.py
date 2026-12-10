import cv2
import numpy as np
import pytest

from core.algorithms import color_constancy, hair_removal, run_pipeline, segmentation


def test_color_and_hair_keep_input_unchanged():
    rgb = np.full((64, 64, 3), [90, 120, 150], dtype=np.uint8)
    rgb[8:56, 31:33] = 0
    original = rgb.copy()

    corrected = color_constancy.apply(rgb)
    assert np.ptp(corrected[0, 0]) < np.ptp(rgb[0, 0])
    restored, hair = hair_removal.apply(corrected)
    assert hair[32, 31] and not hair[32, 4]
    assert restored[32, 31].mean() > corrected[32, 31].mean()
    assert np.array_equal(rgb, original)


def test_pipeline_finds_centered_lesion_without_changing_input():
    rgb = np.full((128, 128, 3), 180, dtype=np.uint8)
    cv2.circle(rgb, (64, 64), 23, (55, 55, 55), thickness=-1)
    original = rgb.copy()
    result, mask, info = run_pipeline(rgb)
    assert (result.shape, result.dtype) == (rgb.shape, rgb.dtype)
    assert mask.shape == rgb.shape[:2] and mask.dtype == bool
    expected = original[:, :, 0] < 100
    dice = 2 * np.count_nonzero(mask & expected) / (mask.sum() + expected.sum())
    assert dice >= 0.95
    assert {"failed", "reason", "area_ratio", "threshold", "edge_ratio"} <= info.keys()
    assert not info["failed"]
    assert np.array_equal(rgb, original)


def test_segmentation_marks_uniform_image_failed():
    _, info = segmentation.apply(np.zeros((64, 64, 3), dtype=np.uint8), channel="L*")
    assert info["failed"] and info["reason"]


@pytest.mark.parametrize("params", [{"p": 0}, {"p": 9}, {"gamma": 0.9}, {"gamma": 2.3}])
def test_color_constancy_rejects_out_of_range_parameters(params):
    with pytest.raises(ValueError):
        color_constancy.apply(np.zeros((16, 16, 3), dtype=np.uint8), **params)


def test_color_constancy_rejects_non_uint8():
    with pytest.raises(ValueError, match="uint8"):
        color_constancy.apply(np.zeros((16, 16, 3), dtype=np.float32))


def test_color_constancy_keeps_black_image_black():
    rgb = np.zeros((16, 16, 3), dtype=np.uint8)
    with np.errstate(divide="raise", invalid="raise"):
        assert np.array_equal(color_constancy.apply(rgb), rgb)
