"""케이스 (FR-01·FR-03). 담당: 팀원 2.

규칙 (계획서 6.1 · 18.2 · 18.3):
- 맨 먼저 require()로 권한을 확인한다. 만들기는 "case.create", 보기는 "case.read".
- 케이스 번호(MC-0001)는 counters/cases 를 트랜잭션으로 1씩 올려 발급한다 (동시에 눌러도 겹치지 않음).
- 저장이 끝까지 성공한 뒤에만 audit.log(..., "allow")를 남긴다 (트랜잭션 밖). 조회는 남기지 않는다.
- 저장은 영어 코드, 화면 표시는 아래 표의 한국어 (Status 와 같은 방식).

저장소는 앱 시작 시 configure(repo)로 한 번 넣어 준다 (bootstrap이 자동으로 부른다).
"""
import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from repositories.base import Repository
from services import audit, permissions
from services.errors import NotFound, ValidationError
from services.types import Actor, Status

COLLECTION = "cases"
COUNTER = ("counters", "cases")  # 문서 counters/cases 의 next_number

# 검사 구분: 저장 값 → 화면 표시
EXAM_TYPES: dict[str, str] = {
    "dermoscopy": "피부경",
    "clinical": "임상 사진",
}

# 부위: ISIC 2020 anatom_site_general_challenge 값을 그대로 저장한다 (seed·검색·비교 카드가 같은 값을 씀)
BODY_SITES: dict[str, str] = {
    "head/neck": "머리·목",
    "upper extremity": "팔",
    "lower extremity": "다리",
    "torso": "몸통",
    "palms/soles": "손바닥·발바닥",
    "oral/genital": "구강·생식기",
    "": "부위 미상",  # ISIC에도 빈 값이 있다 (부분집합 1,260장 중 19장)
}

logger = logging.getLogger("dermapacs")
_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """케이스를 쓸 저장소를 정한다. None이면 설정을 지운다 (테스트용)."""
    global _repo
    _repo = repo


