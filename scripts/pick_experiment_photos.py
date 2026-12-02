"""알고리즘 실험용 조건별 사진 고르기 (팀원 3 실험 요청). 담당: 팀원 2.

    uv run python scripts/pick_experiment_photos.py --images-dir ~/dermapacs-data/subset_v1 \\
        --out ~/dermapacs-data/experiment_v1 [--limit 40]
    open ~/dermapacs-data/experiment_v1/check_*.jpg     # 묶음별 확인용 그림 (새로 들어온 사진은 빨간 NEW)

data_manifest/subset.csv에서 시연용(demo_case_no > 0)을 뺀 사진을 하나씩 열어 작게(긴 변 512px) 줄인 뒤
숫자 몇 개를 재고, 조건마다 골라 out/<조건>/에 원본 DICOM과 1,024px PNG를 복사한다.
고른 목록과 숫자는 data_manifest/experiment_photos.csv에 남긴다 (사진 자체는 저장소에 올리지 않음).

조건 (기본 60장, 아래 PLAN에서 바꿀 수 있음):
  color    20  색 보정: 배경 피부가 넓게 보이는 사진 중 밝기 5단계 × 붉은 정도 4단계로 고르게
  hair     20  털 제거: 털이 많은 10 + 거의 없는 10
  segment  20  분할: 대비 높음 7 + 대비 낮음 7 + 가장자리 어두움(비네팅) 6

재는 값 (사진마다, 512px 기준):
  lesion_ratio  병변 비율. 회색조를 Otsu 문턱값으로 나눠 어두운 쪽을 병변으로 본다 (대략값).
  skin_ratio    병변이 아니고 너무 어둡지도 않은(회색 40 초과) 피부 비율
  brightness    전체 밝기 평균 (0-255)
  warmth        피부의 R-B 평균 (클수록 붉음/노랑, 작을수록 푸르스름)
  hair_ratio    블랙햇(닫힘 - 원본, 9px)으로 찾은 가늘고 어두운 선 픽셀 비율
  contrast      피부 밝기 평균 - 병변 밝기 평균
  corner_dark   1 - (가장 밝은 모서리 밝기 / 가운데 밝기). 네 모서리가 모두 어두워야 커진다 (렌즈 그늘).

정한 것 (팀원 2):
- 같은 사진은 한 조건에만, 한 조건 안에서는 환자(patient_id)당 한 장만 고른다 (비슷한 사진 몰림 방지).
- 숫자는 대략값이다. 고른 뒤 사람이 한 번 훑어보고, 이상한 사진은 EXCLUDE에 이유와 함께 넣어 다시 고른다.
- 1,000장 넘게 DICOM을 여는 데 몇 분 걸려서, 재는 값은 out/metrics_all.csv에 저장해 두고 다음 실행 때 다시 쓴다
  (--remeasure로 다시 잼).
"""
import argparse
import csv
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import image_io  # noqa: E402

SUBSET_CSV = ROOT / "data_manifest" / "subset.csv"
MANIFEST_OUT = ROOT / "data_manifest" / "experiment_photos.csv"
METRICS = ("lesion_ratio", "skin_ratio", "brightness", "warmth", "hair_ratio", "contrast", "corner_dark")
THUMB = 512
HAIR_KERNEL = 9        # 512px에서 털 굵기보다 큰 크기
HAIR_THRESHOLD = 20    # 블랙햇 값이 이보다 크면 털 후보
DARK = 40              # 이보다 어두운 픽셀은 피부로 치지 않음 (비네팅·검은 테두리)

# 사람이 훑어보고 뺀 사진 (이름: 이유). 다시 실행하면 그 자리를 다음 후보가 채운다.
EXCLUDE: dict[str, str] = {
    "ISIC_3097899": "대비 낮음 후보였지만 병변이 거의 보이지 않음 (자·털만 보임)",
    "ISIC_9174306": "대비 높음 후보였지만 털이 아주 많고 둥근 검은 테두리가 있어 조건이 섞임",
    "ISIC_9223743": "털 많음 후보였지만 털에 가려 병변이 거의 보이지 않음",
    "ISIC_6051431": "털 많음 후보였지만 털에 가려 병변이 거의 보이지 않음",
    "ISIC_7346228": "비네팅 후보였지만 검은 물체가 모서리를 가리고 병변이 흐림",
    "ISIC_6644659": "대비 낮음 후보였지만 병변은 진하고 보라색 펜 줄이 가로질러 조건이 섞임",
    "ISIC_4733537": "비네팅 후보였지만 어두운 부분이 렌즈 그늘이 아니라 콧구멍(신체 부위)",
    "ISIC_9863642": "비네팅 후보였지만 어두운 부분이 귀 뒤 배경이고 젤 방울이 병변을 가림",
}

