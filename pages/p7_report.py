"""P7 리포트 (FR-12, 계획서 9장). 담당: 팀원 1 (11/29 #34 재배정) · 12/8.

- 케이스는 주소의 ?case_id=로 받는다 (계획서 17.5). 없으면 케이스 ID를 입력받는다.
- 소견·사용한 처리 이력·참고 사례를 reports.save_draft()로 저장한다.
  작성은 note.write(배정된 검토자 + 검토 중)만, 그 외에는 조회만. 입력 칸을 숨기는 것은 화면 편의이고
  거부는 서비스가 한다.
- 참고 사례는 P6 유사 병변 검색(FR-16)에서 고른다. 여기서는 뺄 수만 있다.
- Markdown 다운로드는 저장된 내용 기준이다.
- 확정 버튼·이전 판 보기는 #62(transition) 병합 뒤 (#34 남은 일).
"""
import streamlit as st

from services import cases, reports
from services.types import STATUS_LABELS, Status
from ui.common import BANNER, require_actor, show_error

actor = require_actor()
st.title("리포트")

case_id = (st.query_params.get("case_id") or "").strip()
if not case_id:
    entered = st.text_input("케이스 ID", placeholder="MC-0001")
    if st.button("리포트 열기") and entered.strip():
        st.query_params["case_id"] = entered.strip()
        st.rerun()
    st.stop()

try:
    case = cases.get_case(actor, case_id)
    report = reports.get_report(actor, case_id)
    runs = reports.list_committed_runs(actor, case_id)
    ref_names = reports.reference_names(actor, case_id)
except Exception as e:
    show_error(e)
    st.stop()

st.caption(f"{case_id} · {STATUS_LABELS[Status(case['status'])]} · "
           f"{cases.body_site_label(case.get('body_site'))}")
if report.get("finalized_at"):
    st.success(f"확정된 리포트입니다 ({reports.format_kst(report['finalized_at'])}). 고칠 수 없습니다.")
elif report["version"]:
    st.caption(f"초안 v{report['version']} · 마지막 저장 {reports.format_kst(report.get('updated_at'))}")
else:
    st.caption("아직 저장한 초안이 없습니다.")

labels = {r["_id"]: reports.run_label(r) for r in runs}

if reports.can_write(actor, case, report):
    with st.form(f"p7.form.{case_id}"):
        findings = st.text_area("소견", value=report["findings"], height=200,
                                max_chars=reports.MAX_FINDINGS)
        run_options = list(labels) + [r for r in report["used_run_ids"] if r not in labels]
        used = st.multiselect("사용한 처리 이력", run_options, default=report["used_run_ids"],
                              format_func=lambda r: labels.get(r, r))
        refs = st.multiselect("참고 사례 (P6 유사 병변 검색에서 고름)", report["reference_image_ids"],
                              default=report["reference_image_ids"],
                              format_func=lambda i: reports.reference_label(i, ref_names))
        if st.form_submit_button("초안 저장"):
            try:
                reports.save_draft(actor, case_id, findings, used, refs)
            except Exception as e:
                show_error(e)
            else:
                st.toast("리포트 초안을 저장했습니다.")
                st.rerun()
    if not runs:
        st.caption("완료된 처리 이력이 아직 없습니다. P5 뷰어에서 처리하면 여기서 고를 수 있습니다.")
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

st.download_button("Markdown 다운로드", reports.to_markdown(case, report, runs, banner=BANNER, ref_names=ref_names),
                   file_name=f"{case_id}_report.md", mime="text/markdown")
st.caption("다운로드는 저장된 내용 기준입니다. 고친 내용은 먼저 저장하세요.")

if st.button("케이스 상세로"):
    st.switch_page("pages/p4_case_detail.py", query_params={"case_id": case_id})
