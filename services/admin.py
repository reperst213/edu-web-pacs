"""관리자 기능 (FR-08). 담당: 팀원 1.

- 지금(#48): 사용자 목록 list_users, 역할 변경 set_role
- 다음(#30): 배정(T1)·재배정(T7)·재오픈(T6). 팀원 4의 review.transition()(#31)이 나온 뒤
  내부에서 transition()을 호출한다. status 필드를 직접 쓰지 않는다 (계획서 18.3).

규칙: 맨 먼저 require(), 저장이 끝까지 성공한 뒤 audit.log(..., "allow"), 조회는 기록하지 않는다.
저장소는 앱 시작 시 configure(repo) (services.bootstrap이 넣어 준다).
"""
import logging

from repositories.base import Repository
from services import audit, permissions
from services.errors import NotFound, ValidationError
from services.types import ROLE_LABELS, ROLES, Actor, Role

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


def assign(actor: Actor, case_id: str, reviewer_uid: str, reason: str = "") -> int:
    """반환: 새 version."""
    raise NotImplementedError("팀원 1 · #30 (review.transition() #31 이후)")


def reopen(actor: Actor, case_id: str, reason: str) -> int:
    raise NotImplementedError("팀원 1 · #30 (review.transition() #31 이후)")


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
