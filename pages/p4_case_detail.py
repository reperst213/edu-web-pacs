"""P4 케이스 상세 (계획서 9장). 담당: 팀원 4 · 12/5 (메모 패널은 팀원 1의 ui/notes_panel.py, #43).

주소 ?case_id=MC-0001 로 케이스를 받는다 (P1·P2에서 ui.review_panels.open_case()로 이동).
"""
import streamlit as st

from services import review
from services.errors import AppError
from ui.common import require_actor, show_error
from ui.review_panels import event_history, fmt_time, status_buttons, status_label

actor = require_actor()
st.title("케이스 상세")

case_id = st.text_input("케이스 ID", value=st.query_params.get("case_id", ""),
                        placeholder="MC-0001", key="review.case_input").strip()
if not case_id:
    st.info("대시보드나 케이스 검색에서 케이스를 고르거나, 케이스 ID를 입력하세요.")
    st.stop()
st.query_params["case_id"] = case_id

flash = st.session_state.pop("review.flash", None)
if flash:
    st.success(flash)

try:
    case = review.load_case(actor, case_id)
except AppError as e:
    show_error(e)
    st.stop()

info, actions = st.columns([3, 2])
with info:
    st.subheader(case_id)
    st.markdown(
        f"- 상태: **{status_label(case.get('status'))}** · version {case.get('version')}\n"
        f"- 담당 검토자: {case.get('assignee_uid') or '미배정'}\n"
        f"- 검사 구분: {case.get('exam_type') or '-'} · 부위: {case.get('body_site') or '부위 미상'}\n"
        f"- 등록: {case.get('registered_by') or '-'} · {fmt_time(case.get('registered_at'))}\n"
        f"- 영상: {case.get('image_count', '-')}장"
    )
with actions:
    st.subheader("상태 변경")
    try:
        status_buttons(actor, case)
    except Exception as e:
        show_error(e)

st.subheader("변경 이력")
event_history(actor, case_id)

st.subheader("영상")
st.caption("준비 중 · 영상 썸네일 (images 서비스, 팀원 2)")

try:
    from ui.notes_panel import notes_panel  # 팀원 1 (#43)
except ImportError:
    st.subheader("메모")
    st.caption("준비 중 · 메모 패널 (#43)")
else:
    notes_panel(actor, case_id, case_status=case["status"])  # "메모" 제목은 패널이 그린다
