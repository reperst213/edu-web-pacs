"""검토 상태 전이·작업 목록·이벤트 이력 (FR-09, FR-10). 담당: 팀원 4 · 기한 12/4~12/5.

케이스 상태를 바꾸는 경로는 이 함수 하나다 (계획서 4장, 18.3).
저장소 트랜잭션 안에서 권한·현재 상태·version·전이 조건을 확인하고, 상태와 events를 함께 쓴다.

전이 7개 (계획서 4장):
  T1 접수 → 배정        관리자          영상 1장 이상, 활성 검토자 지정
  T2 배정 → 검토 중     배정된 검토자
  T3 검토 중 → 보완 요청 배정된 검토자    사유 필수
  T4 검토 중 → 완료     배정된 검토자    처리 이력 1건 이상 + 리포트 소견. 리포트 확정(잠금)
  T5 보완 요청 → 배정   등록 담당자      보완 요청 뒤 영상 1장 이상 추가·교체, 담당자 유지
  T6 완료 → 검토 중     관리자          사유 필수. 리포트 이전 판을 revisions에 보존
  T7 배정 → 배정        관리자          사유 기록, 새 검토자 지정

정한 것 (팀원 4):
- 트랜잭션 안에서는 저장소 읽기·쓰기만 한다 (#19 리뷰). 거부 감사 로그는 트랜잭션이 끝난 뒤 남긴다.
- 확인 순서: 케이스 있음 → 정해진 전이인가 → 권한 → version → 사유·조건.
- T1·T7의 새 검토자는 키워드 인자 assignee_uid로 받는다 (admin.assign()이 넘긴다).
- T5 판단: T3 때 케이스에 rework_requested_at을 남기고, 그 뒤 uploaded_at인 영상이 있는지 본다.
- 입력 문제(사유 누락, 잘못된 검토자)는 ValidationError,
  상태 조건 미충족(영상·처리 이력·소견 없음)은 InvalidTransition.
"""
import logging
import uuid
from datetime import datetime, timezone
from typing import NamedTuple

from repositories.base import Repository
from services import audit, permissions
from services.errors import (AppError, ConcurrentUpdate, InvalidTransition, NotFound,
                             PermissionDenied, ValidationError)
from services.types import STATUS_LABELS, Actor, Status

logger = logging.getLogger(__name__)

CASES = "cases"


class Transition(NamedTuple):
    code: str          # "T1" ~ "T7"
    action: str        # 계획서 18.2 권한 action
    needs_reason: bool


TRANSITIONS: dict[tuple[Status, Status], Transition] = {
    (Status.RECEIVED, Status.ASSIGNED): Transition("T1", "case.assign", False),
    (Status.ASSIGNED, Status.IN_REVIEW): Transition("T2", "review.start", False),
    (Status.IN_REVIEW, Status.NEEDS_REWORK): Transition("T3", "review.request_rework", True),
    (Status.IN_REVIEW, Status.DONE): Transition("T4", "review.complete", False),
    (Status.NEEDS_REWORK, Status.ASSIGNED): Transition("T5", "review.resubmit", False),
    (Status.DONE, Status.IN_REVIEW): Transition("T6", "case.reopen", True),
    (Status.ASSIGNED, Status.ASSIGNED): Transition("T7", "case.assign", True),
}

_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """앱 시작 시 bootstrap.configure_services()가 넣어 준다. None이면 지운다 (테스트용)."""
    global _repo
    _repo = repo


def _now() -> datetime:
    return datetime.now(timezone.utc)


def events_col(case_id: str) -> str:
    return f"{CASES}/{case_id}/events"


def allowed_targets(actor: Actor, case: dict) -> list[Status]:
    """화면(P4)이 버튼을 그릴 때 쓴다. 지금 상태·역할에서 권한상 가능한 도착 상태 목록.

    조건(영상 수 등)은 보지 않는다. 최종 검사는 항상 transition()이 한다.
    """
    try:
        current = Status(case.get("status"))
    except ValueError:
        return []
    return [to for (frm, to), t in TRANSITIONS.items()
            if frm == current and permissions._deny_reason(actor, t.action, case) is None]


class _Rejected(Exception):
    """트랜잭션 안에서 거부. 감사 로그는 트랜잭션 밖에서 남긴다."""

    def __init__(self, error: AppError, action: str):
        super().__init__(error.message)
        self.error = error
        self.action = action