PLAN = {"color": 20, "hair_many": 10, "hair_none": 10,
        "contrast_high": 7, "contrast_low": 7, "vignette": 6}
CATEGORY = {"color": "color", "hair_many": "hair", "hair_none": "hair",
            "contrast_high": "segment", "contrast_low": "segment", "vignette": "segment"}


# ---------- 재기 ----------

def otsu_threshold(gray: np.ndarray) -> float:
    """회색조(0-255)를 두 무리로 가장 잘 나누는 문턱값 (이 값 이하가 어두운 무리)."""
    hist = np.bincount(gray.astype(np.uint8).ravel(), minlength=256).astype(float)
    total = hist.sum()
    levels = np.arange(256)
    w0 = np.cumsum(hist)
    w1 = total - w0
    m0 = np.cumsum(hist * levels)
    mean_all = m0[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mean_all * w0 / total - m0) ** 2 / (w0 * w1 / total)
    between[~np.isfinite(between)] = 0
    return float(np.argmax(between))


def thumbnail(rgb: np.ndarray, size: int = THUMB) -> np.ndarray:
    img = Image.fromarray(rgb)
    img.thumbnail((size, size), Image.Resampling.BILINEAR, reducing_gap=2.0)  # 큰 사진도 빠르게
    return np.asarray(img)


