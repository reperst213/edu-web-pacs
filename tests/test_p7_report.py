"""P7 리포트 화면(#34)과 화면용 reports 함수 테스트. 서비스·권한은 진짜, 저장소는 MemoryRepository."""
from datetime import datetime, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from repositories.memory_repo import MemoryRepository
from services import audit, cases, reports, review
from services.errors import PermissionDenied
from services.types import Actor
from ui.common import BANNER

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "p7_report.py")
REG = Actor(uid="u-reg", role="registrar", email="reg@x.test")
REV = Actor(uid="u-rev", role="reviewer", email="rev@x.test")
OTHER_REV = Actor(uid="u-rev2", role="reviewer", email="rev2@x.test")
ADMIN = Actor(uid="u-adm", role="admin", email="adm@x.test")
CASE = "MC-0001"
T0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)  # KST 10:00


@pytest.fixture
def repo():
    r = MemoryRepository()
    for svc in (cases, reports, audit, review):
        svc.configure(r)
    r.create("cases", CASE, {
        "case_id": CASE, "exam_type": "dermoscopy", "body_site": "torso",
        "registered_by": REG.uid, "registered_at": T0, "assignee_uid": REV.uid,
        "status": "IN_REVIEW", "version": 3, "image_count": 1, "is_mock": True})
    r.create("processing_runs", "run-b", {"case_id": CASE, "state": "committed", "algorithm": "A1",
                                          "version": "0.1", "image_id": "IMG-1", "created_at": T0})
    r.create("processing_runs", "run-a", {"case_id": CASE, "state": "committed", "image_id": "IMG-1"})
    r.create("processing_runs", "run-p", {"case_id": CASE, "state": "pending"})
    r.create("processing_runs", "run-x", {"case_id": "MC-0002", "state": "committed"})
    yield r
    for svc in (cases, reports, audit, review):
        svc.configure(None)


def set_status(repo, status):
    repo.update("cases", CASE, {"status": status})


def finalize(repo):
    repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T0))


# ── 화면용 함수 ────────────────────────────────────────────────

def test_list_committed_runs_only_this_case_oldest_first(repo):
    runs = reports.list_committed_runs(REV, CASE)
    assert [r["_id"] for r in runs] == ["run-a", "run-b"]  # 시각 없는 것이 먼저, pending·다른 케이스 제외


def test_list_committed_runs_needs_case_read(repo):
    with pytest.raises(PermissionDenied):
        reports.list_committed_runs(OTHER_REV, CASE)


@pytest.mark.parametrize("actor,status,finalized,expected", [
    (REV, "IN_REVIEW", False, True),
    (REV, "IN_REVIEW", True, False),   # 확정 뒤에는 못 고침
    (REV, "ASSIGNED", False, False),   # 검토 중이 아님
    (OTHER_REV, "IN_REVIEW", False, False),
    (REG, "IN_REVIEW", False, False),
    (ADMIN, "IN_REVIEW", False, False),
])
def test_can_write(actor, status, finalized, expected):
    case = {"case_id": CASE, "registered_by": REG.uid, "assignee_uid": REV.uid, "status": status}
    report = {"finalized_at": T0 if finalized else None}
    assert reports.can_write(actor, case, report) is expected


def test_run_label_skips_missing_values():
    assert reports.run_label({"_id": "abcdef1234", "algorithm": "A1", "version": "0.1",
                              "image_id": "IMG-1", "created_at": T0}) == \
        "abcdef12 · A1 0.1 · IMG-1 · 2026-12-03 10:00"
    assert reports.run_label({"_id": "abcdef1234"}) == "abcdef12"


def test_markdown_has_disclaimer_findings_runs_and_references(repo):
    repo.create("images", "IMG-ref-1", {"case_id": "MC-0009", "source_name": "ISIC_0015719"})
    reports.save_draft(REV, CASE, "경계가 불규칙함", ["run-b"], ["IMG-ref-1", "IMG-ref-2"])
    case = repo.get("cases", CASE)
    md = reports.to_markdown(case, reports.get_report(REV, CASE), reports.list_committed_runs(REV, CASE),
                             banner=BANNER, ref_names=reports.reference_names(REV, CASE))
    assert md.startswith(f"# 요약 리포트 {CASE}\n")
    assert f"> {BANNER}\n" in md  # 화면과 같은 문구 (ui.common.BANNER 한 곳)
    assert "- 부위: 몸통" in md and "- 케이스 상태: 검토 중" in md and "초안 v1" in md
    assert "## 소견\n\n경계가 불규칙함\n" in md
    assert "- run-b · A1 0.1 · IMG-1 · 2026-12-03 10:00" in md
    assert "## 참고 사례\n\n- IMG-ref-1 (ISIC_0015719)\n- IMG-ref-2\n" in md  # 이름 모르면 ID만


