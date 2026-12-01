"""시연용 케이스 20개 넣기 (계획서 19.2 팀원 2 카드). 담당: 팀원 2.

    uv run python scripts/seed_demo.py --dry-run   # 무엇을 넣을지만 출력 (DB를 읽기만 함)
    uv run python scripts/seed_demo.py             # Firestore에 넣기

- data_manifest/subset.csv의 demo_case_no 1~20 = 케이스 1~20 (환자 1명의 사진 8~12장 묶음, #21에서 선별).
- 상태: 1~5 접수 · 6~10 배정 · 11~15 검토 중 · 16~20 완료 (각 5개). 담당 검토자는 reviewer1.
  reviewer2는 "미배정 거부 시험용"이라 배정하지 않는다 (create_users.py).
- 사용자는 users에서 이메일로 찾는다. 없으면 "create_users.py를 먼저 실행하세요"로 멈춘다.
- 케이스는 cases.create_case()로 만든다 (번호 발급·검사·감사 로그가 실제와 같음).
  상태 변경은 아직 review.transition()(팀원 4, #31)이 없어서 이 스크립트가 직접 쓰고,
  계획서 6.1 형식 그대로 cases/{id}/events에 이력을 남긴다 (from_status, to_status, actor_uid, reason, at).
- 이미 케이스가 하나라도 있으면 멈춘다 (두 번 넣어 번호가 MC-0021부터 이어지는 것을 막음).
- 영상은 #75(images) 병합 뒤 이 스크립트에 붙인다: 같은 demo_case_no 사진을 upload_image로 올리고
  lesion_id·anatom_site·diagnosis_ref를 이 CSV 값으로 채운다.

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
from services import cases  # noqa: E402
from services.types import Actor, Status  # noqa: E402

SUBSET_CSV = ROOT / "data_manifest" / "subset.csv"
DOMAIN = "dermapacs.test"  # scripts/create_users.py DEFAULT_DOMAIN과 같게
EMAILS = {"registrar": f"registrar1@{DOMAIN}", "reviewer": f"reviewer1@{DOMAIN}", "admin": f"admin1@{DOMAIN}"}
KST = ZoneInfo("Asia/Seoul")
N_CASES = 20
EXAM_TYPE = "dermoscopy"  # ISIC 2020은 모두 피부경 영상

# 케이스 번호 → 목표 상태와 거쳐 갈 단계
PATH = {
    Status.RECEIVED: [],
    Status.ASSIGNED: [(Status.RECEIVED, Status.ASSIGNED, "admin", "시연 데이터: 배정")],
    Status.IN_REVIEW: [(Status.RECEIVED, Status.ASSIGNED, "admin", "시연 데이터: 배정"),
                       (Status.ASSIGNED, Status.IN_REVIEW, "reviewer", "시연 데이터: 검토 시작")],
    Status.DONE: [(Status.RECEIVED, Status.ASSIGNED, "admin", "시연 데이터: 배정"),
                  (Status.ASSIGNED, Status.IN_REVIEW, "reviewer", "시연 데이터: 검토 시작"),
                  (Status.IN_REVIEW, Status.DONE, "reviewer", "시연 데이터: 검토 완료")],
}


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
                     "images": [r["image_name"] for r in rows]})
    return plan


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


def seed(repo: Repository, uids: dict[str, str], plan: list[dict] | None = None,
         now: datetime | None = None) -> list[str]:
    """케이스 20개를 만든다. cases.configure(repo)·audit.configure(repo)가 되어 있어야 한다. 반환: case_id 목록."""
    if repo.query("cases", limit=1):
        raise SystemExit("이미 케이스가 있습니다. 빈 DB에서만 실행하세요 (두 번 넣으면 번호가 이어짐).")
    plan = plan or load_plan()
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(KST).date()
    actors = {role: Actor(uid=uid, role=role) for role, uid in uids.items()}

    created = []
    for item in plan:
        no = item["demo_case_no"]
        case_id = cases.create_case(actors["registrar"], EXAM_TYPE, item["body_site"])
        # 등록일을 지난 20일에 하루씩 나눈다 (P2 등록일 필터 시연용). 1번이 가장 오래됨.
        day = today - timedelta(days=N_CASES - no + 1)
        at = datetime.combine(day, time(10, 0), tzinfo=KST).astimezone(timezone.utc)
        fields: dict = {"registered_at": at}

        version = 1
        for i, (src, dst, role, reason) in enumerate(PATH[item["status"]], start=1):
            event_at = at + timedelta(hours=i)
            repo.create(f"cases/{case_id}/events", f"seed-{i}", {
                "from_status": src.value, "to_status": dst.value,
                "actor_uid": actors[role].uid, "reason": reason, "at": event_at})
            version += 1
            if dst == Status.ASSIGNED:
                fields["assignee_uid"] = actors["reviewer"].uid
        fields.update(status=item["status"].value, version=version)
        repo.update("cases", case_id, fields)
        created.append(case_id)
    return created


def main() -> None:
    parser = argparse.ArgumentParser(description="시연용 케이스 20개 넣기 (Firestore)")
    parser.add_argument("--dry-run", action="store_true", help="무엇을 넣을지만 출력")
    args = parser.parse_args()

    plan = load_plan()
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
    created = seed(repo, uids, plan)
    print(f"완료: {created[0]} ~ {created[-1]} ({len(created)}개)")


if __name__ == "__main__":
    main()