def transition(actor: Actor, case_id: str, to: Status, expected_version: int,
               reason: str = "", *, assignee_uid: str | None = None) -> int:
    """반환: 새 version. 허용되지 않으면 InvalidTransition/PermissionDenied/ConcurrentUpdate.

    assignee_uid: T1(배정)·T7(재배정)에서만 쓰는 새 검토자 uid.
    """
    repo = _need_repo()
    reason = (reason or "").strip()

    def run(tx: Repository) -> tuple[int, Transition]:
        return _transition_in_tx(tx, actor, case_id, to, expected_version, reason, assignee_uid)

    try:
        new_version, t = repo.run_transaction(run)
    except _Rejected as r:
        _audit(actor, r.action, case_id, "deny", r.error.message)
        raise r.error from None
    _audit(actor, t.action, case_id, "allow", f"{t.code} {reason}".strip())
    return new_version


def _transition_in_tx(tx: Repository, actor: Actor, case_id: str, to, expected_version: int,
                      reason: str, assignee_uid: str | None) -> tuple[int, Transition]:
    # ── 읽기 (Firestore 트랜잭션은 읽기를 모두 먼저 한다) ──
    case = tx.get(CASES, case_id)
    if case is None:
        raise _Rejected(NotFound(f"케이스 {case_id}를 찾을 수 없습니다."), "review.transition")
    case.setdefault("case_id", case_id)

    try:
        to = Status(to)
        frm = Status(case.get("status"))
    except ValueError:
        raise _Rejected(InvalidTransition("알 수 없는 상태입니다."), "review.transition") from None
    t = TRANSITIONS.get((frm, to))
    if t is None:
        raise _Rejected(InvalidTransition(
            f"'{STATUS_LABELS[frm]}' 상태에서 '{STATUS_LABELS[to]}'(으)로 바꿀 수 없습니다."),
            "review.transition")

    denied = permissions._deny_reason(actor, t.action, case)
    if denied is not None:
        raise _Rejected(PermissionDenied(denied), t.action)

    if case.get("version") != expected_version:
        raise _Rejected(ConcurrentUpdate(
            "다른 사용자가 먼저 변경했습니다. 새로고침한 뒤 다시 시도하세요."), t.action)

    if t.needs_reason and not reason:
        raise _Rejected(ValidationError("사유를 입력해야 합니다."), t.action)

    def reject(error: AppError):
        raise _Rejected(error, t.action)

    report = None
    if t.code in ("T1", "T7"):
        _check_assignee(tx, case, assignee_uid, t.code, reject)
    if t.code == "T1" and not _images(tx, case_id):
        reject(InvalidTransition("영상이 1장 이상 있어야 배정할 수 있습니다."))
    if t.code == "T4":
        report = tx.get("reports", case_id)
        if not _committed_runs(tx, case_id):
            reject(InvalidTransition("처리 이력이 1건 이상 있어야 완료할 수 있습니다."))
        if not report or not str(report.get("findings") or "").strip():
            reject(InvalidTransition("리포트 소견을 작성해야 완료할 수 있습니다."))
    if t.code == "T5":
        since = case.get("rework_requested_at")
        new_images = [i for i in _images(tx, case_id)
                      if since is None or (i.get("uploaded_at") and i["uploaded_at"] > since)]
        if not new_images:
            reject(InvalidTransition("보완 요청 뒤 영상을 1장 이상 추가하거나 교체해야 재제출할 수 있습니다."))
    if t.code == "T6":
        report = tx.get("reports", case_id)

    # ── 쓰기 ──
    now = _now()
    new_version = expected_version + 1
    changes: dict = {"status": to.value, "version": new_version, "updated_at": now}
    event: dict = {"transition": t.code, "from_status": frm.value, "to_status": to.value,
                   "actor_uid": actor.uid, "reason": reason, "at": now}
    if t.code in ("T1", "T7"):
        changes["assignee_uid"] = assignee_uid
        event["from_assignee"] = case.get("assignee_uid")
        event["to_assignee"] = assignee_uid
    if t.code == "T3":
        changes["rework_requested_at"] = now
    if t.code == "T4":
        # 리포트 확정(잠금). 계획서 18.3: reports.finalize()는 T4 안에서만 → 같은 트랜잭션에서 쓴다.
        tx.update("reports", case_id, {"finalized_by": actor.uid, "finalized_at": now,
                                       "version": int(report.get("version") or 0) + 1})
    if t.code == "T6" and report is not None and report.get("finalized_at") is not None:
        snapshot = {k: v for k, v in report.items() if k != "_id"}
        tx.create(f"reports/{case_id}/revisions", uuid.uuid4().hex,
                  {**snapshot, "archived_at": now, "archived_by": actor.uid, "reason": reason})
        tx.update("reports", case_id, {"finalized_by": None, "finalized_at": None})

    tx.update(CASES, case_id, changes)
    tx.create(events_col(case_id), uuid.uuid4().hex, event)
    return new_version, t


