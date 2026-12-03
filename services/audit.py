"""감사 로그 (FR-14). 담당: 팀원 1 · 기한 12/1. Firestore audit_logs에 남긴다.

저장소는 앱 시작 시 configure(repo)로 한 번 넣어 준다.
조회(list_logs)는 관리자만 (require "audit.read"), 조회 자체는 기록하지 않는다.
이 모듈은 repositories.base.Repository 인터페이스만 쓴다 (Firestore를 직접 부르지 않는다).
"""
import uuid
from datetime import datetime, timezone

from repositories.base import Repository
from services.types import Actor

COLLECTION = "audit_logs"
RESULTS: tuple[str, ...] = ("allow", "deny", "error")

_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """감사 로그를 쓸 저장소를 정한다. None이면 설정을 지운다 (테스트용)."""
    global _repo
    _repo = repo


def log(actor: Actor, action: str, target: str, result: str, reason: str = "") -> None:
    """result: "allow" | "deny" | "error"."""
    if result not in RESULTS:
        raise ValueError(f"result는 {RESULTS} 중 하나여야 합니다: {result!r}")
    if _repo is None:
        raise RuntimeError("audit.configure(repo)를 먼저 호출해야 합니다.")
    _repo.create(COLLECTION, uuid.uuid4().hex, {
        "actor_uid": actor.uid,
        "action": action,
        "target": target,
        "result": result,
        "reason": reason,
        "at": datetime.now(timezone.utc),
    })


def list_logs(actor: Actor, *, action: str | None = None, result: str | None = None,
              actor_uid: str | None = None, limit: int = 50,
              start_after: str | None = None) -> tuple[list[dict], str | None]:
    """감사 로그를 최신순으로 돌려준다 (P8). 반환: (기록 목록, 다음 페이지 cursor 또는 None).

    각 dict에는 "log_id"가 들어 있다. 다음 페이지는 start_after=cursor로 부른다.
    Firestore에서는 where + at 정렬에 복합 색인이 필요하다 (firestore.indexes.json).
    """
    from services import permissions  # permissions가 audit를 쓰므로 순환 import를 피한다

    permissions.require(actor, "audit.read")
    if result is not None and result not in RESULTS:
        raise ValueError(f"result는 {RESULTS} 중 하나여야 합니다: {result!r}")
    if _repo is None:
        raise RuntimeError("audit.configure(repo)를 먼저 호출해야 합니다.")

    where = [(field, "==", value) for field, value in
             (("action", action), ("result", result), ("actor_uid", actor_uid)) if value]
    docs = _repo.query(COLLECTION, where=where or None, order_by=[("at", "desc")],
                       limit=limit + 1, start_after=start_after)
    page = [{"log_id": d.pop("_id"), **d} for d in docs[:limit]]
    cursor = page[-1]["log_id"] if len(docs) > limit else None
    return page, cursor
