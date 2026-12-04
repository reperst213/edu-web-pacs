"""시연용 케이스 20개 넣기 (계획서 19.2 팀원 2 카드). 담당: 팀원 2.

    uv run python scripts/seed_demo.py --images-dir ~/dermapacs-data/subset_v1 --dry-run   # 확인만
    uv run python scripts/seed_demo.py --images-dir ~/dermapacs-data/subset_v1             # Firestore에 넣기

- data_manifest/subset.csv의 demo_case_no 1~20 = 케이스 1~20 (환자 1명의 사진 8~12장 묶음, #21에서 선별).
- 상태: 1~5 접수 · 6~10 배정 · 11~15 검토 중 · 16~20 완료 (각 5개). 담당 검토자는 reviewer1.
  reviewer2는 "미배정 거부 시험용"이라 배정하지 않는다 (create_users.py).
- 사용자는 users에서 이메일로 찾는다. 없으면 "create_users.py를 먼저 실행하세요"로 멈춘다.
- 케이스는 cases.create_case()로 만든다 (번호 발급·검사·감사 로그가 실제와 같음).
  상태 변경은 아직 review.transition()(팀원 4, #31)이 없어서 이 스크립트가 직접 쓰고,
  계획서 6.1 형식 그대로 cases/{id}/events에 이력을 남긴다 (from_status, to_status, actor_uid, reason, at).
- 이미 케이스가 하나라도 있으면 멈춘다 (두 번 넣어 번호가 MC-0021부터 이어지는 것을 막음).
- 영상: 케이스를 만든 직후(접수 상태) 같은 demo_case_no 사진을 images.upload_image()로 올리고,
  images 문서의 lesion_id·anatom_site·diagnosis_ref를 CSV 값(lesion_id, anatom_site_general_challenge,
  diagnosis)으로 채운다. 업로드는 접수 상태에서만 되므로 배정보다 먼저 한다 (#76 리뷰 ③).
  사진 파일은 저장소에 없으므로 --images-dir로 폴더를 받는다. 쓰기 전에 204장이 다 있는지 먼저 확인한다.

로컬 모드(MemoryRepository)는 앱을 끄면 비므로, 앱 쪽에서 seed(repo, uids)를 직접 부를 수 있게 함수로 나눴다.
"""
import argparse
import csv
import sys
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from repositories.base import Repository  # noqa: E402
from services import cases, images, reports, review  # noqa: E402
from services.types import Actor, Status  # noqa: E402

SUBSET_CSV = ROOT / "data_manifest" / "subset.csv"
DOMAIN = "dermapacs.test"  # scripts/create_users.py DEFAULT_DOMAIN과 같게
EMAILS = {"registrar": f"registrar1@{DOMAIN}", "reviewer": f"reviewer1@{DOMAIN}", "admin": f"admin1@{DOMAIN}"}
KST = ZoneInfo("Asia/Seoul")
N_CASES = 20
EXAM_TYPE = "dermoscopy"  # ISIC 2020은 모두 피부경 영상
IMAGE_EXTS = (".dcm", ".png", ".jpg", ".jpeg")

