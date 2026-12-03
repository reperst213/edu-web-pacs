"""요약 리포트 (FR-12). 담당: 팀원 1 (11/29 #34에서 팀원 2 → 팀원 1로 재배정).

- save_draft, get_report (#34 1단계, PR #57)
- finalize(tx, ...), reopen(tx, ...) (#64): review.transition()의 T4·T6 트랜잭션 안에서만 부른다.
  리포트 확정·잠금·이전 판 보존 규칙을 이 파일 한 곳에 둔다. 저장소 읽기·쓰기만 하고 audit.log()는 부르지 않는다.

규칙 (계획서 2장·4장·6.1·18.2·18.3):
- 권한: 작성·수정 = "note.write"(배정된 검토자 + 검토 중), 조회 = "case.read". 맨 먼저 require().
- 상태 조건은 require()와 별도로 트랜잭션 안에서 한 번 더 확인한다 (T4와 동시에 저장되는 것을 막음).
- 저장은 run_transaction 안에서 읽기 먼저·쓰기 나중. 트랜잭션 안에서는 audit.log()를 부르지 않는다
  (Firestore가 fn을 다시 실행할 수 있음). 저장이 끝까지 성공한 뒤 밖에서 audit.log(..., "allow").
- 저장 데이터에 "_id"를 넣지 않고 필드 이름에 점(.)을 쓰지 않는다 (#51 prepare_data 규칙).
"""
import logging
import uuid
from datetime import datetime, timezone

from repositories.base import Repository
from services import audit, permissions
from services.errors import NotFound, ValidationError
from services.types import Actor, Status

COLLECTION = "reports"
MAX_FINDINGS = 5000  # 글자 수
MAX_REFERENCES = 20  # 참고 사례 개수 (검색 1회 k=5, 여러 번 고를 수 있음)

logger = logging.getLogger("dermapacs")
_repo: Repository | None = None


def configure(repo: Repository | None) -> None:
    """리포트를 쓸 저장소를 정한다. None이면 설정을 지운다 (테스트용)."""
    global _repo
    _repo = repo


def _get_repo() -> Repository:
    if _repo is None:
        raise RuntimeError("reports.configure(repo)를 먼저 호출해야 합니다.")
    return _repo


def _load_case(repo: Repository, case_id: str) -> dict:
    case = repo.get("cases", case_id)
    if case is None:
        raise NotFound(f"케이스 {case_id}를 찾을 수 없습니다.")
    return case


def _id_list(values, label: str) -> list[str]:
    """문자열 ID 목록으로 바꾼다. 순서는 지키고 중복은 뺀다."""
    if values is None:
        return []
    if isinstance(values, str) or not all(isinstance(v, str) and v.strip() for v in values):
        raise ValidationError(f"{label} 목록 형식이 올바르지 않습니다.")
    return list(dict.fromkeys(v.strip() for v in values))


def _empty(case_id: str) -> dict:
    return {"case_id": case_id, "findings": "", "used_run_ids": [], "reference_image_ids": [],
            "version": 0, "updated_by": None, "updated_at": None,
            "finalized_by": None, "finalized_at": None}


