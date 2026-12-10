"""검색 대상 썸네일·특징 행렬 만들기 (계획서 6.2·8.2). 담당: 팀원 4.

팀원 PC에서 실행하고, 결과만 JCloud의 DATA_DIR로 옮긴다.
JCloud 디스크가 10GB라 검색 대상 1,073장은 원본 대신 썸네일만 서버에 둔다.

  thumbs/{image_name}.jpg          긴 변 512px JPEG (이미 작으면 그대로 크기 유지)
  features/search_index.npz        75차원 특징 행렬 + 메타데이터 + ALGO_VERSION·FEATURE_VERSION

사용법 (저장소 맨 위 폴더에서):
  uv run python scripts/build_features.py thumbs --src <select_subset.py extract로 꺼낸 폴더>
  uv run python scripts/build_features.py thumbs --src <폴더> --out <DATA_DIR>/thumbs --force

  uv run python scripts/build_features.py features --src <같은 폴더>
  uv run python scripts/build_features.py features --src <폴더> --out <DATA_DIR>/features/search_index.npz

features는 썸네일이 아니라 처리용 사본(긴 변 1,024px, image_io.make_preview)에서
최종 파이프라인(run_pipeline)을 돌린다. 질의도 같은 크기에서 돌리므로 형태학 커널(px)이 같은 의미를 가진다.
분할에 실패한 사진은 failed=True로 남겨 두고 검색에서 뺀다. ALGO_VERSION이 바뀌면 다시 만든다.
"""
import argparse
import csv
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 저장소 맨 위를 import 경로에

from core import algorithms, features  # noqa: E402
from core.image_io import _read_dicom, make_preview  # noqa: E402  업로드용 10MB 제한 없이 DICOM만 읽는다
from services.search import INDEX_REL, META_FIELDS, save_index  # noqa: E402
from storage.files import data_dir  # noqa: E402

THUMB_LONG_SIDE = 512
THUMB_QUALITY = 85
DEFAULT_CSV = Path("data_manifest/subset.csv")


def search_ids(csv_path: Path) -> list[str]:
    """subset.csv에서 검색 대상(in_search=1) image_name 목록."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        return sorted(r["image_name"] for r in csv.DictReader(f) if r["in_search"] == "1")


def make_thumbnail(rgb: np.ndarray) -> Image.Image:
    """긴 변 512px로 줄인 RGB 이미지 (이미 작으면 그대로)."""
    img = Image.fromarray(rgb).convert("RGB")
    width, height = img.size
    long_side = max(width, height)
    if long_side > THUMB_LONG_SIDE:
        scale = THUMB_LONG_SIDE / long_side
        img = img.resize((max(1, round(width * scale)), max(1, round(height * scale))),
                         Image.Resampling.LANCZOS)
    return img


def build_thumbs(src: Path, ids: list[str], out: Path, force: bool = False) -> dict[str, list[str]]:
    """src/{id}.dcm → out/{id}.jpg. 결과: made / skipped / missing / failed 이름 목록."""
    out.mkdir(parents=True, exist_ok=True)
    result: dict[str, list[str]] = {"made": [], "skipped": [], "missing": [], "failed": []}
    for i, image_id in enumerate(ids, start=1):
        dst = out / f"{image_id}.jpg"
        if dst.exists() and not force:
            result["skipped"].append(image_id)
            continue
        dcm = src / f"{image_id}.dcm"
        if not dcm.exists():
            result["missing"].append(image_id)
            continue
        tmp = dst.with_suffix(".jpg.tmp")
        try:
            rgb, _ = _read_dicom(dcm.read_bytes())
            make_thumbnail(rgb).save(tmp, "JPEG", quality=THUMB_QUALITY, optimize=True)
            tmp.replace(dst)  # 다 쓴 뒤에 이름을 바꿔, 중간에 끊겨도 반쪽 파일이 남지 않게
            result["made"].append(image_id)
        except Exception as e:  # 한 장이 깨져도 나머지는 계속
            tmp.unlink(missing_ok=True)
            result["failed"].append(f"{image_id} ({e})")
        if i % 100 == 0:
            print(f"  {i}/{len(ids)}")
    return result


def read_meta(csv_path: Path, ids: list[str]) -> dict[str, list[str]]:
    """제외 규칙·카드 표시에 쓸 메타데이터 (ids 순서)."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = {r["image_name"]: r for r in csv.DictReader(f)}
    column = {"anatom_site": "anatom_site_general_challenge"}
    return {k: [rows.get(i, {}).get(column.get(k, k), "") or "" for i in ids] for k in META_FIELDS}


