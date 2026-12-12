"""P1 대시보드 (계획서 9장). 담당: 팀원 1(틀·관리자·등록 담당자, #60) · 팀원 4(검토자 작업 목록, FR-10, #63).

- 관리자: 상태별 건수, 미배정(접수 상태) 목록.
- 등록 담당자: 내가 접수한 케이스 중 완료 전인 것.
- 검토자: #63 worklist() 자리 (팀원 4).
- 목록·건수는 cases.search_cases()로만 읽는다 (누가 무엇을 보는지는 서비스가 정함, #89 색인 범위 안).
- 행을 누르면 그 케이스가 바로 열린다 (ui.case_nav.case_table, 12/12 PACS형 화면).
- 맨 위에 상태별 건수 5칸.
"""
from zoneinfo import ZoneInfo

import streamlit as st

from services import cases
from services.types import STATUS_LABELS, Status
from ui.case_nav import case_table
from ui.common import STATUS_COLORS, mono, require_actor, show_error

KST = ZoneInfo("Asia/Seoul")


def fetch_all(actor, filters: dict) -> list[dict]:
    """search_cases를 끝 페이지까지 읽는다 (최근 등록순)."""
    found, cursor = [], None
    while True:
        rows, cursor = cases.search_cases(actor, filters, page_size=cases.MAX_PAGE_SIZE, cursor=cursor)
        found += rows
        if cursor is None:
            return found


def table_rows(rows: list[dict]) -> list[dict]:
    def when(value):
        return value.astimezone(KST).strftime("%Y-%m-%d %H:%M") if value is not None else "-"
    return [{"케이스 ID": c.get("case_id") or c["_id"],
             "상태": STATUS_LABELS.get(Status(c["status"]), c["status"]),
             "부위": cases.body_site_label(c.get("body_site")),
             "영상": c.get("image_count", 0),
             "등록일": when(c.get("registered_at"))}
            for c in rows]


def status_counts(rows: list[dict]) -> None:
    """상태별 건수를 한 줄로 (라벨 앞 상태 점, 0건은 흐리게). 상자 다섯 개 대신 (12/12 미니멀)."""
    by = {s: 0 for s in Status}
    for c in rows:
        try:
            by[Status(c["status"])] += 1
        except ValueError:
            pass
    items = "".join(
        f'<div style="display:flex;align-items:baseline;gap:8px;opacity:{1 if by[s] else 0.45};">'
        f'<div style="font-size:0.78rem;color:#8E949B;">'
        f'<span style="display:inline-block;width:6px;height:6px;border-radius:50%;'
        f'background:{STATUS_COLORS[s]};margin-right:6px;vertical-align:middle;"></span>'
        f'{STATUS_LABELS[s]}</div>'
        f'<div style="font-size:1.15rem;">{mono(by[s])}</div></div>'
        for s in Status)
    st.markdown(f'<div style="display:flex;flex-wrap:wrap;gap:8px 32px;padding:2px 0 10px;">{items}</div>',
                unsafe_allow_html=True)


actor = require_actor()
st.title("작업 목록")

if actor.role == "admin":
    try:
        everything = fetch_all(actor, {})
    except Exception as e:
        show_error(e)
        st.stop()
    status_counts(everything)
    unassigned = [c for c in everything if c["status"] == Status.RECEIVED.value]
    st.subheader(f"미배정 케이스 (접수 상태) · {len(unassigned)}건")
    case_table(table_rows(unassigned), "p1_unassigned")

elif actor.role == "registrar":
    try:
        everything = fetch_all(actor, {})
    except Exception as e:
        show_error(e)
        st.stop()
    status_counts(everything)
    mine = [c for c in everything if c["status"] != Status.DONE.value]
    st.subheader(f"내 접수 목록 (완료 전) · {len(mine)}건")
    case_table(table_rows(mine), "p1_mine")

else:  # 검토자: 처리할 업무 / 완료한 업무 (review.worklist, 팀원 4)
    from services import review
    try:
        lists = review.worklist(actor)
    except Exception as e:
        show_error(e)
        st.stop()
    status_counts([*lists["todo"], *lists["done"]])
    todo, done = st.tabs([f"처리할 업무 ({len(lists['todo'])})", f"완료한 업무 ({len(lists['done'])})"])
    with todo:
        case_table(table_rows(lists["todo"]), "p1_todo")
    with done:
        case_table(table_rows(lists["done"]), "p1_done")
