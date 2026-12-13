"""특화 기능 특징 벡터 (계획서 8.2). 담당: 팀원 4.

75차원 = Lab 평균·표준편차 6 + 색 다양도 1 + a*b* 히스토그램 8×8 64
       + 면적 비율 1 + 비대칭도 2 + 경계 불규칙도 1

입력은 A1 → A2 → A3 최종 파이프라인(core.algorithms.run_pipeline, ALGO_VERSION 0.2)의
(털을 지운 RGB, bool 마스크)를 그대로 쓴다. 검색 대상과 질의 모두 처리용 사본(긴 변 1,024px)에서
파이프라인을 돌려야 형태학 커널 크기(px)가 같은 의미를 가진다.

검색 거리(services.search)는 세 묶음으로 나눠 가중치를 준다.
  GROUPS["color"]  0:7    Lab 평균·표준편차 + 색 다양도
  GROUPS["hist"]   7:71   a*b* 히스토그램 (합 1)
  GROUPS["shape"]  71:75  면적 비율 + 비대칭도 2 + 경계 불규칙도
"""
import cv2
import numpy as np

FEATURE_VERSION = "0.1"
FEATURE_DIM = 75

AB_BINS = 8
AB_RANGE = (-32.0, 64.0)  # 피부경 사진의 a*·b*는 대부분 이 안에 있다. 밖은 가장자리 칸으로 넣는다.
MIN_MASK_PIXELS = 16

GROUPS: dict[str, slice] = {
    "color": slice(0, 7),
    "hist": slice(7, 71),
    "shape": slice(71, 75),
}
GROUP_LABELS = {"color": "색 통계", "hist": "색 분포", "shape": "모양"}
NAMES: tuple[str, ...] = (
    ("L_mean", "a_mean", "b_mean", "L_std", "a_std", "b_std", "color_variety")
    + tuple(f"ab_{i}_{j}" for i in range(AB_BINS) for j in range(AB_BINS))
    + ("area_ratio", "asymmetry_major", "asymmetry_minor", "border_irregularity")
)


def _check(rgb, mask) -> None:
    if (not isinstance(rgb, np.ndarray) or rgb.ndim != 3 or rgb.shape[2] != 3
            or rgb.size == 0 or rgb.dtype != np.uint8):
        raise ValueError("특징 추출에는 uint8 RGB 영상이 필요합니다.")
    if not isinstance(mask, np.ndarray) or mask.dtype != np.bool_ or mask.shape != rgb.shape[:2]:
        raise ValueError("마스크는 영상과 같은 높이·너비의 bool 배열이어야 합니다.")
    if int(mask.sum()) < MIN_MASK_PIXELS:
        raise ValueError("병변 마스크가 너무 작아 특징을 계산할 수 없습니다.")


def _ab_histogram(ab: np.ndarray) -> np.ndarray:
    low, high = AB_RANGE
    clipped = np.clip(ab, low, np.nextafter(high, low))
    hist, _, _ = np.histogram2d(clipped[:, 0], clipped[:, 1], bins=AB_BINS,
                                range=(AB_RANGE, AB_RANGE))
    return (hist / hist.sum()).ravel()


def _entropy(prob: np.ndarray) -> float:
    """0(한 가지 색) ~ 1(64칸에 고르게)."""
    p = prob[prob > 0]
    return float(-(p * np.log(p)).sum() / np.log(prob.size))


def _asymmetry(mask: np.ndarray) -> tuple[float, float]:
    """주축·부축으로 뒤집었을 때 겹치지 않는 넓이 / (2 × 병변 넓이). 0 = 대칭."""
    ys, xs = np.nonzero(mask)
    cx, cy = xs.mean(), ys.mean()
    m = cv2.moments(mask.astype(np.uint8), binaryImage=True)
    angle = 0.5 * np.degrees(np.arctan2(2 * m["mu11"], m["mu20"] - m["mu02"]))
    # 병변 중심을 새 캔버스 가운데로 옮기고 주축을 가로로 돌린다
    radius = int(np.ceil(np.sqrt(((xs - cx) ** 2 + (ys - cy) ** 2).max()))) + 2
    size = 2 * radius + 1
    rot = cv2.getRotationMatrix2D((float(cx), float(cy)), float(angle), 1.0)
    rot[0, 2] += radius - cx
    rot[1, 2] += radius - cy
    aligned = cv2.warpAffine(mask.astype(np.uint8), rot, (size, size),
                             flags=cv2.INTER_NEAREST, borderValue=0) > 0
    area = aligned.sum()
    if area == 0:
        return 0.0, 0.0
    major = np.logical_xor(aligned, aligned[::-1, :]).sum() / (2 * area)  # 주축(가로) 기준 위아래
    minor = np.logical_xor(aligned, aligned[:, ::-1]).sum() / (2 * area)  # 부축 기준 좌우
    return float(major), float(minor)


def _border_irregularity(mask: np.ndarray) -> float:
    """1 − 4πA/P². 원이면 0, 들쭉날쭉할수록 1에 가깝다."""
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    contour = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(contour)
    perimeter = cv2.arcLength(contour, True)
    if area <= 0 or perimeter <= 0:
        return 1.0
    return float(np.clip(1.0 - 4 * np.pi * area / perimeter ** 2, 0.0, 1.0))


def extract(rgb, mask):
    """반환: float32 배열 (75,). 마스크가 비었거나 너무 작으면 ValueError."""
    _check(rgb, mask)
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    pixels = lab[mask]
    hist = _ab_histogram(pixels[:, 1:])
    vector = np.concatenate([
        pixels.mean(axis=0), pixels.std(axis=0), [_entropy(hist)], hist,
        [float(mask.mean())], _asymmetry(mask), [_border_irregularity(mask)],
    ]).astype(np.float32)
    assert vector.shape == (FEATURE_DIM,)
    return vector


def summary(vector) -> dict:
    """근거 카드에 보일 몇 가지 값 (DB에 저장하는 작은 dict)."""
    v = [float(x) for x in np.asarray(vector, dtype=float)]  # Firestore는 NumPy 숫자를 받지 않는다
    return {
        "L_mean": round(v[0], 2), "a_mean": round(v[1], 2), "b_mean": round(v[2], 2),
        "color_variety": round(v[6], 3), "area_ratio": round(v[71], 4),
        "asymmetry": round((v[72] + v[73]) / 2, 3), "border_irregularity": round(v[74], 3),
    }
