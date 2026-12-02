"""scripts/pick_experiment_photos.py 테스트. 사진은 numpy로 그린 가짜 피부·병변."""
import numpy as np
import pytest

from scripts import pick_experiment_photos as pick


def skin(h=200, w=200, color=(200, 150, 130)):
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = color
    return img


def with_lesion(img, darkness=60):
    out = img.copy()
    h, w = out.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    out[(yy - h // 2) ** 2 + (xx - w // 2) ** 2 < (min(h, w) // 5) ** 2] = darkness
    return out


def with_hair(img, lines=12):
    out = img.copy()
    for i in range(lines):
        out[:, 10 + i * 15: 12 + i * 15] = 30  # 2px 굵기 어두운 세로줄
    return out


def with_vignette(img):
    out = img.astype(float)
    h, w = out.shape[:2]
    yy, xx = np.mgrid[:h, :w]
    dist = np.sqrt((yy - h / 2) ** 2 + (xx - w / 2) ** 2) / np.sqrt((h / 2) ** 2 + (w / 2) ** 2)
    return (out * (1 - 0.8 * dist[..., None] ** 2)).clip(0, 255).astype(np.uint8)


# ---------- 재기 ----------

def test_otsu_splits_two_groups():
    gray = np.array([50] * 100 + [200] * 100, float)
    assert 50 <= pick.otsu_threshold(gray) < 200


def test_hair_ratio_higher_with_hair():
    base = with_lesion(skin())
    assert pick.measure(with_hair(base))["hair_ratio"] > pick.measure(base)["hair_ratio"] + 0.05


def test_contrast_higher_for_darker_lesion():
    assert pick.measure(with_lesion(skin(), 30))["contrast"] > pick.measure(with_lesion(skin(), 150))["contrast"]


def test_corner_dark_higher_with_vignette():
    base = with_lesion(skin())
    assert pick.measure(with_vignette(base))["corner_dark"] > pick.measure(base)["corner_dark"] + 0.2


def test_one_dark_corner_is_not_vignette():
    """콧구멍·귀 뒤처럼 한쪽 모서리만 어두우면 비네팅 점수가 낮다."""
    one_corner = with_lesion(skin())
    one_corner[:60, :60] = 10
    assert pick.measure(one_corner)["corner_dark"] < 0.1
    assert pick.measure(with_vignette(with_lesion(skin())))["corner_dark"] > 0.3


def test_warmth_and_brightness():
    red = pick.measure(skin(color=(220, 140, 100)))
    blue = pick.measure(skin(color=(150, 150, 190)))
    assert red["warmth"] > 0 > blue["warmth"]
    assert pick.measure(skin(color=(230, 200, 190)))["brightness"] > pick.measure(skin(color=(90, 70, 60)))["brightness"]


def test_thumbnail_long_side():
    assert max(pick.thumbnail(skin(1000, 1500)).shape[:2]) == 512


# ---------- 고르기 ----------

def fake_rows(n=300, seed=0):
    rng = np.random.default_rng(seed)
    return [{"image_name": f"ISIC_{i:07d}", "patient_id": f"IP_{i // 2}", "diagnosis": "nevus",
             "lesion_ratio": float(rng.uniform(0.05, 0.5)), "skin_ratio": float(rng.uniform(0.3, 0.95)),
             "brightness": float(rng.uniform(60, 220)), "warmth": float(rng.uniform(-10, 80)),
             "hair_ratio": float(rng.uniform(0, 0.2)), "contrast": float(rng.uniform(5, 120)),
             "corner_dark": float(rng.uniform(0, 0.6))} for i in range(n)]


def test_select_counts_and_no_duplicates():
    picked = pick.select(fake_rows())
    assert len(picked) == sum(pick.PLAN.values()) == 60
    names = [r["image_name"] for r in picked]
    assert len(names) == len(set(names))
    for group, n in pick.PLAN.items():
        assert sum(r["group"] == group for r in picked) == n


def test_one_photo_per_patient_in_each_group():
    picked = pick.select(fake_rows())
    for group in pick.PLAN:
        patients = [r["patient_id"] for r in picked if r["group"] == group]
        assert len(patients) == len(set(patients))


def test_groups_match_their_condition():
    rows = fake_rows()
    picked = pick.select(rows)
    by = lambda g, m: [r[m] for r in picked if r["group"] == g]  # noqa: E731
    assert min(by("hair_many", "hair_ratio")) > max(by("hair_none", "hair_ratio"))
    assert min(by("contrast_high", "contrast")) > max(by("contrast_low", "contrast"))
    assert min(by("vignette", "corner_dark")) > 0.4
    assert min(by("color", "skin_ratio")) >= 0.6


def test_color_spreads_brightness():
    picked = [r for r in pick.select(fake_rows()) if r["group"] == "color"]
    values = sorted(r["brightness"] for r in picked)
    assert values[-1] - values[0] > 100  # 어두운 것부터 밝은 것까지


def test_same_input_same_result():
    assert pick.select(fake_rows()) == pick.select(list(reversed(fake_rows())))


def test_excluded_photo_is_never_picked(monkeypatch):
    rows = fake_rows()
    first = pick.select(rows)[0]["image_name"]
    monkeypatch.setattr(pick, "EXCLUDE", {first: "시험"})
    again = pick.select(rows)
    assert first not in [r["image_name"] for r in again]
    assert len(again) == 60  # 빈자리는 다음 후보가 채움


def test_candidates_exclude_demo():
    rows = pick.load_candidates()
    assert rows and all(int(r["demo_case_no"] or 0) == 0 for r in rows)