def test_markdown_empty_and_finalized(repo):
    case = repo.get("cases", CASE)
    md = reports.to_markdown(case, reports.get_report(REV, CASE), banner=BANNER)
    assert "아직 저장하지 않음" in md and "(아직 작성하지 않음)" in md
    assert md.count("- 없음") == 2

    reports.save_draft(REV, CASE, "소견", [], [])
    finalize(repo)
    md = reports.to_markdown(case, reports.get_report(REV, CASE), banner=BANNER)
    assert f"- 리포트: 확정 (2026-12-03 10:00, {REV.uid})" in md


def test_reference_names_and_label(repo):
    repo.create("images", "IMG-ref-1", {"case_id": "MC-0009", "source_name": "ISIC_0015719"})
    reports.save_draft(REV, CASE, "", [], ["IMG-ref-1", "IMG-gone"])
    assert reports.reference_names(REV, CASE) == {"IMG-ref-1": "ISIC_0015719", "IMG-gone": ""}
    assert reports.reference_label("IMG-ref-1", {"IMG-ref-1": "ISIC_0015719"}) == "IMG-ref-1 (ISIC_0015719)"
    assert reports.reference_label("IMG-gone", {"IMG-gone": ""}) == "IMG-gone"
    with pytest.raises(PermissionDenied):
        reports.reference_names(OTHER_REV, CASE)


# ── 화면 (AppTest) ─────────────────────────────────────────────

def open_page(actor=REV, case_id=CASE) -> AppTest:
    at = AppTest.from_file(PAGE, default_timeout=20)
    if actor is not None:
        at.session_state["auth.actor"] = actor
    if case_id:
        at.query_params["case_id"] = case_id
    return at.run()


def button(at, label):
    return next(b for b in at.button if b.label == label)


def multiselect(at, label):
    return next(m for m in at.multiselect if m.label.startswith(label))


def test_needs_login(repo):
    at = open_page(actor=None)
    assert any("로그인" in w.value for w in at.warning)


def test_without_case_id_asks_for_it(repo):
    at = open_page(case_id=None)
    assert not at.exception
    assert at.text_input[0].label == "케이스 ID"
    at.text_input[0].input(CASE)
    button(at, "리포트 열기").click().run()
    assert at.query_params["case_id"] == CASE
    assert at.title[0].value == "리포트" and not at.exception


def test_case_id_input_stays_and_switches_case(repo):
    repo.create("cases", "MC-0002", {
        "case_id": "MC-0002", "exam_type": "dermoscopy", "body_site": "lower extremity",
        "registered_by": REG.uid, "registered_at": T0, "assignee_uid": REV.uid,
        "status": "IN_REVIEW", "version": 1, "image_count": 0, "is_mock": True})
    at = open_page()
    box = next(t for t in at.text_input if t.label == "케이스 ID")
    assert box.value == CASE                                   # 연 뒤에도 입력칸이 남고 지금 ID가 들어 있음
    box.input("MC-0002")
    button(at, "리포트 열기").click().run()
    assert not at.exception
    assert at.query_params["case_id"] == "MC-0002"
    assert any(c.value.startswith("MC-0002 · ") for c in at.caption)
    assert next(t for t in at.text_input if t.label == "케이스 ID").value == "MC-0002"


def test_assigned_reviewer_writes_and_saves(repo):
    at = open_page()
    assert not at.exception
    assert multiselect(at, "사용한 처리 이력").options == [  # committed만, 표시명은 run_label
        "run-a · IMG-1", "run-b · A1 0.1 · IMG-1 · 2026-12-03 10:00"]
    at.text_area[0].input("경계가 불규칙함")
    multiselect(at, "사용한 처리 이력").select("run-b")
    button(at, "초안 저장").click().run()  # 폼 제출
    assert not at.exception and not at.error
    saved = repo.get("reports", CASE)
    assert saved["findings"] == "경계가 불규칙함" and saved["used_run_ids"] == ["run-b"]
    assert any("초안 v1" in c.value for c in at.caption)


def test_registrar_reads_only(repo):
    repo.create("images", "IMG-ref-1", {"case_id": "MC-0009", "source_name": "ISIC_0015719"})
    reports.save_draft(REV, CASE, "소견 본문", [], ["IMG-ref-1"])
    at = open_page(REG)
    assert not at.exception
    assert len(at.text_area) == 0 and len(at.multiselect) == 0
    texts = [t.value for t in at.text]
    assert "소견 본문" in texts and "- IMG-ref-1 (ISIC_0015719)" in texts
    assert any("배정된 검토자" in c.value for c in at.caption)


def test_reviewer_cannot_write_when_not_in_review(repo):
    set_status(repo, "ASSIGNED")
    at = open_page()
    assert len(at.text_area) == 0


def test_finalized_report_is_read_only(repo):
    reports.save_draft(REV, CASE, "확정할 소견", [], [])
    finalize(repo)
    at = open_page()
    assert len(at.text_area) == 0
    assert any("확정된 리포트" in s.value for s in at.success)