def save_draft(actor: Actor, case_id: str, findings: str,
               used_run_ids: list[str], reference_image_ids: list[str]) -> None:
    """리포트 초안을 저장한다 (같은 케이스에 덮어쓰고 version을 1 올린다).

    소견은 비워 둔 채 저장할 수 있다. 비어 있으면 T4(완료)에서 거부된다 (계획서 4장).
    """
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "note.write", case)

    # 입력 검사 (저장소를 건드리기 전에)
    if not isinstance(findings, str):
        raise ValidationError("소견은 글자로 입력하세요.")
    text = findings.strip()
    if len(text) > MAX_FINDINGS:
        raise ValidationError(f"소견은 {MAX_FINDINGS:,}자까지 쓸 수 있습니다 (지금 {len(text):,}자).")
    runs = _id_list(used_run_ids, "사용한 처리 이력")
    refs = _id_list(reference_image_ids, "참고 사례")
    if len(refs) > MAX_REFERENCES:
        raise ValidationError(f"참고 사례는 {MAX_REFERENCES}개까지 고를 수 있습니다.")
    for run_id in runs:
        run = repo.get("processing_runs", run_id)
        if run is None or run.get("case_id") != case_id:
            raise ValidationError(f"이 케이스의 처리 이력이 아닙니다: {run_id}")
        if run.get("state") != "committed":  # state가 없으면 완료로 보지 않는다 (#57 리뷰)
            raise ValidationError(f"끝나지 않았거나 실패한 처리 이력은 넣을 수 없습니다: {run_id}")

    def write(tx: Repository) -> int:
        # 읽기 먼저
        current = tx.get("cases", case_id)
        if current is None or current.get("status") != Status.IN_REVIEW.value:
            raise ValidationError("검토 중인 케이스에만 리포트를 쓸 수 있습니다.")
        report = tx.get(COLLECTION, case_id)
        if report is not None and report.get("finalized_at") is not None:
            raise ValidationError("확정된 리포트는 고칠 수 없습니다.")
        # 쓰기 나중
        now = datetime.now(timezone.utc)
        fields = {"findings": text, "used_run_ids": runs, "reference_image_ids": refs,
                  "updated_by": actor.uid, "updated_at": now}
        if report is None:
            version = 1
            tx.create(COLLECTION, case_id, {**_empty(case_id), **fields,
                                            "version": version, "created_at": now})
        else:
            version = int(report.get("version", 0)) + 1
            tx.update(COLLECTION, case_id, {**fields, "version": version})
        return version

    version = repo.run_transaction(write)

    try:  # 트랜잭션 밖, 저장이 끝난 뒤
        audit.log(actor, "note.write", f"reports/{case_id}", "allow",
                  reason=f"리포트 초안 저장 (v{version})")
    except Exception:
        logger.exception("감사 로그 기록 실패 (note.write allow, reports/%s)", case_id)


def revisions_col(case_id: str) -> str:
    return f"{COLLECTION}/{case_id}/revisions"


def finalize(tx: Repository, actor: Actor, case_id: str, *, at: datetime | None = None) -> int:
    """T4(검토 중 → 완료) 트랜잭션 안에서 리포트를 확정(잠금)한다. 반환: 리포트의 새 version.

    - tx: review.transition()이 넘기는 트랜잭션에 묶인 저장소. 이 함수는 tx 읽기·쓰기만 한다.
    - 소견이 비었으면(리포트가 없어도) ValidationError → 예외가 트랜잭션 밖으로 나가 전이 전체가 취소된다.
    - at: 전이 시각. transition()이 케이스·events와 같은 시각을 넘긴다 (없으면 지금).
    - Firestore 트랜잭션은 읽기를 먼저 해야 하므로, 이 함수를 트랜잭션의 다른 쓰기보다 먼저 부른다.
    - audit.log()는 부르지 않는다 (fn이 다시 실행될 수 있음). 기록은 transition()이 트랜잭션 밖에서.
    """
    report = tx.get(COLLECTION, case_id)
    if not report or not str(report.get("findings") or "").strip():
        raise ValidationError("리포트 소견을 작성해야 완료할 수 있습니다.")
    version = int(report.get("version") or 0) + 1
    tx.update(COLLECTION, case_id, {"finalized_by": actor.uid,
                                    "finalized_at": at or datetime.now(timezone.utc),
                                    "version": version})
    return version


def reopen(tx: Repository, actor: Actor, case_id: str, *, reason: str = "",
           at: datetime | None = None) -> str | None:
    """T6(완료 → 검토 중) 트랜잭션 안에서 확정된 판을 revisions에 보존하고 잠금을 푼다.

    반환: 만든 revision 문서 ID. 리포트가 없거나 확정되지 않았으면 아무것도 안 하고 None.
    - revision = 그때 리포트 전체 + archived_at·archived_by·reason (reason은 T6 사유)
    - finalize()와 같이 tx 읽기·쓰기만, 다른 쓰기보다 먼저 부르고, audit.log()는 부르지 않는다.
    """
    report = tx.get(COLLECTION, case_id)
    if report is None or report.get("finalized_at") is None:
        return None
    now = at or datetime.now(timezone.utc)
    snapshot = {k: v for k, v in report.items() if k != "_id"}  # prepare_data 규칙: "_id" 빼고 저장
    revision_id = uuid.uuid4().hex
    tx.create(revisions_col(case_id), revision_id,
              {**snapshot, "archived_at": now, "archived_by": actor.uid, "reason": reason})
    tx.update(COLLECTION, case_id, {"finalized_by": None, "finalized_at": None})
    return revision_id


def get_report(actor: Actor, case_id: str) -> dict:
    """케이스의 리포트. 아직 없으면 빈 초안 모양(version 0)을 돌려준다."""
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "case.read", case)
    report = repo.get(COLLECTION, case_id)
    return _empty(case_id) if report is None else {**_empty(case_id), **report}
