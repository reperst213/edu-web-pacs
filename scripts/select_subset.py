"""ISIC 2020 부분집합 선별·추출 (계획서 10.1·10.2). 담당: 팀원 2.

1) 선별: 공식 중복 목록을 뺀 뒤, 시드를 고정해 고른다 → data_manifest/subset.csv
   - 검색 대상: melanoma 200 · nevus 500 · unknown 150 · 그 외 확정 진단은 전부
   - 시연 케이스: 영상이 8~12장인 환자 20명 (약 200장, 검색 대상과 겹쳐도 됨)
2) 추출: zip 전체를 풀지 않고 subset.csv 에 든 파일만 꺼낸다

사용법 (저장소 맨 위 폴더에서):
  uv run python scripts/select_subset.py select --gt <GroundTruth_v2.csv> --dup <Duplicates.csv>
  uv run python scripts/select_subset.py extract --zip <DICOM_corrected.zip> --out <꺼낼 폴더>
"""
import argparse
import csv
import random
import zipfile
from collections import defaultdict
from pathlib import Path

SEED = 2026
SEARCH_QUOTA = {"melanoma": 200, "nevus": 500, "unknown": 150}  # 여기 없는 진단은 전부
DEMO_PATIENTS = 20
DEMO_MIN_IMAGES, DEMO_MAX_IMAGES = 8, 12
DEFAULT_CSV = Path("data_manifest/subset.csv")


def read_rows(gt_path: Path) -> list[dict]:
    with open(gt_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_duplicates(dup_path: Path) -> set[str]:
    """중복 쌍에서 두 번째 사진(image_name_2)을 뺄 목록으로 돌려준다."""
    with open(dup_path, newline="", encoding="utf-8") as f:
        return {row["image_name_2"] for row in csv.DictReader(f)}


def select(rows: list[dict], duplicate_ids: set[str], seed: int = SEED) -> list[dict]:
    rng = random.Random(seed)  # 시드 고정: 누가 돌려도 같은 결과
    rows = sorted((r for r in rows if r["image_name"] not in duplicate_ids),
                  key=lambda r: r["image_name"])

    # 1) 검색 대상: 진단별로 정해진 수만큼 무작위로
    by_diagnosis = defaultdict(list)
    for r in rows:
        by_diagnosis[r["diagnosis"]].append(r)
    search_ids = set()
    for diagnosis in sorted(by_diagnosis):
        items = by_diagnosis[diagnosis]
        quota = SEARCH_QUOTA.get(diagnosis)
        chosen = items if quota is None or len(items) <= quota else rng.sample(items, quota)
        search_ids.update(r["image_name"] for r in chosen)

    # 2) 시연 케이스: 영상 8~12장인 환자 20명
    by_patient = defaultdict(list)
    for r in rows:
        by_patient[r["patient_id"]].append(r)
    candidates = sorted(p for p, imgs in by_patient.items()
                        if DEMO_MIN_IMAGES <= len(imgs) <= DEMO_MAX_IMAGES)
    if len(candidates) < DEMO_PATIENTS:
        raise ValueError(f"시연 후보 환자가 {len(candidates)}명뿐입니다 (필요: {DEMO_PATIENTS}명)")
    demo_case_no = {}
    for no, patient in enumerate(sorted(rng.sample(candidates, DEMO_PATIENTS)), start=1):
        for r in by_patient[patient]:
            demo_case_no[r["image_name"]] = no

    # 3) 둘 중 하나라도 해당하면 목록에 넣는다
    return [{**r,
             "in_search": int(r["image_name"] in search_ids),
             "demo_case_no": demo_case_no.get(r["image_name"], "")}
            for r in rows
            if r["image_name"] in search_ids or r["image_name"] in demo_case_no]


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def extract(zip_path: Path, csv_path: Path, out_dir: Path) -> tuple[int, list[str]]:
    """목록에 든 .dcm만 out_dir에 꺼낸다. (꺼낸 수, zip에 없던 이름) 을 돌려준다."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        wanted = {row["image_name"] for row in csv.DictReader(f)}
    out_dir.mkdir(parents=True, exist_ok=True)
    found = set()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.namelist():
            name = Path(member).stem  # train/ISIC_0015719.dcm → ISIC_0015719
            if member.endswith(".dcm") and name in wanted:
                (out_dir / f"{name}.dcm").write_bytes(zf.read(member))
                found.add(name)
    return len(found), sorted(wanted - found)


def main() -> None:
    parser = argparse.ArgumentParser(description="ISIC 2020 부분집합 선별·추출")
    sub = parser.add_subparsers(dest="command", required=True)
    p_sel = sub.add_parser("select", help="subset.csv 만들기")
    p_sel.add_argument("--gt", type=Path, required=True, help="ISIC_2020_Training_GroundTruth_v2.csv")
    p_sel.add_argument("--dup", type=Path, required=True, help="ISIC_2020_Training_Duplicates.csv")
    p_sel.add_argument("--out", type=Path, default=DEFAULT_CSV)
    p_ext = sub.add_parser("extract", help="subset.csv 에 든 파일만 zip에서 꺼내기")
    p_ext.add_argument("--zip", type=Path, required=True, help="ISIC_2020_Train_DICOM_corrected.zip")
    p_ext.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    p_ext.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "select":
        rows = select(read_rows(args.gt), read_duplicates(args.dup))
        write_csv(rows, args.out)
        n_search = sum(r["in_search"] for r in rows)
        n_demo = sum(1 for r in rows if r["demo_case_no"] != "")
        print(f"저장: {args.out} · 전체 {len(rows)}장 (검색 대상 {n_search} · 시연 {n_demo})")
    else:
        n, missing = extract(args.zip, args.csv, args.out)
        print(f"꺼냄: {n}장 → {args.out}")
        if missing:
            print(f"zip에 없음: {len(missing)}장 (예: {missing[:3]})")


if __name__ == "__main__":
    main()