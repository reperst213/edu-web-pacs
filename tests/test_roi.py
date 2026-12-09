import numpy as np
import pytest

from core.roi import roi_stats
from services.errors import ValidationError
from services.types import Roi


def test_roi_stats_uses_only_selected_rectangle():
    rgb = np.zeros((16, 16, 3), dtype=np.uint8)
    rgb[4:12, 3:7] = [40, 90, 150]
    rgb[4:12, 7:11] = [80, 90, 150]

    stats = roi_stats(rgb, Roi(x=3, y=4, w=8, h=8))

    assert stats["roi"] == {"x": 3, "y": 4, "w": 8, "h": 8}
    assert stats["rgb"]["R"]["mean"] == pytest.approx(60.0)
    assert stats["rgb"]["R"]["var"] == pytest.approx(400.0)
    assert stats["rgb"]["R"]["std"] == pytest.approx(20.0)
    assert sum(stats["rgb"]["R"]["hist"]["counts"]) == 64
    assert sum(stats["lab"]["L"]["hist"]["counts"]) == 64


@pytest.mark.parametrize(
    ("roi", "message"),
    [
        (Roi(x=0, y=0, w=7, h=8), "8px 이상"),
        (Roi(x=0, y=0, w=8, h=7), "8px 이상"),
        (Roi(x=-1, y=0, w=8, h=8), "영상 범위"),
        (Roi(x=10, y=0, w=8, h=8), "영상 범위"),
    ],
)
def test_roi_stats_rejects_invalid_rectangle(roi, message):
    rgb = np.zeros((16, 16, 3), dtype=np.uint8)

    with pytest.raises(ValidationError, match=message):
        roi_stats(rgb, roi)


def test_roi_stats_uses_mask_pixels():
    rgb = np.zeros((16, 16, 3), dtype=np.uint8)
    rgb[2:6, 3:7] = [60, 90, 150]
    mask = np.zeros((16, 16), dtype=bool)
    mask[2:6, 3:7] = True

    stats = roi_stats(rgb, mask=mask)

    assert stats["mask_area_ratio"] == pytest.approx(16 / 256)
    assert stats["rgb"]["R"]["mean"] == pytest.approx(60.0)
    assert sum(stats["rgb"]["R"]["hist"]["counts"]) == 16


@pytest.mark.parametrize("roi", [Roi(1.5, 0, 8, 8), Roi(0, 0, 8.5, 8)])
def test_roi_rejects_fractional_coordinates_and_sizes(roi):
    rgb = np.zeros((16, 16, 3), dtype=np.uint8)
    with pytest.raises(ValidationError):
        roi_stats(rgb, roi)