def measure(rgb: np.ndarray) -> dict:
    """작게 줄인 RGB uint8 (H, W, 3) 한 장의 숫자들."""
    gray = rgb.astype(float).mean(axis=2)
    lesion = gray <= otsu_threshold(gray)  # 문턱값 이하가 어두운 무리
    skin = ~lesion & (gray > DARK)

    skin_px = rgb[skin].astype(float)
    warmth = float((skin_px[:, 0] - skin_px[:, 2]).mean()) if len(skin_px) else 0.0
    contrast = float(gray[skin].mean() - gray[lesion].mean()) if skin.any() and lesion.any() else 0.0

    g8 = Image.fromarray(gray.astype(np.uint8))
    closed = g8.filter(ImageFilter.MaxFilter(HAIR_KERNEL)).filter(ImageFilter.MinFilter(HAIR_KERNEL))
    blackhat = np.asarray(closed, dtype=int) - np.asarray(g8, dtype=int)

    h, w = gray.shape
    k = max(1, min(h, w) // 10)
    corner_means = [float(c.mean()) for c in (gray[:k, :k], gray[:k, -k:], gray[-k:, :k], gray[-k:, -k:])]
    center = gray[h // 4: 3 * h // 4, w // 4: 3 * w // 4]

    return {"lesion_ratio": round(float(lesion.mean()), 4),
            "skin_ratio": round(float(skin.mean()), 4),
            "brightness": round(float(gray.mean()), 2),
            "warmth": round(warmth, 2),
            "hair_ratio": round(float((blackhat > HAIR_THRESHOLD).mean()), 4),
            "contrast": round(contrast, 2),
            # 가장 밝은 모서리 기준: 렌즈 그늘은 네 모서리가 모두 어둡다 (콧구멍·귀 뒤처럼 한쪽만 어두운 사진 제외)
            "corner_dark": round(1 - max(corner_means) / max(float(center.mean()), 1.0), 4)}


# ---------- 고르기 ----------

def _take(pool: list[dict], n: int, used: set[str], key=None, reverse=False) -> list[dict]:
    """pool에서 n장. 이미 쓴 사진은 빼고, 환자당 한 장."""
    rows = sorted(pool, key=key, reverse=reverse) if key else list(pool)
    picked, patients = [], set()
    for row in rows:
        if len(picked) == n:
            break
        if row["image_name"] in used or row["patient_id"] in patients:
            continue
        picked.append(row)
        patients.add(row["patient_id"])
        used.add(row["image_name"])
    return picked


def _spread(pool: list[dict], n: int, used: set[str]) -> list[dict]:
    """색 보정용: 밝기 5단계 × 붉은 정도 4단계 칸마다 고르게 (칸이 비면 남은 자리를 가까운 순으로)."""
    if not pool:
        return []
    bright = np.quantile([r["brightness"] for r in pool], [0.2, 0.4, 0.6, 0.8])
    warm = np.quantile([r["warmth"] for r in pool], [0.25, 0.5, 0.75])
    cells: dict[tuple[int, int], list[dict]] = {}
    for r in pool:
        cell = (int(np.searchsorted(bright, r["brightness"])), int(np.searchsorted(warm, r["warmth"])))
        cells.setdefault(cell, []).append(r)
    picked = []
    for cell in sorted(cells):  # 칸마다 피부가 가장 넓게 보이는 사진 한 장
        picked += _take(cells[cell], 1, used, key=lambda r: -r["skin_ratio"])
    if len(picked) < n:
        picked += _take(pool, n - len(picked), used, key=lambda r: -r["skin_ratio"])
    return picked[:n]


def select(rows: list[dict], plan: dict[str, int] = PLAN) -> list[dict]:
    """반환: 고른 행 (group·category 칸 추가). 같은 사진은 한 번만."""
    rows = sorted((r for r in rows if r["image_name"] not in EXCLUDE),
                  key=lambda r: r["image_name"])  # 사람이 뺀 사진 제외, 같은 입력이면 같은 결과
    has_lesion = [r for r in rows if 0.02 <= r["lesion_ratio"] <= 0.8]
    used: set[str] = set()
    groups = {
        # 이미 고른 사진과 겹치지 않게, 조건이 가장 뚜렷한 것부터
        "vignette": _take(rows, plan["vignette"], used, key=lambda r: -r["corner_dark"]),
        "hair_many": _take(has_lesion, plan["hair_many"], used, key=lambda r: -r["hair_ratio"]),
        "hair_none": _take([r for r in has_lesion if r["corner_dark"] < 0.15], plan["hair_none"], used,
                           key=lambda r: r["hair_ratio"]),
        "contrast_high": _take([r for r in has_lesion if r["corner_dark"] < 0.15], plan["contrast_high"], used,
                               key=lambda r: -r["contrast"]),
        "contrast_low": _take([r for r in has_lesion if r["corner_dark"] < 0.15], plan["contrast_low"], used,
                              key=lambda r: r["contrast"]),
        "color": _spread([r for r in rows if r["skin_ratio"] >= 0.6 and r["image_name"] not in used],
                         plan["color"], used),
    }
    picked = []
    for group in PLAN:  # 출력 순서를 PLAN 순서로
        for r in groups[group]:
            picked.append({**r, "group": group, "category": CATEGORY[group]})
    return picked


# ---------- 파일 ----------

def load_candidates(csv_path: Path = SUBSET_CSV) -> list[dict]:
    """시연용을 뺀 subset 행."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if int(r["demo_case_no"] or 0) == 0]


def find_file(images_dir: Path, name: str) -> Path | None:
    for ext in (".dcm", ".png", ".jpg", ".jpeg"):
        if (images_dir / f"{name}{ext}").is_file():
            return images_dir / f"{name}{ext}"
    return None


def measure_all(candidates: list[dict], images_dir: Path, cache: Path, remeasure: bool) -> list[dict]:
    done: dict[str, dict] = {}
    if cache.is_file() and not remeasure:
        with open(cache, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                done[r["image_name"]] = {**r, **{m: float(r[m]) for m in METRICS}}
    rows = []
    for i, cand in enumerate(candidates, start=1):
        name = cand["image_name"]
        if name not in done:
            path = find_file(images_dir, name)
            if path is None:
                print(f"  없음, 건너뜀: {name}")
                continue
            rgb, _ = image_io.read_image(path.read_bytes(), path.name)
            small = thumbnail(rgb)
            del rgb  # 원본 배열은 바로 버린다 (2,400만 픽셀)
            done[name] = {"image_name": name, "patient_id": cand["patient_id"],
                          "diagnosis": cand["diagnosis"], **measure(small)}
        rows.append(done[name])
        if i % 50 == 0:
            print(f"  {i}/{len(candidates)}장 측정", flush=True)
    cache.parent.mkdir(parents=True, exist_ok=True)
    with open(cache, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["image_name", "patient_id", "diagnosis", *METRICS],
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted(done.values(), key=lambda r: r["image_name"]))
    return rows


def write_outputs(picked: list[dict], images_dir: Path, out: Path, manifest: Path) -> None:
    for category in set(CATEGORY.values()):  # 지난번에 복사한 사진(뺀 사진 포함)을 지우고 새로
        shutil.rmtree(out / category, ignore_errors=True)
    for r in picked:
        folder = out / r["category"]
        folder.mkdir(parents=True, exist_ok=True)
        src = find_file(images_dir, r["image_name"])
        shutil.copy2(src, folder / src.name)
        rgb, _ = image_io.read_image(src.read_bytes(), src.name)
        Image.fromarray(image_io.make_preview(rgb)).save(folder / f"{r['image_name']}.png")
        del rgb
    with open(manifest, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["category", "group", "image_name", "patient_id", "diagnosis",
                                               *METRICS], lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(picked)


def previous_names(manifest: Path) -> set[str]:
    if not manifest.is_file():
        return set()
    with open(manifest, newline="", encoding="utf-8") as f:
        return {r["image_name"] for r in csv.DictReader(f)}


def make_sheets(picked: list[dict], out: Path, new: set[str]) -> list[Path]:
    """묶음마다 썸네일을 모은 확인용 그림 out/check_<group>.jpg. 새로 들어온 사진은 이름 앞에 NEW."""
    paths = []
    for group in PLAN:
        rows = [r for r in picked if r["group"] == group]
        if not rows:
            continue
        cols, size = 5, 300
        sheet = Image.new("RGB", (cols * size, ((len(rows) - 1) // cols + 1) * (size + 24)), "white")
        draw = ImageDraw.Draw(sheet)
        for i, r in enumerate(rows):
            with Image.open(out / r["category"] / f"{r['image_name']}.png") as img:
                img.thumbnail((size, size))
                x, y = (i % cols) * size, (i // cols) * (size + 24)
                sheet.paste(img, (x, y))
            mark = "NEW " if r["image_name"] in new else ""
            draw.text((x + 4, y + size + 4), f"{i + 1}. {mark}{r['image_name']}",
                      fill="red" if mark else "black")
        path = out / f"check_{group}.jpg"
        sheet.save(path, quality=85)
        paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description="알고리즘 실험용 조건별 사진 고르기")
    parser.add_argument("--images-dir", type=Path, required=True, help="subset 사진 폴더")
    parser.add_argument("--out", type=Path, required=True, help="고른 사진을 복사할 폴더 (저장소 밖)")
    parser.add_argument("--limit", type=int, help="앞에서 N장만 재 보기 (시험용)")
    parser.add_argument("--remeasure", action="store_true", help="저장해 둔 측정값을 무시하고 다시 재기")
    args = parser.parse_args()

    images_dir, out = args.images_dir.expanduser(), args.out.expanduser()
    if out.resolve().is_relative_to(ROOT):
        sys.exit("--out은 저장소 밖 폴더여야 합니다 (사진은 GitHub에 올리지 않음).")
    candidates = load_candidates()[: args.limit] if args.limit else load_candidates()
    print(f"후보 {len(candidates)}장 측정 시작 (시연용 제외)")
    rows = measure_all(candidates, images_dir, out / "metrics_all.csv", args.remeasure)
    before = previous_names(MANIFEST_OUT)
    picked = select(rows)
    write_outputs(picked, images_dir, out, MANIFEST_OUT)
    new = {r["image_name"] for r in picked} - before if before else set()
    make_sheets(picked, out, new)
    for group, n in PLAN.items():
        got = sum(1 for r in picked if r["group"] == group)
        print(f"  {group:<14} {got}/{n}장")
    for r in picked:
        if r["image_name"] in new:
            print(f"  새로 들어옴: {r['group']:<14} {r['image_name']}")
    print(f"완료: {out} 에 {len(picked)}장, 목록 {MANIFEST_OUT.relative_to(ROOT)}, 확인용 그림 check_*.jpg")


if __name__ == "__main__":
    main()