def _check_assignee(tx: Repository, case: dict, assignee_uid: str | None, code: str, reject) -> None:
    if not assignee_uid:
        reject(ValidationError("배정할 검토자를 선택해야 합니다."))
    user = tx.get("users", assignee_uid)
    if not user or user.get("role") != "reviewer" or not user.get("active", False):
        reject(ValidationError("활성 상태인 검토자만 배정할 수 있습니다."))
    if code == "T7" and assignee_uid == case.get("assignee_uid"):
        reject(ValidationError("지금 담당자와 다른 검토자를 선택해야 합니다."))


def _images(tx: Repository, case_id: str) -> list[dict]:
    return tx.query("images", where=[("case_id", "==", case_id)])


def _committed_runs(tx: Repository, case_id: str) -> list[dict]:
    runs = tx.query("processing_runs", where=[("case_id", "==", case_id)])
    return [r for r in runs if r.get("state") == "committed"]


def _audit(actor: Actor, action: str, target: str, result: str, reason: str) -> None:
    try:
        audit.log(actor, action, target, result, reason)
    except Exception:  # 기록 실패가 전이 결과를 바꾸면 안 된다
        logger.exception("감사 로그 기록 실패: %s %s %s", actor.uid, action, target)


TODO_STATUSES = (Status.ASSIGNED, Status.IN_REVIEW, Status.NEEDS_REWORK)


def worklist(actor: Actor) -> dict:
    """반환: {"todo": [...], "done": [...]} (FR-10, P1).

    - 검토자: 나에게 배정된 케이스. todo = 배정·검토 중·보완 요청, done = 완료
    - 등록 담당자: 내가 등록한 케이스. todo = 완료 전 전부, done = 완료
    - 관리자: 전체 케이스. 같은 기준
    목록은 where로 먼저 거르고 케이스마다 require()를 부르지 않는다
    (케이스마다 부르면 deny 감사 로그가 쌓인다, #9 리뷰). 열 때는 P4가 case.read를 확인한다.
    todo는 오래된 순(registered_at), done은 최근 순(updated_at).
    """
    repo = _need_repo()
    if actor.role == "reviewer":
        cases = repo.query(CASES, where=[("assignee_uid", "==", actor.uid)])
    elif actor.role == "registrar":
        cases = repo.query(CASES, where=[("registered_by", "==", actor.uid)])
    else:
        cases = repo.query(CASES)
    if actor.role == "reviewer":
        todo = [c for c in cases if c.get("status") in {s.value for s in TODO_STATUSES}]
    else:
        todo = [c for c in cases if c.get("status") != Status.DONE.value]
    done = [c for c in cases if c.get("status") == Status.DONE.value]
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    todo.sort(key=lambda c: (c.get("registered_at") or oldest, c.get("case_id") or c["_id"]))
    done.sort(key=lambda c: c.get("updated_at") or oldest, reverse=True)
    return {"todo": todo, "done": done}


def load_case(actor: Actor, case_id: str) -> dict:
    """P4용 케이스 문서 (case.read 확인). 팀원 2의 cases.get_case()가 생기기 전까지 P4가 쓴다."""
    case = _need_repo().get(CASES, case_id)
    if case is None:
        raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
    case.setdefault("case_id", case_id)
    permissions.require(actor, "case.read", case)
    return case


def list_events(actor: Actor, case_id: str) -> list[dict]:
    """케이스 상태·배정 변경 이력 (P4). 오래된 순. 볼 권한이 없으면 PermissionDenied."""
    repo = _need_repo()
    load_case(actor, case_id)
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(repo.query(events_col(case_id)), key=lambda e: e.get("at") or oldest)


def _need_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("review.configure(repo)를 먼저 호출해야 합니다.")
    return _repo