def target_status(n: int) -> Status:
    """1~5 접수, 6~10 배정, 11~15 검토 중, 16~20 완료."""
    return [Status.RECEIVED, Status.ASSIGNED, Status.IN_REVIEW, Status.DONE][(n - 1) // 5]


def load_plan(csv_path: Path = SUBSET_CSV) -> list[dict]:
    """demo_case_no별로 사진을 묶고, 가장 많은 부위를 케이스 부위로 정한다."""
    groups: dict[int, list[dict]] = defaultdict(list)
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            no = int(row["demo_case_no"] or 0)
            if no > 0:
                groups[no].append(row)
    if sorted(groups) != list(range(1, N_CASES + 1)):
        raise SystemExit(f"subset.csv의 demo_case_no가 1~{N_CASES}이 아닙니다: {sorted(groups)}")
    plan = []
    for no in range(1, N_CASES + 1):
        rows = groups[no]
        site = Counter(r["anatom_site_general_challenge"] for r in rows).most_common(1)[0][0]
        plan.append({"demo_case_no": no, "body_site": site, "status": target_status(no),
                     "images": [{"name": r["image_name"], "lesion_id": r["lesion_id"] or None,
                                 "anatom_site": r["anatom_site_general_challenge"],
                                 "diagnosis_ref": r["diagnosis"] or None} for r in rows]})
    return plan


def find_image_files(plan: list[dict], images_dir: Path) -> dict[str, Path]:
    """사진 이름 → 파일 경로. 하나라도 없으면 아무것도 쓰기 전에 멈춘다."""
    found, missing = {}, []
    for item in plan:
        for img in item["images"]:
            path = next((images_dir / f"{img['name']}{ext}" for ext in IMAGE_EXTS
                         if (images_dir / f"{img['name']}{ext}").is_file()), None)
            if path is None:
                missing.append(img["name"])
            else:
                found[img["name"]] = path
    if missing:
        raise SystemExit(f"{images_dir}에 사진이 없습니다 ({len(missing)}장): {', '.join(missing[:5])} …")
    return found


def find_uids(repo: Repository) -> dict[str, str]:
    """역할 → uid. 이메일로 users 문서를 찾는다."""
    uids, missing = {}, []
    for role, email in EMAILS.items():
        rows = repo.query("users", where=[("email", "==", email)], limit=1)
        if rows:
            uids[role] = rows[0]["_id"]
        else:
            missing.append(email)
    if missing:
        raise SystemExit("계정이 없습니다: " + ", ".join(missing)
                         + "\nscripts/create_users.py를 먼저 실행하세요.")
    return uids


# 시연 데이터 사유 (events·감사 로그에 남음)
REASON_ASSIGN = "시연 데이터: 배정"
REASON_START = "시연 데이터: 검토 시작"
DEMO_FINDINGS = "시연용 소견 초안입니다. 처리 이력을 붙인 뒤 완료합니다."


def seed(repo: Repository, uids: dict[str, str], plan: list[dict] | None = None,
         now: datetime | None = None, images_dir: Path | None = None,
         progress=None) -> list[str]:
    """케이스 20개를 만든다. 반환: case_id 목록.

    상태 변경은 앱과 같이 review.transition()으로 한다 (#80). 그래서
    - 영상이 있어야 배정된다 (T1 조건). images_dir가 None이면 모든 케이스가 접수 상태로 남는다.
    - 배정할 검토자가 users에 활성 reviewer로 있어야 한다 (create_users.py가 만든다).
    - 완료 예정 케이스(16-20번)는 검토 시작 뒤 소견 초안까지 저장하고 검토 중으로 둔다.
      완료(T4)에는 처리 이력이 필요한데 processing.run()이 아직 없어서다 (팀원 3).
    cases·images·review·reports·audit에 configure(repo)가 되어 있어야 한다 (CLI는 bootstrap.configure_services).
    """
    if repo.query("cases", limit=1):
        raise SystemExit("이미 케이스가 있습니다. 빈 DB에서만 실행하세요 (두 번 넣으면 번호가 이어짐).")
    plan = plan or load_plan()
    files = find_image_files(plan, images_dir) if images_dir is not None else {}
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(KST).date()
    actors = {role: Actor(uid=uid, role=role) for role, uid in uids.items()}

    created = []
    for item in plan:
        no = item["demo_case_no"]
        case_id = cases.create_case(actors["registrar"], EXAM_TYPE, item["body_site"])

        # 영상은 접수 상태일 때 먼저 올린다 (배정 뒤에는 업로드가 막힘)
        for img in item["images"] if files else []:
            path = files[img["name"]]
            image_id = images.upload_image(actors["registrar"], case_id, path.name, path.read_bytes())
            repo.update("images", image_id, {"lesion_id": img["lesion_id"],
                                             "anatom_site": img["anatom_site"],
                                             "diagnosis_ref": img["diagnosis_ref"]})
        if progress:
            progress(case_id, len(item["images"]) if files else 0)
        # 등록일을 지난 20일에 하루씩 나눈다 (P2 등록일 필터 시연용). 1번이 가장 오래됨.
        day = today - timedelta(days=N_CASES - no + 1)
        at = datetime.combine(day, time(10, 0), tzinfo=KST).astimezone(timezone.utc)
        repo.update("cases", case_id, {"registered_at": at})

        if files:
            _advance(repo, case_id, item["status"], actors)
        created.append(case_id)
    return created


def _advance(repo: Repository, case_id: str, target: Status, actors: dict[str, Actor]) -> None:
    """목표 상태까지 review.transition()으로 옮긴다 (T1 배정 → T2 검토 시작)."""
    if target == Status.RECEIVED:
        return
    admin, reviewer = actors["admin"], actors["reviewer"]
    version = repo.get("cases", case_id)["version"]
    version = review.transition(admin, case_id, Status.ASSIGNED, version, REASON_ASSIGN,
                                assignee_uid=reviewer.uid)
    if target == Status.ASSIGNED:
        return
    review.transition(reviewer, case_id, Status.IN_REVIEW, version, REASON_START)
    if target == Status.DONE:
        reports.save_draft(reviewer, case_id, DEMO_FINDINGS, [], [])
        # TODO(#80): processing.run()이 생기면 영상 1장을 처리하고
        #            review.transition(reviewer, case_id, Status.DONE, 새 version)으로 완료한다.


def main() -> None:
    parser = argparse.ArgumentParser(description="시연용 케이스 20개 넣기 (Firestore)")
    parser.add_argument("--images-dir", type=Path,
                        help="시연용 ISIC 사진 폴더 (예: ~/dermapacs-data/subset_v1). 없으면 영상 없이 케이스만")
    parser.add_argument("--dry-run", action="store_true", help="무엇을 넣을지만 출력")
    args = parser.parse_args()

    plan = load_plan()
    images_dir = args.images_dir.expanduser() if args.images_dir else None
    if images_dir is not None:
        find_image_files(plan, images_dir)  # 사진이 다 있는지 DB에 쓰기 전에 확인
        print(f"사진 폴더 확인: {images_dir} ({sum(len(p['images']) for p in plan)}장)")
    else:
        print("--images-dir가 없어서 영상 없이 케이스만 넣습니다. 영상이 없으면 배정할 수 없어 모두 접수 상태로 남습니다.")
    from repositories.firestore_repo import FirestoreRepository  # .env의 키로 연결 (#53)
    from services import bootstrap

    repo = FirestoreRepository()
    uids = find_uids(repo)
    for item in plan:
        print(f"demo {item['demo_case_no']:>2}  {item['status'].value:<10} "
              f"{cases.body_site_label(item['body_site']):<8} 사진 {len(item['images'])}장")
    if args.dry_run:
        print("--dry-run: 아무것도 쓰지 않았습니다.")
        return
    bootstrap.configure_services(repo)
    created = seed(repo, uids, plan, images_dir=images_dir,
                   progress=lambda cid, n: print(f"  {cid} 영상 {n}장", flush=True))
    print(f"완료: {created[0]} ~ {created[-1]} ({len(created)}개)")
    done_planned = [c for c, item in zip(created, plan) if item["status"] == Status.DONE]
    if images_dir is not None and done_planned:
        print(f"안내: 완료 예정 {len(done_planned)}개({done_planned[0]} - {done_planned[-1]})는 "
              "검토 중 + 소견 초안까지 넣었습니다. 완료에는 처리 이력이 필요해서 "
              "processing.run()이 생긴 뒤 마무리합니다 (Issue #80).")


if __name__ == "__main__":
    main()
