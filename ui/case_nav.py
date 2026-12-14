"""케이스 열기·유지·이동 (디자인 캔버스 "케이스 바", 12/12). 담당: 팀원 1.

사용성 원칙
- 표의 행을 누르면 그 케이스가 바로 열린다 (case_table). "열어 볼 케이스" 선택 상자는 쓰지 않는다.
- 케이스를 한 번 열면 개요·뷰어·유사 병변·리포트를 오가도, 뒤로 가기를 눌러도 같은 케이스가 유지된다.
  케이스 ID는 주소 ?case_id= → 이번 세션에 마지막으로 연 케이스 순서로 찾는다 (current_case).
- 케이스 화면(P4~P7)은 사이드바에 없고, 케이스 바의 탭으로만 오간다 (app.py).
- 표 칸에 링크를 넣지 않는다: Streamlit 링크는 새 탭으로 열리고, 새 탭은 로그인이 풀린 세션이다.

session_state 키는 auth. 접두어 (README 규칙, 로그아웃하면 함께 지워짐).
"""
import html

import streamlit as st

from services.types import Actor

P1 = "pages/p1_dashboard.py"
P2 = "pages/p2_case_search.py"
P3 = "pages/p3_case_register.py"
P4 = "pages/p4_case_detail.py"
P5 = "pages/p5_viewer.py"
P6 = "pages/p6_similar_search.py"
P7 = "pages/p7_report.py"
P8 = "pages/p8_admin.py"
P9 = "pages/p9_ai_segmentation.py"
CASE_TABS = [("개요", P4), ("뷰어 · 처리", P5), ("AI 분할", P9), ("유사 병변", P6), ("리포트", P7)]
ORIGIN_LABELS = {P1: "작업 목록으로", P2: "케이스 검색으로", P3: "케이스 등록으로"}

CURRENT = "auth.case.current"   # 지금 열린 케이스 ID
CASE_LIST = "auth.case.list"    # 그 케이스를 연 표의 ID 순서 (이전·다음 케이스)
ORIGIN = "auth.case.origin"     # 돌아갈 화면 (P1·P2, 등록 직후면 P3)


def open_case(case_id: str, ids: list[str] | None = None, origin: str | None = None,
              page: str = P4) -> None:
    """케이스를 열고 기억한 뒤 page로 이동한다 (기본 P4 개요)."""
    st.session_state[CURRENT] = case_id
    if ids is not None:
        st.session_state[CASE_LIST] = list(ids)
    if origin is not None:
        st.session_state[ORIGIN] = origin
    st.switch_page(page, query_params={"case_id": case_id})


def current_case() -> str:
    """지금 화면의 케이스 ID. 주소 → 세션 순서로 찾고, 둘 다 없으면 안내 후 멈춘다 (입력칸을 띄우지 않음)."""
    from_url = (st.query_params.get("case_id") or "").strip()
    if from_url:
        st.session_state[CURRENT] = from_url
        return from_url
    remembered = st.session_state.get(CURRENT)
    if remembered:
        st.query_params["case_id"] = remembered  # 주소에도 남겨 뒤로 가기·공유가 같은 케이스를 가리키게
        return remembered
    st.info("열린 케이스가 없습니다. 작업 목록이나 케이스 검색에서 케이스를 고르세요.")
    if st.button("작업 목록으로", type="primary"):
        st.switch_page(P1)
    st.stop()


def case_table(rows: list[dict], key: str, origin: str = P1, id_col: str = "케이스 ID") -> None:
    """행을 누르면 바로 그 케이스를 여는 표.

    선택 상태가 남아 있으면 목록으로 돌아올 때마다 다시 열리므로, 열 때마다 표 key를 바꿔 선택을 비운다.
    """
    if not rows:
        st.caption("해당하는 케이스가 없습니다.")
        return
    gen_key = f"auth.table_gen.{key}"
    gen = st.session_state.get(gen_key, 0)
    # 행 선택 칸뿐 아니라 아무 칸이나 눌러도 열리게 셀 선택도 켠다 (single-row만이면 칸을 눌러도 반응이 없음)
    height = 38 + 35 * min(len(rows), 20)  # 20행까지는 표 안 스크롤 없이 다 보이게 (쪽 넘김과 이중 스크롤 방지)
    event = st.dataframe(rows, hide_index=True, width="stretch", height=height, on_select="rerun",
                         selection_mode=["single-row", "single-cell"], key=f"auth.table.{key}.{gen}")
    picked = _picked_row(event)
    if picked is not None:
        st.session_state[gen_key] = gen + 1
        open_case(rows[picked][id_col], [r[id_col] for r in rows], origin)
    st.caption("행을 누르면 그 케이스가 열립니다.")


