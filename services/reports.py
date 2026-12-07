"""요약 리포트 (FR-12). 담당: 팀원 1 (11/29 #34에서 팀원 2 → 팀원 1로 재배정).

- save_draft, get_report (#34 1단계, PR #57)
- list_committed_runs, reference_names, list_revisions, can_write, run_label, reference_label, to_markdown:
  P7 리포트 화면용 (#34)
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
from zoneinfo import ZoneInfo

from repositories.base import Repository
from services import audit, cases, permissions
from services.errors import NotFound, ValidationError
from services.types import STATUS_LABELS, Actor, Status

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


# ── P7 리포트 화면용 (#34) ─────────────────────────────────────────

KST = ZoneInfo("Asia/Seoul")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def list_committed_runs(actor: Actor, case_id: str) -> list[dict]:
    """리포트에 넣을 수 있는 이 케이스의 처리 이력 (state == "committed"), 오래된 것부터.

    processing.list_runs(image_id)(팀원 3)는 영상별이라, P7은 케이스 전체를 여기서 읽는다.
    save_draft()가 받는 used_run_ids와 같은 조건이다. 각 문서에는 query()가 붙인 "_id"(run_id)가 있다.
    """
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "case.read", case)
    runs = repo.query("processing_runs", where=[("case_id", "==", case_id),
                                                ("state", "==", "committed")])
    return sorted(runs, key=lambda r: (r.get("created_at") or _EPOCH, r["_id"]))


ISIC_PREFIX = "ISIC_"


def reference_names(actor: Actor, case_id: str) -> dict[str, str]:
    """리포트 참고 사례의 원본 이름(images.source_name, 예: ISIC_0015719). {image_id: 이름}.

    참고 사례 ID는 보통 P6 검색 대상의 ISIC image_name이라(#35·#36) 그 자체가 이름이므로 찾지 않는다.
    업로드한 영상 ID(IMG-…)만 images 문서에서 찾는다. 이름을 모르면 빈 문자열.
    """
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "case.read", case)
    report = repo.get(COLLECTION, case_id) or {}
    return {i: "" if i.startswith(ISIC_PREFIX) else ((repo.get("images", i) or {}).get("source_name") or "")
            for i in report.get("reference_image_ids") or []}


def reference_label(image_id: str, names: dict[str, str] | None = None) -> str:
    """참고 사례 한 줄. ISIC_…는 그대로(이름이 곧 ID), IMG-…는 "IMG-… (ISIC_…)", 이름을 모르면 ID만."""
    if image_id.startswith(ISIC_PREFIX):
        return image_id
    name = (names or {}).get(image_id)
    return f"{image_id} ({name})" if name else image_id


def list_revisions(actor: Actor, case_id: str) -> list[dict]:
    """재오픈(T6) 때 보존한 이전 판들, 최근 것부터. 각 판에는 그때 리포트 전체 + archived_at·archived_by·reason."""
    repo = _get_repo()
    case = _load_case(repo, case_id)
    permissions.require(actor, "case.read", case)
    revs = repo.query(revisions_col(case_id))
    return sorted(revs, key=lambda r: (r.get("archived_at") or _EPOCH, r["_id"]), reverse=True)


def can_write(actor: Actor, case: dict, report: dict) -> bool:
    """화면에서 입력 칸을 보일지 (note.write 허용 + 확정 전). 실제 거부는 save_draft()가 한다."""
    return (permissions._deny_reason(actor, "note.write", case) is None
            and report.get("finalized_at") is None)


def format_kst(dt: datetime | None) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M") if dt else ""


def run_label(run: dict) -> str:
    """처리 이력 한 줄: run_id 앞 8자리 · 알고리즘 버전 · 영상 · 시각 (없는 값은 뺀다)."""
    algo = " ".join(str(run[k]) for k in ("algorithm", "version") if run.get(k))
    parts = [run.get("_id", "")[:8], algo, run.get("image_id") or "", format_kst(run.get("created_at"))]
    return " · ".join(p for p in parts if p)


def to_markdown(case: dict, report: dict, runs: list[dict] | None = None, *, banner: str,
                ref_names: dict[str, str] | None = None) -> str:
    """다운로드용 Markdown (저장된 리포트 기준).

    runs는 used_run_ids를 설명할 처리 이력 문서들, ref_names는 reference_names()의 결과.
    banner는 화면 안내 문구(ui.common.BANNER)를 그대로 받는다 — 문구는 한 곳에만 둔다.
    """
    case_id = report.get("case_id") or case.get("case_id", "")
    by_id = {r["_id"]: r for r in runs or []}
    status = case.get("status", "")
    try:
        status_text = STATUS_LABELS[Status(status)]
    except ValueError:
        status_text = status
    if report.get("finalized_at"):
        state = f"확정 ({format_kst(report['finalized_at'])}, {report.get('finalized_by') or ''})"
    elif report.get("version"):
        state = f"초안 v{report['version']} ({format_kst(report.get('updated_at'))} 저장)"
    else:
        state = "아직 저장하지 않음"

    lines = [
        f"# 요약 리포트 {case_id}",
        "",
        f"> {banner}",
        "",
        f"- 검사 구분: {cases.EXAM_TYPES.get(case.get('exam_type'), case.get('exam_type') or '')}",
        f"- 부위: {cases.body_site_label(case.get('body_site'))}",
        f"- 케이스 상태: {status_text}",
        f"- 리포트: {state}",
        "",
        "## 소견",
        "",
        (report.get("findings") or "").strip() or "(아직 작성하지 않음)",
        "",
        "## 사용한 처리 이력",
        "",
    ]
    used = report.get("used_run_ids") or []
    lines += [f"- {run_label(by_id[r]) if r in by_id else r}" for r in used] or ["- 없음"]
    lines += ["", "## 참고 사례", ""]
    lines += [f"- {reference_label(i, ref_names)}" for i in report.get("reference_image_ids") or []] or ["- 없음"]
    return "\n".join(lines) + "\n"
