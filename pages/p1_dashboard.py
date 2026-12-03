"""P1 대시보드 (계획서 9장). 담당: 팀원 1(틀·관리자·등록 담당자, #60) · 팀원 4(검토자 작업 목록, FR-10, #63).

- 관리자: 상태별 건수, 미배정(접수 상태) 목록.
- 등록 담당자: 내가 접수한 케이스 중 완료 전인 것.
- 검토자: #63 worklist() 자리 (팀원 4).
- 목록·건수는 cases.search_cases()로만 읽는다 (누가 무엇을 보는지는 서비스가 정함, #89 색인 범위 안).
- 고른 케이스는 주소의 ?case_id=로 P4에 넘긴다 (계획서 17.5).
"""
from zoneinfo import ZoneInfo

import streamlit as st

from services import cases
from services.types import STATUS_LABELS, Status
from ui.common import require_actor, show_error

KST = ZoneInfo("Asia/Seoul")


def fetch_all(actor, filters: dict) -> list[dict]:
    """search_cases를 끝 페이지까지 읽는다 (최근 등록순)."""
    found, cursor = [], None
    while True:
        rows, cursor = cases.search_cases(actor, filters, page_size=cases.MAX_PAGE_SIZE, cursor=cursor)
        found += rows
        if cursor is None:
            return found


def case_table(rows: list[dict], key: str) -> None:
    """케이스 표 + 고르면 P4로 이동."""
    if not rows:
        st.caption("해당하는 케이스가 없습니다.")
        return
    st.dataframe(
        [{"케이스 ID": c["case_id"],
          "상태": STATUS_LABELS.get(Status(c["status"]), c["status"]),
          "부위": cases.body_site_label(c.get("body_site")),
          "영상": c.get("image_count", 0),
          "등록일": c["registered_at"].astimezone(KST).strftime("%Y-%m-%d %H:%M")}
         for c in rows],
        hide_index=True, width="stretch")
    chosen = st.selectbox("열어 볼 케이스", [c["case_id"] for c in rows], key=f"p1.{key}.choice")
    if st.button("케이스 상세 열기", key=f"p1.{key}.open"):
        st.switch_page("pages/p4_case_detail.py", query_params={"case_id": chosen})


actor = require_actor()
st.title("대시보드")

if actor.role == "admin":
    try:
        by_status = {s: fetch_all(actor, {"status": s.value}) for s in Status}
    except Exception as e:
        show_error(e)
        st.stop()
    st.subheader("상태별 건수")
    for col, s in zip(st.columns(len(Status)), Status):
        col.metric(STATUS_LABELS[s], len(by_status[s]))
    unassigned = by_status[Status.RECEIVED]
    st.subheader(f"미배정 케이스 (접수 상태) · {len(unassigned)}건")
    case_table(unassigned, "unassigned")

elif actor.role == "registrar":
    try:
        mine = [c for c in fetch_all(actor, {}) if c["status"] != Status.DONE.value]
    except Exception as e:
        show_error(e)
        st.stop()
    st.subheader(f"내 접수 목록 (완료 전) · {len(mine)}건")
    case_table(mine, "mine")

else:  # 검토자: 처리할 업무 / 완료한 업무 탭은 #63 worklist() (팀원 4)
    from ui.review_panels import worklist_tabs  # 팀원 4
    worklist_tabs(actor)