def _get_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("cases.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def body_site_label(body_site: str | None) -> str:
    """화면에 보일 부위 이름. 빈 값·None·모르는 값은 "부위 미상"."""
    return BODY_SITES.get(body_site or "", "부위 미상")


def create_case(actor: Actor, exam_type: str, body_site: str) -> str:
    """반환: case_id (MC-0001 형식, counters/cases 트랜잭션으로 발급)."""
    permissions.require(actor, "case.create")

    body_site = body_site or ""  # None 도 "부위 미상"으로 받는다
    if exam_type not in EXAM_TYPES:
        raise ValidationError(f"검사 구분을 목록에서 고르세요: {exam_type!r}")
    if body_site not in BODY_SITES:
        raise ValidationError(f"부위를 목록에서 고르세요: {body_site!r}")

    def issue_and_create(tx: Repository) -> str:
        # 읽기 먼저 (Firestore 트랜잭션 규칙)
        counter = tx.get(*COUNTER)
        number = (counter or {}).get("next_number", 1)
        case_id = f"MC-{number:04d}"
        # 쓰기 나중
        if counter is None:
            tx.create(*COUNTER, {"next_number": number + 1})
        else:
            tx.update(*COUNTER, {"next_number": number + 1})
        tx.create(COLLECTION, case_id, {
            "case_id": case_id,
            "exam_type": exam_type,
            "body_site": body_site,
            "registered_by": actor.uid,
            "registered_at": datetime.now(timezone.utc),
            "assignee_uid": None,
            "status": Status.RECEIVED.value,
            "version": 1,
            "image_count": 0,
            "is_mock": True,  # 모든 케이스가 교육용 모의 케이스
        })
        return case_id

    case_id = _get_repo().run_transaction(issue_and_create)

    try:
        audit.log(actor, "case.create", case_id, "allow")
    except Exception:
        # 케이스는 이미 만들어졌다. 감사 로그 실패 때문에 사용자에게 실패로 보이지 않게 한다.
        logger.exception("감사 로그 기록 실패 (case.create allow, %s)", case_id)
    return case_id


def get_case(actor: Actor, case_id: str) -> dict:
    """케이스 하나. 없으면 NotFound, 볼 권한이 없으면 PermissionDenied."""
    case = _get_repo().get(COLLECTION, case_id)
    if case is None:
        raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
    permissions.require(actor, "case.read", case)
    return case


KST = ZoneInfo("Asia/Seoul")
FILTER_KEYS = ("case_id", "status", "assignee_uid", "body_site", "date_from", "date_to")
MAX_PAGE_SIZE = 100


def _kst_midnight(day: date) -> datetime:
    """한국 날짜의 0시를 UTC 시각으로 바꾼다 (DB의 registered_at은 UTC)."""
    return datetime.combine(day, time.min, tzinfo=KST).astimezone(timezone.utc)


def _clean_filters(filters: dict | None) -> dict:
    """빈 값을 빼고 형식을 검사한다. body_site는 ""(부위 미상)도 조건이라 None일 때만 뺀다."""
    filters = dict(filters or {})
    unknown = set(filters) - set(FILTER_KEYS)
    if unknown:
        raise ValidationError(f"알 수 없는 검색 조건입니다: {', '.join(sorted(unknown))}")
    clean = {k: v for k, v in filters.items()
             if v is not None and (k == "body_site" or v != "")}
    if "status" in clean and clean["status"] not in {s.value for s in Status}:
        raise ValidationError(f"알 수 없는 상태입니다: {clean['status']}")
    if "body_site" in clean and clean["body_site"] not in BODY_SITES:
        raise ValidationError(f"알 수 없는 부위입니다: {clean['body_site']}")
    for key in ("date_from", "date_to"):
        if key in clean and (not isinstance(clean[key], date) or isinstance(clean[key], datetime)):
            raise ValidationError("등록일은 날짜(년-월-일)로 고르세요.")
    if "date_from" in clean and "date_to" in clean and clean["date_from"] > clean["date_to"]:
        raise ValidationError("등록일 범위의 시작이 끝보다 늦습니다.")
    if "case_id" in clean:
        clean["case_id"] = str(clean["case_id"]).strip().upper()
    return clean


def _matches(case: dict, clean: dict) -> bool:
    """케이스 ID로 한 건을 찾았을 때 나머지 조건도 맞는지 확인한다."""
    for key in ("status", "assignee_uid", "body_site"):
        if key in clean and case.get(key) != clean[key]:
            return False
    at = case.get("registered_at")
    if "date_from" in clean and (at is None or at < _kst_midnight(clean["date_from"])):
        return False
    if "date_to" in clean and (at is None or at >= _kst_midnight(clean["date_to"] + timedelta(days=1))):
        return False
    return True


def search_cases(actor: Actor, filters: dict, page_size: int = 20,
                 cursor: str | None = None) -> tuple[list[dict], str | None]:
    """반환: (케이스 목록, 다음 페이지 cursor 또는 None).

    filters 키 (FR-03 "케이스 ID·상태·담당자·부위·등록일 범위"):
      case_id      "MC-0003" (정확히 같은 것 한 건)
      status       Status 값 ("RECEIVED" …)
      assignee_uid 담당 검토자 uid
      body_site    BODY_SITES 키 ("" = 부위 미상)
      date_from, date_to  datetime.date, 한국 날짜 기준, 양 끝 포함
    빈 값("" 또는 None)인 조건은 무시한다.

    누가 무엇을 보나 (#9 리뷰에서 정한 규칙: 목록은 where로 거르고 require는 단건에서만):
      등록 담당자 = 내가 등록한 케이스, 검토자 = 나에게 배정된 케이스, 관리자 = 전부.
    등록일 최신순, page_size개씩. cursor는 앞 페이지 마지막 케이스 ID.
    조회라서 감사 로그는 남기지 않는다.
    """
    if not isinstance(page_size, int) or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValidationError(f"한 페이지 개수는 1~{MAX_PAGE_SIZE}개입니다.")
    clean = _clean_filters(filters)
    repo = _get_repo()

    # 역할에 따라 볼 수 있는 범위
    where: list[tuple[str, str, object]] = []
    if actor.role == "registrar":
        where.append(("registered_by", "==", actor.uid))
    elif actor.role == "reviewer":
        if clean.get("assignee_uid", actor.uid) != actor.uid:
            return [], None  # 다른 검토자의 케이스는 볼 수 없다
        clean.pop("assignee_uid", None)
        where.append(("assignee_uid", "==", actor.uid))

    # 케이스 ID는 문서 ID라서 바로 꺼내고, 범위·나머지 조건은 여기서 확인한다
    if "case_id" in clean:
        if cursor is not None:
            return [], None
        case = repo.get(COLLECTION, clean["case_id"])
        if case is None or not _matches(case, clean):
            return [], None
        if any(case.get(field) != value for field, _, value in where):
            return [], None
        return [case], None

    for key in ("status", "assignee_uid", "body_site"):
        if key in clean:
            where.append((key, "==", clean[key]))
    if "date_from" in clean:
        where.append(("registered_at", ">=", _kst_midnight(clean["date_from"])))
    if "date_to" in clean:
        where.append(("registered_at", "<", _kst_midnight(clean["date_to"] + timedelta(days=1))))

    rows = repo.query(COLLECTION, where=where, order_by=[("registered_at", "desc")],
                      limit=page_size + 1, start_after=cursor)
    has_more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = rows[-1]["_id"] if has_more else None
    return [{k: v for k, v in row.items() if k != "_id"} for row in rows], next_cursor
