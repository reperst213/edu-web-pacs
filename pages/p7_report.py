"""P7 리포트 (FR-12, 계획서 9장). 담당: 팀원 1 (11/29 #34 재배정) · 12/8.

- 케이스는 ui.case_nav.current_case() (주소 → 이번 세션에 연 케이스), 맨 위는 공통 케이스 바 (12/12 PACS형).
  다른 케이스는 케이스 바의 이전·다음이나 목록에서 연다.
- 소견·사용한 처리 이력·참고 사례를 reports.save_draft()로 저장한다.
  작성은 note.write(배정된 검토자 + 검토 중)만, 그 외에는 조회만. 입력 칸을 숨기는 것은 화면 편의이고
  거부는 서비스가 한다.
- 참고 사례는 P6 유사 병변 검색(FR-16)에서 고른다. 여기서는 뺄 수만 있다.
- Markdown 다운로드는 저장된 내용 기준이다.
- 확정: review.allowed_targets()에 완료가 있으면(배정된 검토자 + 검토 중) 버튼을 보이고
  review.transition(DONE)을 부른다. 처리 이력·소견 조건은 서비스가 확인하고 거부 문장을 그대로 보인다.
  version은 지난 화면에 보여 준 값을 넘기고, 충돌이면 안내 후 새로 읽는다 (P8과 같은 방식).
- 이전 판: 재오픈(T6) 때 보존한 reports/{case_id}/revisions, 최근 것부터.
"""
import streamlit as st

from services import cases, processing, reports, review
from services.errors import ConcurrentUpdate
from services.types import Status
from ui.case_nav import case_bar, current_case
from ui.common import BANNER, require_actor, run_text, show_error

actor = require_actor()
case_id = current_case()

NOTICE = f"auth.p7_notice.{case_id}"
SEEN = f"auth.p7_seen_version.{case_id}"  # 지난 화면에 보여 준 케이스 version
if NOTICE in st.session_state:
    st.warning(st.session_state.pop(NOTICE) + " (화면을 새로 읽었습니다)")

try:
    case = cases.get_case(actor, case_id)
    report = reports.get_report(actor, case_id)
    runs = reports.list_committed_runs(actor, case_id)
    ref_names = reports.reference_names(actor, case_id)
    revisions = reports.list_revisions(actor, case_id)
except Exception as e:
    show_error(e)
    st.stop()
seen_version = st.session_state.get(SEEN, case["version"])
st.session_state[SEEN] = case["version"]

case_bar(actor, case, "리포트")
if report.get("finalized_at"):
    st.success(f"확정된 리포트입니다 ({reports.format_kst(report['finalized_at'])}). 고칠 수 없습니다.")
elif report["version"]:
    st.caption(f"초안 v{report['version']} · 마지막 저장 {reports.format_kst(report.get('updated_at'))}")
else:
    st.caption("아직 저장한 초안이 없습니다.")

try:
    image_names = {d["_id"]: d.get("source_name") or d["_id"]
                   for d in processing.list_case_images(actor, case_id)}
except Exception:
    image_names = {}
labels = {r["_id"]: run_text(r, image_names) for r in runs}

if reports.can_write(actor, case, report):
    with st.form(f"p7.form.{case_id}"):
        findings = st.text_area("소견", value=report["findings"], height=200,
                                max_chars=reports.MAX_FINDINGS)
        run_options = list(labels) + [r for r in report["used_run_ids"] if r not in labels]
        if run_options:
            used = st.multiselect("사용한 처리 이력", run_options, default=report["used_run_ids"],
                                  format_func=lambda r: labels.get(r, r), placeholder="처리 이력 고르기")
        else:  # 빈 목록이면 Streamlit이 영어 안내(No options to select)를 띄운다
            used = []
            st.caption("사용한 처리 이력 · 아직 없음 — 뷰어에서 처리하면 여기서 고를 수 있습니다.")
        if report["reference_image_ids"]:
            refs = st.multiselect("참고 사례 (P6 유사 병변 검색에서 고름)", report["reference_image_ids"],
                                  default=report["reference_image_ids"],
                                  format_func=lambda i: reports.reference_label(i, ref_names))
        else:
            refs = []
            st.caption("참고 사례 · 아직 없음 — 유사 병변 탭에서 고르면 여기에 들어옵니다.")
        if st.form_submit_button("초안 저장"):
            try:
                reports.save_draft(actor, case_id, findings, used, refs)
            except Exception as e:
                show_error(e)
            else:
                st.toast("리포트 초안을 저장했습니다.")
                st.rerun()
else:
    st.subheader("소견")
    st.text(report["findings"] or "(아직 작성하지 않음)")  # 사용자가 쓴 글은 Markdown으로 해석하지 않는다
    st.subheader("사용한 처리 이력")
    for r in report["used_run_ids"] or ["없음"]:
        st.text(f"- {labels.get(r, r)}")
    st.subheader("참고 사례")
    for i in report["reference_image_ids"] or ["없음"]:
        st.text(f"- {reports.reference_label(i, ref_names)}")
    if not report.get("finalized_at"):
        st.caption("작성은 배정된 검토자가 '검토 중' 상태에서만 할 수 있습니다.")

if Status.DONE in review.allowed_targets(actor, case):
    st.subheader("확정")
    st.caption("저장된 초안으로 확정하고 케이스를 완료합니다. 확정한 리포트는 고칠 수 없습니다 (재오픈은 관리자).")
    if st.button("리포트 확정 · 검토 완료", type="primary"):
        try:
            review.transition(actor, case_id, Status.DONE, seen_version)
        except ConcurrentUpdate as e:
            st.session_state[NOTICE] = e.message
            st.session_state.pop(SEEN, None)
            st.rerun()
        except Exception as e:
            show_error(e)  # 처리 이력·소견 없음 등은 서비스 문장 그대로
        else:
            st.session_state.pop(SEEN, None)
            st.toast("리포트를 확정하고 케이스를 완료했습니다.")
            st.rerun()

st.download_button("Markdown 다운로드", reports.to_markdown(case, report, runs, banner=BANNER, ref_names=ref_names),
                   file_name=f"{case_id}_report.md", mime="text/markdown")
st.caption("다운로드는 저장된 내용 기준입니다. 고친 내용은 먼저 저장하세요.")

if revisions:  # 0개면 제목도 그리지 않는다 (빈 정보)
    st.subheader(f"이전 판 · {len(revisions)}개")
for rev in revisions:
    title = (f"v{rev.get('version', '?')} · 확정 {reports.format_kst(rev.get('finalized_at'))} · "
             f"재오픈 {reports.format_kst(rev.get('archived_at'))} ({rev.get('reason') or '사유 없음'})")
    with st.expander(title):
        st.text(rev.get("findings") or "(소견 없음)")
        st.caption("사용한 처리 이력: " + (", ".join(labels.get(r, r) for r in rev.get("used_run_ids") or [])
                                         or "없음"))
        st.caption("참고 사례: " + (", ".join(reports.reference_label(i, ref_names)
                                          for i in rev.get("reference_image_ids") or []) or "없음"))
