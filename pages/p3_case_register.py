"""P3 케이스 등록 (FR-01·02, 계획서 9장). 담당: 팀원 2.

- 새 케이스: 검사 정보(검사 구분·부위) + 여러 영상 → create_case 후 파일마다 upload_image, 파일별 성공·실패 표
- 기존 케이스에 영상 추가: 접수·보완 요청 상태인 내 케이스 (보완 요청 뒤 다시 올릴 때)
- 권한·상태·형식 검사는 서비스가 한다. 검토자에게 폼을 숨기는 것은 편의일 뿐이다.
- 처리 부분은 ui/case_register.py (Streamlit 없이 테스트)
"""
import streamlit as st

from services import cases
from services.types import STATUS_LABELS, Status
from ui.case_nav import P3, open_case
from ui.case_register import count_results, register_case, upload_files
from ui.common import require_actor, show_error

FILE_TYPES = ["dcm", "png", "jpg", "jpeg"]
RESULT_KEY = "p3.result"

actor = require_actor()
st.title("케이스 등록")

if actor.role not in ("registrar", "admin"):
    st.info("케이스 등록은 등록 담당자와 관리자만 할 수 있습니다.")
    st.stop()

st.caption("DICOM(.dcm)·PNG·JPEG, 파일당 10MB까지 올릴 수 있습니다. 잘못된 파일은 사유와 함께 아래 표에 나옵니다.")
tab_new, tab_add = st.tabs(["새 케이스", "기존 케이스에 영상 추가"])

# ── 새 케이스 ────────────────────────────────────────────
with tab_new:
    with st.form("p3.new", clear_on_submit=True):
        c1, c2 = st.columns(2)
        exam_type = c1.selectbox("검사 구분", list(cases.EXAM_TYPES), format_func=cases.EXAM_TYPES.get)
        body_site = c2.selectbox("부위", list(cases.BODY_SITES), format_func=cases.body_site_label)
        new_files = st.file_uploader("영상 (여러 개 선택 가능)", type=FILE_TYPES,
                                     accept_multiple_files=True, key="p3.new.files")
        new_submitted = st.form_submit_button("케이스 등록", type="primary")
    if new_submitted:
        if not new_files:
            st.warning("영상을 하나 이상 선택하세요.")
        else:
            with st.spinner(f"케이스를 만들고 영상 {len(new_files)}개를 올리는 중입니다..."):
                try:
                    case_id, rows = register_case(actor, exam_type, body_site,
                                                  [(f.name, f.getvalue()) for f in new_files])
                    st.session_state[RESULT_KEY] = {"case_id": case_id, "rows": rows, "new": True}
                except Exception as e:
                    show_error(e)

# ── 기존 케이스에 영상 추가 ──────────────────────────────
with tab_add:
    open_cases: list[dict] = []
    try:
        for status in (Status.RECEIVED, Status.NEEDS_REWORK):
            found, _ = cases.search_cases(actor, {"status": status.value}, page_size=100)
            open_cases += found
    except Exception as e:
        show_error(e)

    if not open_cases:
        st.info("영상을 더 올릴 수 있는 케이스(접수·보완 요청)가 없습니다.")
    else:
        labels = {c["case_id"]: (f"{c['case_id']} · {STATUS_LABELS[Status(c['status'])]} · "
                                 f"{cases.body_site_label(c.get('body_site', ''))} · 영상 {c.get('image_count', 0)}장")
                  for c in open_cases}
        with st.form("p3.add", clear_on_submit=True):
            target = st.selectbox("케이스", list(labels), format_func=labels.get)
            add_files = st.file_uploader("영상 (여러 개 선택 가능)", type=FILE_TYPES,
                                         accept_multiple_files=True, key="p3.add.files")
            add_submitted = st.form_submit_button("영상 올리기", type="primary")
        if add_submitted:
            if not add_files:
                st.warning("영상을 하나 이상 선택하세요.")
            else:
                with st.spinner(f"영상 {len(add_files)}개를 올리는 중입니다..."):
                    rows = upload_files(actor, target, [(f.name, f.getvalue()) for f in add_files])
                st.session_state[RESULT_KEY] = {"case_id": target, "rows": rows, "new": False}

# ── 결과 ─────────────────────────────────────────────────
result = st.session_state.get(RESULT_KEY)
if result:
    ok, failed = count_results(result["rows"])
    head = f"케이스 {result['case_id']}를 만들었습니다. " if result["new"] else f"케이스 {result['case_id']}: "
    (st.success if failed == 0 else st.warning)(f"{head}영상 {ok}개 성공, {failed}개 실패")
    st.dataframe(result["rows"], hide_index=True, width="stretch")
    if st.button(f"{result['case_id']} 열기 →", type="primary"):
        open_case(result["case_id"], [result["case_id"]], P3)