def test_other_reviewer_sees_permission_error(repo):
    at = open_page(OTHER_REV)
    assert any("배정된 검토자" in e.value for e in at.error)
    assert len(at.text_area) == 0


def test_unknown_case_shows_error(repo):
    at = open_page(case_id="MC-9999")
    assert any("찾을 수 없습니다" in e.value for e in at.error)


# ── #34 남은 일: ISIC 참고 사례, 이전 판, 확정 버튼 ─────────────────

T_REOPEN = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)  # KST 11:00


def test_isic_reference_id_is_its_own_name(repo):
    repo.create("images", "ISIC_0015719", {"source_name": "다른 이름"})  # 찾지 않으므로 무시됨
    reports.save_draft(REV, CASE, "", [], ["ISIC_0015719", "IMG-x"])
    names = reports.reference_names(REV, CASE)
    assert names == {"ISIC_0015719": "", "IMG-x": ""}
    assert reports.reference_label("ISIC_0015719", names) == "ISIC_0015719"
    md = reports.to_markdown(repo.get("cases", CASE), reports.get_report(REV, CASE), banner=BANNER, ref_names=names)
    assert "- ISIC_0015719\n- IMG-x\n" in md


def make_revisions(repo, n=2):
    """확정 → 재오픈을 n번 해서 이전 판을 만든다 (판마다 소견이 다름)."""
    for i in range(1, n + 1):
        reports.save_draft(REV, CASE, f"소견 {i}", ["run-b"], ["ISIC_000000{i}"])
        repo.run_transaction(lambda tx: reports.finalize(tx, REV, CASE, at=T0))
        repo.run_transaction(lambda tx, i=i: reports.reopen(tx, ADMIN, CASE, reason=f"사유 {i}",
                                                            at=T_REOPEN.replace(hour=2 + i)))


def test_list_revisions_newest_first_and_needs_case_read(repo):
    make_revisions(repo)
    revs = reports.list_revisions(REG, CASE)
    assert [(r["findings"], r["reason"]) for r in revs] == [("소견 2", "사유 2"), ("소견 1", "사유 1")]
    with pytest.raises(PermissionDenied):
        reports.list_revisions(OTHER_REV, CASE)


def test_page_shows_revisions(repo):
    make_revisions(repo)
    at = open_page(REG)
    assert not at.exception
    assert any("이전 판 · 2개" in h.value for h in at.subheader)
    labels = [e.label for e in at.expander]
    assert len(labels) == 2 and "사유 2" in labels[0] and "확정 2026-12-03 10:00" in labels[0]
    assert "소견 2" in [t.value for t in at.text]


def confirm_button(at):
    return next((b for b in at.button if b.label == "리포트 확정 · 검토 완료"), None)


def test_reviewer_confirms_and_case_is_done(repo):
    reports.save_draft(REV, CASE, "경계가 불규칙함", ["run-b"], [])
    at = open_page()
    confirm_button(at).click().run()
    assert not at.exception and not at.error
    assert repo.get("cases", CASE)["status"] == "DONE"
    assert repo.get("reports", CASE)["finalized_by"] == REV.uid
    assert any("확정된 리포트" in x.value for x in at.success)
    assert confirm_button(at) is None and len(at.text_area) == 0


def test_confirm_without_committed_run_shows_service_reason(repo):
    for run_id in ("run-a", "run-b"):
        repo.update("processing_runs", run_id, {"state": "failed"})
    reports.save_draft(REV, CASE, "소견", [], [])
    at = open_page()
    confirm_button(at).click().run()
    assert [e.value for e in at.error] == ["처리 이력이 1건 이상 있어야 완료할 수 있습니다."]
    assert repo.get("cases", CASE)["status"] == "IN_REVIEW"


def test_confirm_without_findings_shows_service_reason(repo):
    at = open_page()
    confirm_button(at).click().run()
    assert [e.value for e in at.error] == ["리포트 소견을 작성해야 완료할 수 있습니다."]
    assert repo.get("cases", CASE)["status"] == "IN_REVIEW"


def test_confirm_conflict_shows_notice_and_reloads(repo):
    reports.save_draft(REV, CASE, "소견", ["run-b"], [])
    at = open_page()
    repo.update("cases", CASE, {"version": 4})  # 화면을 연 뒤 다른 사람이 바꿈
    confirm_button(at).click().run()
    assert any("다른 사용자가 먼저 변경" in w.value and "새로 읽었습니다" in w.value for w in at.warning)
    assert repo.get("cases", CASE)["status"] == "IN_REVIEW"
    confirm_button(at).click().run()  # 새로 읽은 version으로 다시
    assert repo.get("cases", CASE)["status"] == "DONE"


@pytest.mark.parametrize("actor", [REG, ADMIN])
def test_no_confirm_button_for_others(repo, actor):
    at = open_page(actor)
    assert confirm_button(at) is None
