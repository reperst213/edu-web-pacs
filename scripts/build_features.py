"""검색 대상 썸네일·특징 행렬 만들기 (계획서 6.2·8.2). 담당: 팀원 4.

팀원 PC에서 실행하고, 결과만 JCloud의 DATA_DIR로 옮긴다.
JCloud 디스크가 10GB라 검색 대상 1,073장은 원본 대신 썸네일만 서버에 둔다.

  thumbs/{image_name}.jpg   긴 변 512px JPEG (이미 작으면 그대로 크기 유지)

사용법 (저장소 맨 위 폴더에서):
  uv run python scripts/build_features.py thumbs --src <select_subset.py extract로 꺼낸 폴더>
  uv run python scripts/build_features.py thumbs --src <폴더> --out <DATA_DIR>/thumbs --force

특징 행렬(features 명령)은 core/features.extract() 구현(12/7) 뒤에 추가한다.
"""
import argparse
import csv
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 저장소 맨 위를 import 경로에

from core.image_io import _read_dicom  # noqa: E402  업로드용 10MB 제한 없이 DICOM만 읽는다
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


def main() -> None:
    parser = argparse.ArgumentParser(description="검색 대상 썸네일·특징 행렬 만들기")
    sub = parser.add_subparsers(dest="command", required=True)
    p_th = sub.add_parser("thumbs", help="검색 대상 썸네일(긴 변 512px JPEG) 만들기")
    p_th.add_argument("--src", type=Path, required=True, help="원본 .dcm 폴더")
    p_th.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    p_th.add_argument("--out", type=Path, default=None, help="기본: $DATA_DIR/thumbs")
    p_th.add_argument("--force", action="store_true", help="이미 있는 썸네일도 다시 만들기")
    args = parser.parse_args()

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