def _picked_row(event) -> int | None:
    """표에서 눌린 행 번호. 행 선택(rows)이 먼저, 없으면 눌린 칸(cells)의 행."""
    selection = getattr(event, "selection", None) if event else None
    if not selection:
        return None
    rows = list(getattr(selection, "rows", None) or [])
    if rows:
        return rows[0]
    cells = list(getattr(selection, "cells", None) or [])
    return cells[0][0] if cells else None


def _neighbors(case_id: str) -> tuple[str | None, str | None, int, int]:
    ids = st.session_state.get(CASE_LIST) or []
    if case_id not in ids:
        return None, None, 0, 0
    i = ids.index(case_id)
    return (ids[i - 1] if i > 0 else None, ids[i + 1] if i + 1 < len(ids) else None, i + 1, len(ids))


def _actions(actor: Actor, case: dict) -> None:
    """상태 버튼 칸. 할 수 있는 것이 없으면 비워 둔다 (긴 안내 문장 대신).
    관리자는 접수 케이스에서 배정하러 갈 수 있게 관리 화면 버튼을 둔다 (배정은 P8에서만 한다)."""
    from services import review
    from services.types import Status
    from ui.review_panels import BUTTONS, status_buttons  # 팀원 4 (상태 버튼은 허용된 것만)

    try:
        current = Status(case["status"])
        targets = [to for to in review.allowed_targets(actor, case) if (current, to) in BUTTONS]
    except Exception:
        current, targets = None, []
    if targets:
        status_buttons(actor, case)
    elif actor.role == "admin" and current == Status.RECEIVED:
        if st.button("관리에서 배정 →", type="tertiary", key="auth.bar.assign"):
            st.switch_page(P8)


def case_bar(actor: Actor, case: dict, active: str) -> None:
    """케이스 화면(P4~P7) 맨 위: 돌아가기·이전/다음 → ID·상태·정보·상태 버튼 → 탭."""
    from services import auth, cases
    from ui.common import mono, status_chip
    from ui.review_panels import fmt_time

    case_id = case.get("case_id") or case["_id"]
    page = dict(CASE_TABS)[active]
    origin = st.session_state.get(ORIGIN, P1)

    nav_l, nav_r = st.columns([5, 4], vertical_alignment="center")
    if nav_l.button(f"← {ORIGIN_LABELS.get(origin, '작업 목록으로')}", type="tertiary", key="auth.bar.back"):
        st.switch_page(origin)
    prev_id, next_id, pos, total = _neighbors(case_id)
    if total:
        b1, b2, b3 = nav_r.columns([3, 2, 3], vertical_alignment="center")
        if prev_id and b1.button(f"← {prev_id}", type="tertiary", key="auth.bar.prev"):
            open_case(prev_id, page=page)
        b2.markdown(f'<div style="white-space:nowrap;text-align:center;">{mono(f"{pos} / {total}")}</div>',
                    unsafe_allow_html=True)
        if next_id and b3.button(f"{next_id} →", type="tertiary", key="auth.bar.next"):
            open_case(next_id, page=page)

    try:
        emails = auth.user_emails([case.get("assignee_uid"), case.get("registered_by")])
    except Exception:
        emails = {}
    assignee = case.get("assignee_uid")
    head, actions = st.columns([3, 2], vertical_alignment="top")
    meta = (f"{html.escape(cases.EXAM_TYPES.get(case.get('exam_type'), case.get('exam_type') or '-'))} · "
            f"{html.escape(cases.body_site_label(case.get('body_site')))} · 영상 {mono(case.get('image_count', 0))}장"
            f" · 담당 {mono(emails.get(assignee, assignee) if assignee else '미배정')}"
            f" · 등록 {mono(emails.get(case.get('registered_by'), case.get('registered_by') or '-'))}"
            f" {mono(fmt_time(case.get('registered_at')))}")
    head.markdown(
        f'<div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px;">'
        f'<span style="font-size:1.35rem;font-weight:600;">{mono(case_id)}</span>{status_chip(case.get("status"))}'
        f'<span style="color:#8E949B;">{mono("v" + str(case.get("version")))}</span></div>'
        f'<div style="color:#AEB4BB;font-size:0.85rem;margin-top:4px;">{meta}</div>',
        unsafe_allow_html=True)
    with actions.container(key="auth_bar_actions"):
        _actions(actor, case)

    tabs = [(label, path) for label, path in CASE_TABS
            if not (path == P6 and actor.role == "registrar")]  # 유사 병변 검색은 검토자·관리자
    with st.container(key="auth_bar_tabs"):  # CSS가 밑줄 탭으로 그린다 (ui.common)
        for col, (label, path) in zip(st.columns(len(tabs) + 3)[:len(tabs)], tabs):
            if col.button(label, type="primary" if label == active else "secondary",
                          key=f"auth.bar.tab.{label}") and label != active:
                st.switch_page(path, query_params={"case_id": case_id})
    st.divider()