def feature_row(rgb: np.ndarray) -> tuple[np.ndarray, bool, str]:
    """처리용 사본 → (특징 75, 실패 여부, 사유)."""
    result, mask, info = algorithms.run_pipeline(make_preview(rgb))
    if info.get("failed"):
        return np.zeros(features.FEATURE_DIM, np.float32), True, info.get("reason", "")
    return features.extract(result, mask), False, ""


def build_features(src: Path, ids: list[str], meta: dict[str, list[str]], out: Path) -> dict[str, list[str]]:
    """src/{id}.dcm → 특징 행렬 out (npz). 결과: ok / seg_failed / missing / failed 이름 목록.

    원본이 없거나 읽기 실패한 사진도 failed=True로 행렬에 남겨 순서를 subset.csv와 맞춘다.
    """
    result: dict[str, list[str]] = {"ok": [], "seg_failed": [], "missing": [], "failed": []}
    rows, failed, reasons = [], [], []
    for i, image_id in enumerate(ids, start=1):
        dcm = src / f"{image_id}.dcm"
        vector, bad, reason = np.zeros(features.FEATURE_DIM, np.float32), True, ""
        if not dcm.exists():
            result["missing"].append(image_id)
            reason = "원본 없음"
        else:
            try:
                rgb, _ = _read_dicom(dcm.read_bytes())
                vector, bad, reason = feature_row(rgb)
                result["seg_failed" if bad else "ok"].append(image_id)
            except Exception as e:  # 한 장이 깨져도 나머지는 계속
                result["failed"].append(f"{image_id} ({e})")
                reason = f"처리 오류: {e}"
        rows.append(vector)
        failed.append(bad)
        reasons.append(reason)
        if i % 50 == 0:
            print(f"  {i}/{len(ids)}")
    matrix = np.vstack(rows) if rows else np.zeros((0, features.FEATURE_DIM), np.float32)
    save_index(out, ids, matrix, failed, reasons, meta)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="검색 대상 썸네일·특징 행렬 만들기")
    sub = parser.add_subparsers(dest="command", required=True)
    p_th = sub.add_parser("thumbs", help="검색 대상 썸네일(긴 변 512px JPEG) 만들기")
    p_th.add_argument("--src", type=Path, required=True, help="원본 .dcm 폴더")
    p_th.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    p_th.add_argument("--out", type=Path, default=None, help="기본: $DATA_DIR/thumbs")
    p_th.add_argument("--force", action="store_true", help="이미 있는 썸네일도 다시 만들기")
    p_fe = sub.add_parser("features", help="검색 대상 특징 행렬(features/search_index.npz) 만들기")
    p_fe.add_argument("--src", type=Path, required=True, help="원본 .dcm 폴더")
    p_fe.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    p_fe.add_argument("--out", type=Path, default=None, help=f"기본: $DATA_DIR/{INDEX_REL}")
    args = parser.parse_args()

    if args.command == "features":
        out = args.out or data_dir() / INDEX_REL
        ids = search_ids(args.csv)
        print(f"검색 대상 {len(ids)}장 → {out} (알고리즘 {algorithms.ALGO_VERSION}, "
              f"특징 {features.FEATURE_VERSION})")
        r = build_features(args.src, ids, read_meta(args.csv, ids), out)
        print(f"성공 {len(r['ok'])} · 분할 실패(검색 제외) {len(r['seg_failed'])} · "
              f"원본 없음 {len(r['missing'])} · 오류 {len(r['failed'])}")
        for key in ("missing", "failed"):
            if r[key]:
                print(f"{key}: {r[key][:5]}")
        if r["missing"] or r["failed"]:
            sys.exit(1)
        return

    if args.command == "thumbs":
        out = args.out or data_dir() / "thumbs"
        ids = search_ids(args.csv)
        print(f"검색 대상 {len(ids)}장 → {out}")
        r = build_thumbs(args.src, ids, out, force=args.force)
        print(f"만듦 {len(r['made'])} · 건너뜀(이미 있음) {len(r['skipped'])} · "
              f"원본 없음 {len(r['missing'])} · 실패 {len(r['failed'])}")
        for key in ("missing", "failed"):
            if r[key]:
                print(f"{key}: {r[key][:5]}")
        if r["missing"] or r["failed"]:
            sys.exit(1)


if __name__ == "__main__":
    main()
