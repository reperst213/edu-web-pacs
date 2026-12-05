"""관리자 기능 (FR-08). 담당: 팀원 1.

- #48: 사용자 목록 list_users, 역할 변경 set_role
- #30: 배정(T1)·재배정(T7)·재오픈(T6), 배정 화면용 list_active_reviewers.
  상태는 review.transition() 하나로만 바꾼다 (status 필드를 직접 쓰지 않음, 계획서 18.3).
  권한·version·사유·검토자 검사와 감사 로그(allow/deny)는 transition()이 한다.
  expected_version은 화면이 케이스를 읽을 때의 version (다르면 ConcurrentUpdate).
  transition()은 도착 상태만 받으므로, 다른 전이(→ 배정 T5, → 검토 중 T2)로 새지 않게
  먼저 require()로 관리자 권한을, 이어서 지금 상태(배정: 접수·배정, 재오픈: 완료)를 확인한다.
  상태가 그 사이 바뀌었으면 version도 바뀌어 transition()이 ConcurrentUpdate로 막는다.

규칙: 맨 먼저 require(), 저장이 끝까지 성공한 뒤 audit.log(..., "allow"), 조회는 기록하지 않는다.
저장소는 앱 시작 시 configure(repo) (services.bootstrap이 넣어 준다).
"""
import logging

from repositories.base import Repository
from services import audit, permissions, review
from services.errors import InvalidTransition, NotFound, ValidationError
from services.types import ROLE_LABELS, ROLES, STATUS_LABELS, Actor, Role, Status

USERS = "users"
logger = logging.getLogger("dermapacs")
_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """사용자 문서를 읽고 쓸 저장소를 정한다. None이면 설정을 지운다 (테스트용)."""
    global _repo
    _repo = repo


def _get_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("admin.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def _check_from(actor: Actor, case_id: str, action: str, allowed: tuple[Status, ...]) -> None:
    """관리자 권한(맨 먼저 require) + 지금 상태가 이 기능의 출발 상태인지."""
    case = _get_repo().get("cases", case_id)
    if case is None:
        raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
    permissions.require(actor, action, case)
    if case.get("status") not in {s.value for s in allowed}:
        names = "·".join(STATUS_LABELS[s] for s in allowed)
        raise InvalidTransition(f"'{names}' 상태인 케이스에서만 할 수 있습니다.")


def assign(actor: Actor, case_id: str, reviewer_uid: str, reason: str = "", *,
           expected_version: int) -> int:
    """배정(T1, 접수 → 배정) 또는 재배정(T7, 배정 → 배정, 사유 필수). 반환: 새 version.

    어느 쪽인지는 케이스의 지금 상태로 transition()이 정한다.
    """
    _check_from(actor, case_id, "case.assign", (Status.RECEIVED, Status.ASSIGNED))
    return review.transition(actor, case_id, Status.ASSIGNED, expected_version, reason,
                             assignee_uid=reviewer_uid)


def reopen(actor: Actor, case_id: str, reason: str, *, expected_version: int) -> int:
    """재오픈(T6, 완료 → 검토 중, 사유 필수). 리포트 이전 판 보존은 transition()이 한다. 반환: 새 version."""
    _check_from(actor, case_id, "case.reopen", (Status.DONE,))
    return review.transition(actor, case_id, Status.IN_REVIEW, expected_version, reason)


def list_active_reviewers(actor: Actor) -> list[dict]:
    """배정 화면용: 활성 검토자만 (list_users와 같은 모양, 이메일순)."""
    return [u for u in list_users(actor) if u["role"] == "reviewer" and u["active"]]


def list_users(actor: Actor) -> list[dict]:
    """역할 변경 화면용. 반환: [{"uid", "email", "display_name", "role", "active"}] (이메일순)."""
    permissions.require(actor, "user.manage")
    docs = _get_repo().query(USERS, order_by=[("email", "asc")])
    return [{"uid": d["_id"], "email": d.get("email", ""), "display_name": d.get("display_name", ""),
             "role": d.get("role"), "active": d.get("active", False)} for d in docs]


def set_role(actor: Actor, uid: str, role: Role) -> None:
    """사용자 역할을 바꾼다. 바뀐 역할은 그 사용자의 다음 화면부터 적용된다 (get_actor가 매번 DB를 읽음)."""
    permissions.require(actor, "user.manage")

    if role not in ROLES:
        raise ValidationError(f"알 수 없는 역할입니다: {role!r}")
    if uid == actor.uid:
        # 마지막 관리자가 자기 역할을 내려 관리 화면에 아무도 못 들어오는 일을 막는다
        raise ValidationError("자기 역할은 바꿀 수 없습니다. 다른 관리자에게 요청하세요.")
    repo = _get_repo()
    user = repo.get(USERS, uid)
    if user is None:
        raise NotFound("사용자를 찾을 수 없습니다.")
    old = user.get("role")
    if old == role:
        return  # 바뀌는 것이 없으면 저장도 기록도 하지 않는다

    repo.update(USERS, uid, {"role": role})
    try:
        audit.log(actor, "user.manage", f"users/{uid}", "allow",
                  reason=f"역할 변경: {ROLE_LABELS.get(old, old)} → {ROLE_LABELS[role]}")
    except Exception:
        logger.exception("감사 로그 기록 실패 (user.manage allow, %s)", uid)
