"""검토 메모 (FR-11). 담당: 팀원 1 (11/29 #33에서 팀원 2 → 팀원 1로 재배정).

M1(12/5): add_note, list_notes. edit_note와 수정 이력(notes/{id}/revisions)은 12/8 PR.

규칙 (계획서 18.2·18.3):
- 맨 먼저 require()로 권한을 확인한다. 쓰기는 "note.write", 읽기는 "case.read".
- 상태 조건(검토 중일 때만 쓰기)은 require()와 별도로 여기서도 확인한다.
- 저장이 끝까지 성공한 뒤에만 audit.log(..., "allow")를 남긴다. 조회는 남기지 않는다.

저장소는 앱 시작 시 configure(repo)로 한 번 넣어 준다 (audit.configure와 같은 방식).
"""
import logging
import uuid
from datetime import datetime, timezone

from repositories.base import Repository
from services import audit, permissions
from services.errors import NotFound, ValidationError
from services.types import Actor, Status

COLLECTION = "notes"
MAX_LENGTH = 2000  # 글자 수. 소견 한두 문단이면 충분하다

logger = logging.getLogger("dermapacs")
_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """메모를 쓸 저장소를 정한다. None이면 설정을 지운다 (테스트용)."""
    global _repo
    _repo = repo


def _get_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("notes.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def _load_case(repo: Repository, case_id: str) -> dict:
    case = repo.get("cases", case_id)
    if case is None:
        raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
    return case


def _check_link(repo: Repository, col: str, doc_id: str | None, case_id: str, label: str) -> None:
    """메모를 연결할 영상·처리 이력이 같은 케이스의 것인지 확인한다."""
    if doc_id is None:
        return
    doc = repo.get(col, doc_id)
    if doc is None or doc.get("case_id") != case_id:
        raise ValidationError(f"이 케이스의 {label}이 아닙니다: {doc_id}")


def add_note(actor: Actor, case_id: str, body: str,
             image_id: str | None = None, run_id: str | None = None) -> str:
    """메모를 남긴다. 반환: note_id."""
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "note.write", case)

    if case.get("status") != Status.IN_REVIEW.value:
        raise ValidationError("검토 중인 케이스에만 메모를 남길 수 있습니다.")
    text = (body or "").strip()
    if not text:
        raise ValidationError("메모 내용을 입력하세요.")
    if len(text) > MAX_LENGTH:
        raise ValidationError(f"메모는 {MAX_LENGTH:,}자까지 쓸 수 있습니다 (지금 {len(text):,}자).")
    _check_link(repo, "images", image_id, case_id, "영상")
    _check_link(repo, "processing_runs", run_id, case_id, "처리 이력")

    note_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    repo.create(COLLECTION, note_id, {
        "case_id": case_id,
        "image_id": image_id,
        "run_id": run_id,
        "author_uid": actor.uid,
        "body": text,
        "created_at": now,
        "updated_at": now,
    })

    try:
        audit.log(actor, "note.write", f"{case_id}/{note_id}", "allow")
    except Exception:
        # 메모는 이미 저장됐다. 감사 로그 실패 때문에 사용자에게 저장 실패로 보이지 않게 한다.
        logger.exception("감사 로그 기록 실패 (note.write allow, %s/%s)", case_id, note_id)
    return note_id


def edit_note(actor: Actor, note_id: str, body: str) -> None:
    raise NotImplementedError("팀원 1 · 12/8 (#33 남은 일: 수정 + revisions 보존)")


def list_notes(actor: Actor, case_id: str) -> list[dict]:
    """케이스의 메모를 오래된 것부터 돌려준다. 각 dict에 "note_id"가 들어 있다."""
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "case.read", case)

    docs = repo.query(COLLECTION, where=[("case_id", "==", case_id)],
                      order_by=[("created_at", "asc")])
    return [{"note_id": d.pop("_id"), **d} for d in docs]
